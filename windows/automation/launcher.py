"""Build and launch the local cat GUI and automation service together."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import json
from urllib.request import Request, urlopen
from pathlib import Path

from .recognition import ROOT
from .server import PORT, make_server
from .storage import RUNTIME


def existing_service_available():
    try:
        token = (RUNTIME / "token.txt").read_text(encoding="ascii").strip()
        request = Request(f"http://127.0.0.1:{PORT}/api/status",
                          headers={"X-Azur-Automation": token})
        with urlopen(request, timeout=3) as response:
            result = json.load(response)
        return isinstance(result.get("job"), dict) and "stage" in result
    except (OSError, ValueError):
        return False


def ensure_built():
    build = ROOT / "build-windows"
    cmake = ROOT / ".venv/Scripts/cmake.exe"
    zig = ROOT / ".venv/Lib/site-packages/ziglang/zig.exe"
    ninja = ROOT / ".venv/Scripts/ninja.exe"
    for path in (cmake, zig, ninja):
        if not path.is_file():
            raise RuntimeError(f"缺少本地构建依赖：{path}")
    env = os.environ.copy()
    env["PATH"] = str(ninja.parent) + os.pathsep + env.get("PATH", "")
    env["ZIG_LOCAL_CACHE_DIR"] = str(build / "zig-cache")
    env["ZIG_GLOBAL_CACHE_DIR"] = str(build / "zig-global-cache")
    subprocess.run([str(cmake), "-S", str(ROOT / "game"), "-B", str(build), "-G", "Ninja",
                    f"-DCMAKE_CXX_COMPILER={zig}", "-DCMAKE_CXX_COMPILER_ARG1=c++",
                    f"-DPython3_EXECUTABLE={sys.executable}"], env=env, check=True)
    subprocess.run([str(cmake), "--build", str(build), "--parallel", "4"], env=env, check=True)
    executable = build / "azur_cat.exe"
    if not executable.is_file():
        raise RuntimeError("Windows 指挥猫程序未生成")
    return executable


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    executable = ensure_built()
    server = None
    if not existing_service_available():
        try:
            server = make_server()
        except OSError:
            if not existing_service_available():
                raise RuntimeError("模拟器助手端口 8765 已被占用或旧会话失效，请关闭旧 AzurCat 启动窗口后重新打开。") from None
    if server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
    print("模拟器助手已连接（127.0.0.1:8765）。", flush=True)
    try:
        return subprocess.call([str(executable)], cwd=ROOT)
    finally:
        if server:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
