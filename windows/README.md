# Windows 指挥猫助手

## 首次启动

1. 安装 64 位 Python 3.12。在本目录打开 PowerShell，运行 `& .\安装依赖.ps1`，等待 Python 依赖和 C++ 构建工具安装完成。
2. 双击 `启动指挥猫助手.cmd`。首次启动会编译 C++ 核心，然后打开本地网页。保持启动窗口运行。
3. 在网页查看图鉴、导入库存或规划编队。首次启动使用空库存。存档位于 `game/user_data/`。

## 模拟器识别资源

- 在 MaaCommonAssets 的 OCR 目录选择简体中文模型，将 `det.onnx`、`rec.onnx` 和 `keys.txt` 放到 `automation/resource/model/ocr/`。在本目录运行 `.\.venv\Scripts\python.exe -c "from automation.recognition import TextRecognizer; TextRecognizer()"` 验证模型可加载。[MaaCommonAssets OCR](https://github.com/MaaXYZ/MaaCommonAssets/tree/main/OCR)
- 在网页的指挥猫资料更新功能预览并应用 Wiki 头像，或从已有安装复制 `game/data/azur_lane/assets/commander_cats/` 中的头像。
- 实机自动校验还需要与当前游戏界面匹配的立绘和天赋图标模板。有已有安装时，将 `automation/resource/portraits/`、`automation/resource/talent_icons/`（含 manifest.json）复制到同名目录。陪玩满经验识别还会使用 `automation/resource/recognition_samples/tasks/feed-max-exp.png`。这些本机采集的模板没有随源码分发；仅安装 OCR 模型无法完成全部自动校验。
- 新安装也可以从自己的 1280×720 游戏截图制作模板。详情页立绘裁取左上角 (150, 100)、宽 510、高 425 的区域，以规则库中的猫种 ID 命名为 `portraits/<cat_id>.png`。普通详情页的三个天赋图标左上角为 (767, 163)、(767, 264)、(767, 365)，重置预览页为 (413, 248)、(413, 348)、(413, 448)，均裁取 64×64 像素。把图标保存到 `talent_icons/`，并在该目录的 `manifest.json` 中逐个登记，例如 `{"templates":[{"id":"command_carrier_1","reset":false,"file":"command_carrier_1.png"}]}`。只登记人工确认的猫种、天赋和界面。首次扫描时查看校验结果，缺失的模板按对应种类补齐。
- 模拟器使用 1280×720 横屏。在“模拟器助手 → 通用设置”选择 ADB 设备。退出占用设备的 ALAS，再勾选需要执行的任务。点击“同步并开始任务”后，已勾选的改名、陪玩等操作会在游戏内执行。

## 离线测试

从本目录运行以下 PowerShell 命令。CTest 使用首次启动生成的构建目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s automation/tests
.\.venv\Scripts\ctest.exe --test-dir build-windows --output-on-failure
```

公开测试使用合成库存、图像和模拟设备。实机截图回放依赖本地采集资料。
