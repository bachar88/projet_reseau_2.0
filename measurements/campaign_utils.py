"""Parsing helpers for the Mininet measurement campaign."""
import datetime
import json
import math
import re


def parse_iperf(text):
    """Return received throughput in Mb/s or raise for incomplete iperf output."""
    start = text.find('{')
    if start < 0:
        raise ValueError('iperf3 output contains no JSON')
    try:
        data, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        raise ValueError(f'invalid iperf3 JSON: {exc}') from exc

    if data.get('error'):
        raise ValueError(f"iperf3 reported an error: {data['error']}")
    end = data.get('end') or {}
    summary = end.get('sum_received') or end.get('sum')
    if not summary or 'bits_per_second' not in summary:
        raise ValueError('iperf3 JSON has no completed receive summary')

    throughput = float(summary['bits_per_second']) / 1e6
    if not math.isfinite(throughput) or throughput < 0:
        raise ValueError(f'invalid iperf3 throughput: {throughput}')
    return throughput


def parse_ping_replies(text):
    """Return (epoch timestamp, ICMP sequence) for each successful ping reply."""
    return [
        (float(timestamp), int(sequence))
        for timestamp, sequence in re.findall(
            r'^\[(\d+(?:\.\d+)?)\].*icmp_seq=(\d+)', text, re.M
        )
    ]


def parse_iperf_intervals(data):
    """Return the client start epoch and interval throughput samples."""
    timestamp = (data.get('start') or {}).get('timestamp') or {}
    start_epoch = timestamp.get('timesecs')
    if start_epoch is None and timestamp.get('time'):
        start_epoch = datetime.datetime.fromisoformat(
            timestamp['time'].replace('Z', '+00:00')
        ).timestamp()
    if start_epoch is None:
        raise ValueError('iperf3 JSON has no start timestamp')

    server_output = data.get('server_output_json')
    if isinstance(server_output, str):
        try:
            server_output = json.loads(server_output)
        except json.JSONDecodeError as exc:
            raise ValueError(f'invalid iperf3 server JSON: {exc}') from exc
    if not isinstance(server_output, dict):
        raise ValueError(
            'iperf3 JSON has no server-side intervals; rerun with --get-server-output'
        )
    intervals = server_output.get('intervals', [])
    samples = []
    for interval in intervals:
        summary = interval.get('sum_received') or interval.get('sum')
        if not summary or 'bits_per_second' not in summary:
            continue
        midpoint = (float(summary['start']) + float(summary['end'])) / 2
        throughput = float(summary['bits_per_second']) / 1e6
        if math.isfinite(midpoint) and math.isfinite(throughput) and throughput >= 0:
            samples.append((midpoint, throughput))
    if not samples:
        raise ValueError('iperf3 JSON has no valid interval samples')
    return float(start_epoch), samples


def bucket_interval_samples(runs):
    """Group interval rates from repeated runs into cut-relative seconds."""
    buckets = {}
    for run in runs:
        for seconds, throughput in run:
            bucket = math.floor(seconds)
            buckets.setdefault(bucket, []).append(throughput)
    return buckets


def interruption(text, cut_time):
    """Return measurable recovery time and lost replies across a link cut.

    A continuous sequence across the cut means no interruption was observed;
    it must not be reported as a near-zero recovery.
    """
    replies = parse_ping_replies(text)
    before = [reply for reply in replies if reply[0] <= cut_time]
    after = [reply for reply in replies if reply[0] > cut_time]
    if not before or not after:
        return None, None

    missed = max(0, after[0][1] - before[-1][1] - 1)
    if missed == 0:
        return None, 0
    return max(0.0, after[0][0] - cut_time), missed
