#!/usr/bin/env python3
"""15-minute live-demo rehearsal: nominal connectivity, SC1 congestion, SC2 link failure."""
import argparse
import csv
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'topo'))
from mininet.log import setLogLevel
from topo_common import RESULTS_DIR
from topo_sdn import start_sdn


def event_rows():
    path=os.path.join(RESULTS_DIR,'events.csv')
    try:
        with open(path,newline='') as f: return list(csv.DictReader(f))
    except FileNotFoundError: return []


def main():
    p=argparse.ArgumentParser(); p.add_argument('--userspace',action='store_true'); p.add_argument('--duration',type=int,default=20); args=p.parse_args()
    setLogLevel('warning')
    net,topo,state=start_sdn(args.userspace)
    try:
        print('\n[1/3] SC0 - nominel')
        loss=net.pingAll(timeout=2)
        print(f'pingAll: {loss}% loss')
        h1,h2,h3,h4=net.get('h1','h2','h3','h4')
        h3.cmd('iperf3 -s -p 5201 >/dev/null 2>&1 &'); h4.cmd('iperf3 -s -p 5202 >/dev/null 2>&1 &'); time.sleep(.5)
        h2.cmd(f'iperf3 -c 10.0.0.4 -p 5202 -t {args.duration} -J >/tmp/demo_h2.json 2>&1 &')
        h1.cmd(f'iperf3 -c 10.0.0.3 -p 5201 -t {args.duration} -J >/tmp/demo_h1.json 2>&1 &')
        print('iperf3 SC0/SC1 in progress (h1→h3 and h2→h4)')
        time.sleep(1)
        print('\n[2/3] SC1 - congestion')
        print('Two TCP flows are running; observe controller events:')
        time.sleep(min(args.duration,10))
        print('Events:');
        for r in event_rows()[-12:]: print(' ',r)
        print('\n[3/3] SC2 - cut s2-s4')
        h1.cmd(f'ping -D -i 0.01 -c {int((25)/.01)} 10.0.0.3 >/tmp/demo_sc2_ping.txt 2>&1 &'); time.sleep(3)
        cut=time.time(); net.configLinkStatus('s2','s4','down')
        print('Link down; waiting for controller reactive reroute')
        time.sleep(8)
        net.pingAll(timeout=2)
        print('Reroute events:')
        for r in event_rows():
            if r['event'] in ('link_down','reroute','reroute_failed','unreachable'): print(' ',r)
        net.configLinkStatus('s2','s4','up'); time.sleep(5)
        print('\nDémo terminée; état SC2 restauré.')
    finally:
        net.stop()

if __name__=='__main__': main()
