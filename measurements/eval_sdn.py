#!/usr/bin/env python3
"""Final SDN benchmark (SC0-SC6 + transversal Flow-Mod & control-overhead metrics).

Run with: sudo ./run.sh eval [--quick] [--userspace]
"""
import argparse
from collections import Counter
import csv
import json
import os
import re
import shlex
import signal
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'topo'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mininet.log import setLogLevel  # noqa: E402
from campaign_utils import (  # noqa: E402
    interruption, parse_iperf, parse_iperf_intervals, parse_ping_replies,
)
from topo_common import (  # noqa: E402
    RESULTS_DIR, load_topology, wait_controller, wait_discovery,
)
from topo_sdn import start_sdn  # noqa: E402

RYU_BIN = os.path.join(ROOT, '.venv-ryu', 'bin', 'ryu-manager')
CTRL_SCRIPT = os.path.join(ROOT, 'controller', 'sdn_controller.py')
PIDFILE = '/tmp/sdn_ryu.pid'
OUT_DIR = os.path.join(RESULTS_DIR, 'eval')


def read_events(path=None):
    path = path or os.path.join(RESULTS_DIR, 'events.csv')
    if not os.path.exists(path):
        return []
    with open(path, newline='') as f:
        return list(csv.DictReader(f))


def parse_ping_rtt(text):
    m = re.search(r'= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms', text)
    loss = re.search(r'([\d.]+)% packet loss', text)
    return (
        float(m.group(2)) if m else None,
        float(loss.group(1)) if loss else None,
    )


