# 离屏界面测试

在仓库根目录运行 `tools/dev/run_tests.sh -q`。脚本使用当前工作区的 .venv 和 Qt offscreen。测试仅用仿真和临时数据。

## 复现实验电脑的 125% 缩放

设置 1920×1080 的虚拟屏幕。单独设置 `QT_SCALE_FACTOR=1.25` 会缩小默认离屏桌面的逻辑尺寸，可能容不下窗口恢复测试中的 770×500 窗口。以下命令用相对路径，避免平台插件误读工作区路径中的中文。

```sh
mkdir -p .lda-home
cat > .lda-home/screen.json <<'JSON'
{"screens":[{"name":"offscreen","x":0,"y":0,"width":1920,"height":1080,"logicalDpi":96,"logicalBaseDpi":96,"dpr":1.0}]}
JSON

QT_QPA_PLATFORM=offscreen:configfile=.lda-home/screen.json \
QT_SCALE_FACTOR=1.25 LDA_HOME="$(mktemp -d)" \
tools/dev/run_tests.sh -q tests/test_microscope_window.py tests/test_camera_panel.py \
  tests/test_independent_view.py tests/test_ui_geometry.py tests/test_version.py \
  -o faulthandler_timeout=120
```

在上述配置下，Qt 逻辑屏幕为 1536×864。macOS 离屏字体与 Windows 的 Segoe UI 有差异，真机检查见[硬件验收](../../docs/HARDWARE_VALIDATION.md#alpha12-camera)。

## 重建 Notebook 报告夹具

在仓库根目录运行 `.venv/bin/python -m tools.dev.report_conditions`，再运行 `tools/dev/run_tests.sh -q tests/test_report_conditions.py`。只重写 [合成夹具目录](../../tests/fixtures/report-conditions-v1/README.md) 中的 HTML 和 JSON。使用固定时间、UTC 和模拟路径，临时 TDMS 随生成结束删除。

## Data 页实测

`tools/dev/measure_data_page.py` 用合成文件测换文件、大文件显示、CSV 导出，以及仿真录制期间翻文件的数字。大文件（约 720 MB）写在系统临时目录，结束时删除。各项不要同时运行，会互相影响。

```sh
.venv/bin/python tools/dev/measure_data_page.py m1   # 或 m2、m3、m4-control、m4-browse
```

`m4-control` 只录制，`m4-browse` 边录边翻文件和导出，两者对比。仿真没有真实硬件缓冲和 AO 时序，结果不能代替真机。
