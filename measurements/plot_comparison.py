#!/usr/bin/env python3
"""Generate throughput, latency, recovery, and reproducibility plots."""
import csv
import json
import os
import sys
import statistics

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from campaign_utils import bucket_interval_samples, parse_iperf_intervals

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV = os.path.join(ROOT, 'results', 'campaign', 'summary.csv')
OUT = os.path.join(ROOT, 'report', 'figures')
os.makedirs(OUT, exist_ok=True)

try:
    import pandas as pd
    import matplotlib.pyplot as plt
except ImportError as exc:
    print('Missing pandas/matplotlib:', exc)
    sys.exit(2)

if not os.path.exists(CSV):
    print('Run the campaign first:', CSV)
    sys.exit(1)

df = pd.read_csv(CSV)

# Aggregate throughput (SC0/SC1). Incomplete repetitions stay visible in n/N.
expected_reps = int(df['rep'].max())
raw_root = os.path.join(ROOT, 'results', 'campaign', 'raw')
raw_dirs = [
    os.path.join(raw_root, name) for name in os.listdir(raw_root)
] if os.path.isdir(raw_root) else []
raw_dirs = [path for path in raw_dirs if os.path.isfile(os.path.join(path, 'metadata.json'))]
latest_raw_dir = max(raw_dirs, key=os.path.getmtime) if raw_dirs else None
if latest_raw_dir:
    try:
        with open(os.path.join(latest_raw_dir, 'metadata.json')) as metadata_file:
            expected_reps = int(json.load(metadata_file).get('repetitions', expected_reps))
    except (OSError, ValueError, TypeError) as exc:
        print(f'WARNING: unable to read campaign metadata: {exc}')

plt.figure(figsize=(9, 5))
scenarios = ['SC0', 'SC1']
positions = range(len(scenarios))
for mode in ('classic', 'sdn'):
    means = []
    for position, scenario in zip(positions, scenarios):
        values = df.loc[
            (df['mode'] == mode) & (df['scenario'] == scenario)
            & (df['metric'] == 'aggregate_mbps'), 'value'
        ].dropna().astype(float)
        means.append(values.mean() if len(values) else float('nan'))
        if len(values):
            plt.annotate(
                f'{mode} n={len(values)}/{expected_reps}',
                (position, values.mean()), xytext=(0, 8),
                textcoords='offset points', ha='center', fontsize=8,
            )
    plt.plot(positions, means, marker='o', label=mode)
plt.xticks(list(positions), scenarios)
plt.axhline(10, color='gray', linestyle='--', label='STP 10 Mb/s nominal limit')
plt.ylabel('Débit agrégé (Mb/s)'); plt.title('Débit agrégé SC0/SC1'); plt.legend(); plt.grid(alpha=.3)
plt.tight_layout(); plt.savefig(os.path.join(OUT, 'throughput_comparison.png'), dpi=180); plt.close()

# Latency SC0
lat = df[(df['metric']=='latency_avg_ms')].dropna(subset=['value'])
if not lat.empty:
    plt.figure(figsize=(8,5)); lat.boxplot(by='mode', column='value'); plt.suptitle('');
    plt.title('Latence moyenne SC0'); plt.ylabel('RTT moyen (ms)')
    plt.tight_layout(); plt.savefig(os.path.join(OUT, 'latency_comparison.png'), dpi=180); plt.close()

# Failure recovery: legacy records without sequence-gap evidence are excluded.
rec = df[df['metric']=='recovery_s'].dropna(subset=['value']).copy()
rec['detail'] = rec['detail'].fillna('')
rec = rec[
    rec['detail'].str.contains('missed_replies=', regex=False)
    & ~rec['detail'].str.contains('invalid=', regex=False)
]
if not rec.empty:
    plt.figure(figsize=(8,5));
    rec.boxplot(by=['mode','scenario'], column='value', grid=False)
    plt.axhline(1.0, color='red', linestyle='--', label='ENF1 reactive 1 s')
    plt.suptitle(''); plt.title('Temps de reprise des pannes'); plt.ylabel('secondes'); plt.legend()
    plt.tight_layout(); plt.savefig(os.path.join(OUT, 'recovery_comparison.png'), dpi=180); plt.close()
