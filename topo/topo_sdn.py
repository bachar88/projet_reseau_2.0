#!/usr/bin/env python3
"""Reseau SDN : meme topologie que topo_classique.py, pilotee par Ryu.

Differences avec la reference (rapport, section 9.1) :
  - RemoteController 127.0.0.1:6653 au lieu de controller=None ;
  - OVS en OpenFlow13 + failMode secure ; STP et priorites supprimes ;
  - attente de la connexion du controleur (et non 45 s de STP), puis
    verification que les 4 commutateurs et les 5 liens de coeur sont decouverts.

Le controleur doit deja ecouter (voir run.sh) :
  ryu-manager --observe-links controller/sdn_controller.py
Lancer : sudo python3 topo/topo_sdn.py [--no-cli] [--userspace]
"""
import argparse
import sys

from mininet.cli import CLI
from mininet.log import setLogLevel, info, error

from topo_common import (load_topology, build_net, wait_controller,
                         wait_discovery, fix_userspace_offload, log)


def start_sdn(userspace=False, discovery_timeout=15):
    """Demarre le reseau SDN et retourne (net, topo, etat_decouverte)."""
    topo = load_topology()
    net = build_net(topo, 'sdn', userspace=userspace)
    net.build()
    net.start()
    if userspace:
        fix_userspace_offload(net)
    log('Attente de la connexion des commutateurs au controleur')
    if not wait_controller(net, timeout=10):
        error('*** ERREUR : commutateurs non connectes au controleur '
              '(ryu-manager est-il lance ?)\n')
    log('Attente de la decouverte LLDP des liens de coeur')
    state = wait_discovery(topo, timeout=discovery_timeout)
    n = state.get('core_links_up') if state else 0
    info(f"*** Commutateurs vus par le controleur : "
         f"{len(state['switches']) if state else 0}/{len(topo['switches'])}, "
         f"liens de coeur : {n}/{len(topo['core_links'])}\n")
    if state and state.get('mismatches'):
        error(f"*** ECART configuration / decouverte : {state['mismatches']}\n")
    return net, topo, state


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--no-cli', action='store_true')
    p.add_argument('--pingall', action='store_true',
                   help='lance pingAll apres le demarrage')
    p.add_argument('--userspace', action='store_true')
    args = p.parse_args()

    setLogLevel('info')
    net, topo, state = start_sdn(args.userspace)
    ok = bool(state) and state.get('core_links_up') == len(topo['core_links'])
    if args.pingall:
        loss = net.pingAll()
        ok = ok and loss == 0
    if not args.no_cli:
        CLI(net)
    net.stop()
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
