"""FlowProgrammer : construction, installation et suppression des regles (table 0).

Regles (rapport, tableau 12) :
  100  eth_type=ARP                    -> controleur   (ARP par procuration)
   50  ip, ipv4_src, ipv4_dst          -> output(port) (regle de chemin)
    5  eth_type=IPv6                   -> abandon      (bruit IPv6)
    0  tout                            -> controleur   (table-miss)
  LLDP (0x88cc) -> controleur : installee par ryu.topology.

Cookie de chaque regle (64 bits) :
  APP_TAG << 56 | id_couple << 8 | id_chemin
APP_TAG marque nos regles : on peut les effacer au (re)demarrage sans toucher
la regle LLDP de ryu.topology. Un couple s'efface avec le masque 0xFF00.

Chaque installation est suivie d'un Barrier : on attend la reponse avant de
passer au commutateur suivant (ordre aval -> amont) et on mesure la duree du
premier Flow-Mod a la derniere Barrier Reply (EF5, ENF2).
Les methodes qui attendent un Barrier doivent tourner dans un green thread
(hub.spawn), jamais directement dans un gestionnaire d'evenement Ryu.
"""
import time

from ryu.lib import hub

APP_TAG = 0x5D
TAG_MASK = 0xFF << 56
PRIO_ARP, PRIO_PATH, PRIO_IPV6, PRIO_MISS = 100, 50, 5, 0
BARRIER_TIMEOUT = 1.0     # s
FLOW_RETRIES = 1


def make_cookie(pair_id=0, path_id=0):
    return (APP_TAG << 56) | ((pair_id & 0xFF) << 8) | (path_id & 0xFF)


