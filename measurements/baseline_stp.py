#!/usr/bin/env python3
"""Mesures de reference sur le reseau classique STP (semaine 2, role R&M).

Remplit les « mesures de reference » de la section 6 du rapport, avec le
protocole de la section 9.8 (tableau 15) :
  - latence  : ping h1 -> h3, 100 paquets, N repetitions (defaut 5)
  - debit    : iperf3 -t 30 -J, h1 -> h3 seul, puis h1 -> h3 + h2 -> h4 en
               parallele (SC0) : montre que STP plafonne l'agregat a ~10 Mb/s
  - reconvergence STP : ping -i 0.01 -D h1 -> h3, coupure du lien s2-s4 (SC2)
               apres 5 s ; duree d'interruption = plus grand trou entre deux
               reponses ; pertes = paquets sans reponse. Repetitions (defaut 10).

Sorties (results/baseline_stp/) : fichiers bruts (ping_*.txt, iperf_*.json,
reconv_*.txt) + summary.csv (metrique, repetition, valeur) + stats affichees.

Lancer : sudo ./run.sh baseline            (campagne complete, ~35 min)
         sudo ./run.sh baseline --quick    (1 repetition de chaque, ~4 min)
"""
import argparse
import csv
import json
import os
import re
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'topo'))
from mininet.log import setLogLevel  # noqa: E402
from topo_common import RESULTS_DIR, log  # noqa: E402
from topo_classique import start_classic, STP_WAIT  # noqa: E402

OUT = os.path.join(RESULTS_DIR, 'baseline_stp')
CT = '--connect-timeout 3000'   # ms : echec rapide si le serveur ne repond pas


def parse_ping_rtt(text):
    """Ligne 'rtt min/avg/max/mdev = a/b/c/d ms' -> dict, et taux de perte."""
    m = re.search(r'= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms', text)
    loss = re.search(r'([\d.]+)% packet loss', text)
    res = dict(zip(('min', 'avg', 'max', 'mdev'), map(float, m.groups()))) if m else {}
    res['loss_pct'] = float(loss.group(1)) if loss else None
    return res


def parse_interruption(text, cut_time):
    """Sortie de 'ping -D -i 0.01' -> (interruption_s, paquets_perdus, retabli).

    interruption = plus grand ecart entre deux reponses consecutives autour de
    la coupure (instant cut_time, horloge de la VM) ; pertes = numeros icmp_seq
    manquants entre la premiere et la derniere reponse.
    """
    replies = [(float(t), int(s)) for t, s in
               re.findall(r'^\[(\d+\.\d+)\].*icmp_seq=(\d+)', text, re.M)]
    if len(replies) < 2:
        return None, None, False
    before = [r for r in replies if r[0] <= cut_time]
    after = [r for r in replies if r[0] > cut_time]
    if not after:
        return None, None, False          # jamais retabli pendant la mesure
    last_before = before[-1][0] if before else cut_time
    interruption = after[0][0] - last_before
    seqs = {s for _, s in replies}
    lost = (max(seqs) - min(seqs) + 1) - len(seqs)
    return interruption, lost, True


def iperf_mbps(js):
    try:
        d = json.loads(js[js.index('{'):])
        return d['end']['sum_received']['bits_per_second'] / 1e6
    except (ValueError, KeyError):
        return None


class Summary:
    def __init__(self):
        self.rows = []

    def add(self, metric, rep, value):
        self.rows.append((metric, rep, value))
        print(f'    {metric} #{rep}: {value}', flush=True)

    def save(self):
        with open(os.path.join(OUT, 'summary.csv'), 'w', newline='') as f:
            w = csv.writer(f)
            w.writerow(['metric', 'rep', 'value'])
            w.writerows(self.rows)

    def stats(self):
        by = {}
        for m, _, v in self.rows:
            if v is not None:
                by.setdefault(m, []).append(v)
        lines = ['metrique;n;moyenne;ecart_type;min;max']
        for m, vals in by.items():
            sd = statistics.stdev(vals) if len(vals) > 1 else 0.0
            lines.append(f'{m};{len(vals)};{statistics.mean(vals):.3f};{sd:.3f};'
                         f'{min(vals):.3f};{max(vals):.3f}')
        return '\n'.join(lines)


def measure_latency(net, s, reps, count):
    h1 = net.get('h1')
    h1.cmd('ping -c 3 -W 1 10.0.0.3')     # ARP / tables MAC remplies
    for i in range(1, reps + 1):
        out = h1.cmd(f'ping -c {count} -i 0.2 10.0.0.3')
        open(os.path.join(OUT, f'ping_h1h3_{i}.txt'), 'w').write(out)
        r = parse_ping_rtt(out)
        s.add('rtt_avg_ms_h1h3', i, r.get('avg'))
        s.add('rtt_mdev_ms_h1h3', i, r.get('mdev'))
        s.add('ping_loss_pct_h1h3', i, r.get('loss_pct'))


