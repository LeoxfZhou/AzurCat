import unittest
from unittest.mock import patch

from automation.benchmark import evaluate


class BenchmarkCoverageTests(unittest.TestCase):
    @patch('automation.benchmark.annotations', return_value=[{}])
    def test_missing_records_cannot_look_successful(self, _):
        report = evaluate({'run_id': 'test', 'status': 'complete', 'cats': []})
        self.assertEqual(report['missing_indices'], [1])
        self.assertFalse(report['benchmark_passed'])

    @patch('automation.benchmark.automatically_verified', return_value=True)
    @patch('automation.benchmark.annotations', return_value=[])
    def test_extra_accepted_record_is_reported(self, *_):
        report = evaluate({'run_id': 'test', 'status': 'complete', 'cats': [{}]})
        self.assertEqual(report['extra_indices'], [1])
        self.assertEqual(report['false_accept_indices'], [1])
        self.assertFalse(report['benchmark_passed'])
