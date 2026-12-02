"""Application Ryu du projet 7 - squelette de la semaine 3.

Lancer (depuis la racine du depot) :
  .venv-ryu/bin/ryu-manager --observe-links controller/sdn_controller.py

Modules (rapport, tableau 11) :
  TopologyManager  graphe (LLDP via ryu.topology) + attributs de topology.json
  HostTracker      table des hotes, ARP par procuration
  FlowProgrammer   regles de base, regles IPv4 par couple, Barrier
  MetricsLogger    results/events.csv
Prevus plus tard : StatsMonitor + PathEngine (S5), EventManager (S6).

Variables d'environnement : SDN_TOPOLOGY (chemin de topology.json),
SDN_RESULTS (dossier de sortie, defaut results/).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import (CONFIG_DISPATCHER, MAIN_DISPATCHER,
                                    DEAD_DISPATCHER, set_ev_cls)
from ryu.lib import hub
from ryu.lib.packet import packet, ethernet, arp, ipv4, ether_types
from ryu.ofproto import ofproto_v1_3
from ryu.topology import event as topo_event

from metrics_logger import MetricsLogger
from topology_manager import TopologyManager
from host_tracker import HostTracker
from flow_programmer import FlowProgrammer
from stats_monitor import StatsMonitor
from path_engine import PathEngine
from event_manager import EventManager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOPOLOGY = os.environ.get('SDN_TOPOLOGY', os.path.join(ROOT, 'config', 'topology.json'))
RESULTS = os.environ.get('SDN_RESULTS', os.path.join(ROOT, 'results'))
STATE_PERIOD = 0.5        # s, ecriture de results/topology_state.json


class SDNController(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        with open(TOPOLOGY) as f:
            topo = json.load(f)
        os.makedirs(RESULTS, exist_ok=True)
        self.metrics = MetricsLogger(os.path.join(RESULTS, 'events.csv'))
        self.datapaths = {}
        self.topo = TopologyManager(topo, self.metrics)
        self.hosts = HostTracker(self.topo, self.metrics)
        self.flows = FlowProgrammer(self.datapaths, self.metrics, self.logger)
        self.installed = {}       # (src_ip, dst_ip) -> chemin (liste de dpid)
        self.in_progress = {}     # (ip_a, ip_b) trie -> hub.Event
        self.stats = StatsMonitor(self.datapaths, self.topo, self.metrics)
        self.paths = PathEngine(self.topo, self.stats, self.metrics)
        self.event_manager = EventManager(
            self.topo, self.hosts, self.flows, self.paths,
            self.installed, self.metrics)
        self.stats.event_manager = self.event_manager
        self.stats.start()
        self._state_file = os.path.join(RESULTS, 'topology_state.json')
        self._dumped_version = -1
        self.metrics.log('controller_start', detail=TOPOLOGY)
        hub.spawn(self._state_loop)

    # ================================================================ OpenFlow
    @set_ev_cls(ofp_event.EventOFPStateChange, [MAIN_DISPATCHER, DEAD_DISPATCHER])
    def _state_change(self, ev):
        dp = ev.datapath
        if ev.state == MAIN_DISPATCHER:
            self.datapaths[dp.id] = dp
        elif ev.state == DEAD_DISPATCHER and dp.id in self.datapaths:
            del self.datapaths[dp.id]
            self.metrics.log('switch_disconnected', dpid=dp.id)

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def _features(self, ev):
        dp = ev.msg.datapath
        self.datapaths[dp.id] = dp
        self.metrics.log('switch_connected', dpid=dp.id)
        self.flows.install_base_rules(dp)
        # Les regles de chemin de ce commutateur ont ete effacees :
        # les couples qui le traversent seront reinstalles au prochain ARP/IPv4.
        for key, path in list(self.installed.items()):
            if dp.id in path:
                del self.installed[key]

    @set_ev_cls(ofp_event.EventOFPBarrierReply, MAIN_DISPATCHER)
    def _barrier_reply(self, ev):
        self.flows.on_barrier_reply(ev.msg.xid)

    @set_ev_cls(ofp_event.EventOFPPortStatsReply, MAIN_DISPATCHER)
    def _port_stats_reply(self, ev):
        self.stats.on_port_stats_reply(ev.msg)

    @set_ev_cls(ofp_event.EventOFPFlowStatsReply, MAIN_DISPATCHER)
    def _flow_stats_reply(self, ev):
        self.stats.on_flow_stats_reply(ev.msg)

    @set_ev_cls(ofp_event.EventOFPErrorMsg, [CONFIG_DISPATCHER, MAIN_DISPATCHER])
    def _error(self, ev):
        m = ev.msg
        self.flows.on_error(m.datapath.id, m.xid)
        self.metrics.log('of_error', dpid=m.datapath.id,
                         detail=f'xid={m.xid} type={m.type} code={m.code}')

    @set_ev_cls(ofp_event.EventOFPPortStatus, MAIN_DISPATCHER)
    def _port_status(self, ev):
        m = ev.msg
        dpid = m.datapath.id
        port = m.desc.port_no
        ofp = m.datapath.ofproto
        down = bool(m.desc.state & ofp.OFPPS_LINK_DOWN) or m.reason == ofp.OFPPR_DELETE
        self.metrics.log('port_status', dpid=dpid, port=port,
                         detail=f'reason={m.reason} state={"DOWN" if down else "UP"}')
        if down:
            exp = self.topo.expected.get((dpid, port))
            if exp is not None:
                dst_dpid, dst_port = exp[0], exp[1]
                if self.topo.link_delete(dpid, port, dst_dpid, dst_port):
                    self.event_manager.on_link_down(dpid, dst_dpid)

    # ================================================================ topologie
    @set_ev_cls(topo_event.EventSwitchEnter)
    def _sw_enter(self, ev):
        self.topo.switch_enter(ev.switch.dp.id)

    @set_ev_cls(topo_event.EventSwitchLeave)
    def _sw_leave(self, ev):
        for src, dst in self.topo.switch_leave(ev.switch.dp.id):
            self.event_manager.on_link_down(src, dst)

    @set_ev_cls(topo_event.EventLinkAdd)
    def _link_add(self, ev):
        s, d = ev.link.src, ev.link.dst
        if self.topo.link_add(s.dpid, s.port_no, d.dpid, d.port_no):
            self.event_manager.on_link_up(s.dpid, d.dpid)

    @set_ev_cls(topo_event.EventLinkDelete)
    def _link_delete(self, ev):
        s, d = ev.link.src, ev.link.dst
        if self.topo.link_delete(s.dpid, s.port_no, d.dpid, d.port_no):
            self.event_manager.on_link_down(s.dpid, d.dpid)

    def _state_loop(self):
        """Ecrit l'etat du graphe quand il change (lu par topo_sdn.py et T3)."""
        while True:
            if self.topo.version != self._dumped_version:
                self._dumped_version = self.topo.version
                try:
                    self.topo.dump(self._state_file, self.hosts.as_dict())
                except OSError as e:
                    self.logger.warning('etat non ecrit : %s', e)
            hub.sleep(STATE_PERIOD)

    # ================================================================ Packet-In
    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def _packet_in(self, ev):
        msg = ev.msg
        dp = msg.datapath
        in_port = msg.match['in_port']
        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)
        if eth is None or eth.ethertype == ether_types.ETH_TYPE_LLDP:
            return                       # LLDP : traite par ryu.topology
        if not self.topo.is_access_port(dp.id, in_port):
            return                       # jamais d'apprentissage sur le coeur
        a = pkt.get_protocol(arp.arp)
        if a is not None:
            hub.spawn(self._handle_arp, dp.id, in_port, a, msg.data)
            return
        ip = pkt.get_protocol(ipv4.ipv4)
        if ip is not None:
            hub.spawn(self._handle_ipv4, dp.id, in_port, eth, ip, msg.data)

    # ---------------------------------------------------------------- ARP
    def _learn(self, ip, mac, dpid, port):
        if self.hosts.learn(ip, mac, dpid, port) == HostTracker.MOVED:
            # Hote deplace : on efface ses couples, ils seront reinstalles
            for (s, d) in list(self.installed):
                if ip in (s, d):
                    self.flows.delete_pair(self.hosts.pair_id(s, d))
                    del self.installed[(s, d)]

    def _handle_arp(self, dpid, in_port, a, data):
        self._learn(a.src_ip, a.src_mac, dpid, in_port)
        if a.opcode == arp.ARP_REQUEST:
            if a.src_ip == a.dst_ip:
                return                               # ARP gratuit : apprentissage seul
            target = self.hosts.get(a.dst_ip)
            if target is None:
                # Destination inconnue : diffusion sur les ports d'acces seulement
                for d, p in self.hosts.flood_targets(dpid, in_port):
                    self.flows.packet_out(d, p, data)
                self.metrics.log('arp_flood', dpid=dpid, src=a.src_ip,
                                 dst=a.dst_ip)
                return
            # Destination connue : regles d'abord, puis reponse par procuration
            self._ensure_pair(a.src_ip, a.dst_ip)
            reply = HostTracker.build_arp_reply(target, a.src_mac, a.src_ip)
            self.flows.packet_out(dpid, in_port, reply)
            self.metrics.log('arp_proxy_reply', dpid=dpid, src=a.dst_ip,
                             dst=a.src_ip)
        elif a.opcode == arp.ARP_REPLY:
            requester = self.hosts.get(a.dst_ip)
            if requester is None:
                self.metrics.log('arp_drop', dpid=dpid, src=a.src_ip,
                                 dst=a.dst_ip, detail='demandeur inconnu')
                return
            self._ensure_pair(a.src_ip, a.dst_ip)
            self.flows.packet_out(requester.dpid, requester.port, data)

    # ---------------------------------------------------------------- IPv4
    def _handle_ipv4(self, dpid, in_port, eth, ip, data):
        """IPv4 arrive en table-miss (couple sans regle, ex. apres redemarrage)."""
        self._learn(ip.src, eth.src, dpid, in_port)
        if self.hosts.get(ip.dst) is None:
            return
        if self._ensure_pair(ip.src, ip.dst):
            # Reinjection du paquet dans la table : il suit la nouvelle regle
            dp = self.datapaths.get(dpid)
            if dp:
                self.flows.packet_out(dpid, dp.ofproto.OFPP_TABLE, data,
                                      in_port=in_port)

    # ---------------------------------------------------------------- couples
    def _ensure_pair(self, ip_a, ip_b):
        """Installe les deux sens du couple (a, b) s'ils ne le sont pas deja.

        Un verrou par couple non oriente evite deux installations simultanees
        (requete ARP et reponse ARP traitees en parallele).
        """
        if (ip_a, ip_b) in self.installed and (ip_b, ip_a) in self.installed:
            return True
        key = tuple(sorted((ip_a, ip_b)))
        ev = self.in_progress.get(key)
        if ev is not None:
            ev.wait(timeout=2)
            return (ip_a, ip_b) in self.installed
        ev = self.in_progress[key] = hub.Event()
        try:
            return self._install_pair(ip_a, ip_b)
        finally:
            ev.set()
            self.in_progress.pop(key, None)

    def _install_pair(self, ip_a, ip_b):
        ha, hb = self.hosts.get(ip_a), self.hosts.get(ip_b)
        ok = True
        for src, dst in ((ha, hb), (hb, ha)):
            p = self.paths.select(src.dpid, dst.dpid)
            if p is None:
                self.metrics.log('unreachable', src=src.ip, dst=dst.ip)
                ok = False
                continue
            label = self.topo.path_name(p)
            pid = self.topo.path_id(p)
            hops = self.topo.hops(p, src.port, dst.port)
            done, _ = self.flows.install_path(
                src.ip, dst.ip, hops, self.hosts.pair_id(src.ip, dst.ip), pid, label)
            if done:
                self.installed[(src.ip, dst.ip)] = p
                self.paths.record_selection(src.dpid, dst.dpid, p)
            ok = ok and done
        return ok
