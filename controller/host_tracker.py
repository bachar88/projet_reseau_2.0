"""HostTracker : table des hotes (IP -> MAC, commutateur, port) et ARP par procuration.

Les hotes sont appris uniquement sur les ports d'acces (jamais sur un port de
coeur), et l'ARP n'est diffuse que sur les ports d'acces : les liens de coeur
ne voient donc aucune trame de diffusion, d'ou l'absence de boucle sans STP.
"""
from ryu.lib.packet import packet, ethernet, arp, ether_types


class Host:
    def __init__(self, ip, mac, dpid, port):
        self.ip, self.mac, self.dpid, self.port = ip, mac, dpid, port

    def as_dict(self):
        return dict(mac=self.mac, dpid=self.dpid, port=self.port)


class HostTracker:
    NEW, MOVED, SAME = 'new', 'moved', 'same'

    def __init__(self, topo_mgr, metrics):
        self.topo = topo_mgr
        self.metrics = metrics
        self.hosts = {}           # ip -> Host
        # index des hotes dans la configuration : sert a l'identifiant de couple
        self.index = {h['ip']: i + 1 for i, h in enumerate(topo_mgr.topo['hosts'])}

    def learn(self, ip, mac, dpid, port):
        h = self.hosts.get(ip)
        if h is None:
            self.hosts[ip] = Host(ip, mac, dpid, port)
            self.metrics.log('host_learned', dpid=dpid, port=port, src=ip,
                             detail=mac)
            return self.NEW
        if (h.mac, h.dpid, h.port) != (mac, dpid, port):
            old = f'{h.dpid}:{h.port}'
            h.mac, h.dpid, h.port = mac, dpid, port
            self.metrics.log('host_moved', dpid=dpid, port=port, src=ip,
                             detail=f'ancien {old}')
            return self.MOVED
        return self.SAME

    def get(self, ip):
        return self.hosts.get(ip)

    def pair_id(self, src_ip, dst_ip):
        """Identifiant de couple oriente sur 8 bits : (index_src << 4) | index_dst."""
        return (self.index.get(src_ip, 0) << 4) | self.index.get(dst_ip, 0)

    def flood_targets(self, in_dpid, in_port):
        """Ports d'acces de tous les commutateurs, sauf le port d'entree."""
        return [(d, p) for d, ports in self.topo.access_ports.items()
                for p in sorted(ports) if (d, p) != (in_dpid, in_port)]

    def as_dict(self):
        return {ip: h.as_dict() for ip, h in self.hosts.items()}

    @staticmethod
    def build_arp_reply(target, requester_mac, requester_ip):
        """Reponse ARP fabriquee par le controleur au nom de 'target'."""
        p = packet.Packet()
        p.add_protocol(ethernet.ethernet(ethertype=ether_types.ETH_TYPE_ARP,
                                         dst=requester_mac, src=target.mac))
        p.add_protocol(arp.arp(opcode=arp.ARP_REPLY,
                               src_mac=target.mac, src_ip=target.ip,
                               dst_mac=requester_mac, dst_ip=requester_ip))
        p.serialize()
        return p.data
