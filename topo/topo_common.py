#!/usr/bin/env python3
"""Construction Mininet commune au reseau classique et au reseau SDN.

Tout vient de config/topology.json (source unique) : les deux reseaux ont donc
exactement les memes hotes, adresses, numeros de ports et parametres TCLink
(exigence EF1, comparaison equitable).
"""
import json
import os
import subprocess
import time

from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from mininet.link import TCLink
from mininet.log import info

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_TOPOLOGY = os.path.join(ROOT, 'config', 'topology.json')
RESULTS_DIR = os.environ.get('SDN_RESULTS', os.path.join(ROOT, 'results'))


def load_topology(path=None):
    path = path or os.environ.get('SDN_TOPOLOGY', DEFAULT_TOPOLOGY)
    with open(path) as f:
        return json.load(f)


def build_net(topo, mode, userspace=False):
    """Construit (sans le demarrer) le reseau Mininet.

    mode = 'classic' : OVS standalone (action NORMAL) + STP, sans controleur.
    mode = 'sdn'     : OVS OpenFlow 1.3, failMode secure, controleur distant.
    userspace=True   : datapath OVS en espace utilisateur (si le module noyau
                       openvswitch est absent, ex. conteneur ou WSL).
    """
    assert mode in ('classic', 'sdn')
    net = Mininet(switch=OVSSwitch, link=TCLink, controller=None,
                  autoSetMacs=False, build=False)
    if mode == 'sdn':
        c = topo['controller']
        net.addController('c0', controller=RemoteController,
                          ip=c['ip'], port=c['port'])

    datapath = 'user' if userspace else 'kernel'
    sw = {}
    for s in topo['switches']:
        if mode == 'classic':
            sw[s['name']] = net.addSwitch(
                s['name'], cls=OVSSwitch, failMode='standalone', stp=True,
                dpid=f"{s['dpid']:016x}", datapath=datapath)
        else:
            sw[s['name']] = net.addSwitch(
                s['name'], cls=OVSSwitch, protocols='OpenFlow13',
                failMode='secure', dpid=f"{s['dpid']:016x}", datapath=datapath)

    hosts = {}
    for h in topo['hosts']:
        hosts[h['name']] = net.addHost(
            h['name'], ip=f"{h['ip']}/{h['prefix']}", mac=h['mac'])
        net.addLink(hosts[h['name']], sw[h['switch']], port2=h['port'],
                    bw=h['bw_mbps'], delay=f"{h['delay_ms']}ms")

    for l in topo['core_links']:
        net.addLink(sw[l['a']], sw[l['b']], port1=l['a_port'],
                    port2=l['b_port'], bw=l['bw_mbps'],
                    delay=f"{l['delay_ms']}ms")
    return net


def fix_userspace_offload(net):
    """Datapath userspace : desactive l'offload de checksum TX des hotes.

    Sinon les segments TCP sortent avec une somme de controle partielle que le
    datapath userspace ne complete pas : ping passe, mais iperf3 (TCP) echoue.
    """
    for h in net.hosts:
        for intf in h.intfNames():
            if intf != 'lo':
                h.cmd(f'ethtool -K {intf} tx off >/dev/null 2>&1')


def set_stp_priorities(net, topo):
    """Priorites STP fixees : arbre identique a chaque lancement (rapport 6.2)."""
    for s in topo['switches']:
        node = net.get(s['name'])
        node.cmd(f"ovs-vsctl set bridge {s['name']} "
                 f"other_config:stp-priority={s['stp_priority']}")


def disable_ipv6(net):
    """Retire le bruit IPv6 (ND, MLD) des hotes : captures et compteurs plus lisibles."""
    for h in net.hosts:
        for opt in ('all', 'default', 'lo'):
            h.cmd(f'sysctl -qw net.ipv6.conf.{opt}.disable_ipv6=1')


def wait_controller(net, timeout=10):
    """Attend que chaque commutateur soit connecte au controleur."""
    n = len(net.switches)
    deadline = time.time() + timeout
    while time.time() < deadline:
        out = subprocess.run(['ovs-vsctl', '--bare', '--columns=is_connected',
                              'list', 'Controller'],
                             capture_output=True, text=True).stdout.split()
        if out.count('true') >= n:
            return True
        time.sleep(0.5)
    return False


def wait_discovery(topo, timeout=15):
    """Attend que le controleur ait decouvert les liens de coeur (fichier d'etat).

    Le TopologyManager ecrit results/topology_state.json a chaque changement.
    """
    path = os.path.join(RESULTS_DIR, 'topology_state.json')
    expected = len(topo['core_links'])
    deadline = time.time() + timeout
    state = None
    while time.time() < deadline:
        try:
            with open(path) as f:
                state = json.load(f)
            if state.get('core_links_up') == expected:
                return state
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    return state


def link_name_by_ports(topo):
    """(switch, port) -> description lisible, utile aux tests."""
    m = {}
    for h in topo['hosts']:
        m[(h['switch'], h['port'])] = h['name']
    for l in topo['core_links']:
        m[(l['a'], l['a_port'])] = l['b']
        m[(l['b'], l['b_port'])] = l['a']
    return m


def log(msg):
    info(f'*** {msg}\n')
