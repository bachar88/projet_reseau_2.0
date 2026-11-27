#!/usr/bin/env python3
"""Reseau classique (reference) : losange s1-s4 + lien transversal s2-s3.

Commutateurs Open vSwitch en mode standalone (NORMAL) avec STP, sans controleur.
Meme comportement que la version du rapport (section 6.1.2), mais la topologie
est lue dans config/topology.json (source unique partagee avec topo_sdn.py).

Lancer : sudo python3 topo/topo_classique.py [--no-cli] [--userspace]
"""
import argparse
import time

from mininet.cli import CLI
from mininet.log import setLogLevel, info

from topo_common import (load_topology, build_net, set_stp_priorities,
                         fix_userspace_offload, log)

STP_WAIT = 45   # secondes : listening 15 + learning 15 + marge


def start_classic(userspace=False, wait=STP_WAIT):
    topo = load_topology()
    net = build_net(topo, 'classic', userspace=userspace)
    net.build()
    net.start()
    if userspace:
        fix_userspace_offload(net)
    set_stp_priorities(net, topo)
    log(f'Attente de la convergence STP ({wait} s)')
    time.sleep(wait)
    return net, topo


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--no-cli', action='store_true')
    p.add_argument('--userspace', action='store_true',
                   help='datapath OVS userspace (pas de module noyau)')
    args = p.parse_args()

    setLogLevel('info')
    net, topo = start_classic(args.userspace)
    for s in topo['switches']:
        info(f"--- stp/show {s['name']}\n")
        info(net.get(s['name']).cmd(f"ovs-appctl stp/show {s['name']}") + '\n')
    log('Test de connectivite')
    net.pingAll()
    if not args.no_cli:
        CLI(net)
    net.stop()


if __name__ == '__main__':
    main()
