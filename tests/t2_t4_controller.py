#!/usr/bin/env python3
"""Tests de validation de la semaine 3 (rapport, tableau 16).

T2 (EF2, ENF9) : pingAll a 0 % de perte, et pas de tempete de diffusion
                 (compteurs des ports de coeur bornes pendant le pingAll).
T3 (EF3)       : les 5 liens de coeur sont decouverts, sans ecart avec topology.json.
T4 (EF4, EF5)  : pour chacun des 12 couples orientes, une chaine de regles
                 priority=50 mene du port de l'hote source au port de l'hote
                 destination (suivie commutateur par commutateur dans dump-flows),
                 et le temps d'installation est journalise dans events.csv.

Prerequis : controleur lance (sudo ./run.sh t2t4 s'en charge).
"""
import argparse
import csv
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'topo'))
from mininet.log import setLogLevel  # noqa: E402
from topo_common import RESULTS_DIR  # noqa: E402
from topo_sdn import start_sdn  # noqa: E402

STORM_LIMIT = 2000      # paquets sur tous les ports de coeur pendant le pingAll


def ofctl(*args):
    return subprocess.run(['ovs-ofctl', '-O', 'OpenFlow13', *args],
                          capture_output=True, text=True).stdout


def core_tx_packets(topo):
    """Somme des paquets emis sur les ports de coeur (dump-ports)."""
    total = 0
    for l in topo['core_links']:
        for sw, port in ((l['a'], l['a_port']), (l['b'], l['b_port'])):
            out = ofctl('dump-ports', sw, str(port))
            m = re.search(r'tx pkts=(\d+)', out)
            total += int(m.group(1)) if m else 0
    return total


def path_rules(switch):
    """{(src_ip, dst_ip): port_sortie} pour les regles priority=50 du commutateur."""
    rules = {}
    for line in ofctl('dump-flows', switch).splitlines():
        if 'priority=50' not in line:
            continue
        src = re.search(r'nw_src=([\d.]+)', line)
        dst = re.search(r'nw_dst=([\d.]+)', line)
        out = re.search(r'actions=output:"?[\w-]*?(\d+)"?', line)
        if src and dst and out:
            rules[(src.group(1), dst.group(1))] = int(out.group(1))
    return rules


def follow(topo, rules, src, dst):
    """Suit les regles depuis le commutateur de src. Retourne la liste des sauts."""
    neighbor = {}
    for l in topo['core_links']:
        neighbor[(l['a'], l['a_port'])] = l['b']
        neighbor[(l['b'], l['b_port'])] = l['a']
    sw, hops = src['switch'], []
    for _ in range(len(topo['switches']) + 1):     # garde-fou anti-boucle
        port = rules[sw].get((src['ip'], dst['ip']))
        if port is None:
            return hops, False
        hops.append(sw)
        if (sw, port) == (dst['switch'], dst['port']):
            return hops, True
        if (sw, port) not in neighbor:
            return hops, False
        sw = neighbor[(sw, port)]
    return hops, False


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--userspace', action='store_true')
    a = p.parse_args()
    setLogLevel('warning')
    rows, ok_all = [], True

    def check(label, ok, detail=''):
        nonlocal ok_all
        rows.append(f"[{'OK ' if ok else 'ECHEC'}] {label} {detail}")
        ok_all = ok_all and ok
        print(rows[-1], flush=True)

    net, topo, state = start_sdn(a.userspace)
    try:
        # ---- T3
        n = state.get('core_links_up') if state else 0
        check('T3 liens de coeur decouverts', n == len(topo['core_links']),
              f'{n}/{len(topo["core_links"])}')
        check('T3 aucun ecart avec topology.json',
              bool(state) and not state.get('mismatches'),
              str(state.get('mismatches') if state else 'pas d\'etat'))
        check('T3 commutateurs connectes',
              bool(state) and len(state['switches']) == len(topo['switches']),
              f"{len(state['switches']) if state else 0}/{len(topo['switches'])}")

        # ---- T2
        before = core_tx_packets(topo)
        loss = net.pingAll(timeout=2)
        time.sleep(1)
        delta = core_tx_packets(topo) - before
        check('T2 pingAll', loss == 0, f'{loss}% de perte')
        check('T2 pas de tempete de diffusion', delta < STORM_LIMIT,
              f'{delta} paquets sur les ports de coeur (< {STORM_LIMIT})')

        # ---- T4
        rules = {s['name']: path_rules(s['name']) for s in topo['switches']}
        hosts = topo['hosts']
        pairs = [(s, d) for s in hosts for d in hosts if s is not d]
        good = 0
        for s, d in pairs:
            hops, ok = follow(topo, rules, s, d)
            good += ok
            check(f"T4 regles {s['name']}->{d['name']}", ok, '-'.join(hops))
        check('T4 couples orientes couverts', good == len(pairs),
              f'{good}/{len(pairs)}')
        with open(os.path.join(RESULTS_DIR, 'events.csv')) as f:
            inst = [r for r in csv.DictReader(f) if r['event'] == 'rules_installed']
        logged = {(r['src'], r['dst']) for r in inst if r['duration_ms']}
        check('T4 temps d\'installation journalises',
              all((s['ip'], d['ip']) in logged for s, d in pairs),
              f'{len(logged)}/{len(pairs)} couples dans events.csv')
        if inst:
            durs = sorted(float(r['duration_ms']) for r in inst)
            check('T4 temps d\'installation < 100 ms (ENF2)', durs[-1] < 100,
                  f'median {durs[len(durs) // 2]:.2f} ms, max {durs[-1]:.2f} ms')
    finally:
        net.stop()

    res = 'REUSSI' if ok_all else 'ECHEC'
    with open(os.path.join(RESULTS_DIR, 'validation_t2_t4.txt'), 'w') as f:
        f.write('\n'.join(rows) + f'\nRESULTAT T2-T4: {res}\n')
    print(f'RESULTAT T2-T4: {res}')
    sys.exit(0 if ok_all else 1)


if __name__ == '__main__':
    main()
