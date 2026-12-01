import unittest
from unittest.mock import Mock,patch
from automation.scan_recovery import recover
from automation.rename import Renamer
from automation.recognition import Recognizer
import numpy as np


class AutoRecoveryTests(unittest.TestCase):
    def test_header_traditional_ocr_is_same_page_not_unknown(self):
        reader=Recognizer.__new__(Recognizer);reader.ocr=Mock()
        for text,page in [('貓窝','cattery'),('猫窩','cattery'),('天賦','talents'),('其他','unknown')]:
            reader.ocr.read.return_value=[{'text':text}]
            self.assertEqual(reader.page(np.zeros((720,1280,3),dtype=np.uint8)),page)

    def test_valid_evidence_never_opens_device(self):
        with patch('automation.scan_recovery.repair_evidence') as offline,patch('automation.scan_recovery.Device') as device:
            recover({'cats':[{'current_evidence':{'verified':True}}]},Mock(),Mock())
            offline.assert_called_once();device.assert_not_called()

    def test_cooldown_requires_explicit_game_wording(self):
        worker=Renamer.__new__(Renamer);worker.recognizer=Mock()
        for text,expected in [('更名时间未到',True),('每日只能更名一次',True),('还需要1小时后才能再次更名',True),('每只指挥喵每天只能进行一次更名操作',False),('未看到更名弹窗',False),('网络异常',False),('天赋重置时间未到',False)]:
            worker.recognizer.ocr.read.return_value=[{'text':text}]
            self.assertEqual(worker._rename_cooldown(None),expected)

if __name__=='__main__':unittest.main()
