import unittest
from unittest.mock import Mock, patch
from automation.task_device import TaskDevice
from automation.rename import GridPositionError

class PositionRecoveryTests(unittest.TestCase):
    def driver(self):
        d=TaskDevice.__new__(TaskDevice)
        d.run=Mock();d.run.run_id="test";d.recognizer=Mock();d.nav=Mock();d.screen=Mock();d.observe=Mock();d.publish_stage=Mock()
        d.stage={};d.cats={'cat':{'nickname':'name'}};d.inventory_moved=False
        return d

    def test_position_failure_uses_verified_local_lookup(self):
        d=self.driver();d.nav._verify_position.side_effect=[GridPositionError('old'),None]
        with patch('automation.task_index.locate',return_value='verified') as locate,patch('automation.task_index.refresh') as refresh:
            d.select('cat')
            locate.assert_called_once_with(d,'cat');refresh.assert_not_called()
        self.assertEqual(d.nav._verify_position.call_count,1)
        self.assertTrue(d.stage['positions_stale'])
        d.publish_stage.assert_called_once();d.observe.assert_called_once()

    def test_second_failure_stops_without_observing_or_consuming(self):
        d=self.driver();d.nav._verify_position.side_effect=GridPositionError('old')
        with patch('automation.task_index.locate',side_effect=GridPositionError('unresolved')) as locate:
            with self.assertRaises(GridPositionError):d.select('cat')
            locate.assert_called_once()
        d.observe.assert_not_called()

    def test_identity_conflict_is_not_retried(self):
        d=self.driver();d.nav._verify_position.side_effect=RuntimeError('wrong cat')
        with patch('automation.task_index.refresh') as refresh:
            with self.assertRaisesRegex(RuntimeError,'wrong cat'):d.select('cat')
            refresh.assert_not_called()
        d.observe.assert_not_called()

    def test_stale_flag_locates_target_without_using_cached_slots(self):
        d=self.driver();d.inventory_moved=True
        calls=[]
        d.nav._verify_position.side_effect=lambda _:calls.append('verify')
        with patch('automation.task_index.locate',side_effect=lambda *_:calls.append('locate')):
            d.select('cat')
        self.assertEqual(calls,['locate'])


    def test_confirmed_feed_uses_live_per_item_checks_without_rescanning(self):
        d=self.driver();d.device=Mock(serial='device')
        d.run.ctx=dict(signature='same',targets=['cat'],protected=['cat'],selected=['cat'])
        d.run.config={'skill_after_max':True}
        d.cats.update(material={'nickname':'material'})
        d.facts={'cat':{'level':20,'skill_level':1}}
        plan=[dict(target='cat',materials=['material'],skill_only=False)]
        d.run.preview=dict(device='device',signature='same',plan=plan,facts={})
        d.prepare_feed=Mock();d.skill=Mock();d.feed_one=Mock()
        with patch('automation.task_device.feeding_plan',return_value=plan):d.feed()
        d.prepare_feed.assert_not_called();d.skill.assert_called_once_with('cat')
        d.feed_one.assert_called_once_with('cat','material')
        d.run.preview['signature']='changed'
        with self.assertRaisesRegex(RuntimeError,'重新预览'):d.feed()
        self.assertEqual(d.feed_one.call_count,1)

    def test_confirmed_feed_rejects_policy_mismatch_before_consuming(self):
        d=self.driver();d.device=Mock(serial='device')
        d.run.ctx=dict(signature='same',targets=['cat'],protected=['cat'],selected=['cat'])
        d.run.config={};d.run.preview=dict(device='device',signature='same',plan=[dict(target='cat',materials=['material'])],facts={})
        d.feed_one=Mock()
        with patch('automation.task_device.feeding_plan',return_value=[]):
            with self.assertRaisesRegex(RuntimeError,'保护规则'):d.feed()
        d.feed_one.assert_not_called()

    def test_ellipsized_material_requires_full_name_before_accepting(self):
        import numpy as np
        d=self.driver();d.device=Mock();d.recognizer=Mock()
        d.screen.return_value=np.zeros((720,1280,3),dtype=np.uint8)
        d.words=Mock(return_value=[dict(text='战巡兼伤B..',score=.853805,box=[860,380,100,25])])
        d.recognizer.ocr.consensus.side_effect=[dict(consistent=True,value=''),dict(consistent=True,value='1/10'),dict(consistent=True,value='战巡兼伤B10')]
        d.select_feed_material('material','战巡兼伤B10')
        d.device.click.assert_called_once_with(910,330)
        d.device.swipe.assert_not_called()

    def test_wrong_full_name_is_deselected_never_accepted(self):
        import numpy as np
        d=self.driver();d.device=Mock();d.recognizer=Mock()
        d.screen.return_value=np.zeros((720,1280,3),dtype=np.uint8)
        d.words=Mock(return_value=[dict(text='战巡兼伤B..',score=.887079,box=[860,380,100,25])])
        d.recognizer.ocr.consensus.side_effect=[dict(consistent=True,value=''),dict(consistent=True,value='1/10'),dict(consistent=True,value='战巡兼伤B11'),dict(consistent=True,value='0/10')]
        with self.assertRaisesRegex(RuntimeError,'未找到'):d.select_feed_material('material','战巡兼伤B10')
        self.assertEqual(d.device.click.call_count,2)

    def test_in_game_fleet_material_is_cancelled_not_unequipped(self):
        import numpy as np
        from automation.task_device import FeedMaterialUnavailable
        d=self.driver();d.device=Mock();d.recognizer=Mock();d.click_text=Mock()
        d.screen.return_value=np.zeros((720,1280,3),dtype=np.uint8)
        d.words=Mock(return_value=[dict(text='猫名字',score=.99,box=[860,380,100,25])])
        d.recognizer.ocr.consensus.side_effect=[dict(consistent=True,value='正在编队中，是否让指挥喵休息？'),dict(consistent=True,value='0/10')]
        with self.assertRaises(FeedMaterialUnavailable):d.select_feed_material('material','猫名字')
        self.assertEqual([c.args[1] for c in d.click_text.call_args_list],['取消','取消'])


    def test_clipped_avatar_is_scrolled_into_view_before_click(self):
        import numpy as np
        d=self.driver();d.device=Mock();d.recognizer=Mock()
        d.screen.return_value=np.zeros((720,1280,3),dtype=np.uint8)
        d.words=Mock(side_effect=[[dict(text='猫名字',score=.99,box=[735,150,100,25])],[dict(text='猫名字',score=.99,box=[735,300,100,25])]])
        d.recognizer.ocr.consensus.side_effect=[dict(consistent=True,value=''),dict(consistent=True,value='1/10'),dict(consistent=True,value='猫名字')]
        d.select_feed_material('material','猫名字')
        d.device.swipe.assert_called_once_with(1180,250,1180,400)
        d.device.click.assert_called_once_with(785,250)


    def test_full_level_confirmation_requires_actual_skill_gain(self):
        d=self.driver();d.run.config={'skill_after_max':True};d.click_text=Mock()
        before=dict(level=30,skill=2,skill_exp=1)
        expected=dict(skill=2,skill_exp=2)
        d.recognizer.page.return_value='feed'
        with patch('automation.task_device.feed_confirmation',side_effect=['rarity','max_level','max_level',None]), \
                patch('automation.task_device.feed_state',return_value=expected),patch('automation.task_device.time.sleep'):
            d.confirm_feed_rarity('cat',before,expected)
        self.assertEqual(d.click_text.call_count,2)
        d.click_text.reset_mock()
        with patch('automation.task_device.feed_confirmation',return_value='max_level'):
            with self.assertRaisesRegex(RuntimeError,'技能收益'):d.confirm_feed_rarity('cat',before,dict(skill=2,skill_exp=1))
        d.click_text.assert_not_called()

    def test_pending_feed_no_effect_requires_exact_before_state_and_balance(self):
        import numpy as np
        d=self.driver();d.device=Mock();d.recognizer=Mock();d.click_text=Mock()
        d.cats['material']={'nickname':'material'}
        d.screen.return_value=np.zeros((720,1280,3),dtype=np.uint8)
        d.recognizer.page.return_value='feed'
        d.recognizer.ocr.nickname.return_value=dict(consistent=True,value='name')
        d.recognizer.ocr.consensus.return_value=dict(consistent=True,value='2/70')
        before=dict(level=30,skill=2,skill_exp=1)
        action=dict(id='pending',cat='cat',details=dict(material='material',before=before,balance=100))
        with patch('automation.task_device.feed_confirmation',return_value='rarity'),patch('automation.task_device.feed_state',return_value=before),patch('automation.task_device.number',side_effect=[0,100]),patch('automation.task_device.task_actions.no_effect') as commit:
            self.assertTrue(d.recover_pending_feed(action));commit.assert_called_once()
        with patch('automation.task_device.feed_confirmation',return_value='rarity'),patch('automation.task_device.feed_state',return_value=before),patch('automation.task_device.number',side_effect=[0,90]),patch('automation.task_device.task_actions.no_effect') as commit:
            self.assertFalse(d.recover_pending_feed(action));commit.assert_not_called()


    def test_multiple_level_experience_and_cap(self):
        from automation.task_growth import projected_experience
        self.assertEqual(projected_experience('SSR',5,5000,8),(8,0))
        self.assertEqual(projected_experience('SSR',29,103000,30),(30,0))
        self.assertEqual(projected_experience('SR',5,600,6),(6,0))
        self.assertEqual(projected_experience('R',5,500,6),(6,0))
        with self.assertRaises(ValueError):projected_experience('SSR',5,1622,7)

    def test_completed_feed_recovery_commits_only_verified_deletion(self):
        import numpy as np
        d=self.driver();d.device=Mock();d.recognizer=Mock();d.facts={};d.refresh_feed_growth=Mock()
        d.cats['material']={'nickname':'material'};d.run.preview=None
        d.screen.return_value=np.zeros((720,1280,3),dtype=np.uint8)
        d.recognizer.page.return_value='feed'
        d.recognizer.ocr.nickname.return_value=dict(consistent=True,value='name')
        d.recognizer.ocr.consensus.return_value=dict(consistent=True,value='1/70')
        expected=dict(level=6,skill=2,experience=522,skill_exp=0)
        action=dict(id='pending',cat='cat',details=dict(material='material',evidence='preview.png',before={},balance=100,cost=10))
        d.finish_feed=Mock()
        with patch('automation.task_device.feed_confirmation',return_value=None),patch('automation.task_device.cv2.imread',return_value=d.screen.return_value),patch('automation.task_device.feed_state',return_value=expected),patch('automation.task_device.number',return_value=90):
            self.assertTrue(d.recover_pending_feed(action))
            d.finish_feed.assert_called_once_with('cat','material','pending',expected)
            d.finish_feed.reset_mock();d.recognizer.ocr.consensus.return_value=dict(consistent=True,value='2/70')
            self.assertFalse(d.recover_pending_feed(action));d.finish_feed.assert_not_called()


    def test_index_retries_only_reversible_position_failure_once(self):
        from automation.task_index import refresh
        d=self.driver()
        with patch('automation.task_index._refresh',side_effect=[GridPositionError('shift'),None]) as worker:
            refresh(d);self.assertEqual(worker.call_count,2)
        with patch('automation.task_index._refresh',side_effect=GridPositionError('shift')) as worker:
            with self.assertRaises(GridPositionError):refresh(d)
            self.assertEqual(worker.call_count,2)


