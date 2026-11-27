#!/usr/bin/env python3
"""T1 (EF1) : les ports et les debits/delais du reseau deploye correspondent aux
tableaux 1 a 3 du rapport (donc a config/topology.json).

Trois verifications :
  1. Ports   : ovs-ofctl show -> numero OpenFlow de chaque interface == topology.json
  2. tc      : sur CHAQUE interface de chaque lien, la classe htb a le debit attendu
               et le qdisc netem le delai attendu (verifie lien par lien).
  3. Mesure  : ping et iperf3 h1 -> h3 sur le chemin utilise (A) :
               RTT ~ 2 x (1+5+5+1) = 24 ms, debit ~ 10 Mb/s (goulot du chemin A).
     Les liens de coeur ne sont pas mesurables un par un avec iperf3 (les hotes
     ne sont que sur s1 et s4) : la verification 2 couvre chaque lien, la 3 confirme
     que tc limite bien le trafic reel.

Lancer : sudo ./run.sh t1    (ou : sudo python3 tests/t1_topology.py --mode classic)
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'topo'))
from mininet.log import setLogLevel   # noqa: E402
from topo_common import (load_topology, build_net, set_stp_priorities,  # noqa: E402
                         fix_userspace_offload, RESULTS_DIR)  # noqa: E402

RATE_UNITS = {'': 1e-6, 'K': 1e-3, 'M': 1.0, 'G': 1e3}
TIME_UNITS = {'us': 1e-3, 'ms': 1.0, 's': 1e3}


def parse_htb_rate(text):
    """'class htb 5:1 root ... rate 10Mbit ceil ...' -> 10.0 (Mb/s) ou None."""
    m = re.search(r'class htb \S+ .*?\brate (\d+(?:\.\d+)?)([KMG]?)bit', text)
    return float(m.group(1)) * RATE_UNITS[m.group(2)] if m else None


def parse_netem_delay(text):
    """'qdisc netem 10: ... delay 5ms' -> 5.0 (ms) ou None."""
    m = re.search(r'qdisc netem .*?\bdelay (\d+(?:\.\d+)?)(us|ms|s)\b', text)
    return float(m.group(1)) * TIME_UNITS[m.group(2)] if m else None


def ofport_map(switch):
    """{nom_interface: numero_port_OpenFlow} via ovs-ofctl show."""
    out = subprocess.run(['ovs-ofctl', '-O', 'OpenFlow13', 'show', switch],
                         capture_output=True, text=True).stdout
    return {name: int(num) for num, name in re.findall(r'^\s*(\d+)\((\S+)\):', out, re.M)}


class Report:
    def __init__(self):
        self.rows, self.ok = [], True

    def check(self, label, ok, detail=''):
        self.rows.append(f"[{'OK ' if ok else 'ECHEC'}] {label} {detail}")
        self.ok = self.ok and ok
        print(self.rows[-1], flush=True)


def expected_interfaces(topo):
    """[(switch, port, bw, delay, description)] pour toutes les extremites de lien."""
    res = []
    for h in topo['hosts']:
        res.append((h['switch'], h['port'], h['bw_mbps'], h['delay_ms'], f"{h['switch']}-{h['name']}"))
    for l in topo['core_links']:
        d = f"{l['a']}-{l['b']}"
        res.append((l['a'], l['a_port'], l['bw_mbps'], l['delay_ms'], d))
        res.append((l['b'], l['b_port'], l['bw_mbps'], l['delay_ms'], d))
    return res


def run(mode, userspace, skip_measure):
    topo = load_topology()
    net = build_net(topo, mode, userspace=userspace)
    net.build()
    net.start()
    if userspace:
        fix_userspace_offload(net)
    r = Report()
    try:
        if mode == 'classic':
            set_stp_priorities(net, topo)
        print(f'\n===== T1 - reseau {mode} =====')

        # 1. Numerotation des ports
        for s in topo['switches']:
            got = ofport_map(s['name'])
            for sw, port, _bw, _d, desc in expected_interfaces(topo):
                if sw != s['name']:
                    continue
                intf = f'{sw}-eth{port}'
                r.check(f'port {intf:9s} ({desc})', got.get(intf) == port,
                        f'attendu {port}, lu {got.get(intf)}')

        # 2. Parametres tc de chaque interface
        for sw, port, bw, delay, desc in expected_interfaces(topo):
            intf = f'{sw}-eth{port}'
            node = net.get(sw)
            rate = parse_htb_rate(node.cmd(f'tc class show dev {intf}'))
            dly = parse_netem_delay(node.cmd(f'tc qdisc show dev {intf}'))
            r.check(f'tc {intf:9s} ({desc})',
                    rate is not None and abs(rate - bw) < 0.01 * bw and
                    dly is not None and abs(dly - delay) < 0.01,
                    f'debit {rate} / {bw} Mb/s, delai {dly} / {delay} ms')

        # 3. Mesure de bout en bout h1 -> h3
        if not skip_measure:
            wait = 45 if mode == 'classic' else 3
            print(f'(attente {wait} s : convergence STP / controleur)', flush=True)
            time.sleep(wait)
            h1, h3 = net.get('h1', 'h3')
            h1.cmd('ping -c 3 -W 1 10.0.0.3')                  # ARP + regles
            out = h1.cmd('ping -c 20 -i 0.2 10.0.0.3')
            m = re.search(r'= [\d.]+/([\d.]+)/', out)
            rtt = float(m.group(1)) if m else None
            r.check('RTT h1->h3 (attendu ~24 ms)',
                    rtt is not None and 22 <= rtt <= 30, f'moyen {rtt} ms')
            h3.cmd('iperf3 -s -1 -p 5201 >/dev/null 2>&1 &')
            time.sleep(0.5)
            js = h1.cmd('iperf3 -c 10.0.0.3 -p 5201 -t 10 -J --connect-timeout 3000')
            try:
                bps = json.loads(js[js.index('{'):])['end']['sum_received']['bits_per_second']
                mbps = bps / 1e6
            except (ValueError, KeyError):
                mbps = None
            r.check('debit h1->h3 chemin A (attendu 8.5 a 10 Mb/s)',
                    mbps is not None and 8.5 <= mbps <= 10.5, f'{mbps and round(mbps, 2)} Mb/s')
    finally:
        net.stop()

    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(os.path.join(RESULTS_DIR, f't1_{mode}.txt'), 'w') as f:
        f.write('\n'.join(r.rows) + f"\nRESULTAT T1 {mode}: {'REUSSI' if r.ok else 'ECHEC'}\n")
    print(f"RESULTAT T1 {mode}: {'REUSSI' if r.ok else 'ECHEC'}")
    return r.ok


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['classic', 'sdn'], default='sdn')
    p.add_argument('--userspace', action='store_true')
    p.add_argument('--skip-measure', action='store_true',
                   help='ports et tc seulement (pas de ping/iperf3)')
    a = p.parse_args()
    setLogLevel('warning')
    sys.exit(0 if run(a.mode, a.userspace, a.skip_measure) else 1)
