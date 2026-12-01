#!/usr/bin/env python3
"""Automated Week 7 measurement campaign: SC0-SC3, classic/STP and SDN L1."""
import argparse
import csv
import os
import re
import shlex
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'topo'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mininet.log import setLogLevel
from campaign_utils import interruption, parse_iperf, parse_ping_replies
from topo_common import RESULTS_DIR
from topo_classique import start_classic, STP_WAIT
from topo_sdn import start_sdn

OUT = os.path.join(RESULTS_DIR, 'campaign')
IPERF_PORTS = (5201, 5202)


def parse_ping(text):
    m = re.search(r'= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms', text)
    loss = re.search(r'([\d.]+)% packet loss', text)
    return (float(m.group(2)) if m else None,
            float(loss.group(1)) if loss else None)


class Campaign:
    def __init__(self, modes, reps, duration, quick, scenarios):
        os.makedirs(OUT, exist_ok=True)
        self.rows = []
        self.modes = modes
        self.reps = reps
        self.duration = duration
        self.quick = quick
        self.scenarios = sorted(scenarios)
        self.run_id = f'{time.strftime("%Y%m%d-%H%M%S")}-{os.getpid()}'
        self.raw_dir = os.path.join(OUT, 'raw', self.run_id)
        os.makedirs(self.raw_dir, exist_ok=True)

    def add(self, mode, scenario, rep, metric, value, detail=''):
        self.rows.append({'timestamp': time.time(), 'mode': mode, 'scenario': scenario,
                          'rep': rep, 'metric': metric, 'value': value, 'detail': detail})

    def save(self):
        path = os.path.join(OUT, 'summary.csv')
        fields = ['timestamp', 'mode', 'scenario', 'rep', 'metric', 'value', 'detail']
        for output in (path, os.path.join(OUT, f'summary-{self.run_id}.csv')):
            with open(output, 'w', newline='') as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(self.rows)
        metadata = {
            'run_id': self.run_id,
            'modes': self.modes,
            'scenarios': self.scenarios,
            'repetitions': self.reps,
            'duration_seconds': self.duration,
            'quick': self.quick,
            'updated_epoch': time.time(),
        }
        with open(os.path.join(self.raw_dir, 'metadata.json'), 'w') as f:
            import json
            json.dump(metadata, f, indent=2)
        print('Campaign CSV:', path)