def measure_throughput(net, s, reps, duration):
    h1, h2, h3, h4 = net.get('h1', 'h2', 'h3', 'h4')
    h3.cmd('iperf3 -s -p 5201 >/dev/null 2>&1 &')
    h4.cmd('iperf3 -s -p 5202 >/dev/null 2>&1 &')
    time.sleep(1)
    for i in range(1, reps + 1):
        js = h1.cmd(f'iperf3 -c 10.0.0.3 -p 5201 -t {duration} -i 1 -J {CT}')
        open(os.path.join(OUT, f'iperf_single_{i}.json'), 'w').write(js)
        s.add('throughput_mbps_h1h3_seul', i, iperf_mbps(js))
        # SC0 : deux flux simultanes, comme SC1 cote SDN
        h2.cmd(f'iperf3 -c 10.0.0.4 -p 5202 -t {duration} -i 1 -J {CT} '
               f'> /tmp/iperf_h2h4.json 2>&1 &')
        js1 = h1.cmd(f'iperf3 -c 10.0.0.3 -p 5201 -t {duration} -i 1 -J {CT}')
        time.sleep(2)
        js2 = h2.cmd('cat /tmp/iperf_h2h4.json')
        open(os.path.join(OUT, f'iperf_parallel_h1h3_{i}.json'), 'w').write(js1)
        open(os.path.join(OUT, f'iperf_parallel_h2h4_{i}.json'), 'w').write(js2)
        a, b = iperf_mbps(js1), iperf_mbps(js2)
        s.add('throughput_mbps_parallele_h1h3', i, a)
        s.add('throughput_mbps_parallele_h2h4', i, b)
        s.add('throughput_mbps_agrege', i, (a + b) if a is not None and b is not None else None)
    h3.cmd('kill %iperf3')
    h4.cmd('kill %iperf3')


def measure_reconvergence(net, s, reps, observe):
    h1 = net.get('h1')
    for i in range(1, reps + 1):
        log(f'Reconvergence STP #{i} : coupure s2-s4')
        # pas de -w : ping s'arreterait aux premieres erreurs pendant la panne
        h1.cmd(f'ping -D -i 0.01 -c {int((observe + 5) / 0.01)} 10.0.0.3 '
               f'> /tmp/reconv.txt 2>&1 &')
        time.sleep(5)
        t_cut = time.time()
        net.configLinkStatus('s2', 's4', 'down')
        time.sleep(observe)
        h1.cmd('kill -INT %ping; wait')   # SIGINT : ping ecrit ses statistiques
        out = h1.cmd('cat /tmp/reconv.txt')
        open(os.path.join(OUT, f'reconv_s2s4_{i}.txt'), 'w').write(
            f'# coupure a {t_cut:.6f}\n' + out)
        intr, lost, ok = parse_interruption(out, t_cut)
        s.add('stp_interruption_s', i, intr)
        s.add('stp_pertes_paquets', i, lost)
        if not ok:
            print('    ATTENTION : trafic non retabli pendant la fenetre', flush=True)
        # Retablissement + attente de stabilite avant la repetition suivante
        net.configLinkStatus('s2', 's4', 'up')
        log(f'Lien retabli, attente de stabilite STP ({STP_WAIT} s)')
        time.sleep(STP_WAIT)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--userspace', action='store_true')
    p.add_argument('--quick', action='store_true', help='1 repetition de chaque')
    p.add_argument('--skip', nargs='*', default=[],
                   choices=['latency', 'throughput', 'reconvergence'])
    a = p.parse_args()
    reps_lat, reps_tp, reps_rc = (1, 1, 1) if a.quick else (5, 5, 10)
    duration = 10 if a.quick else 30

    setLogLevel('warning')
    os.makedirs(OUT, exist_ok=True)
    s = Summary()
    net, _topo = start_classic(a.userspace)
    try:
        if 'latency' not in a.skip:
            log('Latence (ping 100 paquets)')
            measure_latency(net, s, reps_lat, 100)
        if 'throughput' not in a.skip:
            log(f'Debit (iperf3 {duration} s)')
            measure_throughput(net, s, reps_tp, duration)
        if 'reconvergence' not in a.skip:
            log('Reconvergence STP apres coupure de s2-s4 (SC2)')
            measure_reconvergence(net, s, reps_rc, observe=60)
    finally:
        s.save()
        net.stop()
    st = s.stats()
    open(os.path.join(OUT, 'stats.csv'), 'w').write(st + '\n')
    print('\n===== Mesures de reference STP =====\n' + st.replace(';', '\t'))
    print(f'\nFichiers : {OUT}')


if __name__ == '__main__':
    main()
