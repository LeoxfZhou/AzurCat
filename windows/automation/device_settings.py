"""User-selectable local ADB address for the scanner and renamer."""

from __future__ import annotations

import json
import re

from maa.toolkit import Toolkit

from .storage import RUNTIME, safe_write_json

DEFAULT_SERIAL = "emulator-5556"
CONFIG = RUNTIME / "device.json"


def normalize_serial(value: str) -> str:
    value = str(value).strip()
    if re.fullmatch(r"\d{4,5}", value):
        value = f"emulator-{value}"
    if not re.fullmatch(r"(?:emulator-\d{4,5}|127\.0\.0\.1:\d{4,5})", value):
        raise ValueError("请输入模拟器端口（如 5556）、emulator-5556 或 127.0.0.1:5555")
    port = int(value.rsplit(":", 1)[-1] if ":" in value else value.split("-")[-1])
    if port < 1024 or port > 65535:
        raise ValueError("ADB 端口超出允许范围")
    return value


def selected_serial() -> str:
    if not CONFIG.exists():
        return DEFAULT_SERIAL
    value = json.loads(CONFIG.read_text(encoding="utf-8")).get("serial", DEFAULT_SERIAL)
    return normalize_serial(value)


def save_serial(value: str) -> str:
    serial = normalize_serial(value)
    safe_write_json(CONFIG, {"serial": serial})
    return serial


def connected_devices() -> list[dict]:
    return [{"name": item.name, "serial": item.address}
            for item in Toolkit.find_adb_devices()]