def _wait_for_listener(host, port, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        output = host.cmd(f"ss -ltn 'sport = :{port}'")
        if 'LISTEN' in output and f':{port}' in output:
            return
        time.sleep(0.1)
    raise RuntimeError(f'iperf3 server on port {port} did not become ready')


def _start_iperf_server(host, port, log_path, json_output=False):
    json_flag = ' -J' if json_output else ''
    host.cmd(
        f'iperf3 -s -1 -p {port}{json_flag} '
        f'> {shlex.quote(log_path)} 2>&1 &'
    )
    _wait_for_listener(host, port)


def _start_iperf_client(
    host, address, port, duration, output_path, status_path,
    get_server_output=False,
):
    for path in (output_path, status_path):
        if os.path.exists(path):
            os.remove(path)
    server_output_flag = ' --get-server-output' if get_server_output else ''
    command = (
        f'iperf3 -c {address} -p {port} -t {duration} -i 1 -J'
        f'{server_output_flag} '
        f'> {shlex.quote(output_path)} 2>&1; '
        f'rc=$?; printf "%s\\n" "$rc" > {shlex.quote(status_path)}'
    )
    host.cmd(f'({command}) </dev/null >/dev/null 2>&1 &')


def _wait_for_ping_after(output_path, cut_time, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with open(output_path) as f:
                replies = parse_ping_replies(f.read())
            if any(timestamp > cut_time for timestamp, _ in replies):
                return True
        except OSError:
            pass
        time.sleep(0.1)
    return False


def _collect_iperf(output_path, status_path, duration):
    deadline = time.monotonic() + duration + 30
    while not os.path.isfile(status_path):
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f'iperf3 client did not finish: {os.path.basename(output_path)}'
            )
        time.sleep(0.1)

    with open(status_path) as f:
        exit_code = f.read().strip()
    with open(output_path, errors='replace') as f:
        raw = f.read()
    if exit_code != '0':
        raise RuntimeError(
            f'{os.path.basename(output_path)} exited with status {exit_code}: '
            f'{raw[-400:]}'
        )
    try:
        return parse_iperf(raw)
    except ValueError as exc:
        raise RuntimeError(
            f'{os.path.basename(output_path)}: {exc}: {raw[-400:]}'
        ) from exc


def run_parallel_iperf(net, campaign, mode, scenario, rep, duration):
    h1, h2, h3, h4 = net.get('h1', 'h2', 'h3', 'h4')
    prefix = f'{mode}_{scenario}_{rep:02d}'
    output_paths = [
        os.path.join(campaign.raw_dir, f'{prefix}_h1h3.json'),
        os.path.join(campaign.raw_dir, f'{prefix}_h2h4.json'),
    ]
    status_paths = [
        os.path.join(campaign.raw_dir, f'{prefix}_h1h3.exit'),
        os.path.join(campaign.raw_dir, f'{prefix}_h2h4.exit'),
    ]
    servers = ((h3, IPERF_PORTS[0]), (h4, IPERF_PORTS[1]))
    for index, (server, port) in enumerate(servers):
        server_log = os.path.join(campaign.raw_dir, f'{prefix}_server{index + 1}.log')
        _start_iperf_server(server, port, server_log)

    _start_iperf_client(
        h1, '10.0.0.3', IPERF_PORTS[0], duration, output_paths[0], status_paths[0]
    )
    _start_iperf_client(
        h2, '10.0.0.4', IPERF_PORTS[1], duration, output_paths[1], status_paths[1]
    )

    return [
        _collect_iperf(output_path, status_path, duration)
        for output_path, status_path in zip(output_paths, status_paths)
    ]


def sc0(net, campaign, mode, rep, duration):
    try:
        a, b = run_parallel_iperf(net, campaign, mode, 'SC0', rep, duration)
    except RuntimeError as exc:
        campaign.add(mode, 'SC0', rep, 'measurement_error', None, str(exc))
        raise
    campaign.add(mode, 'SC0', rep, 'throughput_h1h3_mbps', a)
    campaign.add(mode, 'SC0', rep, 'throughput_h2h4_mbps', b)
    campaign.add(mode, 'SC0', rep, 'aggregate_mbps', a + b)
    h1 = net.get('h1')
    out = h1.cmd('ping -c 100 -i 0.01 10.0.0.3')
    open(os.path.join(OUT, f'{mode}_SC0_{rep}_ping.txt'), 'w').write(out)
    rtt, loss = parse_ping(out)
    campaign.add(mode, 'SC0', rep, 'latency_avg_ms', rtt)
    campaign.add(mode, 'SC0', rep, 'packet_loss_pct', loss)


def sc1(net, campaign, mode, rep, duration):
    try:
        a, b = run_parallel_iperf(net, campaign, mode, 'SC1', rep, duration)
    except RuntimeError as exc:
        campaign.add(mode, 'SC1', rep, 'measurement_error', None, str(exc))
        raise
    campaign.add(mode, 'SC1', rep, 'throughput_h1h3_mbps', a)
    campaign.add(mode, 'SC1', rep, 'throughput_h2h4_mbps', b)
    campaign.add(mode, 'SC1', rep, 'aggregate_mbps', a + b)


def _run_failure_test(net, campaign, mode, scenario, rep, observe, link):
    h1, h3 = net.get('h1', 'h3')
    output_path = os.path.join(
        campaign.raw_dir, f'{mode}_{scenario}_{rep:02d}_ping.txt'
    )
    pid_path = os.path.join(
        campaign.raw_dir, f'{mode}_{scenario}_{rep:02d}_ping.pid'
    )
    if os.path.exists(output_path):
        os.remove(output_path)
    if os.path.exists(pid_path):
        os.remove(pid_path)
    recovery_timeout = STP_WAIT
    count = int((observe + recovery_timeout + 15) / 0.01)
    h1.cmd(
        f'ping -D -i 0.01 -c {count} 10.0.0.3 > {shlex.quote(output_path)} 2>&1 '
        f'& echo $! > {shlex.quote(pid_path)}'
    )

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            with open(output_path) as f:
                if len(parse_ping_replies(f.read())) >= 3:
                    break
        except OSError:
            pass
        time.sleep(0.1)
    else:
        raise RuntimeError(f'{scenario}: ping did not establish before the link cut')

    iperf_prefix = f'{mode}_{scenario}_{rep:02d}_failure_h1h3'
    iperf_path = os.path.join(campaign.raw_dir, f'{iperf_prefix}.json')
    iperf_status = os.path.join(campaign.raw_dir, f'{iperf_prefix}.exit')
    server_log = os.path.join(campaign.raw_dir, f'{iperf_prefix}_server.log')
    failure_duration = observe + recovery_timeout + 10
    _start_iperf_server(h3, IPERF_PORTS[0], server_log, json_output=True)
    _start_iperf_client(
        h1, '10.0.0.3', IPERF_PORTS[0], failure_duration,
        iperf_path, iperf_status, get_server_output=True,
    )
    time.sleep(1)
    net.configLinkStatus(link[0], link[1], 'down')
    cut_time = time.time()
    campaign.add(
        mode, scenario, rep, 'failure_epoch', cut_time,
        f'link={link[0]}-{link[1]}',
    )
    time.sleep(observe)
    post_cut_reply = _wait_for_ping_after(
        output_path, cut_time, recovery_timeout
    )

    try:
        with open(pid_path) as f:
            ping_pid = int(f.read().strip())
        h1.cmd(f'kill -INT {ping_pid} 2>/dev/null; wait {ping_pid}')
    except (OSError, ValueError):
        raise RuntimeError(f'{scenario}: could not stop the probe ping process')

    with open(output_path) as f:
        text = f.read()
    detail_path = os.path.join(OUT, f'{mode}_{scenario}_{rep}_ping.txt')
    with open(detail_path, 'w') as f:
        f.write(text)
    recovery, missed = interruption(text, cut_time)
    detail = (
        f'link={link[0]}-{link[1]};'
        f'cut_epoch={cut_time:.6f}'
    )
    if not post_cut_reply:
        detail += f';unrecovered_after_s={observe + recovery_timeout}'
        print(
            f'WARNING: {scenario} {mode} rep {rep}: no ping reply after '
            f'{observe + recovery_timeout}s'
        )
    elif recovery is None and missed == 0:
        detail += ';invalid=no_ping_loss_observed'
        detail += ';missed_replies=0'
        print(f'WARNING: {scenario} {mode} rep {rep}: no ping loss observed')
    elif recovery is None:
        detail += ';invalid=ping_probe_not_bracketing_cut'
    else:
        detail += f';missed_replies={missed}'
    campaign.add(mode, scenario, rep, 'recovery_s', recovery, detail)

    net.configLinkStatus(link[0], link[1], 'up')
    time.sleep(STP_WAIT if mode == 'classic' else 2)
    try:
        throughput = _collect_iperf(iperf_path, iperf_status, failure_duration)
        campaign.add(
            mode, scenario, rep, 'failure_throughput_mbps', throughput,
            f'raw={os.path.basename(iperf_path)}',
        )
    except RuntimeError as exc:
        campaign.add(
            mode, scenario, rep, 'failure_throughput_error', None, str(exc)
        )
        print(f'WARNING: {scenario} {mode} rep {rep}: {exc}')


def sc2(net, campaign, mode, rep, duration):
    observe = 20 if campaign.quick else 60
    _run_failure_test(net, campaign, mode, 'SC2', rep, observe, ('s2', 's4'))


def sc3(net, campaign, mode, rep, duration):
    observe = 20 if campaign.quick else 60
    _run_failure_test(net, campaign, mode, 'SC3', rep, observe, ('s1', 's2'))


def run_mode(mode, campaign, userspace, scenarios):
    setLogLevel('warning')
    for rep in range(1, campaign.reps + 1):
        if mode == 'classic':
            net, topo = start_classic(userspace)
        else:
            net, topo, state = start_sdn(userspace)
        try:
            net.pingAll(timeout=2)
            if 'SC0' in scenarios: sc0(net, campaign, mode, rep, campaign.duration)
            if 'SC1' in scenarios: sc1(net, campaign, mode, rep, campaign.duration)
            if 'SC2' in scenarios: sc2(net, campaign, mode, rep, campaign.duration)
            if 'SC3' in scenarios: sc3(net, campaign, mode, rep, campaign.duration)
        finally:
            net.stop()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--quick', action='store_true')
    p.add_argument('--userspace', action='store_true')
    p.add_argument('--mode', choices=['classic', 'sdn', 'both'], default='both')
    p.add_argument('--scenarios', default='SC0,SC1,SC2,SC3')
    p.add_argument('--repetitions', type=int, default=None)
    p.add_argument('--duration', type=int, default=None)
    args = p.parse_args()
    reps = args.repetitions if args.repetitions is not None else (1 if args.quick else 5)
    duration = args.duration if args.duration is not None else (10 if args.quick else 30)
    scenarios = set(x.strip().upper() for x in args.scenarios.split(','))
    if reps < 1 or duration < 1:
        p.error('--repetitions and --duration must be positive')
    valid_scenarios = {'SC0', 'SC1', 'SC2', 'SC3'}
    if not scenarios or not scenarios <= valid_scenarios:
        p.error('--scenarios must contain one or more of SC0,SC1,SC2,SC3')
    modes = ['classic', 'sdn'] if args.mode == 'both' else [args.mode]
    campaign = Campaign(modes, reps, duration, args.quick, scenarios)
    try:
        for mode in modes:
            run_mode(mode, campaign, args.userspace, scenarios)
    finally:
        campaign.save()


if __name__ == '__main__':
    main()
