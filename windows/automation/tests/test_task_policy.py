import unittest
from automation.task_policy import *


class TaskPolicyTests(unittest.TestCase):
    def setUp(self):
        self.config=settings({})
        self.cats=[dict(id='one',cat_id='steel',grade='C',fixed=False),dict(id='two',cat_id='steel',grade='B',fixed=False),
                   dict(id='three',cat_id='steel',grade='备',fixed=False),dict(id='four',cat_id='oscar',grade='C',fixed=False),
                   dict(id='fixed',cat_id='drake',grade='固定',fixed=True)]
        self.document={'plans':[dict(id='p',name='第一',teams=[dict(id='t',priority=1)]),dict(id='q',name='第二',teams=[dict(id='u',priority=1)])]}
        def rec(t,a,b):return dict(stale=False,result=dict(teams=[dict(id=t,name=t,complete=True,
            commander=dict(id=a,targetTalentIds=['fire']),staff=dict(id=b,targetTalentIds=['fire']))]))
        self.recs={'p':rec('t','one','two'),'q':rec('u','fixed','two')}
        self.facts={c['id']:dict(level=1,skill_level=1,locked=False) for c in self.cats}
        self.talents={f'x{n}':dict(family_id='x',level=n,kind='normal') for n in (1,2,3)}
        self.talents.update({x:dict(family_id=x,level=1,kind='special' if x=='fire' else 'normal') for x in ('fire','a','b','c','d','e')})

    def test_execution_order_trains_and_feeds_before_lodging(self):
        self.assertEqual(execution_order(['lodge','feed','lock','talent']),['lock','feed','talent','lodge'])
        self.assertEqual(execution_order(['lodge','talent']),['talent','lodge'])

    def test_protection_does_not_include_graduation(self):
        self.cats[2]['graduated']=True
        targets,protected,_,_=targets_and_protection(self.cats,self.document,self.recs,self.config)
        self.assertEqual(targets,['one','two','fixed']);self.assertEqual(protected,{'one','two','fixed'})

    def test_independent_extra_scopes_and_lodge_fill(self):
        self.config['feed_extra_grades']=['C']
        self.assertEqual(task_targets(self.cats,['one'],self.config,'talent'),['one'])
        self.assertEqual(task_targets(self.cats,['one'],self.config,'feed'),['one','four'])
        self.assertIn('three',task_targets(self.cats,['one'],self.config,'lodge'))
        self.config['lodge_fill']=False
        self.assertEqual(task_targets(self.cats,['one'],self.config,'lodge'),['one'])
        self.assertEqual(len(task_targets(self.cats,['one'],self.config,'graduate')),5)

    def test_v1_migration_does_not_expand_feeding(self):
        c=settings(dict(version=1,enabled=['graduate'],plan_id='p',extra_grades=['B'],extra_ids=['one'],feed_extra=False))
        self.assertEqual(c['enabled'],[]);self.assertTrue(c['scan_graduate'])
        self.assertEqual(c['feed_extra_grades'],[]);self.assertEqual(c['talent_extra_grades'],['B'])
        self.assertNotIn('plan_id',c)

    def test_cross_plan_inconsistent_snapshot_blocks(self):
        self.recs['q']['result']['teams'][0]['staff']['targetTalentIds']=['x3']
        with self.assertRaisesRegex(ValueError,'同优先级'):targets_and_protection(self.cats,self.document,self.recs,self.config)
        self.document['plans'][1]['teams'][0]['priority']=2
        with self.assertRaisesRegex(ValueError,'低优先级'):targets_and_protection(self.cats,self.document,self.recs,self.config)

    def test_graduated_c_material_remains_eligible(self):
        self.cats[3]['graduated']=True;self.config['same_species_only']=False
        plan=feeding_plan(self.cats,['one'],['one'],{'two','fixed'},self.facts,self.config)
        self.assertIn('four',plan[0]['materials'])

    def test_stale_any_plan_blocks_unlock(self):
        self.recs['q']['stale']=True
        with self.assertRaisesRegex(ValueError,'过期'):targets_and_protection(self.cats,self.document,self.recs,self.config)

    def test_empty_floor_and_budget_boundary(self):
        with self.assertRaises(ValueError):may_reset(163392,1000,None,True)
        self.assertTrue(may_reset(101000,1000,100000,True))
        self.assertFalse(may_reset(100999,1000,100000,True))
        self.assertFalse(may_reset(200000,1000,100000,False))
        with self.assertRaises(ValueError):may_reset(200000,None,100000,True)

    def test_settings_defaults_and_types(self):
        self.assertEqual(self.config['lock_grades'],['S','A','B'])
        self.assertFalse(self.config['reset_enabled']);self.assertEqual(self.config['min_coins'],100000)
        self.assertIsNone(settings({'min_coins':None})['min_coins'])
        for value in (dict(min_coins=True),dict(reset_enabled='false'),dict(material_grades=['S']),dict(version=3),dict(version=True)):
            with self.assertRaises(ValueError):settings(value)

    def test_lodge_skips_max_level_and_caps_eight(self):
        facts={str(i):dict(level=30 if i==0 else 29) for i in range(11)}
        self.assertEqual(lodge_plan(list(facts),facts),[str(i) for i in range(1,9)])

    def test_feeding_filters_locked_protected_and_species(self):
        plan=feeding_plan(self.cats,['one'],['one'],{'one','two','fixed'},self.facts,self.config)
        self.assertEqual(plan[0]['materials'],['three'])
        self.facts['three']['locked']=True
        self.assertEqual(feeding_plan(self.cats,['one'],['one'],{'one','two','fixed'},self.facts,self.config),[])

    def test_max_level_skill_only_requires_same_species(self):
        self.facts['one'].update(level=30,skill_level=2);self.config['same_species_only']=False
        self.assertEqual(feeding_plan(self.cats,['one'],['one'],{'one','two','fixed'},self.facts,self.config)[0]['materials'],['three'])
        self.facts['one']['skill_level']=3
        self.assertEqual(feeding_plan(self.cats,['one'],['one'],set(),self.facts,self.config),[])

    def test_feeding_candidate_pools_preserve_leftovers_and_ignore_coin_floor(self):
        self.config.update(same_species_only=False,min_coins=None)
        self.facts['three']['level']=12
        plan=feeding_plan(self.cats,['one','two'],['one','two'],{'fixed'},self.facts,self.config)
        # Same species still takes priority over a lower level different species.
        self.assertEqual([p['materials'] for p in plan],[['three','four'],['three','four']])
        self.assertEqual([p['target'] for p in plan],['one','two'])

    def test_talent_selection_skips_irrelevant_and_owned_special(self):
        self.assertIsNone(choose_talent(['fire','x1'],['fire','a'],['fire','x3'],self.talents))
        self.assertEqual(choose_talent(['fire','x1'],['a','x2'],['fire','x3'],self.talents),
                         dict(talent_id='x2',replacement=None))

    def test_upgrade_and_replacement_are_distinct(self):
        self.assertEqual(choose_talent(['x1','a','b','c','fire'],['x2'],['x3','fire'],self.talents),dict(talent_id='x2',replacement=None))
        result=choose_talent(['x1','a','b','c','fire'],['d'],['x3','d'],self.talents)
        self.assertEqual(result,dict(talent_id='d',replacement='a'))
        self.assertIsNone(choose_talent(['x1'],['x3'],['x3'],self.talents))

    def test_graduation_reads_current_level_not_initial_grade(self):
        self.assertFalse(graduated(['x1','fire'],['x3','fire'],self.talents))
        self.assertTrue(graduated(['x3','fire'],['x3','fire'],self.talents))
        self.assertEqual(graduation_name('潜司速B1'),'潜司速B1成')
        self.assertEqual(graduation_name('潜司速B1成'),'潜司速B1成')
        with self.assertRaises(ValueError):graduation_name('一二三四五六七八')


if __name__=='__main__':unittest.main()
