import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from automation import task_actions as actions


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        p=patch.object(actions,'PATH',Path(self.tmp.name)/'actions.json');p.start();self.addCleanup(p.stop)

    def test_submitted_reset_blocks_repeat_across_restart(self):
        key=actions.submit('emulator-5556','CAT0002','reset',{'cost':7800})
        self.assertTrue(actions.reset_today('emulator-5556','CAT0002'))
        self.assertEqual(len(actions.unresolved('emulator-5556')),1)
        with self.assertRaisesRegex(ValueError,'待确认'):actions.submit('emulator-5556','CAT0002','reset',{})
        actions.verified(key,'after.png')
        self.assertEqual(actions.unresolved('emulator-5556'),[])
        self.assertTrue(actions.reset_today('emulator-5556','CAT0002'))

    def test_other_device_and_explicit_no_effect(self):
        key=actions.submit('first','CAT0001','graduate',{})
        self.assertFalse(actions.unresolved('second'))
        actions.no_effect(key,'游戏明确拒绝')
        self.assertFalse(actions.unresolved('first'))

    def test_graduation_name_is_kept_until_a_verified_reset(self):
        key=actions.submit('d','CAT0001','graduate',{'target':'潜司速B1成'})
        self.assertEqual(actions.graduation_names(),{})
        actions.verified(key,'after.png')
        self.assertEqual(actions.graduation_names(),{'CAT0001':'潜司速B1成'})
        reset=actions.submit('d','CAT0001','reset',{})
        self.assertEqual(actions.graduation_names(),{'CAT0001':'潜司速B1成'})
        actions.verified(reset,'reset.png')
        self.assertEqual(actions.graduation_names(),{})


if __name__=='__main__':unittest.main()
