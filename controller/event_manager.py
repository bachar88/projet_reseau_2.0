from ryu.lib import hub

LINK_UP_DELAY = 5.2


class EventManager:
    def __init__(self, topology, hosts, flows, path_engine, installed, metrics):
        self.topology = topology
        self.hosts = hosts
        self.flows = flows
        self.path_engine = path_engine
        self.installed = installed
        self.metrics = metrics
        self._pending = set()

    def on_congestion(self, dpid, port, utilization, congested):
        self.metrics.log('congestion' if congested else 'congestion_cleared',
                         dpid=dpid, port=port,
                         detail=f'utilization_pct={utilization * 100:.2f}')
        for (src, dst), path in list(self.installed.items()):
            if any(path[i] == dpid and
                   self.topology.links[(path[i], path[i + 1])].src_port == port
                   for i in range(len(path) - 1)):
                self._schedule(src, dst, 'congestion' if congested else 'load_change')

    def on_link_down(self, src_dpid, dst_dpid):
        self.metrics.log('reroute_trigger', dpid=src_dpid,
                         detail=f'link_down={src_dpid}->{dst_dpid}')
        for (src, dst), path in list(self.installed.items()):
            if any({path[i], path[i + 1]} == {src_dpid, dst_dpid}
                   for i in range(len(path) - 1)):
                self._schedule(src, dst, 'link_down', force=True)

    def on_link_up(self, src_dpid, dst_dpid):
        self.metrics.log('reroute_trigger', dpid=src_dpid,
                         detail=f'link_up={src_dpid}->{dst_dpid}')
        for src, dst in list(self.installed):
            hub.spawn(self._schedule_after_stats, src, dst)

    def _schedule_after_stats(self, src, dst):
        hub.sleep(LINK_UP_DELAY)
        self._schedule(src, dst, 'link_up')

    def on_switch_down(self, dpid):
        for (src, dst), path in list(self.installed.items()):
            if dpid in path:
                self._schedule(src, dst, 'switch_down', force=True)

    def _schedule(self, src, dst, reason, force=False):
        key = (src, dst)
        if key in self._pending:
            return
        self._pending.add(key)
        hub.spawn(self._reroute, src, dst, reason, force)

    def _reroute(self, src_ip, dst_ip, reason, force):
        key = (src_ip, dst_ip)
        try:
            src, dst = self.hosts.get(src_ip), self.hosts.get(dst_ip)
            if src is None or dst is None:
                return
            old_path = self.installed.get(key)
            new_path = self.path_engine.select(
                src.dpid, dst.dpid, old_path, force=force)
            if new_path is None:
                self.metrics.log('unreachable', src=src_ip, dst=dst_ip,
                                 detail=f'reason={reason}')
                return
            if old_path == new_path:
                return
            hops = self.topology.hops(new_path, src.port, dst.port)
            pair_id = self.hosts.pair_id(src_ip, dst_ip)
            path_id = self.topology.path_id(new_path)
            ok, _ = self.flows.install_path(
                src_ip, dst_ip, hops, pair_id, path_id,
                self.topology.path_name(new_path))
            if not ok:
                if old_path and all(
                        next_hop in self.topology.neighbors(node)
                        for node, next_hop in zip(old_path, old_path[1:])):
                    old_id = self.topology.path_id(old_path)
                    rollback, _ = self.flows.install_path(
                        src_ip, dst_ip,
                        self.topology.hops(old_path, src.port, dst.port),
                        pair_id, old_id, self.topology.path_name(old_path))
                    self.metrics.log('reroute_rollback' if rollback else 'reroute_rollback_failed',
                                     src=src_ip, dst=dst_ip,
                                     path=self.topology.path_name(old_path),
                                     detail=f'reason={reason}')
                self.metrics.log('reroute_failed', src=src_ip, dst=dst_ip,
                                 path=self.topology.path_name(new_path),
                                 detail=f'reason={reason}')
                return
            self.installed[key] = new_path
            self.path_engine.record_selection(src.dpid, dst.dpid, new_path)
            if old_path is not None:
                old_id = self.topology.path_id(old_path)
                self.flows.delete_path(pair_id, old_id)
            self.metrics.log('reroute', src=src_ip, dst=dst_ip,
                             path=self.topology.path_name(new_path),
                             detail=f'reason={reason}')
        finally:
            self._pending.discard(key)
