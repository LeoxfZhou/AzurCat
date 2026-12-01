import argparse
from pathlib import Path
import json

import cv2
from maa.controller import AdbController
from maa.toolkit import Toolkit
from maa.pipeline import JOCR
from maa.resource import Resource
from maa.tasker import Tasker

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument('screenshot', type=Path)
image_path = parser.parse_args().screenshot
resource = Resource()
job = resource.post_ocr_model(ROOT / "resource/model/ocr").wait()
print("resource", job.status.done)
device = Toolkit.find_adb_devices()[0]
controller = AdbController(device.adb_path, device.address, device.screencap_methods,
                           device.input_methods, device.config)
print("connection", controller.post_connection().wait().status.done)
tasker = Tasker()
print("bind", tasker.bind(resource, controller), "init", tasker.inited)
image = cv2.imread(str(image_path))
detail = tasker.post_recognition("OCR", JOCR(roi=(730, 140, 500, 450)), image).wait().get()
for node in detail.nodes:
    if node.recognition:
        print(json.dumps(node.recognition.raw_detail, ensure_ascii=False)[:15000])