class FlowProgrammer:
    def __init__(self, datapaths, metrics, logger):
        self.datapaths = datapaths      # dpid -> Datapath (tenu par l'appli)
        self.metrics = metrics
        self.logger = logger
        self._barriers = {}             # xid -> hub.Event
        self._flow_errors = {}

    # ------------------------------------------------------------ bas niveau
    def _flow_mod(self, dp, priority, match, actions, cookie, command=None):
        ofp, parser = dp.ofproto, dp.ofproto_parser
        inst = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)]
        return parser.OFPFlowMod(
            datapath=dp, cookie=cookie, table_id=0,
            command=ofp.OFPFC_ADD if command is None else command,
            priority=priority, match=match, instructions=inst)

    def barrier(self, dp):
        """Envoie un Barrier Request et attend la reponse. Retourne True si recue."""
        req = dp.ofproto_parser.OFPBarrierRequest(dp)
        dp.set_xid(req)
        ev = hub.Event()
        self._barriers[req.xid] = ev
        dp.send_msg(req)
        ok = ev.wait(timeout=BARRIER_TIMEOUT)
        self._barriers.pop(req.xid, None)
        return bool(ok)

    def on_barrier_reply(self, xid):
        ev = self._barriers.get(xid)
        if ev:
            ev.set()

    # ------------------------------------------------------------ regles de base
    def install_base_rules(self, dp):
        """Initialisation idempotente : efface NOS regles puis installe la base."""
        ofp, parser = dp.ofproto, dp.ofproto_parser
        # Suppression de toutes les regles portant APP_TAG (pas la regle LLDP)
        dp.send_msg(parser.OFPFlowMod(
            datapath=dp, table_id=ofp.OFPTT_ALL, command=ofp.OFPFC_DELETE,
            cookie=make_cookie(), cookie_mask=TAG_MASK,
            out_port=ofp.OFPP_ANY, out_group=ofp.OFPG_ANY,
            match=parser.OFPMatch()))
        to_ctrl = [parser.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER)]
        rules = [
            (PRIO_MISS, parser.OFPMatch(), to_ctrl),
            (PRIO_ARP, parser.OFPMatch(eth_type=0x0806), to_ctrl),
            (PRIO_IPV6, parser.OFPMatch(eth_type=0x86dd), []),   # [] = abandon
        ]
        for prio, match, actions in rules:
            dp.send_msg(self._flow_mod(dp, prio, match, actions, make_cookie()))
        self.metrics.log('base_rules', dpid=dp.id)

    # ------------------------------------------------------------ regles de chemin
    def _path_rule(self, dp, src_ip, dst_ip, out_port, cookie):
        parser = dp.ofproto_parser
        match = parser.OFPMatch(eth_type=0x0800, ipv4_src=src_ip, ipv4_dst=dst_ip)
        return self._flow_mod(dp, PRIO_PATH, match,
                              [parser.OFPActionOutput(out_port)], cookie)

    def install_path(self, src_ip, dst_ip, hops, pair_id, path_id, path_label=''):
        """Installe un sens (src -> dst) le long de hops = [(dpid, in, out), ...].

        Ordre aval -> amont : le commutateur d'entree recoit sa regle en dernier,
        donc un paquet ne rencontre jamais un commutateur sans regle.
        Retourne (succes, duree_ms).
        """
        cookie = make_cookie(pair_id, path_id)
        t0 = time.perf_counter()
        ok = True
        for dpid, _in, out in reversed(hops):
            dp = self.datapaths.get(dpid)
            if dp is None:
                ok = False
                break
            installed = False
            rejected = False
            for attempt in range(FLOW_RETRIES + 1):
                flow_mod = self._path_rule(dp, src_ip, dst_ip, out, cookie)
                dp.set_xid(flow_mod)
                flow_key = (dp.id, flow_mod.xid)
                self._flow_errors[flow_key] = False
                dp.send_msg(flow_mod)
                barrier_ok = self.barrier(dp)
                flow_error = self._flow_errors.pop(flow_key, False)
                rejected = rejected or flow_error
                if barrier_ok and not flow_error:
                    installed = True
                    break
                if attempt < FLOW_RETRIES:
                    self.metrics.log('flow_retry', dpid=dpid, src=src_ip,
                                     dst=dst_ip,
                                     detail=f'attempt={attempt + 1}')
            if not installed:
                self.metrics.log('flow_rejected' if rejected else 'barrier_timeout',
                                 dpid=dpid, src=src_ip, dst=dst_ip)
                ok = False
                break
        dur = (time.perf_counter() - t0) * 1000
        self.metrics.log('rules_installed' if ok else 'rules_failed',
                         src=src_ip, dst=dst_ip, path=path_label,
                         duration_ms=dur,
                         detail=f'switches={len(hops)} cookie=0x{cookie:016x}')
        return ok, dur

    def on_error(self, dpid, xid):
        key = (dpid, xid)
        if key in self._flow_errors:
            self._flow_errors[key] = True

    def delete_path(self, pair_id, path_id):
        for dp in list(self.datapaths.values()):
            ofp, parser = dp.ofproto, dp.ofproto_parser
            dp.send_msg(parser.OFPFlowMod(
                datapath=dp, table_id=0, command=ofp.OFPFC_DELETE,
                cookie=make_cookie(pair_id, path_id), cookie_mask=TAG_MASK | 0xFFFF,
                out_port=ofp.OFPP_ANY, out_group=ofp.OFPG_ANY,
                match=parser.OFPMatch()))
        self.metrics.log('rules_deleted',
                         detail=f'pair_id=0x{pair_id:02x} path_id={path_id}')

    def delete_pair(self, pair_id):
        """Efface les regles d'un couple oriente sur tous les commutateurs."""
        for dp in list(self.datapaths.values()):
            ofp, parser = dp.ofproto, dp.ofproto_parser
            dp.send_msg(parser.OFPFlowMod(
                datapath=dp, table_id=0, command=ofp.OFPFC_DELETE,
                cookie=make_cookie(pair_id), cookie_mask=TAG_MASK | 0xFF00,
                out_port=ofp.OFPP_ANY, out_group=ofp.OFPG_ANY,
                match=parser.OFPMatch()))
        self.metrics.log('rules_deleted', detail=f'pair_id=0x{pair_id:02x}')

    # ------------------------------------------------------------ Packet-Out
    def packet_out(self, dpid, out_port, data, in_port=None):
        dp = self.datapaths.get(dpid)
        if dp is None:
            return
        ofp, parser = dp.ofproto, dp.ofproto_parser
        dp.send_msg(parser.OFPPacketOut(
            datapath=dp, buffer_id=ofp.OFP_NO_BUFFER,
            in_port=ofp.OFPP_CONTROLLER if in_port is None else in_port,
            actions=[parser.OFPActionOutput(out_port)], data=data))
