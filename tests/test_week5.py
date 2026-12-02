import os
import sys
import time
import types
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'controller'))

try:
    import ryu.lib.hub
except ImportError:
    ryu = types.ModuleType('ryu')
    lib = types.ModuleType('ryu.lib')
    hub = types.ModuleType('ryu.lib.hub')
    hub.spawn = lambda *args, **kwargs: None
    hub.sleep = lambda *args, **kwargs: None
    ryu.lib = lib
    lib.hub = hub
    sys.modules['ryu'] = ryu
    sys.modules['ryu.lib'] = lib
    sys.modules['ryu.lib.hub'] = hub

from path_engine import PathEngine
from stats_monitor import StatsMonitor
from topology_manager import TopologyManager
from event_manager import EventManager
from flow_programmer import FlowProgrammer


class Metrics:
    def __init__(self):
        self.rows = []

    def log(self, event, **fields):
        self.rows.append((event, fields))


class FakeTopology:
    def __init__(self):
        self.links = {
            (1, 2): SimpleNamespace(src_port=3, capacity=10),
            (2, 4): SimpleNamespace(src_port=2, capacity=10),
            (1, 3): SimpleNamespace(src_port=4, capacity=5),
            (3, 4): SimpleNamespace(src_port=2, capacity=5)
        }
        self.routes = {1: {2: 3, 3: 4}, 2: {4: 2}, 3: {4: 2}, 4: {}}

    def neighbors(self, dpid):
        return {dst: port for dst, port in self.routes[dpid].items()}

    def path_name(self, path):
        return 'A' if path == [1, 2, 4] else 'B'

    def path_id(self, path):
        return 1 if path == [1, 2, 4] else 2

    def hops(self, path, in_port, out_port):
        return [(dpid, in_port, out_port) for dpid in path]


class FakeStats:
    def __init__(self, rates):
        self.rates = rates
        self.flow_stats = {}

    def link_rate(self, dpid, port):
        return self.rates.get((dpid, port))


class FakeHosts:
    def __init__(self):
        self.hosts = {
            'a': SimpleNamespace(ip='a', dpid=1, port=1),
            'b': SimpleNamespace(ip='b', dpid=4, port=1),
            'c': SimpleNamespace(ip='c', dpid=1, port=2),
            'd': SimpleNamespace(ip='d', dpid=4, port=2)
        }

    def get(self, ip):
        return self.hosts.get(ip)

    def pair_id(self, src, dst):
        return 0x12


class FakeFlows:
    def __init__(self):
        self.operations = []

    def install_path(self, src, dst, hops, pair_id, path_id, path):
        self.operations.append(('install', path_id))
        return True, 1

    def delete_path(self, pair_id, path_id):
        self.operations.append(('delete', path_id))


class EventRecorder:
    def __init__(self):
        self.calls = []

    def on_congestion(self, *args):
        self.calls.append(args)


