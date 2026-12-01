import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from automation.recognition import ROOT, Recognizer, read_csv
from automation import storage
from automation import device_settings
from automation.device import Device, grid_overlap, same_grid_order, visible_grid_items, cattery_at_top


class OfflineRecognitionTests(unittest.TestCase):


    def test_only_known_cat_rest_reward_is_auto_confirmable(self):
        class StubRecognizer:
            def __init__(self, words):
                self.ocr = self
                self.words = words

            def read(self, image, roi):
                return [{"text": self.words}]

        device = Device.__new__(Device)
        self.assertTrue(device.is_cat_rest_reward(StubRecognizer(
            "指挥官不在的01:00:00里，指挥喵得到了充分休息。共获得360的经验喵~确定"), None))
        self.assertFalse(device.is_cat_rest_reward(StubRecognizer("天赋重置确认"), None))

    def test_grid_verification_tolerates_small_scroll_but_rejects_other_page(self):
        original = np.random.default_rng(8).integers(0, 256, (720, 1280, 3), dtype=np.uint8)
        shifted = np.roll(original, 4, axis=0)
        wrong_position = np.roll(original, 148, axis=0)
        self.assertTrue(same_grid_order(None, original, shifted))
        self.assertFalse(same_grid_order(None, original, wrong_position))

    def test_bottom_page_overlap_uses_avatars_when_names_are_clipped(self):
        before = np.zeros((720, 1280, 3), dtype=np.uint8)
        after = np.zeros_like(before)
        random = np.random.default_rng(7)
        avatars = [random.integers(0, 256, (63, 63, 3), dtype=np.uint8)
                   for _ in range(15)]

        def put(image, slot, avatar, shift=0):
            x = (735, 859, 990, 1118)[slot % 4]
            y = (143, 291, 439)[slot // 4] + shift
            image[y + 12:y + 75, x + 12:x + 75] = avatar

        for slot in range(12):
            put(before, slot, avatars[slot])
        for slot in range(8):
            put(after, slot, avatars[slot + 4], shift=14)
        for slot in range(8, 11):
            put(after, slot, avatars[slot + 4], shift=14)
        self.assertEqual(grid_overlap(before, after, 12, 11), 8)
        self.assertEqual(grid_overlap(before, np.zeros_like(before), 12, 11), 0)

    def test_only_known_google_play_prompt_is_dismissible(self):
        class StubRecognizer:
            def __init__(self, words):
                self.ocr = self
                self.words = words

            def read(self, image, roi):
                return [{"text": self.words}]

        device = Device.__new__(Device)
        self.assertTrue(device.is_google_play_prompt(StubRecognizer(
            '安装Google Play服务请安装 Google Play 服务，才能继续使用"Google Play 商店"。'), None))
        self.assertFalse(device.is_google_play_prompt(StubRecognizer("天赋重置确认"), None))


class InventorySafetyTests(unittest.TestCase):
    def test_existing_inventory_is_accepted_by_review_rules(self):
        rows = [dict(instance_id='CAT0001', cat_id='steel', nickname='测试甲',
                     initial_talent_ids='command_submarine_1 + helm_small_1 + special_fire'),
                dict(instance_id='CAT0002', cat_id='oscar', nickname='测试乙',
                     initial_talent_ids='command_battleship_2 + command_cruiser_1 + gunnery_main_1')]
        self.assertGreater(len(rows), 0)
        for row in rows:
            with self.subTest(instance_id=row["instance_id"]):
                self.assertTrue(storage.validate_record(
                    row["cat_id"], row["nickname"],
                    [value.strip() for value in row["initial_talent_ids"].split("+")]))

    def test_save_backs_up_existing_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "inventory.csv"
            path.write_text("old inventory", encoding="utf-8")
            with patch.object(storage, "INVENTORY", path):
                storage.save_inventory([{"instance_id": "CAT0001", "cat_id": "bella",
                                         "nickname": "测试猫1", "initial_talent_ids": "special_fire"}])
            self.assertEqual(path.read_text(encoding="utf-8").splitlines()[0],
                             ",".join(storage.FIELDNAMES))
            backups = list(Path(directory).glob("inventory.csv.backup-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "old inventory")

    def test_duplicate_nickname_keeps_instances_separate(self):
        rows = [dict(cat_id='steel',initial_talent_ids='command_submarine_1 + helm_small_1 + special_fire'),
                dict(cat_id='oscar',initial_talent_ids='command_battleship_2 + command_cruiser_1 + gunnery_main_1')]
        self.assertEqual(len(rows), 2)
        cats = []
        for row in rows:
            cats.append({"approved": True, "cat_id": {"value": row["cat_id"]},
                         "nickname": {"value": "同名"},
                         "initial_talents": [{"value": value.strip()} for value in
                                             row["initial_talent_ids"].split("+")]})
        with tempfile.TemporaryDirectory() as directory, patch.object(storage, "INVENTORY", Path(directory)/"inventory.csv"):
            result = storage.reviewed_inventory({"status": "complete", "expected_count": 2,
                                             "cats": cats})
        self.assertEqual([row["instance_id"] for row in result], ["CAT0001", "CAT0002"])


class DeviceSettingsTests(unittest.TestCase):
    def test_port_is_saved_and_normalized(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(device_settings, "CONFIG", Path(directory) / "device.json"):
                self.assertEqual(device_settings.save_serial("5558"), "emulator-5558")
                self.assertEqual(device_settings.selected_serial(), "emulator-5558")
                self.assertEqual(device_settings.save_serial("127.0.0.1:5555"),
                                 "127.0.0.1:5555")
                with self.assertRaises(ValueError):
                    device_settings.save_serial("example.com:5555")


if __name__ == "__main__":
    unittest.main()