class AlignmentRecoveryTests(unittest.TestCase):
    def test_waits_for_nickname_after_scroll(self):
        from automation.device import align_cattery_grid
        d=Mock();r=Mock();r.page.return_value='cattery'
        r.ocr.read.side_effect=[[],[dict(box=[750,238,90,20],score=.99,text='战巡兼伤B12')]]
        with patch('automation.device.time.sleep'):
            align_cattery_grid(d,r)
        d.swipe.assert_not_called()
        self.assertEqual(d.screenshot.call_count,2)

    def test_aligns_lower_first_complete_row(self):
        from automation.device import align_cattery_grid
        d=Mock();r=Mock();r.page.return_value='cattery'
        r.ocr.read.side_effect=[[dict(box=[750,290,90,20],score=.99,text='战巡兼伤B12')],
                                [dict(box=[750,238,90,20],score=.99,text='战巡兼伤B12')]]
        align_cattery_grid(d,r)
        d.swipe.assert_called_once_with(1180,215,1180,163,duration=850)

    def test_unreadable_page_stops_without_blind_swipes(self):
        from automation.device import align_cattery_grid
        d=Mock();r=Mock();r.page.return_value='cattery';r.ocr.read.return_value=[]
        with patch('automation.device.time.sleep'),self.assertRaisesRegex(RuntimeError,'多次等待'):
            align_cattery_grid(d,r)
        self.assertEqual(d.screenshot.call_count,6)
        d.swipe.assert_not_called()


