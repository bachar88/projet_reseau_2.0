import argparse
import csv
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'topo'))
from mininet.log import setLogLevel
from topo_common import RESULTS_DIR
from topo_sdn import start_sdn


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--userspace', action='store_true')
    args = parser.parse_args()
    setLogLevel('warning')
    rows = []
    net, topo, _ = start_sdn(args.userspace)
    try:
        loss = net.pingAll(timeout=2)
        time.sleep(3)
        hosts = {host['name']: host for host in topo['hosts']}
        source, destination = hosts['h1'], hosts['h3']
        h1, h3 = net.get(source['name'], destination['name'])
        h3.cmd('iperf3 -s -1 -p 5201 >/dev/null 2>&1 &')
        time.sleep(0.5)
        started = time.time()
        output = h1.cmd(f"iperf3 -c {destination['ip']} -p 5201 -u -b 5M -t 10 -J")
        finished = time.time()
        result = json.loads(output[output.index('{'):])
        measured = result['end']['sum_received']['bits_per_second'] / 1e6
        path = topo['named_paths']['A']
        port = next(link for link in topo['core_links']
                    if link['a'] == path[0] and link['b'] == path[1])
        dpid = next(switch['dpid'] for switch in topo['switches']
                    if switch['name'] == path[0])
        with open(os.path.join(RESULTS_DIR, 'events.csv'), newline='') as f:
            samples = [
                row['detail']
                for row in csv.DictReader(f)
                if row['event'] == 'link_stats'
                and row['dpid'] == str(dpid)
                and row['port'] == str(port['a_port'])
                and started <= float(row['t']) <= finished
            ]
        utilizations = []
        for detail in samples:
            fields = dict(part.split('=', 1) for part in detail.split() if '=' in part)
            if 'utilization_pct' in fields:
                utilizations.append(float(fields['utilization_pct']))
        reported = sum(utilizations) / len(utilizations) if utilizations else None
        expected = measured / port['bw_mbps'] * 100
        close = (len(utilizations) >= 3 and reported is not None and expected > 0 and
                 abs(reported - expected) / expected <= 0.3)
        rows.extend([
            f'[{"OK" if loss == 0 else "FAIL"}] T2 baseline ping loss={loss}%',
            f'[{"OK" if close else "FAIL"}] T5 iperf3_utilization={expected:.2f}% '
            f'monitored={reported if reported is not None else "missing"}% '
            f'samples={len(utilizations)}'
        ])
    finally:
        net.stop()
    os.makedirs(RESULTS_DIR, exist_ok=True)
    passed = all(row.startswith('[OK]') for row in rows)
    with open(os.path.join(RESULTS_DIR, 'validation_t5.txt'), 'w') as f:
        f.write('\n'.join(rows) + f"\nRESULTAT T5: {'REUSSI' if passed else 'ECHEC'}\n")
    print('\n'.join(rows))
    print(f"RESULTAT T5: {'REUSSI' if passed else 'ECHEC'}")
    sys.exit(0 if passed else 1)


if __name__ == '__main__':
    main()
