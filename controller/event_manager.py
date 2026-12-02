import time

from ryu.lib import hub

LINK_UP_DELAY = 5.2
ACTIVE_FLOW_MIN_MBPS = 0.5
FLOW_STATS_MAX_AGE = 3.0


class EventManager:
    def __init__(self, topology, hosts, flows, path_engine, installed, metrics):
        self.topology = topology
        self.hosts = hosts
        self.flows = flows
        self.path_engine = path_engine
        self.installed = installed
        self.metrics = metrics
        self._pending = set()
        self._no_reroute_logged = set()

    def on_congestion(self, dpid, port, utilization, congested):
        key = (dpid, port)
        if not congested:
            self._no_reroute_logged.discard(key)
            self.metrics.log('congestion_cleared',
                             dpid=dpid, port=port,
                             detail=f'utilization_pct={utilization * 100:.2f}')
            return True

        candidates = []
        for (src, dst), path in list(self.installed.items()):
            uses_port = any(
                path[i] == dpid and
                (path[i], path[i + 1]) in self.topology.links and
                self.topology.links[(path[i], path[i + 1])].src_port == port
                for i in range(len(path) - 1))
            if uses_port:
                rate = self._active_flow_rate(src, dst)
                if rate >= ACTIVE_FLOW_MIN_MBPS:
                    candidates.append((rate, src, dst))

        if len(candidates) < 2:
            if key not in self._no_reroute_logged:
                self._no_reroute_logged.add(key)
                self.metrics.log('congestion', dpid=dpid, port=port,
                                 detail=f'utilization_pct={utilization * 100:.2f}')
                self.metrics.log(
                    'congestion_no_reroute', dpid=dpid, port=port,
                    detail=f'active_flows={len(candidates)}; minimum=2')
            return False

        self._no_reroute_logged.discard(key)
        self.metrics.log('congestion', dpid=dpid, port=port,
                         detail=f'utilization_pct={utilization * 100:.2f}')
        # Move one measured flow rather than moving every flow together.
        # Keeping the other flows on the original path prevents the alternate
        # path from immediately becoming the new shared bottleneck.
        _, src, dst = min(candidates)
        self._schedule(src, dst, 'congestion')
        return True

    def _active_flow_rate(self, src, dst):
        stats_monitor = self.path_engine.stats_monitor
        flow_stats = getattr(stats_monitor, 'flow_stats', {})
        now = time.monotonic()
        rates = [
            sample['tx_mbps']
            for (_dpid, _cookie, flow_src, flow_dst), sample in flow_stats.items()
            if flow_src == src and flow_dst == dst
            and not sample.get('stale', False)
            and now - sample.get('updated', 0) <= FLOW_STATS_MAX_AGE
        ]
        return max(rates, default=0.0)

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
                if old_id != path_id:
                    hub.sleep(0.05)
                    self.flows.delete_path(pair_id, old_id)
            self.metrics.log('reroute', src=src_ip, dst=dst_ip,
                             path=self.topology.path_name(new_path),
                             detail=f'reason={reason}')
        finally:
            self._pending.discard(key)
