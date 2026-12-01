import os
import sys
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'measurements')
)
from campaign_utils import (
    bucket_interval_samples,
    interruption,
    parse_iperf,
    parse_iperf_intervals,
)


class CampaignUtilsTests(unittest.TestCase):
    def test_parse_iperf_reads_received_throughput(self):
        result = (
            '{"end":{"sum_received":{"bits_per_second":12500000}}}'
        )
        self.assertEqual(parse_iperf(result), 12.5)

    def test_parse_iperf_rejects_missing_or_failed_summary(self):
        with self.assertRaisesRegex(ValueError, 'no completed receive summary'):
            parse_iperf('{"end":{}}')
        with self.assertRaisesRegex(ValueError, 'reported an error'):
            parse_iperf('{"error":"connection refused"}')

    def test_parse_iperf_intervals_keeps_time_and_received_rate(self):
        start_epoch, samples = parse_iperf_intervals({
            'start': {'timestamp': {'timesecs': 1000}},
            'server_output_json': {
                'intervals': [
                    {'sum': {'start': 0, 'end': 1, 'bits_per_second': 2_500_000}},
                    {'sum': {'start': 1, 'end': 2, 'bits_per_second': 3_000_000}},
                ],
            },
        })
        self.assertEqual(start_epoch, 1000)
        self.assertEqual(samples, [(0.5, 2.5), (1.5, 3.0)])

    def test_parse_iperf_intervals_rejects_sender_only_data(self):
        with self.assertRaisesRegex(ValueError, 'no server-side intervals'):
            parse_iperf_intervals({
                'start': {'timestamp': {'timesecs': 1000}},
                'intervals': [
                    {'sum': {'start': 0, 'end': 1, 'bits_per_second': 20_000_000}},
                ],
            })

    def test_parse_iperf_intervals_prefers_server_received_samples(self):
        start_epoch, samples = parse_iperf_intervals({
            'start': {'timestamp': {'timesecs': 1000}},
            'intervals': [
                {'sum': {'start': 0, 'end': 1, 'bits_per_second': 20_000_000}},
            ],
            'server_output_json': {
                'intervals': [
                    {'sum': {'start': 0, 'end': 1, 'bits_per_second': 8_000_000}},
                ],
            },
        })
        self.assertEqual(start_epoch, 1000)
        self.assertEqual(samples, [(0.5, 8.0)])

    def test_bucket_interval_samples_aligns_repetitions_by_second(self):
        buckets = bucket_interval_samples([
            [(-0.2, 0.0), (0.2, 5.0), (1.2, 6.0)],
            [(-0.1, 2.0), (0.3, 7.0)],
        ])
        self.assertEqual(buckets, {-1: [0.0, 2.0], 0: [5.0, 7.0], 1: [6.0]})

    def test_interruption_does_not_count_continuous_ping_as_recovery(self):
        text = (
            '[100.000000] 64 bytes from host icmp_seq=1\n'
            '[100.100000] 64 bytes from host icmp_seq=2\n'
        )
        self.assertEqual(interruption(text, 100.05), (None, 0))

    def test_interruption_without_post_cut_reply_is_unrecovered(self):
        text = '[100.000000] 64 bytes from host icmp_seq=1\n'
        self.assertEqual(interruption(text, 100.05), (None, None))

    def test_interruption_reports_gap_and_time_from_cut(self):
        text = (
            '[100.000000] 64 bytes from host icmp_seq=1\n'
            '[100.010000] 64 bytes from host icmp_seq=2\n'
            '[100.200000] 64 bytes from host icmp_seq=11\n'
            '[100.210000] 64 bytes from host icmp_seq=12\n'
        )
        recovery, missed = interruption(text, 100.05)
        self.assertAlmostEqual(recovery, 0.15)
        self.assertEqual(missed, 8)


if __name__ == '__main__':
    unittest.main()