def wait_for_listener(host, port, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        out = host.cmd(f"ss -ltn 'sport = :{port}'")
        if 'LISTEN' in out and f':{port}' in out:
            return
        time.sleep(0.1)
    raise RuntimeError(f'iperf3 server on port {port} did not become ready')


def run_iperf_pair(h1, h2, h3, h4, duration, prefix):
    p1 = os.path.join(OUT_DIR, f'{prefix}_h1h3.json')
    p2 = os.path.join(OUT_DIR, f'{prefix}_h2h4.json')
    s1 = os.path.join(OUT_DIR, f'{prefix}_h1h3.exit')
    s2 = os.path.join(OUT_DIR, f'{prefix}_h2h4.exit')
    for fpath in (p1, p2, s1, s2):
        if os.path.exists(fpath):
            os.remove(fpath)
    h3.cmd(f'iperf3 -s -1 -p 5201 >/dev/null 2>&1 &')
    h4.cmd(f'iperf3 -s -1 -p 5202 >/dev/null 2>&1 &')
    wait_for_listener(h3, 5201)
    wait_for_listener(h4, 5202)
    h1.cmd(
        f'(iperf3 -c 10.0.0.3 -p 5201 -t {duration} -i 1 -J --get-server-output '
        f'> {shlex.quote(p1)} 2>&1; printf "%s\\n" "$?" > {shlex.quote(s1)}) '
        f'</dev/null >/dev/null 2>&1 &'
    )
    h2.cmd(
        f'(iperf3 -c 10.0.0.4 -p 5202 -t {duration} -i 1 -J --get-server-output '
        f'> {shlex.quote(p2)} 2>&1; printf "%s\\n" "$?" > {shlex.quote(s2)}) '
        f'</dev/null >/dev/null 2>&1 &'
    )
    deadline = time.monotonic() + duration + 30
    while not (os.path.isfile(s1) and os.path.isfile(s2)):
        if time.monotonic() >= deadline:
            raise RuntimeError('parallel iperf3 did not finish in time')
        time.sleep(0.2)
    with open(p1) as f:
        r1 = parse_iperf(f.read())
    with open(p2) as f:
        r2 = parse_iperf(f.read())
    return r1, r2, p1, p2


def measure_sc0(net, duration):
    h1, h3 = net.get('h1', 'h3')
    ping_out = h1.cmd('ping -c 50 -i 0.02 10.0.0.3')
    rtt_ms, loss_pct = parse_ping_rtt(ping_out)
    out_json = os.path.join(OUT_DIR, 'sc0_h1h3.json')
    h3.cmd('iperf3 -s -1 -p 5201 >/dev/null 2>&1 &')
    wait_for_listener(h3, 5201)
    raw = h1.cmd(f'iperf3 -c 10.0.0.3 -p 5201 -t {duration} -i 1 -J')
    with open(out_json, 'w') as f:
        f.write(raw)
    mbps = parse_iperf(raw)
    return {
        'throughput_h1h3_mbps': round(mbps, 3),
        'rtt_avg_ms': round(rtt_ms, 3) if rtt_ms is not None else None,
        'loss_pct': loss_pct,
    }


def measure_sc1(net, duration):
    h1, h2, h3, h4 = net.get('h1', 'h2', 'h3', 'h4')
    pcap_path = os.path.join(OUT_DIR, 'sc1_control.pcap')
    tcpdump = subprocess.Popen(
        ['tcpdump', '-i', 'lo', '-U', '-w', pcap_path, 'tcp port 6653'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    t_start = time.time()
    try:
        r1, r2, p1, p2 = run_iperf_pair(h1, h2, h3, h4, duration, 'sc1')
    finally:
        t_end = time.time()
        tcpdump.send_signal(signal.SIGINT)
        tcpdump.wait(timeout=5)

    events = [e for e in read_events() if t_start <= float(e['t']) <= t_end + 1.0]
    cong_times = [float(e['t']) for e in events if e['event'] == 'congestion']
    reroute_times = [
        float(e['t']) for e in events
        if e['event'] == 'reroute' and 'reason=congestion' in e.get('detail', '')
    ]
    reaction_s = None
    if cong_times and reroute_times:
        after = [rt for rt in reroute_times if rt >= cong_times[0]]
        if after:
            reaction_s = round(after[0] - cong_times[0], 3)

    # Save per-second receiver-side series for plotting
    series_rows = []
    for label, path in (('h1h3', p1), ('h2h4', p2)):
        with open(path) as f:
            data = json.load(f)
        try:
            _, samples = parse_iperf_intervals(data)
            for midpoint, mbps in samples:
                series_rows.append({
                    'flow': label,
                    't': round(midpoint, 2),
                    'mbps': round(mbps, 3),
                })
        except ValueError:
            for iv in data.get('intervals', []):
                s = iv.get('sum', {})
                series_rows.append({
                    'flow': label,
                    't': round((float(s.get('start', 0)) + float(s.get('end', 0))) / 2, 2),
                    'mbps': round(float(s.get('bits_per_second', 0)) / 1e6, 3),
                })
    with open(os.path.join(OUT_DIR, 'sc1_series.csv'), 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['flow', 't', 'mbps'])
        w.writeheader()
        w.writerows(series_rows)

    ctrl_kbps = measure_control_overhead_kbps(pcap_path, max(1.0, t_end - t_start))
    return {
        'throughput_h1h3_mbps': round(r1, 3),
        'throughput_h2h4_mbps': round(r2, 3),
        'aggregate_mbps': round(r1 + r2, 3),
        'congestion_reaction_s': reaction_s,
        'reroutes_congestion': len(reroute_times),
        'non_lldp_control_kbps': ctrl_kbps,
    }


def measure_control_overhead_kbps(pcap_path, duration_s):
    if not os.path.isfile(pcap_path):
        return None
    with open(pcap_path, 'rb') as pcap_file:
        out = subprocess.run(
            ['tshark', '-r', '-', '-Y', 'openflow_v4 && !lldp',
             '-T', 'fields', '-e', 'frame.len', '-e', 'frame.time_relative'],
            stdin=pcap_file, capture_output=True, text=True,
        )
    if out.returncode != 0:
        return None
    total_bytes = 0
    max_rel = 0.0
    for line in out.stdout.splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            total_bytes += int(parts[0])
            if len(parts) > 1:
                try:
                    max_rel = max(max_rel, float(parts[1]))
                except ValueError:
                    pass
    dur = max_rel if max_rel > 0 else duration_s
    return round((total_bytes * 8) / dur / 1000.0, 3)


def measure_link_cut(net, scenario, sw_a, sw_b, observe_s=15):
    h1 = net.get('h1')
    ping_log = os.path.join(OUT_DIR, f'{scenario.lower()}_ping.txt')
    pid_file = os.path.join(OUT_DIR, f'{scenario.lower()}_ping.pid')
    for fpath in (ping_log, pid_file):
        if os.path.exists(fpath):
            os.remove(fpath)
    count = int((observe_s + 20) / 0.01)
    h1.cmd(
        f'ping -D -i 0.01 -c {count} 10.0.0.3 > {shlex.quote(ping_log)} 2>&1 '
        f'& echo $! > {shlex.quote(pid_file)}'
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if os.path.isfile(ping_log):
            with open(ping_log) as f:
                if len(parse_ping_replies(f.read())) >= 5:
                    break
        time.sleep(0.1)
    time.sleep(1.0)
    t_before_cut = time.time()
    net.configLinkStatus(sw_a, sw_b, 'down')
    cut_epoch = time.time()
    time.sleep(observe_s)
    with open(pid_file) as f:
        pid = int(f.read().strip())
    h1.cmd(f'kill -INT {pid} 2>/dev/null; wait {pid}')
    with open(ping_log) as f:
        text = f.read()
    recovery_s, missed = interruption(text, cut_epoch)
    if recovery_s is None:
        replies = parse_ping_replies(text)
        for prev, curr in zip(replies, replies[1:]):
            if curr[0] >= t_before_cut - 0.5 and curr[1] > prev[1] + 1:
                recovery_s = max(0.0, curr[0] - prev[0])
                missed = curr[1] - prev[1] - 1
                break
    return {
        'link': f'{sw_a}-{sw_b}',
        'recovery_s': round(recovery_s, 4) if recovery_s is not None else None,
        'lost_packets': missed,
    }


def measure_sc4_recovery_stability(net, observe_s=30):
    t_up = time.time()
    net.configLinkStatus('s2', 's4', 'up')
    time.sleep(observe_s)
    events = [e for e in read_events() if float(e['t']) >= t_up]
    reroutes = [e for e in events if e['event'] == 'reroute']
    per_flow = Counter((r.get('src', ''), r.get('dst', '')) for r in reroutes)
    max_per_flow = max(per_flow.values(), default=0)
    h1 = net.get('h1')
    ping_out = h1.cmd('ping -c 10 -i 0.1 10.0.0.3')
    _, loss_pct = parse_ping_rtt(ping_out)
    return {
        'observe_s': observe_s,
        'reroute_count': len(reroutes),
        'max_reroutes_per_flow': max_per_flow,
        'flapping_detected': max_per_flow > 1,
        'loss_pct': loss_pct,
    }


def measure_sc5_controller_stop(net, topo):
    # Ensure active flows exist before stopping controller
    loss_before = net.pingAll(timeout=2)
    if os.path.isfile(PIDFILE):
        with open(PIDFILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, signal.SIGTERM)
    subprocess.run(['pkill', '-f', 'ryu-manager.*sdn_controller.py'], check=False)
    time.sleep(1.0)
    h1 = net.get('h1')
    out_during = h1.cmd('ping -c 20 -i 0.1 10.0.0.3')
    _, loss_during = parse_ping_rtt(out_during)

    # Restart controller so subsequent tests and teardown remain clean
    log_path = os.path.join(RESULTS_DIR, 'controller_sc5_restart.log')
    with open(log_path, 'w') as logf:
        proc = subprocess.Popen(
            [RYU_BIN, '--observe-links', '--ofp-tcp-listen-port', '6653', CTRL_SCRIPT],
            stdout=logf, stderr=subprocess.STDOUT,
        )
    with open(PIDFILE, 'w') as f:
        f.write(str(proc.pid))
    connected = wait_controller(net, timeout=15)
    state = wait_discovery(topo, timeout=15)
    core_up = state.get('core_links_up', 0) if state else 0
    return {
        'loss_before_pct': loss_before,
        'loss_without_controller_pct': loss_during,
        'reconnected': connected,
        'core_links_recovered': core_up,
    }


def measure_sc6_core_isolation(net):
    net.configLinkStatus('s1', 's2', 'down')
    net.configLinkStatus('s1', 's3', 'down')
    time.sleep(2.0)
    loss_isolated = net.pingAll(timeout=1)
    net.configLinkStatus('s1', 's2', 'up')
    net.configLinkStatus('s1', 's3', 'up')
    time.sleep(6.0)
    loss_restored = net.pingAll(timeout=2)
    return {
        'loss_isolated_pct': loss_isolated,
        'loss_restored_pct': loss_restored,
    }


def main():
    parser = argparse.ArgumentParser(description='Final SDN Benchmark (SC0-SC6)')
    parser.add_argument('--userspace', action='store_true')
    parser.add_argument('--quick', action='store_true')
    args = parser.parse_args()

    setLogLevel('warning')
    os.makedirs(OUT_DIR, exist_ok=True)
    duration = 12 if args.quick else 30
    sc4_wait = 15 if args.quick else 30

    net, topo, _ = start_sdn(args.userspace)
    results = {}
    try:
        net.pingAll(timeout=2)
        time.sleep(2.0)

        print('=== SC0: Nominal single-flow TCP & RTT ===', flush=True)
        results['SC0'] = measure_sc0(net, duration)
        print('SC0:', results['SC0'], flush=True)

        print('=== SC1: Parallel load (h1->h3 + h2->h4) & congestion reaction ===', flush=True)
        results['SC1'] = measure_sc1(net, duration)
        print('SC1:', results['SC1'], flush=True)

        print('=== SC2: s2-s4 link cut interruption ===', flush=True)
        results['SC2'] = measure_link_cut(net, 'SC2', 's2', 's4', observe_s=10 if args.quick else 15)
        print('SC2:', results['SC2'], flush=True)

        print('=== SC4: s2-s4 recovery stability ===', flush=True)
        results['SC4'] = measure_sc4_recovery_stability(net, observe_s=sc4_wait)
        print('SC4:', results['SC4'], flush=True)

        print('=== SC3: s1-s2 link cut failover ===', flush=True)
        results['SC3'] = measure_link_cut(net, 'SC3', 's1', 's2', observe_s=10 if args.quick else 15)
        net.configLinkStatus('s1', 's2', 'up')
        time.sleep(5.0)
        print('SC3:', results['SC3'], flush=True)

        # Snapshot events.csv before SC5 restarts the controller
        events_before_sc5 = read_events()
        with open(os.path.join(OUT_DIR, 'events_sc0_sc4.csv'), 'w', newline='') as f:
            if events_before_sc5:
                w = csv.DictWriter(f, fieldnames=events_before_sc5[0].keys())
                w.writeheader()
                w.writerows(events_before_sc5)

        inst_durs = [
            float(e['duration_ms']) for e in events_before_sc5
            if e['event'] == 'rules_installed' and e.get('duration_ms')
        ]
        results['transversal'] = {
            'flow_mod_median_ms': round(statistics.median(inst_durs), 3) if inst_durs else None,
            'flow_mod_max_ms': round(max(inst_durs), 3) if inst_durs else None,
            'non_lldp_control_kbps': results['SC1'].get('non_lldp_control_kbps'),
        }

        print('=== SC5: Controller stop (failMode=secure continuity) ===', flush=True)
        results['SC5'] = measure_sc5_controller_stop(net, topo)
        print('SC5:', results['SC5'], flush=True)

        print('=== SC6: Core isolation & recovery ===', flush=True)
        results['SC6'] = measure_sc6_core_isolation(net)
        print('SC6:', results['SC6'], flush=True)
    finally:
        net.stop()

    summary_json = os.path.join(OUT_DIR, 'eval_sdn_summary.json')
    with open(summary_json, 'w') as f:
        json.dump(results, f, indent=2)
    print('\nSaved evaluation summary:', summary_json)
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