else:
    recovery_figure = os.path.join(OUT, 'recovery_comparison.png')
    if os.path.exists(recovery_figure):
        os.remove(recovery_figure)

# Failure throughput from iperf3 per-second JSON intervals, aligned to the
# recorded link transition (t=0).
failure_figure = os.path.join(OUT, 'throughput_failure_timeline.png')
failure_events = df[df['metric'] == 'failure_epoch']
series = {}
for _, event in failure_events.iterrows():
    if latest_raw_dir is None:
        continue
    mode, scenario, rep = event['mode'], event['scenario'], int(event['rep'])
    raw_path = os.path.join(
        latest_raw_dir, f'{mode}_{scenario}_{rep:02d}_failure_h1h3.json'
    )
    if not os.path.isfile(raw_path):
        print(f'WARNING: failure throughput JSON missing: {raw_path}')
        continue
    try:
        with open(raw_path) as source:
            data = json.load(source)
        start_epoch, intervals = parse_iperf_intervals(data)
        cut_offset = float(event['value']) - float(start_epoch)
        samples = [
            (midpoint - cut_offset, throughput)
            for midpoint, throughput in intervals
        ]
        series.setdefault((mode, scenario), []).append(samples)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f'WARNING: skipping failure time series {raw_path}: {exc}')
        continue

if series:
    fig, axes = plt.subplots(1, 2, figsize=(12, 5), sharey=True)
    for axis, scenario in zip(axes, ('SC2', 'SC3')):
        for mode in ('classic', 'sdn'):
            runs = series.get((mode, scenario), [])
            if not runs:
                continue
            by_time = bucket_interval_samples(runs)
            times = sorted(by_time)
            means = [statistics.mean(by_time[second]) for second in times]
            deviations = [
                statistics.stdev(by_time[second]) if len(by_time[second]) > 1 else 0
                for second in times
            ]
            axis.plot(times, means, label=f'{mode} (n={len(runs)})')
            axis.fill_between(
                times,
                [max(0, mean - deviation) for mean, deviation in zip(means, deviations)],
                [mean + deviation for mean, deviation in zip(means, deviations)],
                alpha=0.15,
            )
        axis.axvline(0, color='red', linestyle='--', label='Coupure du lien')
        axis.set_title(scenario)
        axis.set_xlabel('Temps relatif à la coupure (s)')
        axis.grid(alpha=.3)
        axis.legend()
    axes[0].set_ylabel('Débit reçu h1→h3 (Mb/s)')
    fig.suptitle('Débit pendant une panne, moyenne des répétitions')
    fig.tight_layout()
    fig.savefig(failure_figure, dpi=180)
    plt.close(fig)
else:
    if os.path.exists(failure_figure):
        os.remove(failure_figure)

# Reproducibility coefficient of variation for all numeric metrics
stats_df = df.dropna(subset=['value']).copy()
stats_df['detail'] = stats_df['detail'].fillna('')
stats_df = stats_df[
    (stats_df['metric'] != 'recovery_s')
    | (
        stats_df['detail'].str.contains('missed_replies=', regex=False)
        & ~stats_df['detail'].str.contains('invalid=', regex=False)
    )
]
lines=[]
for (mode, scenario, metric), g in stats_df.groupby(['mode','scenario','metric']):
    vals=g['value'].astype(float)
    mean=statistics.mean(vals)
    sd=statistics.stdev(vals) if len(vals)>1 else None
    cv=(100*sd/abs(mean)) if sd is not None and mean else None
    lines.append((mode,scenario,metric,len(vals),round(mean,4),
                  round(sd,4) if sd is not None else '',
                  round(cv,2) if cv is not None else ''))
with open(os.path.join(OUT, 'stats.csv'),'w',newline='') as f:
    w=csv.writer(f)
    w.writerow(['mode','scenario','metric','valid_n','mean','std','variation_pct'])
    w.writerows(lines)
print('Figures:', OUT)
