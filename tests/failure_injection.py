import argparse
import csv
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'topo'))
from mininet.log import setLogLevel
from topo_common import RESULTS_DIR
from topo_sdn import start_sdn

LINK_WAIT = 8


def read_events():
    with open(os.path.join(RESULTS_DIR, 'events.csv'), newline='') as f:
        return list(csv.DictReader(f))


def find_link(net, names):
    return next(item for item in net.links
                if {item.intf1.node.name, item.intf2.node.name} == set(names))


def check(rows, label, ok, detail=''):
    rows.append(f'[{"OK" if ok else "FAIL"}] {label} {detail}'.rstrip())


def link_events(events, event, names):
    return any(row['event'] == event and all(name in row['detail'] for name in names)
               for row in events)


def run_link_recovery(net, topo, rows):
    names = topo['named_paths']['A'][:2]
    hosts = {host['name']: host for host in topo['hosts']}
    source, destination = hosts['h1'], hosts['h3']
    link = find_link(net, names)
    net.pingAll(timeout=2)
    link.intf1.ifconfig('down')
    time.sleep(LINK_WAIT)
    loss = net.pingAll(timeout=2)
    events = read_events()
    rerouted = any(
        row['event'] == 'reroute' and row['src'] == source['ip'] and
        row['dst'] == destination['ip'] and row['path'] != 'A'
        for row in events)
    check(rows, 'link-down detected', link_events(events, 'link_down', names))
    check(rows, 'alternate path installed', rerouted)
    check(rows, 'connectivity maintained', loss == 0, f'loss={loss}%')
    link.intf1.ifconfig('up')
    time.sleep(LINK_WAIT)
    loss = net.pingAll(timeout=2)
    events = read_events()
    check(rows, 'link-up detected', link_events(events, 'link_up', names))
    check(rows, 'connectivity restored', loss == 0, f'loss={loss}%')


def run_flapping(net, topo, rows):
    names = topo['named_paths']['A'][:2]
    link = find_link(net, names)
    for _ in range(2):
        link.intf1.ifconfig('down')
        time.sleep(LINK_WAIT)
        link.intf1.ifconfig('up')
        time.sleep(LINK_WAIT)
    loss = net.pingAll(timeout=2)
    events = read_events()
    downs = sum(row['event'] == 'link_down' and
                all(name in row['detail'] for name in names) for row in events)
    ups = sum(row['event'] == 'link_up' and
              all(name in row['detail'] for name in names) for row in events)
    check(rows, 'link flapping transitions recorded', downs >= 2 and ups >= 2,
          f'down={downs} up={ups}')
    check(rows, 'connectivity after flapping', loss == 0, f'loss={loss}%')


def run_partition(net, topo, rows):
    links = [find_link(net, path[:2]) for path in
             (topo['named_paths']['A'], topo['named_paths']['B'])]
    for link in links:
        link.intf1.ifconfig('down')
    time.sleep(LINK_WAIT)
    loss = net.pingAll(timeout=2)
    events = read_events()
    unreachable = any(row['event'] == 'unreachable' for row in events)
    check(rows, 'partition reported unreachable', loss > 0 and unreachable,
          f'loss={loss}%')
    for link in links:
        link.intf1.ifconfig('up')
    time.sleep(LINK_WAIT)
    loss = net.pingAll(timeout=2)
    check(rows, 'connectivity after partition restore', loss == 0,
          f'loss={loss}%')


def run_congestion(net, topo, rows):
    net.pingAll(timeout=2)
    time.sleep(3)
    hosts = {host['name']: host for host in topo['hosts']}
    source, destination = hosts['h1'], hosts['h3']
    source2, destination2 = hosts['h2'], hosts['h4']
    h1, h2, h3, h4 = net.get(source['name'], source2['name'],
                             destination['name'], destination2['name'])
    h3.cmd('iperf3 -s -1 -p 5201 >/dev/null 2>&1 &')
    h4.cmd('iperf3 -s -1 -p 5202 >/dev/null 2>&1 &')
    time.sleep(0.5)
    started = time.time()
    h2.cmd(f"iperf3 -c {destination2['ip']} -p 5202 -u -b 5M -t 10 -J >/dev/null 2>&1 &")
    h1.cmd(f"iperf3 -c {destination['ip']} -p 5201 -u -b 4.5M -t 10 -J")
    time.sleep(1)
    events = [row for row in read_events() if float(row['t']) >= started]
    source_switch = next(s for s in topo['switches']
                         if s['name'] == topo['named_paths']['A'][0])
    source_port = next(l['a_port'] for l in topo['core_links']
                       if l['a'] == topo['named_paths']['A'][0]
                       and l['b'] == topo['named_paths']['A'][1])
    congested = any(row['event'] == 'congestion'
                    and row['dpid'] == str(source_switch['dpid'])
                    and row['port'] == str(source_port) for row in events)
    rerouted = any(row['event'] == 'reroute' and row['src'] in (source['ip'], source2['ip'])
                   and row['path'] != 'A' for row in events)
    check(rows, 'congestion detected on path A', congested)
    check(rows, 'flow moved to an alternate path', rerouted)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--userspace', action='store_true')
    parser.add_argument('--scenario',
                        choices=['link', 'flap', 'partition', 'congestion', 'all'],
                        default='link')
    args = parser.parse_args()
    setLogLevel('warning')
    checks = []
    net, topo, _ = start_sdn(args.userspace)
    try:
        scenarios = {
            'link': lambda: run_link_recovery(net, topo, checks),
            'flap': lambda: run_flapping(net, topo, checks),
            'partition': lambda: run_partition(net, topo, checks),
            'congestion': lambda: run_congestion(net, topo, checks)
        }
        selected = scenarios if args.scenario == 'all' else {args.scenario: scenarios[args.scenario]}
        for run in selected.values():
            run()
    finally:
        net.stop()
    passed = all(row.startswith('[OK]') for row in checks)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(os.path.join(RESULTS_DIR, 'validation_failure_injection.txt'), 'w') as f:
        f.write('\n'.join(checks) +
                f"\nRESULTAT FAILURE INJECTION: {'REUSSI' if passed else 'ECHEC'}\n")
    print('\n'.join(checks))
    print(f"RESULTAT FAILURE INJECTION: {'REUSSI' if passed else 'ECHEC'}")
    sys.exit(0 if passed else 1)


if __name__ == '__main__':
    main()