class AvatarNominationTests(unittest.TestCase):
    def navigator(self):
        from automation.rename import Renamer
        n=Renamer.__new__(Renamer);n.stage={'run_id':'test','cats':[dict(instance_id='A',page=0,slot=0,cat_id={'value':'bishamaru'},nickname={'value':'猫名字'})]}
        n._move_to_page=Mock();n._capture=Mock();n._check_stop=Mock();n.device=Mock();n.recognizer=Mock()
        n.recognizer.page.return_value='cattery'
        n.recognizer.grid_slot.return_value={'cat_id':{'value':'wrong-thumbnail'},'bounds':[735,143,88,85]}
        n.recognizer.ocr.nickname.return_value={'consistent':True,'value':'猫名字'}
        return n

    def test_small_avatar_mismatch_requires_full_identity(self):
        n=self.navigator()
        with patch('automation.rename.cv2.imread'),patch('automation.rename.restore_rename_grid'),patch('automation.rename.same_grid_order',return_value=True),patch('automation.rename.portrait_candidates',return_value=[{'value':'bishamaru','inliers':50},{'value':'other','inliers':5}]):
            n._verify_position({'id':'A','current':'猫名字'})
        n.device.click.assert_called_once()

    def test_wrong_full_identity_still_stops(self):
        n=self.navigator()
        with patch('automation.rename.cv2.imread'),patch('automation.rename.restore_rename_grid'),patch('automation.rename.same_grid_order',return_value=True),patch('automation.rename.portrait_candidates',return_value=[{'value':'other','inliers':50},{'value':'bishamaru','inliers':5}]):
            with self.assertRaisesRegex(RuntimeError,'重试三次'):
                n._verify_position({'id':'A','current':'猫名字'})
        self.assertEqual(n.device.click.call_count,3)


class FeedExperienceRegressionTests(unittest.TestCase):

    def test_conflicting_experience_digits_still_stop(self):
        from automation.task_vision import feed_state
        ocr=Mock();ocr.level.return_value={'consistent':True,'value':'LV.21'}
        ocr.consensus.side_effect=[{'consistent':True,'value':'LV.3'},
            {'consistent':False,'value':''},
            {'consistent':False,'value':'27053/40100','readings':['27053/40100',':27058/40100','：27059/40100']}]
        with self.assertRaisesRegex(ValueError,'陪玩等级经验未可靠读齐'):
            feed_state(ocr,None)
