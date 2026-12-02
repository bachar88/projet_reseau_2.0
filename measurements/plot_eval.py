#!/usr/bin/env python3
"""Generate publication plots from live eval results (events_sc0_sc4.csv & ping logs)."""
import csv
import os
import re
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVENTS = os.path.join(ROOT, 'results', 'eval', 'events_sc0_sc4.csv')
OUT_DIR = os.path.join(ROOT, 'report', 'figures')
os.makedirs(OUT_DIR, exist_ok=True)


def plot_sc1():
    with open(EVENTS, newline='') as f:
        rows = list(csv.DictReader(f))
    reroutes = [r for r in rows if r['event'] == 'reroute' and 'reason=congestion' in r['detail']]
    if not reroutes:
        raise RuntimeError('No congestion reroute found in events_sc0_sc4.csv')
    t0 = float(reroutes[0]['t'])

    port3, port4 = {}, {}
    for r in rows:
        if r['event'] == 'link_stats' and r['dpid'] == '1' and r['port'] in ('3', '4'):
            dt = float(r['t']) - t0
            if -5.0 <= dt <= 30.0:
                m = re.search(r'tx_mbps=([\d.]+)', r['detail'])
                if m:
                    val = float(m.group(1))
                    key = round(dt)
                    if r['port'] == '3':
                        port3[key] = val
                    else:
                        port4[key] = val

    ts = sorted(set(port3) & set(port4))
    y_a = [port3[t] for t in ts]
    y_b = [port4[t] for t in ts]
    y_sum = [a + b for a, b in zip(y_a, y_b)]

    plt.figure(figsize=(8.5, 4.5))
    plt.plot(ts, y_a, marker='o', markersize=3.5, label='Chemin A (s1:3, 10 Mb/s)')
    plt.plot(ts, y_b, marker='s', markersize=3.5, label='Chemin B (s1:4, 5 Mb/s)')
    plt.plot(ts, y_sum, marker='^', markersize=3.5, linewidth=2, label='Agrégat SDN (A + B)')
    plt.axhline(9.40, color='gray', linestyle='--', label='Plafond STP mesuré (9,40 Mb/s)')
    plt.axvline(0, color='red', linestyle=':', linewidth=1.5, label='Reroutage congestion (t=0)')
    plt.xlabel('Temps relatif au reroutage de congestion (s)')
    plt.ylabel('Débit instantané mesuré (Mb/s)')
    plt.title('SC1 : Équilibrage de charge dynamique SDN vs Plafond STP')
    plt.grid(alpha=0.3)
    plt.legend(loc='best', fontsize=8)
    plt.tight_layout()
    out = os.path.join(OUT_DIR, 'eval_sc1_throughput.png')
    plt.savefig(out, dpi=200)
    plt.close()
    print('Saved:', out)


def plot_sc2_comparison():
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.6))

    # Left: blackout duration (s) - campaign mean +- std + eval control/outlier
    labels = [
        'STP SC2\n(camp. n=8)',
        'STP SC3\n(camp. n=10)',
        'SDN SC2\n(camp. n=9)',
        'SDN SC3\n(camp. n=10)',
        'SDN ctrl\n(SC2, n=1)',
        'SDN SC2\n(aberr. n=1)',
    ]
    durations = [30.236, 43.182, 0.0365, 0.0510, 0.0249, 1.5285]
    stds = [0.478, 6.189, 0.0057, 0.0067, 0.0, 0.0]
    colors = ['#c0392b', '#922b21', '#27ae60', '#1e8449', '#2980b9', '#e67e22']
    bars = ax1.bar(labels, durations, yerr=stds, capsize=3, color=colors,
                   error_kw={'elinewidth': 1, 'ecolor': '#222'})
    bars[-1].set_hatch('//')
    ax1.set_yscale('log')
    ax1.set_ylim(0.008, 160)
    ax1.axhline(1.0, color='red', linestyle='--', linewidth=1.2, label='Cible réactive (< 1,0 s)')
    ax1.set_ylabel("Durée d'interruption (s, échelle log)")
    ax1.set_title('Temps de reconvergence / basculement')
    ax1.grid(axis='y', alpha=0.3)
    ax1.legend(loc='upper right', fontsize=8)
    for bar, val, err in zip(bars, durations, stds):
        top = val + err
        txt = f'{val:.2f} s' if val >= 1 else f'{val*1000:.1f} ms'
        ax1.text(bar.get_x() + bar.get_width() / 2, top * 1.25, txt,
                 ha='center', va='bottom', fontsize=7.5)
    ax1.tick_params(axis='x', labelsize=7.5)

    # Right: lost packets during ping -D -i 0.01 (n=1 single runs)
    pkt_labels = ['STP (s2-s4, n=1)', 'SDN (s2-s4, n=1)', 'SDN (s1-s2, n=1)']
    lost = [1689, 4, 4]
    pkt_colors = ['#c0392b', '#27ae60', '#2980b9']
    bars2 = ax2.bar(pkt_labels, lost, color=pkt_colors, width=0.55)
    ax2.set_yscale('log')
    ax2.set_ylim(1, 5500)
    ax2.set_ylabel('Paquets ICMP perdus (échelle log)')
    ax2.set_title('Pertes de paquets (ping -D -i 0.01, n=1)')
    ax2.grid(axis='y', alpha=0.3)
    for bar, val in zip(bars2, lost):
        ax2.text(bar.get_x() + bar.get_width() / 2, val * 1.22, f'{val}',
                 ha='center', va='bottom', fontsize=8.5)
    ax2.tick_params(axis='x', labelsize=8)

    fig.suptitle('SC2 / SC3 : Résilience aux pannes de liens (STP vs SDN)')
    fig.tight_layout()
    out = os.path.join(OUT_DIR, 'eval_sc2_stp_vs_sdn.png')
    fig.savefig(out, dpi=200)
    plt.close(fig)
    print('Saved:', out)


if __name__ == '__main__':
    plot_sc1()
    plot_sc2_comparison()
