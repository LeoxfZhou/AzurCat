import copy
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from automation.verification import automatically_verified, record_digest, normalize_label, current_talents_are_initial, VERSION
from automation.storage import reviewed_inventory
from automation.verification import check_talent_icon
from automation.recognition import ROOT
from automation.recognition import TextRecognizer
from automation.portrait import candidates as portrait_candidates
import cv2


class VerificationTests(unittest.TestCase):
    def test_level_agreement_normalizes_punctuation_not_digits(self):
        reader = TextRecognizer.__new__(TextRecognizer)
        with patch.object(reader, 'variants', return_value=[
                [{'text': 'W'}], [{'text': 'LV1'}], [{'text': 'LV.1'}]]):
            result = reader.level(None)
            self.assertTrue(result['consistent'])
            self.assertEqual(result['value'], 'LV.1')
        with patch.object(reader, 'variants', return_value=[
                [{'text': 'W'}], [{'text': 'LV7'}], [{'text': 'LV.1'}]]):
            self.assertFalse(reader.level(None)['consistent'])


    def test_icon_rejects_same_family_wrong_level(self):
        import numpy as np
        image = np.random.default_rng(4).integers(0, 256, (64,64,3), dtype=np.uint8)
        other = 255 - image
        templates = {'command_carrier_1': [(True, image)], 'command_carrier_2': [(True, other)]}
        with patch('automation.verification.icon_templates', return_value=templates):
            self.assertTrue(check_talent_icon(image, 'command_carrier_1', True)['matched'])
            self.assertFalse(check_talent_icon(image, 'command_carrier_2', True)['matched'])
            self.assertFalse(check_talent_icon(image, 'special_fire', True)['matched'])

    def test_unspent_points_preserve_initial_talents(self):
        for level, points in [(1, 0), (6, 1), (27, 5), (30, 6)]:
            self.assertTrue(current_talents_are_initial(level, points, True))
        for level, points in [(27, 4), (6, 0), (31, 6), (None, 5), (27, None), (27, -1)]:
            self.assertFalse(current_talents_are_initial(level, points, True))
        self.assertFalse(current_talents_are_initial(27, 5, False))

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patched=patch('automation.storage.INVENTORY',Path(directory.name)/'inventory.csv')
        patched.start();self.addCleanup(patched.stop)
        self.row = {'cat_id': {'value': 'steel'}, 'nickname': {'value': '测试猫'},
                    'initial_talents': [{'value': 'helm_small_1'}, {'value': 'command_submarine_1'},
                                        {'value': 'special_fire'}], 'page': 0, 'slot': 0}
        self.row['verification'] = {'version': VERSION, 'status': 'passed', 'issues': [],
                                    'digest': record_digest(self.row)}
        self.stage = {'schema_version': VERSION, 'status': 'complete', 'expected_count': 1,
                      'pages': [{'visible': 1, 'overlap': 0}],
                      'count_evidence': [{'consistent': True}],
                      'cats': [self.row]}

    @patch('automation.verification.policy', return_value={'release_validated': True})
    def test_duplicate_positions_cannot_replace_missing_instances(self, _):
        self.stage['expected_count'] = 2
        self.stage['pages'][0]['visible'] = 2
        self.stage['cats'].append(copy.deepcopy(self.row))
        with self.assertRaisesRegex(ValueError, '定位重复'):
            reviewed_inventory(self.stage)

    @patch('automation.verification.policy', return_value={'release_validated': True})
    def test_count_evidence_failure_blocks_import(self, _):
        self.stage['count_evidence'][0]['consistent'] = False
        with self.assertRaisesRegex(ValueError, '数量证据'):
            reviewed_inventory(self.stage)

    def test_changed_fields_invalidate_evidence(self):
        self.assertTrue(automatically_verified(self.row))
        for field, value in [('nickname', {'value': '错误昵称'}), ('cat_id', {'value': 'lime'}),
                             ('initial_talents', []), ('slot', 1)]:
            changed = copy.deepcopy(self.row)
            changed[field] = value
            self.assertFalse(automatically_verified(changed))

    @patch('automation.verification.policy', return_value={'release_validated': True})
    def test_automatic_import_requires_complete_matching_count(self, _):
        self.assertEqual(len(reviewed_inventory(self.stage)), 1)
        self.stage['expected_count'] = 2
        with self.assertRaises(ValueError):
            reviewed_inventory(self.stage)
        self.stage['expected_count'] = 1
        self.stage['status'] = 'running'
        with self.assertRaises(ValueError):
            reviewed_inventory(self.stage)

    @patch('automation.verification.policy', return_value={'release_validated': False})
    def test_unvalidated_release_cannot_import(self, _):
        with self.assertRaises(ValueError):
            reviewed_inventory(self.stage)

    @patch('automation.verification.policy', return_value={'release_validated': True})
    def test_legacy_record_does_not_gain_automatic_approval(self, _):
        self.stage.pop('schema_version')
        with self.assertRaises(ValueError):
            reviewed_inventory(self.stage)

    def test_normalization_does_not_conflate_talent_levels(self):
        self.assertEqual(normalize_label('新晋指挥官 · 空母'), normalize_label('新晋指挥官·空母'))
        self.assertNotEqual(normalize_label('新晋指挥官·空母'), normalize_label('精锐指挥官·空母'))
