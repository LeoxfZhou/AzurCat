import unittest
import cv2
from unittest.mock import Mock
from automation.task_vision import empty_slots
from automation.recognition import Recognizer, ROOT


class EmptySlotTests(unittest.TestCase):

    def test_split_label_is_reassembled_and_counted_once(self):
        r=Mock()
        r.ocr.read.return_value=[dict(box=[771,420,30,13],text='未'),dict(box=[800,421,18,10],text='得'),dict(box=[770,522,51,16],text='未习得')]
        r.ocr.consensus.return_value=dict(value='未习得',consistent=True)
        self.assertEqual(empty_slots(r,None),2)
        self.assertEqual(r.ocr.consensus.call_count,2)

    def test_ambiguous_and_clipped_text_is_not_an_empty_slot(self):
        r=Mock();r.ocr.read.return_value=[dict(box=[770,150,51,10],text='未习得'),dict(box=[771,420,50,16],text='未习得')]
        for reading in (dict(value='未习得',consistent=False),dict(value='未得',consistent=True)):
            r.ocr.consensus.return_value=reading
            self.assertEqual(empty_slots(r,None),0)

if __name__=='__main__':unittest.main()
