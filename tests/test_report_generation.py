import os
import sys
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'measurements')
)
from verify_enf import build_enf, campaign_evidence


def row(mode, scenario, rep, metric, value, detail=''):
    return {
        'mode': mode,
        'scenario': scenario,
        'rep': rep,
        'metric': metric,
        '_value': value,
        'detail': detail,
    }


class ReportGenerationTests(unittest.TestCase):
    def test_incomplete_throughput_is_not_reported_as_complete(self):
        rows = []
        for scenario in ('SC0', 'SC1'):
            for rep in (1, 2):
                rows.append(row('classic', scenario, rep, 'aggregate_mbps', 9.0))
            rows.append(row('sdn', scenario, 1, 'aggregate_mbps', 14.0))

        matrix = build_enf(rows, expected=2)
        enf4 = next(item for item in matrix if item[0] == 'ENF4')
        self.assertIn('incomplète', enf4[3])
        evidence = campaign_evidence(rows, expected=2)
        sdn_sc0 = next(
            item for item in evidence
            if item['mode'] == 'sdn' and item['scenario'] == 'SC0'
        )
        self.assertEqual((sdn_sc0['valid'], sdn_sc0['expected']), (1, 2))

    def test_legacy_recovery_without_sequence_evidence_is_excluded(self):
        rows = [
            row('sdn', 'SC2', 1, 'recovery_s', 0.01),
            row('sdn', 'SC2', 2, 'recovery_s', 0.02,
                'link=s2-s4;missed_replies=1;cut_epoch=100.0'),
        ]
        evidence = campaign_evidence(rows, expected=2)
        recovery = next(item for item in evidence if item['metric'] == 'Reprise mesurée (s)')
        self.assertEqual(recovery['valid'], 1)
        matrix = build_enf(rows, expected=2)
        enf1 = next(item for item in matrix if item[0] == 'ENF1')
        self.assertIn('incomplètes', enf1[3])

    def test_unrecovered_sdn_failure_is_reported_as_failure(self):
        rows = [
            row('sdn', 'SC2', 1, 'recovery_s', None,
                'link=s2-s4;unrecovered_after_s=65'),
        ]
        enf1 = next(item for item in build_enf(rows, expected=1) if item[0] == 'ENF1')
        self.assertIn('Échec', enf1[3])
        self.assertIn('aucune reprise SDN', enf1[2])

    def test_single_quick_repetition_is_not_a_final_pass(self):
        rows = []
        for scenario in ('SC0', 'SC1'):
            for mode in ('classic', 'sdn'):
                rows.append(row(mode, scenario, 1, 'aggregate_mbps', 16.0))
        for scenario in ('SC2', 'SC3'):
            rows.append(row(
                'sdn', scenario, 1, 'recovery_s', 0.05,
                'missed_replies=5;cut_epoch=100.0',
            ))

        matrix = build_enf(rows, expected=1)
        statuses = {item[0]: item[3] for item in matrix}
        self.assertIn('À confirmer', statuses['ENF1'])
        self.assertIn('À confirmer', statuses['ENF4'])

    def test_complete_but_underperforming_campaign_is_reported_as_failure(self):
        rows = []
        for scenario in ('SC0', 'SC1'):
            for mode in ('classic', 'sdn'):
                values = (9.0, 9.0)
                if mode == 'sdn':
                    values = (5.0, 14.0)
                for rep, value in enumerate(values, start=1):
                    rows.append(row(mode, scenario, rep, 'aggregate_mbps', value))

        matrix = build_enf(rows, expected=2)
        statuses = {item[0]: item[3] for item in matrix}
        self.assertIn('non atteint', statuses['ENF4'])
        self.assertIn('Échec', statuses['ENF6'])


if __name__ == '__main__':
    unittest.main()
