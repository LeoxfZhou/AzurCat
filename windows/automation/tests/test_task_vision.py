import unittest
from unittest.mock import Mock
import cv2
import numpy as np
from automation.recognition import ROOT, Recognizer
from automation.task_vision import number,talent_id,page_talents,reset_cost
from automation.device import Scanner


class VisionTests(unittest.TestCase):

    def test_verified_traditional_glyph_is_not_fuzzy_matching(self):
        ocr=Mock();ocr.consensus.return_value={'consistent':True,'value':'颶风之眼'}
        talents={'eye':{'name':'飓风之眼'}}
        self.assertEqual(talent_id(ocr,None,(0,0,1,1),talents),'eye')
        ocr.consensus.return_value={'consistent':True,'value':'飓风之手'}
        with self.assertRaises(ValueError):talent_id(ocr,None,(0,0,1,1),talents)

    def test_disagreement_never_produces_budget_or_talent(self):
        ocr=Mock();ocr.consensus.return_value={'consistent':False,'value':'100000'}
        with self.assertRaises(ValueError):number(ocr,None,(0,0,1,1),'金币')
        ocr.consensus.return_value={'consistent':True,'value':'狼群之手'}
        with self.assertRaises(ValueError):talent_id(ocr,None,(0,0,1,1),{'wolf':{'name':'狼群之首'}})


    def test_five_digit_cost_is_not_clipped(self):
        ocr=Mock();ocr.consensus.side_effect=[{'consistent':True,'value':'是否消耗12345物资，将天赋还原为初始状态'},
                                             {'consistent':True,'value':'12345'}]
        ocr.variants.return_value=[[{'text':'12345'}],[{'text':'12345'}],[{'text':'12345'}]]
        image=np.zeros((720,1280,3),dtype=np.uint8)
        cv2.rectangle(image,(545,170),(615,182),(0,200,0),-1)
        self.assertEqual(reset_cost(ocr,image),12345)
        self.assertGreaterEqual(ocr.consensus.call_args_list[1].args[1][2],78)


if __name__=='__main__':unittest.main()