class Week5Tests(unittest.TestCase):
    def test_selects_path_with_greater_residual_capacity(self):
        topology = FakeTopology()
        stats = FakeStats({(1, 3): 8, (2, 2): 8, (1, 4): 1, (3, 2): 1})
        engine = PathEngine(topology, stats, Metrics())
        self.assertEqual(engine.select(1, 4), [1, 3, 4])

    def test_hysteresis_keeps_current_path_without_twenty_percent_gain(self):
        topology = FakeTopology()
        stats = FakeStats({(1, 3): 5, (2, 2): 5, (1, 4): 0, (3, 2): 0})
        engine = PathEngine(topology, stats, Metrics())
        current = [1, 2, 4]
        self.assertEqual(engine.select(1, 4, current), current)

    def test_hysteresis_accepts_twenty_percent_gain(self):
        topology = FakeTopology()
        stats = FakeStats({(1, 3): 6, (2, 2): 6, (1, 4): 0, (3, 2): 0})
        engine = PathEngine(topology, stats, Metrics())
        self.assertEqual(engine.select(1, 4, [1, 2, 4]), [1, 3, 4])

    def test_failed_path_is_replaced_before_old_rules_are_deleted(self):
        topology = FakeTopology()
        topology.routes[1].pop(2)
        stats = FakeStats({(1, 4): 1, (3, 2): 1})
        metrics = Metrics()
        engine = PathEngine(topology, stats, metrics)
        installed = {('a', 'b'): [1, 2, 4]}
        flows = FakeFlows()
        manager = EventManager(topology, FakeHosts(), flows, engine, installed, metrics)
        manager._reroute('a', 'b', 'link_down', True)
        self.assertEqual(installed[('a', 'b')], [1, 3, 4])
        self.assertEqual(flows.operations, [('install', 2), ('delete', 1)])

    def test_congestion_moves_only_one_active_flow(self):
        topology = FakeTopology()
        stats = FakeStats({})
        now = time.monotonic()
        stats.flow_stats = {
            (1, 1, 'a', 'b'): {'tx_mbps': 4.0, 'updated': now, 'stale': False},
            (1, 2, 'c', 'd'): {'tx_mbps': 4.5, 'updated': now, 'stale': False}
        }
        metrics = Metrics()
        engine = PathEngine(topology, stats, metrics)
        installed = {('a', 'b'): [1, 2, 4], ('c', 'd'): [1, 2, 4]}
        manager = EventManager(topology, FakeHosts(), FakeFlows(), engine,
                               installed, metrics)
        scheduled = []
        manager._schedule = lambda *args, **kwargs: scheduled.append((args, kwargs))

        manager.on_congestion(1, 3, 0.85, True)

        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0][0], ('a', 'b', 'congestion'))

    def test_congestion_does_not_move_a_single_flow_or_on_clear(self):
        topology = FakeTopology()
        stats = FakeStats({})
        stats.flow_stats = {
            (1, 1, 'a', 'b'): {
                'tx_mbps': 9.0, 'updated': time.monotonic(), 'stale': False
            }
        }
        metrics = Metrics()
        engine = PathEngine(topology, stats, metrics)
        manager = EventManager(topology, FakeHosts(), FakeFlows(), engine,
                               {('a', 'b'): [1, 2, 4]}, metrics)
        scheduled = []
        manager._schedule = lambda *args, **kwargs: scheduled.append((args, kwargs))

        manager.on_congestion(1, 3, 0.9, True)
        manager.on_congestion(1, 3, 0.5, False)

        self.assertEqual(scheduled, [])

    def test_down_link_is_removed_from_both_directions(self):
        import json

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, 'config', 'topology.json')) as f:
            config = json.load(f)
        topology = TopologyManager(config, Metrics())
        topology.link_add(1, 3, 2, 1)
        topology.link_add(2, 1, 1, 3)
        self.assertIn(2, topology.neighbors(1))
        topology.link_delete(1, 3, 2, 1)
        self.assertNotIn(2, topology.neighbors(1))
        self.assertNotIn(1, topology.neighbors(2))

    def test_port_rate_uses_counter_delta_and_marks_stale_data(self):
        metrics = Metrics()
        topology = SimpleNamespace(port_capacities={(1, 3): 10}, topo={'hosts': []})
        monitor = StatsMonitor({}, topology, metrics)
        recorder = EventRecorder()
        monitor.event_manager = recorder
        datapath = SimpleNamespace(
            id=1,
            ofproto=SimpleNamespace(OFPMPF_REPLY_MORE=1)
        )

        def reply(xid, byte_count, duration):
            monitor._pending[(1, xid)] = {'kind': 'port', 'body': [], 'sent': 0}
            stat = SimpleNamespace(
                port_no=3, tx_bytes=byte_count, duration_sec=duration,
                duration_nsec=0
            )
            msg = SimpleNamespace(datapath=datapath, xid=xid, flags=0, body=[stat])
            monitor.on_port_stats_reply(msg)

        reply(1, 100, 10)
        reply(2, 1250100, 11)
        self.assertAlmostEqual(monitor.link_rate(1, 3), 10)
        self.assertEqual(recorder.calls, [(1, 3, 1.0, True)])
        reply(3, 1250100, 12)
        self.assertAlmostEqual(monitor.link_rate(1, 3), 7)
        reply(4, 1250100, 13)
        self.assertAlmostEqual(monitor.link_rate(1, 3), 4.9)
        self.assertAlmostEqual(recorder.calls[-1][2], 0.49)
        self.assertFalse(recorder.calls[-1][3])
        monitor.port_stats[(1, 3)]['updated'] -= 4
        monitor._expire_stats()
        self.assertIsNone(monitor.link_rate(1, 3))
        self.assertIn(('stats_stale', {'dpid': 1, 'port': 3,
                                      'detail': 'port statistics expired'}),
                      metrics.rows)

    def test_rejected_flow_mod_is_retried(self):
        metrics = Metrics()
        dp = SimpleNamespace(id=1, set_xid=lambda msg: setattr(msg, 'xid', 1))
        programmer = FlowProgrammer({1: dp}, metrics, None)
        programmer._path_rule = lambda *args: SimpleNamespace(xid=None)
        programmer.barrier = lambda datapath: True
        sent = []

        def send_msg(msg):
            sent.append(msg)
            if len(sent) == 1:
                programmer.on_error(1, msg.xid)

        dp.send_msg = send_msg
        ok, _ = programmer.install_path('a', 'b', [(1, 1, 2)], 0x12, 1, 'A')
        self.assertTrue(ok)
        self.assertEqual(len(sent), 2)
        self.assertIn('flow_retry', [event for event, _ in metrics.rows])

    def test_persistent_flow_rejection_is_reported_as_failure(self):
        metrics = Metrics()
        dp = SimpleNamespace(id=1, set_xid=lambda msg: setattr(msg, 'xid', 1))
        programmer = FlowProgrammer({1: dp}, metrics, None)
        programmer._path_rule = lambda *args: SimpleNamespace(xid=None)
        programmer.barrier = lambda datapath: True

        def send_msg(msg):
            programmer.on_error(1, msg.xid)

        dp.send_msg = send_msg
        ok, _ = programmer.install_path('a', 'b', [(1, 1, 2)], 0x12, 1, 'A')
        self.assertFalse(ok)
        self.assertIn('flow_rejected', [event for event, _ in metrics.rows])

    def test_cookie_collision_guard_skips_delete_when_path_id_matches(self):
        topology = FakeTopology()
        topology.path_id = lambda path: 0
        topology.routes[1].pop(2)
        stats = FakeStats({(1, 4): 1, (3, 2): 1})
        metrics = Metrics()
        engine = PathEngine(topology, stats, metrics)
        installed = {('a', 'b'): [1, 2, 4]}
        flows = FakeFlows()
        manager = EventManager(topology, FakeHosts(), flows, engine, installed, metrics)
        manager._reroute('a', 'b', 'link_down', True)
        self.assertEqual(installed[('a', 'b')], [1, 3, 4])
        self.assertEqual(flows.operations, [('install', 0)])

    def test_congestion_retries_when_second_flow_appears_while_port_still_congested(self):
        metrics = Metrics()
        topology = SimpleNamespace(port_capacities={(1, 3): 10}, topo={'hosts': []})
        monitor = StatsMonitor({}, topology, metrics)
        calls = []

        class RetryEventManager:
            def __init__(self):
                self.allow = False

            def on_congestion(self, dpid, port, utilization, congested):
                calls.append((dpid, port, round(utilization, 2), congested, self.allow))
                return self.allow

        em = RetryEventManager()
        monitor.event_manager = em
        datapath = SimpleNamespace(id=1, ofproto=SimpleNamespace(OFPMPF_REPLY_MORE=1))

        def reply(xid, byte_count, duration):
            monitor._pending[(1, xid)] = {'kind': 'port', 'body': [], 'sent': 0}
            stat = SimpleNamespace(
                port_no=3, tx_bytes=byte_count, duration_sec=duration, duration_nsec=0
            )
            monitor.on_port_stats_reply(
                SimpleNamespace(datapath=datapath, xid=xid, flags=0, body=[stat])
            )

        reply(1, 0, 10)
        reply(2, 1_125_000, 11)   # 9 Mb/s -> 90% congested, allow=False
        em.allow = True
        reply(3, 2_250_000, 12)   # still >= 80% -> retried, now allow=True
        reply(4, 3_375_000, 13)   # already handled -> no duplicate call
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[0][4])
        self.assertTrue(calls[1][4])

    def test_port_status_down_triggers_instant_link_down(self):
        import json
        from ryu.ofproto import ofproto_v1_3
        from sdn_controller import SDNController

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, 'config', 'topology.json')) as f:
            config = json.load(f)
        metrics = Metrics()
        topo = TopologyManager(config, metrics)
        topo.link_add(2, 2, 4, 3)
        topo.link_add(4, 3, 2, 2)
        downs = []
        dummy = SimpleNamespace(
            topo=topo,
            metrics=metrics,
            event_manager=SimpleNamespace(on_link_down=lambda a, b: downs.append((a, b))),
        )
        msg = SimpleNamespace(
            datapath=SimpleNamespace(id=2, ofproto=ofproto_v1_3),
            reason=ofproto_v1_3.OFPPR_MODIFY,
            desc=SimpleNamespace(port_no=2, state=ofproto_v1_3.OFPPS_LINK_DOWN),
        )
        SDNController._port_status(dummy, SimpleNamespace(msg=msg))
        self.assertEqual(downs, [(2, 4)])
        self.assertNotIn(4, topo.neighbors(2))


if __name__ == '__main__':
    unittest.main()
