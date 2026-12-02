import time

from ryu.lib import hub

POLL_INTERVAL = 1.0
EMA_ALPHA = 0.3
STALE_AFTER = 3.0
CONGESTION_HIGH = 0.8
CONGESTION_LOW = 0.6


class StatsMonitor:
    def __init__(self, datapaths, topology, metrics):
        self.datapaths = datapaths
        self.topology = topology
        self.metrics = metrics
        self.event_manager = None
        self.port_stats = {}
        self.flow_stats = {}
        self._port_samples = {}
        self._flow_samples = {}
        self._pending = {}
        self._congestion_handled = set()
        self._running = False

    def start(self):
        if not self._running:
            self._running = True
            hub.spawn(self._poll_loop)

    def _poll_loop(self):
        while self._running:
            self.poll_once()
            self._expire_pending()
            self._expire_stats()
            hub.sleep(POLL_INTERVAL)

    def poll_once(self):
        for dpid, dp in list(self.datapaths.items()):
            ofp, parser = dp.ofproto, dp.ofproto_parser
            flow_request = parser.OFPFlowStatsRequest(
                dp, 0, ofp.OFPTT_ALL, ofp.OFPP_ANY, ofp.OFPG_ANY, 0, 0,
                parser.OFPMatch())
            dp.set_xid(flow_request)
            self._pending[(dp.id, flow_request.xid)] = {
                'kind': 'flow', 'body': [], 'sent': time.monotonic()
            }
            dp.send_msg(flow_request)
            port_request = parser.OFPPortStatsRequest(dp, 0, ofp.OFPP_ANY)
            dp.set_xid(port_request)
            self._pending[(dp.id, port_request.xid)] = {
                'kind': 'port', 'body': [], 'sent': time.monotonic()
            }
            dp.send_msg(port_request)

    def on_port_stats_reply(self, msg):
        rows = self._consume_reply(msg, 'port')
        if rows is None:
            return
        now = time.monotonic()
        for stat in rows:
            dpid, port = msg.datapath.id, stat.port_no
            capacity = self.topology.port_capacities.get((dpid, port))
            if capacity is None:
                continue
            key = (dpid, port)
            duration = stat.duration_sec + stat.duration_nsec / 1e9
            previous = self._port_samples.get(key)
            self._port_samples[key] = {
                'bytes': stat.tx_bytes, 'duration': duration, 'seen': now
            }
            if previous is None:
                continue
            if now - previous['seen'] > STALE_AFTER:
                self.port_stats.pop(key, None)
                self.metrics.log('stats_recovered', dpid=dpid, port=port,
                                 detail='waiting for a fresh counter delta')
                continue
            elapsed = duration - previous['duration']
            byte_delta = stat.tx_bytes - previous['bytes']
            if elapsed <= 0 or byte_delta < 0:
                self.port_stats.pop(key, None)
                self.metrics.log('stats_reset', dpid=dpid, port=port,
                                 detail='port counters or duration reset')
                continue
            raw_mbps = byte_delta * 8 / elapsed / 1e6
            old = self.port_stats.get(key)
            smoothed = (raw_mbps if old is None else
                        EMA_ALPHA * raw_mbps + (1 - EMA_ALPHA) * old['ema_mbps'])
            utilization = smoothed / capacity
            congested = old['congested'] if old else False
            if not congested and utilization >= CONGESTION_HIGH:
                congested = True
            elif congested and utilization <= CONGESTION_LOW:
                congested = False
            self.port_stats[key] = {
                'tx_mbps': raw_mbps,
                'ema_mbps': smoothed,
                'capacity_mbps': capacity,
                'utilization': utilization,
                'updated': now,
                'congested': congested,
                'stale': False
            }
            self.metrics.log(
                'link_stats', dpid=dpid, port=port,
                detail=f'tx_mbps={raw_mbps:.3f} ema_mbps={smoothed:.3f} '
                       f'utilization_pct={utilization * 100:.2f}')
            changed = congested if old is None else congested != old['congested']
            if not congested:
                self._congestion_handled.discard(key)
            if self.event_manager and (
                changed or (
                    congested and utilization >= CONGESTION_HIGH
                    and key not in self._congestion_handled
                )
            ):
                handled = self.event_manager.on_congestion(
                    dpid, port, utilization, congested)
                if congested and handled is not False:
                    self._congestion_handled.add(key)

    def on_flow_stats_reply(self, msg):
        rows = self._consume_reply(msg, 'flow')
        if rows is None:
            return
        now = time.monotonic()
        for stat in rows:
            cookie = stat.cookie
            if (cookie >> 56) & 0xFF != 0x5D:
                continue
            match = stat.match
            src = match.get('ipv4_src')
            dst = match.get('ipv4_dst')
            if not src or not dst:
                continue
            host = next((h for h in self.topology.topo['hosts']
                         if h['ip'] == src), None)
            if host is None or self.topology.name_to_dpid[host['switch']] != msg.datapath.id:
                continue
            key = (msg.datapath.id, cookie, src, dst)
            duration = stat.duration_sec + stat.duration_nsec / 1e9
            previous = self._flow_samples.get(key)
            self._flow_samples[key] = {
                'bytes': stat.byte_count, 'duration': duration, 'seen': now
            }
            if previous is None:
                continue
            if now - previous['seen'] > STALE_AFTER:
                self.flow_stats.pop(key, None)
                self.metrics.log('flow_stats_recovered', dpid=msg.datapath.id,
                                 src=src, dst=dst,
                                 detail=f'cookie=0x{cookie:016x}')
                continue
            elapsed = duration - previous['duration']
            byte_delta = stat.byte_count - previous['bytes']
            if elapsed <= 0 or byte_delta < 0:
                self.flow_stats.pop(key, None)
                self.metrics.log('flow_stats_reset', dpid=msg.datapath.id,
                                 src=src, dst=dst, detail=f'cookie=0x{cookie:016x}')
                continue
            rate = byte_delta * 8 / elapsed / 1e6
            self.flow_stats[key] = {'tx_mbps': rate, 'updated': now, 'stale': False}
            self.metrics.log('flow_stats', dpid=msg.datapath.id, src=src, dst=dst,
                             detail=f'cookie=0x{cookie:016x} tx_mbps={rate:.3f}')

    def _consume_reply(self, msg, kind):
        key = (msg.datapath.id, msg.xid)
        pending = self._pending.get(key)
        if pending is None or pending['kind'] != kind:
            return None
        pending['body'].extend(msg.body)
        if msg.flags & msg.datapath.ofproto.OFPMPF_REPLY_MORE:
            return None
        del self._pending[key]
        return pending['body']

    def _expire_pending(self):
        now = time.monotonic()
        for key, pending in list(self._pending.items()):
            if now - pending['sent'] > STALE_AFTER:
                del self._pending[key]
                self.metrics.log('stats_timeout', dpid=key[0],
                                 detail=f"{pending['kind']} request xid={key[1]}")

    def _expire_stats(self):
        now = time.monotonic()
        for key, values in list(self.port_stats.items()):
            if not values['stale'] and now - values['updated'] > STALE_AFTER:
                values['stale'] = True
                self.metrics.log('stats_stale', dpid=key[0], port=key[1],
                                 detail='port statistics expired')
        for key, values in list(self.flow_stats.items()):
            if not values['stale'] and now - values['updated'] > STALE_AFTER:
                values['stale'] = True
                self.metrics.log('flow_stats_stale', dpid=key[0], src=key[2],
                                 dst=key[3], detail=f'cookie=0x{key[1]:016x}')

    def link_rate(self, dpid, port):
        values = self.port_stats.get((dpid, port))
        if values is None or values['stale']:
            return None
        if time.monotonic() - values['updated'] > STALE_AFTER:
            return None
        return values['ema_mbps']
