import unittest
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
from automation.recognition import TextRecognizer


class OcrCacheTests(unittest.TestCase):
    def test_only_identical_roi_pixels_and_mode_reuse_readings(self):
        reader=TextRecognizer.__new__(TextRecognizer)
        reader._read_cache=OrderedDict();reader.cache_hits=0;reader.tasker=Mock()
        result=[{'text':'天赋选择','box':[2,2,3,3],'score':1}]
        reader.tasker.post_recognition.return_value.wait.return_value.get.return_value=SimpleNamespace(
            nodes=[SimpleNamespace(recognition=SimpleNamespace(raw_detail={'all':result}))])
        image=np.zeros((20,20,3),dtype=np.uint8)
        first=reader.read(image,(2,2,5,5));first[0]['text']='mutated'
        reader.tasker.post_recognition.return_value.wait.return_value.get.return_value.nodes[0].recognition.raw_detail['all']=[{'text':'天赋选择'}]
        self.assertEqual(reader.read(image,(2,2,5,5))[0]['text'],'天赋选择')
        image[15,15]=255
        reader.read(image,(2,2,5,5))
        self.assertEqual(reader.tasker.post_recognition.call_count,1)
        image[3,3]=255
        reader.read(image,(2,2,5,5))
        reader.read(image,(2,2,5,5),only_rec=True)
        reader.read(image,(3,2,5,5))
        self.assertEqual(reader.tasker.post_recognition.call_count,4)
        self.assertEqual(reader.cache_hits,2)
