"""TopologyManager : graphe du reseau (commutateurs, liens, ports, etat).

- Les liens sont decouverts par LLDP (ryu.topology, option --observe-links).
- Les attributs invisibles pour OVS (capacite, delai, imposes par tc) viennent
  de topology.json.
- Aucune constante propre a cette topologie dans le code (ENF7).
"""
import json
import os
from collections import deque

UP, DOWN = 'UP', 'DOWN'


class Link:
    """Lien oriente src -> dst (chaque lien physique donne deux objets Link)."""

    def __init__(self, src, src_port, dst, dst_port, capacity=None, delay=None):
        self.src, self.src_port = src, src_port
        self.dst, self.dst_port = dst, dst_port
        self.capacity = capacity      # Mb/s (config)
        self.delay = delay            # ms (config)
        self.state = UP

    def as_dict(self):
        return dict(src=self.src, src_port=self.src_port, dst=self.dst,
                    dst_port=self.dst_port, capacity_mbps=self.capacity,
                    delay_ms=self.delay, state=self.state)


class TopologyManager:
    def __init__(self, topo, metrics):
        self.topo = topo
        self.metrics = metrics
        self.name_to_dpid = {s['name']: s['dpid'] for s in topo['switches']}
        self.dpid_to_name = {v: k for k, v in self.name_to_dpid.items()}

        # Liens attendus : (dpid, port) -> (dpid_voisin, port_voisin, bw, delai)
        self.expected = {}
        self.port_capacities = {}
        for l in topo['core_links']:
            a, b = self.name_to_dpid[l['a']], self.name_to_dpid[l['b']]
            self.expected[(a, l['a_port'])] = (b, l['b_port'], l['bw_mbps'], l['delay_ms'])
            self.expected[(b, l['b_port'])] = (a, l['a_port'], l['bw_mbps'], l['delay_ms'])
            self.port_capacities[(a, l['a_port'])] = l['bw_mbps']
            self.port_capacities[(b, l['b_port'])] = l['bw_mbps']

        # Ports d'acces (vers les hotes) : seuls ports ou l'ARP est diffuse
        self.access_ports = {}
        for h in topo['hosts']:
            dpid = self.name_to_dpid[h['switch']]
            self.access_ports.setdefault(dpid, set()).add(h['port'])
            self.port_capacities[(dpid, h['port'])] = h['bw_mbps']

        # Chemins nommes (A..D) en DPID, pour le cookie et les journaux
        self.named_paths = {name: [self.name_to_dpid[s] for s in seq]
                            for name, seq in topo.get('named_paths', {}).items()}

        self.switches = set()
        self.links = {}           # (src_dpid, dst_dpid) -> Link
        self.mismatches = []
        self.version = 0          # incremente a chaque changement (etat a ecrire)

    # ------------------------------------------------------------ evenements
    def switch_enter(self, dpid):
        self.switches.add(dpid)
        self.version += 1
        self.metrics.log('switch_enter', dpid=dpid)

    def switch_leave(self, dpid):
        self.switches.discard(dpid)
        affected = {tuple(sorted(key)) for key in self.links if dpid in key}
        changed = []
        for a, b in affected:
            pair_changed = any(
                self.links[key].state != DOWN
                for key in ((a, b), (b, a)) if key in self.links)
            for key in ((a, b), (b, a)):
                link = self.links.get(key)
                if link and link.state != DOWN:
                    link.state = DOWN
                    self.metrics.log('link_down', dpid=key[0],
                                     port=link.src_port,
                                     detail=f'{self.name(key[0])}->{self.name(key[1])}')
            if pair_changed:
                changed.append((a, b))
        self.version += 1
        self.metrics.log('switch_leave', dpid=dpid)
        return changed

    def link_add(self, src, src_port, dst, dst_port):
        was_up = self._physical_link_up(src, dst)
        exp = self.expected.get((src, src_port))
        if exp is None or exp[:2] != (dst, dst_port):
            # Lien decouvert absent de topology.json ou mal cable (tableau 14)
            msg = f'{src}:{src_port}->{dst}:{dst_port} attendu {exp[:2] if exp else None}'
            if msg not in self.mismatches:
                self.mismatches.append(msg)
                self.metrics.log('config_mismatch', dpid=src, port=src_port,
                                 detail=msg)
            cap, delay = None, None
        else:
            cap, delay = exp[2], exp[3]
        link = self.links.get((src, dst))
        if link is None or link.src_port != src_port:
            self.links[(src, dst)] = Link(src, src_port, dst, dst_port, cap, delay)
            self.metrics.log('link_add', dpid=src, port=src_port,
                             detail=f'{self.name(src)}->{self.name(dst)}')
        elif link.state != UP:
            link.state = UP
            self.metrics.log('link_up', dpid=src, port=src_port,
                             detail=f'{self.name(src)}->{self.name(dst)}')
        self.version += 1
        return not was_up and self._physical_link_up(src, dst)

    def link_delete(self, src, src_port, dst, dst_port):
        changed = False
        for key in ((src, dst), (dst, src)):
            link = self.links.get(key)
            if link and link.state != DOWN:
                link.state = DOWN
                changed = True
                self.metrics.log('link_down', dpid=key[0], port=link.src_port,
                                 detail=f'{self.name(key[0])}->{self.name(key[1])}')
        if changed:
            self.version += 1
        return changed

    def _physical_link_up(self, src, dst):
        link, back = self.links.get((src, dst)), self.links.get((dst, src))
        return bool(link and back and link.state == UP and back.state == UP)

    # ------------------------------------------------------------ requetes
    def name(self, dpid):
        return self.dpid_to_name.get(dpid, str(dpid))

    def is_access_port(self, dpid, port):
        return port in self.access_ports.get(dpid, ())

    def neighbors(self, dpid):
        """Voisins joignables par un lien UP : {dpid_voisin: port_de_sortie}."""
        return {dst: l.src_port for (src, dst), l in self.links.items()
                if src == dpid and l.state == UP and self._physical_link_up(src, dst)}

    def core_links_up(self):
        """Nombre de liens physiques UP dans les deux sens (test T3)."""
        seen = set()
        for (a, b), l in self.links.items():
            back = self.links.get((b, a))
            if l.state == UP and back and back.state == UP:
                seen.add(frozenset((a, b)))
        return len(seen)

    def shortest_path(self, src, dst):
        """Plus court chemin en nombre de sauts (BFS), voisins tries par DPID.

        Version provisoire de la semaine 3, deterministe. Elle sera remplacee
        par PathEngine.select() en semaine 5 (le plus large puis le plus court,
        hysteresis) sans toucher aux autres modules (ENF7).
        """
        if src == dst:
            return [src]
        prev = {src: None}
        q = deque([src])
        while q:
            u = q.popleft()
            for v in sorted(self.neighbors(u)):
                if v not in prev:
                    prev[v] = u
                    if v == dst:
                        path = [v]
                        while prev[path[-1]] is not None:
                            path.append(prev[path[-1]])
                        return path[::-1]
                    q.append(v)
        return None

    def path_name(self, path):
        """'A'..'D' si le chemin (dans un sens ou l'autre) est un chemin nomme."""
        for name, seq in self.named_paths.items():
            if path == seq or path == seq[::-1]:
                return name
        return '-'.join(self.name(d) for d in path)

    def path_id(self, path):
        names = sorted(self.named_paths)
        n = self.path_name(path)
        return names.index(n) + 1 if n in names else 0

    def hops(self, path, in_port, out_port):
        """Chemin de DPID -> [(dpid, port_entree, port_sortie), ...]."""
        res = []
        for i, d in enumerate(path):
            pin = in_port if i == 0 else self.links[(path[i - 1], d)].dst_port
            pout = out_port if i == len(path) - 1 else self.links[(d, path[i + 1])].src_port
            res.append((d, pin, pout))
        return res

    # ------------------------------------------------------------ export
    def state(self, hosts=None):
        return dict(switches=sorted(self.switches),
                    links=[l.as_dict() for l in self.links.values()],
                    core_links_up=self.core_links_up(),
                    expected_core_links=len(self.topo['core_links']),
                    mismatches=self.mismatches,
                    hosts=hosts or {})

    def dump(self, path, hosts=None):
        tmp = path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(self.state(hosts), f, indent=2)
        os.replace(tmp, path)     # ecriture atomique : jamais de fichier a moitie ecrit
