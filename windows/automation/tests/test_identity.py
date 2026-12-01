import unittest
from automation.storage import stable_instance_ids


class IdentityTests(unittest.TestCase):
    def row(self, id, name, cat='steel', talents='special_fire'):
        return dict(instance_id=id,nickname=name,cat_id=cat,initial_talent_ids=talents)

    def test_reorder_and_added_removed_do_not_reassign(self):
        a=self.row('CAT0002','甲');b=self.row('CAT0050','乙','oscar')
        new=self.row('','丙','lady','special_wind')
        result=stable_instance_ids([b,a,new],[a,b],['CAT0080'])
        self.assertEqual([r['instance_id'] for r in result],['CAT0050','CAT0002','CAT0081'])
        self.assertEqual(stable_instance_ids([b],[a,b],[]) [0]['instance_id'],'CAT0050')

    def test_identical_instances_pause(self):
        a=self.row('CAT0002','甲')
        with self.assertRaisesRegex(ValueError,'长期身份'):stable_instance_ids([a,a],[a],[])

    def test_changed_nickname_requires_identity_review(self):
        with self.assertRaisesRegex(ValueError,'无法确认'):stable_instance_ids([self.row('','乙')],[self.row('CAT0002','甲')],[])

    def test_same_species_different_nicknames_keep_identity(self):
        a=self.row('CAT0002','甲');b=self.row('CAT0009','乙')
        self.assertEqual([r['instance_id'] for r in stable_instance_ids([b,a],[a,b],[])],['CAT0009','CAT0002'])

    def test_talent_order_not_identity(self):
        a=self.row('CAT0002','甲',talents='special_fire + special_wind')
        b=dict(a,initial_talent_ids='special_wind + special_fire')
        self.assertEqual(stable_instance_ids([b],[a],[])[0]['instance_id'],'CAT0002')
