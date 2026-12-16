# LDA 代码审查报告

> 历史快照（2026-12-08，基于 4.1.0-alpha.11）。正文不再更新，仍未解决的条目见 [HANDOFF.md](HANDOFF.md#2026-12-08-代码审查未解决项)。

**审查日期**：2026-12-08（美东时间）
**审查对象**：LDA 4.1.0-alpha.11，提交 `a810f7a2ec833b758721886e863a71be7818f997`，标签 `v4.1.0-alpha.11`
**代码状态**：本机工作区与 `origin/main` 一致，无未提交修改（`git status` clean）。被 `.gitignore` 排除的本机目录（`tools/npa_report/`、`legacy/private/`、`Nanolipid Tube-015 实验报告.html`）不在本次审查范围内。
**审查方式**：独立通读源码（`lda/` 约 15,200 行 Python，另含报告 JS/CSS）、全部设计文档、CHANGELOG 和 56 个提交的 git 历史；在隔离的 Linux 环境运行全部自动测试；针对可疑点编写 6 个验证脚本（附录 A）。**未修改源代码，未连接实验设备，未读取或改动任何实验数据，未提交或推送。**

---

## 0. 结论摘要

1. **整体质量**：核心采集架构比常见的实验室自研软件扎实。基于绝对样本号的数据流、TDMS 独占创建（`"xb"`）、`incomplete → completed` 状态、`gaps_json`/`integrity`/`command_missing` 等完整性字段、按样本号记录的增益变更、记录“实际写出的 AO”而不是“请求值”、版本与提交号写入每个文件，这些设计方向正确，并且大多有测试覆盖。
2. **最大的问题不在代码风格，而在验证状态与少数隐蔽的数据路径缺陷**：
   - NI-DAQmx 后端在源码中自述“NOT yet run on real hardware”，仓库中没有任何硬件验收记录；但 4.0.0 已按“正式版”发布，与项目自己的 `VERSIONING.md` 规定不符。
   - 已确认 4 个会让“程序看起来正常、数值或记录却不对”的缺陷：Calibrated 组被二次缩放（C-1）、分段录制中途换增益后后续文件的 `scale` 属性错误（C-2）、事件日志与协议运行日志写入失败被静默吞掉（C-3）、录制引擎在持锁状态下做文件 I/O 从而阻塞采集线程（C-4）。
   - 仿真后端不会在 AO 缓冲耗尽时报错，AO 余量统计也会漏记这种情况（C-5），所以全部基于仿真的测试无法发现真机上会触发欠载中止的时序问题。
   - 放大器 α/β/滤波完全依赖手工输入，没有读取 Axopatch 200B 的 telegraph（B-2）。在实际使用中，这很可能是电流标定错误最常见的来源。
3. **自动测试**：140 项中 138 项通过；2 项 UI 几何测试在 Linux 字体环境下失败（C-14）。项目没有 CI，没有 NI 后端的模拟集成测试，也没有 I/O 延迟注入测试。
4. **是否适合长期正式科研使用**：**当前版本（4.1.0-alpha.11）还不适合。** 它是 alpha 版，NI 路径未经验收，并存在上述已确认缺陷。建议先冻结新功能，修复第 6 节中的 P0 项，按 `HARDWARE_VALIDATION.md` 完成并书面记录真机验收，再发布 `4.1.0-beta.1`。之后可以先做小范围正式实验，同时用独立方式（示波器或万用表、模型电路）抽查结果。

---

## 1. 审查依据与环境

| 项目 | 内容 |
|---|---|
| 代码 | `a810f7a`（v4.1.0-alpha.11），`pyproject.toml` 版本 `4.1.0a11` |
| 测试环境 | Linux（容器，2 核），Python 3.13.18，PySide6 6.12.1，pyqtgraph 0.14.0，numpy 2.5.5（锁定文件为 2.5.4），scipy 1.18.1，npTDMS 1.14.0，Pillow 11.1.0，pytest 9.2.0；Qt `offscreen` 平台 |
| 不同于实验室的地方 | 非 Windows 11，无 NI-DAQmx 驱动和 `nidaqmx` 包，无 PCI-6281、Axopatch 200B、NIS-Elements、XE/SICM 读数端 |
| 阅读的文档 | README、docs/DESIGN_SPEC、DATA_FORMAT、DATA_TRACEABILITY_DESIGN、HARDWARE_VALIDATION、USER_GUIDE、VERSIONING、EXPERIMENT_REPORT_1.0、UI_DESIGN_SPEC、CHANGELOG |

### 1.1 自动测试结果

按文件逐个运行（`QT_QPA_PLATFORM=offscreen python -m pytest <file>`）：

| 文件 | 结果 | 耗时 |
|---|---|---|
| test_acquisition_notes | 4 通过 | 3.5 s |
| test_experiment_report | 15 通过 | 2.5 s |
| test_hang_watchdog | 1 通过 | 0.4 s |
| test_hardware_config | 9 通过 | 0.7 s |
| test_recording_logic | 21 通过 | 13.5 s |
| test_regressions | 18 通过 | 9.1 s |
| test_sicm_link | 4 通过（本环境未跳过 UDP 测试） | 2.8 s |
| test_ui_geometry | **30 通过，2 失败** | 494.8 s |
| test_ui_smoke | 14 通过 | 82.2 s |
| test_version | 10 通过 | 0.8 s |
| test_waveform | 12 通过 | 0.1 s |
| **合计** | **138 通过，2 失败** | 约 10 分钟 |

失败项：`test_larger_font_recomputes_reserved_width[light/dark]`，`assert 145 >= 153`，即 20 pt 字体下 Record 按钮宽度小于其 sizeHint。见 C-14。一次性运行整个套件超过 15 分钟未完成，主要耗时在 UI 几何测试。`tests/report_interactions.cjs`、`tests/report_notebook.mjs` 两个 JS 测试未运行。

---

## 2. 问题分级说明

- **阻断（P0）**：正式科研使用前必须解决或完成。
- **高**：在常见操作下可能产生错误数据或实验中断，且不易察觉。
- **中**：特定条件下影响数据正确性、可追溯性或稳定性。
- **低**：影响较小、属于文档/工程质量，或只在少见条件下出现。

每条都标明状态：**已确认**（通过代码和验证脚本复现）、**潜在风险**（代码证据明确，但实际影响取决于硬件或环境）、**需验证**（只能在实验室环境确认）。

---

## 3. 阻断与高优先级问题

### B-1 ［阻断 · 已确认（流程）］NI-DAQmx 路径未经真机验收，4.0.0 却按正式版发布

- **位置**：`lda/hardware/ni_daq.py:3`（“STATUS: written against the nidaqmx-python API but NOT yet run on real hardware.”）；`CHANGELOG.md` 4.0.0 的“验证”只列了模拟启动和 TDMS 读回；4.1.0-alpha.6 写明“PCI-6281 实机验证待完成”；`docs/VERSIONING.md` §1 规定 beta 及以上须通过 `HARDWARE_VALIDATION.md` 全部真机验收。
- **证据**：仓库中没有任何验收记录（日期、操作者、配置、预期与实测值）。CHANGELOG 只提到“用户已在实验室 Windows 电脑上运行 alpha.33”，这不是验收记录。
- **根本原因**：开发节奏极快（2026-12-02 至 12-08 共 56 个提交，4.0.0 在首个提交两天后发布），版本标签代表的是“功能里程碑”，而不是“验证状态”。
- **实际影响**：AI/AO 同步偏移、AO 欠载行为、静态安全输出、采样率实际值、终端模式等只在真机上才有意义的行为都没有证据。`v4.0.0` 这个“正式版”标签会误导以后查阅数据的人。
- **修复建议**：
  1. 完成 `HARDWARE_VALIDATION.md` 第 1–10 步，结果写入仓库（例如 `docs/validation/2026-12-xx_PCI-6281.md`），记录 LDA 版本、提交号、profile 文件哈希和测试 TDMS 文件名。
  2. 在 CHANGELOG 中补注：4.0.0 是“软件功能基线，未经硬件验收”。
  3. 以后只有附带验收记录的版本才能去掉 alpha 后缀。
- **验证方法**：验收记录逐项可复算，例如回环测试中 Raw 与 Command 的边沿索引差。

### B-2 ［高 · 潜在风险（设计）］放大器增益与滤波完全靠手工输入，电流标定可能静默出错

- **位置**：`lda/hardware/config.py:79-137`（`AmplifierProfile`）、`lda/core/workstation.py:118-137`（`set_amplifier`）、`lda/ui/main_window.py:608-617`；README “Amplifier telegraphs are not read”。
- **根本原因**：电流换算 `I[pA] = V × 1000 / (α·β)` 完全取决于软件中的 α、β。操作员拧了 200B 前面板的 α 旋钮却忘记在软件里同步时，软件不会察觉。
- **实际影响**：此后所有电流值（实时读数、电阻估计、报告中的 I–V 电阻和 EP 1 nA 阈值、PSD 噪声）都会按错误倍数偏移（2×、5×、10×……），文件状态仍是 `completed / ok`。Raw 电压虽然保留，但只有知道真实 α 才能纠正。在所有问题中，这一条在实际实验中出现的概率最高。
- **修复建议（按投入从小到大）**：
  1. 流程措施：每次录制前在 Measured Values 区醒目显示当前 α、β、滤波；开始录制时可选弹出“确认放大器设置”。
  2. 硬件措施（推荐）：把 Axopatch 200B 后面板的 Gain / Filter / Mode telegraph 输出接到 PCI-6281 的空闲 AI（例如 ai2–ai4），按 200B 手册的电压编码解码；软件值与 telegraph 不一致时报警。至少把 telegraph 原始电压作为额外 Raw 通道记录，事后可以复核。
  3. 同时核对滤波与采样率：滤波设为 100 kHz（旁路）而采样率是 50 kS/s 时会混叠，界面应当给出警告。
- **验证方法**：在模型电路上切换 α，确认 `calibration_json` 自动出现对应样本号的条目，读回的电流与已知电阻吻合。

---

## 4. 已确认缺陷

### C-1 ［高（条件触发）· 已确认］`Calibrated` 组数据在读取时被二次缩放

- **位置**：`lda/storage/tdms_reader.py:138-159`（`read()`）、`lda/storage/tdms_writer.py:75-88, 107-117`。
- **证据**（验证脚本 V1）：电流通道 scale = 1000 pA/V，Raw = 0.02 V：

  ```
  Raw  physical :                     [20. 20. 20.]
  Calibrated stored (physical=False): [20. 20. 20.]
  Calibrated via read(physical=True): [20000. 20000. 20000.]
  ```
- **根本原因**：写入时 Calibrated 通道也带有 `channel_id`、`scale`、`offset` 属性。读取时，凡是 LDA 文件中带 `channel_id` 的通道都会套用 `calibration_json`，已经是物理量的 Calibrated 数据又被乘了一次 scale。
- **实际影响**：只在硬件配置中勾选“同时保存 Calibrated”（`store_calibrated`，默认关闭）时出现。Data Viewer 列出 Calibrated 通道（默认不勾选）；用户勾选后，波形、坐标和 **CSV 导出** 都会偏大 1000 倍（电流）或 100 倍（电压）。文件本身的数据是正确的。
- **修复建议**：`read()` 只对 `Raw`、`Command` 组套用校准，`Calibrated` 组按原值返回；写入时不给 Calibrated 通道写 `scale`/`offset`，或者改名为 `source_scale` 等，避免外部工具误用。修复之前可以先在硬件对话框中禁用该选项。
- **验证方法**：V1 改为断言 `Calibrated ≈ Raw physical`；增加单元测试，覆盖增益中途变化的情况。

### C-2 ［中 · 已确认］分段录制中途改增益后，后续文件的通道 `scale` 属性仍是会话开始时的值

- **位置**：`lda/core/recording.py:437-446`（新分卷使用 `prev.ai_channels`，即会话创建时冻结的副本）；README Known limitations 写明“the channel `scale` property is the value at the start of the file”。
- **证据**（V2，segmented 1 s × 3，第 1 个文件中途把 α 从 1 改为 10）：

  ```
  0000-IV-000-SIM.tdms  scale prop 1000.0  calib [(None,1000),(55869,100)]  首样本物理/原始 = 1000
  0001-IV-001-SIM.tdms  scale prop 1000.0  calib [(None,1000),(55869,100)]  首样本物理/原始 = 100
  0002-IV-002-SIM.tdms  scale prop 1000.0  calib [(None,1000),(55869,100)]  首样本物理/原始 = 100
  ```
- **根本原因**：同一换算信息分散存放在四处（通道属性、`calibration_json`、`metadata_json.acquisition.channels`、`hardware_json`），分卷时只更新了其中一部分。
- **实际影响**：LDA 自带的读取器按 `calibration_json` 分段换算，结果正确。但只读通道 `scale` 属性的外部脚本（例如 npTDMS 直接读，或者 NPA3 如果这样实现）会把第 2、3 个文件**整体**错算 10 倍。文件看上去完全正常。
- **修复建议**：开新分卷时，用该文件首样本处生效的校准（复用 `_segments()` 的逻辑）写通道 `scale`/`offset`；修正 README 的描述；在 DATA_FORMAT 中明确规定外部工具必须使用 `calibration_json`。
- **验证方法**：重跑 V2，第 2、3 个文件的 `scale prop` 应为 100；需要确认 NPA3 的读取方式。

### C-3 ［中-高 · 已确认］实验事件日志和协议运行日志写入失败时被静默丢弃

- **位置**：`lda/storage/file_manager.py:364-385`（`_append_jsonl`：`except OSError: if require_saved: raise`，其余情况不做任何处理，也不写日志）。
- **证据**（V4，数据根目录不可写）：

  ```
  returned event: Membrane formed | in-memory events: 1 | log records: 0 | file exists: False
  protocol run log -> log records: 0
  ```
- **根本原因**：为了不让日志故障打断实验，选择了吞掉异常，但没有任何替代记录或提示。
- **实际影响**：数据盘拔出、网络盘断开、权限或路径过长时，“Membrane formed”“Peptide added”“Membrane breakdown”等科学注释，以及**只运行、未保存**的协议记录（`protocol_runs.jsonl` 是它们唯一的记录）都会丢失，界面 Event Log 却照常显示。报告的成膜关联（`link_formation_markers`）依赖这些事件。录制期间的用户事件另有一份 TDMS marker，但系统事件和录制间隙的事件没有。
- **修复建议**：写失败时记录 `log.error`；在状态栏显示持续的“事件日志未保存”警示；把未写成功的条目放进内存队列，并写到配置目录下的后备文件，介质恢复后补写；协议运行日志也走同一路径。
- **验证方法**：V4 应能看到错误日志和 UI 警示；恢复可写后，后备条目能补写进 `events.jsonl`。

### C-4 ［中 · 已确认（仿真）；真机影响需验证］录制引擎在持有锁时做文件 I/O，会阻塞采集线程

- **位置**：`lda/core/recording.py:141-163`（`create()` 在 `with self._lock:` 内调用 `w.open()`：建目录、独占创建文件、写首段、flush）；`recording.py:269-271`（采集线程的 `consume()` 要获取同一把锁）。
- **证据**（V5，向 `TdmsSessionWriter.open` 注入延迟，lead = 250 ms）：

  ```
  delay 0.15 s | max loop gap 154.9 ms | acquisition error: None
  delay 0.4 s  | max loop gap 403.9 ms | acquisition error: None   ← 采集循环停顿超过 AO 提前量
  ```
- **根本原因**：UI 线程开始录制时，在锁内执行磁盘操作；采集线程每个数据块都要拿这把锁。
- **实际影响**：数据目录在网络盘、刚唤醒的 USB 硬盘上，或遇到 Windows Defender 对新文件的实时扫描时，开始录制或协议自动建文件的那一刻，采集线程会停顿。停顿超过 AO 提前量（默认 250 ms）时，PCI-6281 上的非再生 AO 会欠载报错（见 C-5），程序随即中止采集、关闭文件、输出回到安全值。现象是“偶发的、一开始录制就中断”。
- **修复建议**：在锁外创建并打开 writer，锁内只登记会话对象；检查其他持锁路径，确保锁内没有 I/O。
- **验证方法**：重跑 V5，`max loop gap` 不应再随注入延迟增长；在实验室电脑上把数据目录指向 USB 硬盘或网络盘，反复开始和停止录制，观察日志中的 AO 余量。

### C-5 ［中 · 已确认］仿真后端不会在 AO 欠载时报错，AO 余量统计也会漏记

- **位置**：`lda/hardware/simulated_daq.py:211-226`（`write_ao` 只检查溢出，不检查 `_ao_written < _elapsed_samples()`）、`simulated_daq.py:135`（只在 `read()` 时比较）；`lda/core/acquisition.py:108-119`（`min_ao_backlog_ms` 只在循环开头测量）、`acquisition.py:144`（sink 之后的第二次 `service()` 不记录余量）。
- **证据**：V5 中采集循环停顿 404 ms（大于 250 ms 提前量），统计到的最小 AO 余量却是 248.7 ms，也没有任何错误。
- **根本原因**：仿真时钟按墙钟推进，但仿真只在“读取的样本超过已写 AO”时才报欠载；停顿之后会先补写再读取，所以永远不会触发。而 NI 在 `DONT_ALLOW_REGENERATION` 模式下，缓冲一旦耗尽就会停止生成，并在后续调用时报错（一般为 -200290）。
- **实际影响**：所有基于仿真的回归测试和故障注入都无法发现“真机上会因欠载中止”的时序问题。日志里的 “Low AO buffer margin” 与 hang 诊断也会低估风险。这使 B-1 的硬件验收更加必要。
- **修复建议**：仿真的 `ao_backlog()`/`write_ao()` 在 backlog < 0 时抛出 `HardwareError("Output underflow")`；两次 `service()` 前都记录余量；增加“sink 内停顿超过 lead 必须报错”的回归测试。
- **验证方法**：修复后，V5 在 0.4 s 注入下应得到 acquisition fault，文件 `integrity` 为 `command_missing` 或 `incomplete`。

### C-6 ［中 · 已确认（代码）；数值需真机确认］NI 实际采样率、量程、终端模式没有回读和记录

- **位置**：`lda/hardware/ni_daq.py:120-156`（`cfg_samp_clk_timing` 后没有读取 `ai_task.timing.samp_clk_rate`、`ai_term_cfg`、`ai_rng_high/low`、`ai_conv_rate`）；`lda/ui/dialogs/hardware_dialog.py:244`（采样率可在 1–10,000,000 S/s 间任意输入）；示例 profile `examples/hardware/pci6281_axopatch200b.json` 的终端为 `Default`。
- **根本原因**：设计上把“请求值”当作“实际值”。
- **实际影响**：
  - 顶栏下拉的 10/20/25/50/100 kS/s 都能整除 20 MHz 时基，不受影响。但在硬件对话框输入其他速率（例如 30 kS/s）时，DAQmx 会把速率调整到时基可以整除的值，TDMS 仍写请求值，时间轴、频率轴和 PSD 都会有系统误差（30 kS/s 时 20 MHz / 30 kS/s = 666.7 不是整数，偏差约 0.05–0.1%，具体值以驱动为准）。
  - `Default` 终端模式由驱动决定，实际是 RSE、NRSE 还是 DIFF 没有记录。接线与模式不匹配会带来偏置或噪声，事后无法追查。
- **修复建议**：启动后读回上述属性；采样率与请求值不一致时拒绝启动，或者用实际值并写入 TDMS；把实际终端模式、量程和转换时钟写入 `hardware_json` 或根属性；PCI-6281 profile 显式指定终端模式。同时记录 NI-DAQmx 驱动版本（`driver_status()` 已有，但没有写入文件）。
- **验证方法**：在实验室电脑上设置 30 kS/s，比较读回值；在 NI MAX 中核对终端模式。

### C-7 ［中 · 已确认］输入饱和没有写入 TDMS

- **位置**：`lda/core/acquisition.py:180-189`（只发布总线事件，状态栏显示 3 秒）。
- **实际影响**：电流超出 AI 量程被削顶的录制，文件状态仍是 `completed / ok`，文件里没有任何饱和标记。报告中的 I–V 估计会自行检查削顶，但外部分析工具和以后查阅数据的人看不到。
- **修复建议**：按会话统计各通道的饱和样本数和区间，写入 marker 以及根属性（如 `saturation_json`）；Data Viewer 和报告中显示。
- **验证方法**：仿真中把 α 调到使电流超出 ±10 V，确认文件中出现饱和信息。

### C-8 ［低-中 · 已确认］“AI/AO 同步已验证”标志不随配置变化失效

- **位置**：`lda/ui/dialogs/hardware_dialog.py:383`、`lda/ui/main_window.py:1007-1021`（改采样率时复制 profile，`sync_verified` 一并保留）。
- **实际影响**：在 50 kS/s、两通道的配置下通过回环测试后，改成 100 kS/s 或调整通道顺序，新文件仍写入 `sync_status = verified`。`HARDWARE_VALIDATION.md` 明确要求“只对被测试覆盖的配置标记已验证”。
- **修复建议**：保存已验证配置的指纹（设备、采样率、AI/AO 物理通道顺序、终端、量程、lead），任何一项不一致就自动回到 `unverified`。
- **验证方法**：单元测试，修改 profile 后 `_root_props()["sync_status"]` 应为 `unverified`。

### C-9 ［中 · 已确认（工程）］实验室安装使用未锁定版本的依赖

- **位置**：`run_windows.bat:11`、`run_mac.command` 安装 `requirements.txt`（全是 `>=`）；`requirements-lock.txt` 只作“测试版本参考”。
- **实际影响**：在实验室电脑上重建 `.venv`（脚本检测到复制来的环境时会自动删除并重建）会装上未经测试的最新 numpy、PySide6、npTDMS、nidaqmx。两台电脑或两个时间点的同一 LDA 版本，可能在不同依赖版本上运行，而 TDMS 只记录 LDA 自身版本。
- **修复建议**：安装脚本使用锁定文件（需要时加 `--require-hashes`）；把关键依赖版本（numpy、npTDMS、PySide6、nidaqmx、NI-DAQmx 驱动）写进 TDMS 根属性和 About。
- **验证方法**：新建环境后 `pip freeze` 与锁定文件一致；TDMS 中能看到依赖版本。

### C-10 ［低-中 · 已确认］没有全局异常钩子

- **位置**：全仓库没有 `sys.excepthook` 或 `threading.excepthook`（grep 确认）。
- **实际影响**：Qt 槽函数（包括每 100 ms 执行的 `ws.poll()`）中未捕获的异常只打印到控制台，不进日志文件。`poll()` 中途抛出异常时，已从 `_deferred` 取出的条目（如录制完成后的媒体索引登记、重复录制的调度）会丢失。
- **修复建议**：在 `main.py` 安装两个钩子，写入日志并在 UI 上给出非阻塞提示；`poll()` 内对每个条目单独捕获异常。

### C-11 ［低 · 已确认］TDMS 数据段只 flush、不 fsync，与文档描述不符

- **位置**：`lda/storage/tdms_writer.py:173-174`（`_sync` 只调用 `flush()`）；只在 `close()` 时 fsync（`:162-171`）。文件头注释写的是“Every flushed segment is complete on disk”。
- **实际影响**：断电或系统蓝屏时，操作系统缓存中最近几秒的数据可能丢失，最坏情况下文件尾部损坏。程序崩溃不受影响，因为数据已经交给了操作系统。
- **修复建议**：写线程每 5–10 秒 fsync 一次；修正注释和文档。

### C-12 ［低 · 已确认］协议各段时长独立四舍五入：短于半个采样的段被静默丢弃，长循环累积漂移

- **位置**：`lda/protocols/waveform_generator.py:38-39, 75-76`。
- **证据**（V3，50 kS/s）：
  - 循环 100 mV × 30 µs / 0 mV × 10 µs，1000 次：0 mV 段（0.5 个样本，按银行家舍入为 0）**全部被丢弃**，输出变成恒定 100 mV。
  - 每级 0.10001 s，5000 个循环：比名义时长少 100 ms。
- **实际影响**：毫秒级以上的常规协议不受影响；TDMS 的 Command 通道记录的是实际输出，数据本身是真实的。但协议快照中的名义时长与实际不符，校验时也没有提示。
- **修复建议**：按累计时间计算段边界（`round(累计时间 × rate)`）；任何一段取整为 0，或总时长偏差超过 1 个样本时，在 `validate()` 中警告。

### C-13 ［低 · 已确认（流程）］版本号与标签不一一对应

- **证据**：`8f2f020`（新增 IV/EP 报告分析，+1598 行）和 `e2f2366` 都沿用 `e1dab68` 的 `4.1.0-alpha.5`，违反“行为改变必须换版本号”；CHANGELOG 中的 4.1.0-alpha.1、alpha.3、alpha.9 在代码里从未出现，也没有对应标签；1.0.0-alpha.7–29 没有标签。
- **实际影响**：TDMS 中的 `app_version` 可能对应多份代码。好在 `app_commit` 仍能区分，所以属于低风险。
- **修复建议**：加一个发布检查（pre-push 钩子或 CI）：版本号变化必须带标签，同一版本号只能对应一个提交。

### C-14 ［低 · 已确认（测试）］UI 几何测试依赖字体环境

- **证据**：Linux 字体下 `test_larger_font_recomputes_reserved_width` 失败（Record 按钮 145 px < sizeHint 153 px）。
- **实际影响**：说明按钮的预留宽度依赖平台字体度量；Windows 在 125%/150% 缩放下是否截断文字需要实测。
- **修复建议**：预留宽度由实际 `sizeHint` 动态计算；在 Windows 上跑一遍几何测试。

---

## 5. 潜在风险与需验证项

| 编号 | 级别 | 内容 | 证据 | 建议的验证方法 |
|---|---|---|---|---|
| D-1 | 中 · 需验证 | **GIL 竞争**：报告导出（`ThreadPoolExecutor`，`main_window.py:105, 796`）、PSD、绘图与采集线程在同一 Python 进程中，监测或录制期间也允许导出报告 | V6（2 核虚拟机，仿真）：无负载时循环最大间隔 13 ms；加 3 个纯 Python 计算线程后为 119 ms，最小 AO 余量降到 172 ms | 在实验室电脑上 50 kS/s 录制的同时导出一个大实验的报告，看日志中的 `Low AO buffer margin`。缓解办法：录制时禁止导出，或改为子进程导出；把 lead 调到 500 ms |
| D-2 | 中 · 需验证 | PCI-6281 的 AI/AO 同步偏移、多路复用时序偏差、DAC 更新延迟 | 设计依赖回环测试（文档已说明） | HARDWARE_VALIDATION 第 3 步，10 次重复 |
| D-3 | 中 · 需验证 | 停止监测、F12 或程序崩溃后的 AO 实际电平；崩溃或断电时 AO 保持最后一个值 | `acquisition.py:157-178`；README 已说明软件无法保证 | 第 4 步；评估是否需要硬件看门狗或继电器 |
| D-4 | 低 · 需验证 | `nidaqmx` 1.x Python 包对 NI-DAQmx 运行时版本的要求，以及新版驱动在 Windows 11 上对 PCI-6281 的支持 | 依赖未锁定（C-9） | 在实验室电脑上记录驱动版本和 `nidaqmx` 版本 |
| D-5 | 低 · 潜在风险 | Windows 路径长度：文件夹名由 Program、溶液、脂质、肽拼接，`safe_name` 不截断 | `report_files.py:72-73`、`file_manager.py:134-156`；常见取值约 205 字符 | 确认 LongPathsEnabled；建议每段路径限制在 80 字符以内 |
| D-6 | 低 · 潜在风险 | 自定义 URL 协议 `lda-report-v1:` 导出报告时自动注册，接受 UNC 路径（`file://server/share/...`），网页上的链接可诱导访问外部 SMB 共享 | `file_action.py:57-66, 143-151`、`main_window.py:811` | 只接受本地盘符路径；打开前确认 |
| D-7 | 低 · 潜在风险 | 重复录制间隔、自动 EP 间隔和 SICM 事件映射使用 `time.time()`；文档要求在两台电脑间同步时钟，监测中途调整时钟会影响这些时间 | `workstation.py:551-559, 609, 628` | 间隔调度改用 `time.monotonic()` |
| D-8 | 低 · 已确认 | `events.jsonl` 的 `sample_index` 和 TDMS 的 `start_sample` 都相对于“本次监测会话”，但没有会话 ID；跨会话无法用样本号排序或对应 | `file_manager.py:338-350` | 每次开始监测生成 `monitor_session_id`，写入事件和 TDMS |
| D-9 | 低 · 已确认 | 实时图和 Measured Values 用当前 scale 换算整个环形缓冲区，改增益后旧数据显示失真（只影响显示）；Data Viewer 不在时间轴上标出 `gaps_json` 中的数据缺口 | `measurements.py:168-198`、`data_viewer.py` | 显示按 calibration 分段换算；缺口用阴影标出 |
| D-10 | 低 · 潜在风险 | 浏览器 localStorage 中的报告初筛和备注，清理浏览器数据后会丢失（文档已说明） | `review.js` | 提供导出备注的按钮 |
| D-11 | 低 · 潜在风险 | `StageBuffer._rows` 无上限增长（5 Hz 约 1.8 万行/小时），`window()` 线性扫描；网络中断时每个文件收尾都在写线程等待 0.8 s | `xe_stage.py:41-45` | 按时间裁剪旧行 |
| D-12 | 低 · 已确认 | 启动协议失败时，已为其创建的 TDMS 会留下一个 0 样本、状态为 `completed` 的文件 | `protocol_engine.py:161-166` | 改标为 `aborted_before_start`，或删除空文件 |

---

## 6. 架构、技术债与工程质量

**做得好的地方**（应当保留）：

- 采集、输出、录制、协议四个引擎职责清楚，UI 只通过 `Workstation` 和事件总线交互；协议边界由 AO 写入位置决定，精确到样本。
- 输出安全不变量集中在 `OutputEngine._generate`：Disarm 时所有通道强制安全值，限幅与 DAQ 量程双重裁剪，越限会记录。
- 数据完整性字段齐全（`file_status`、`integrity`、`gaps_json`、`command_missing_*`、`issues`、`stop_reason`）；文件永不覆盖；写线程异常不会让线程退出。
- 文档质量高，主动写明已知限制（AO 提前量造成的延迟、多路复用偏差、1 S/s 回退等）。

**技术债与改进方向**（按必要性排序，不建议为形式而重构）：

1. **换算信息分散在四处**（通道属性、`calibration_json`、`metadata_json.acquisition.channels`、`hardware_json`）。C-1 和 C-2 都源于此。建议明确 `calibration_json` 是唯一权威来源，其余只作显示或冗余，并用测试保证一致。
2. **UI 大文件**：`main_window.py` 1381 行、`quick_control.py` 1108 行、`tabs.py` 791 行，SICM 连接、报告导出、NIS 等逻辑都混在窗口类中。只有在继续加功能时才值得拆分，优先把报告导出和 SICM 管理移出 MainWindow。
3. **报告子系统和安全关键的采集程序共用一个发布节奏和进程**：4.1.0 的 11 个 alpha 主要是报告功能，每次报告改动都会改变采集程序的版本号，并要求重新验收。建议把报告生成做成独立命令行工具或子进程，单独维护版本（数据格式 `LDA-Studio/1` 保持不变），采集端尽量少改。
4. **开发节奏与多 AI 协作**：7 天 56 个提交，其中有标注为“GPT working tree”的提交（`f92214d`）。建议设一个“采集稳定分支”，只接受修复，新功能在其他分支验证后合并。
5. **存储效率**：18 位 ADC 数据用 float64 保存，每样本 8 字节；50 kS/s、3 行时约 1.2 MB/s，即 4.3 GB/小时。当前可接受；长时间 DT 记录较多时，可以评估 DAQmx 原始码（int32 加换算系数）或 float32。不紧急。
6. **测试体系**：没有 CI；没有 NI 后端的模拟集成测试（只有一个部分写入的单测）；没有 I/O 延迟或 GIL 负载的故障注入测试；整套测试在 2 核环境约需 10 分钟以上，UI 几何测试占了 80%。建议：在 GitHub Actions 上分“快速核心测试”和“UI 测试”两组跑；补充 C-1 至 C-5 的回归测试；用 mock 的 `nidaqmx` 测试启动、读、写、停止和错误码路径。

---

## 7. 修复优先级

| 优先级 | 项目 | 理由 |
|---|---|---|
| **P0：正式实验前完成** | B-1 硬件验收并书面记录；B-2 至少做到流程防呆（录制前确认 α/β/滤波），telegraph 接入列入计划；C-3 事件日志失败可见并可补写；C-4 锁内 I/O；C-5 仿真欠载建模和余量统计；C-1 修复，或先禁用 `store_calibrated` | 直接关系数据正确性、可追溯性，以及真机上会不会中途中断 |
| **P1：beta 阶段完成** | C-2、C-6、C-7、C-8、C-9、C-10；D-1 的实测；补 CI 和回归测试 | 外部工具能否正确读取、配置可追溯、长期稳定 |
| **P2：有空再做** | C-11 至 C-14，D-5 至 D-12，第 6 节中的重构 | 影响小或只在少见条件下出现 |

建议的推进方式：冻结报告类新功能 → 修复 P0 → 在实验室按验收清单完成 1 h 长录（第 9 步）和回环测试 → 发布 `4.1.0-beta.1`，附验收记录 → 小范围正式实验，同时独立核对 → 观察两到四周无异常后发布 `4.1.0`。

---

## 8. 对“是否适合长期正式科研使用”的判断

**目前不适合。** 原因不是代码质量差（核心设计在同类软件中属于上乘），而是：

1. 真实硬件路径没有验收证据（B-1），而仿真对最关键的真机故障模式（AO 欠载）建模不正确（C-5），现有测试通过并不能说明真机可靠。
2. 存在已确认的、会产生“看起来正常的错误”的路径：电流标定依赖手工同步（B-2）、外部工具读分段文件时的换算错误（C-2）、Calibrated 导出的数值错误（C-1）、实验注释静默丢失（C-3）。
3. 版本处于 alpha，功能仍在快速变化，项目自己的版本规范也规定 alpha 不能用于正式实验。

完成第 7 节 P0 项并取得硬件验收记录后，可以进入“小范围正式使用、同时独立核对”的阶段。

---

## 9. 未能验证的内容

- 任何真实硬件行为：PCI-6281 上的 NI-DAQmx 任务创建、AI/AO 同步、AO 欠载错误码、静态安全输出、采样率调整、终端模式；Axopatch 200B 的实际增益、极性和外部命令档位。
- Windows 11 特有行为：文件锁、Defender 扫描延迟、长路径、高 DPI 布局、`run_windows.bat`、自定义 URL 协议、NIS-Elements 窗口预览与录像、`windows-capture`。
- SICM/XE 双机链路、UI Automation 读取 Piezo Z、跨机时钟校正的实际精度。
- NPA3 及 Mac 连接器（不在仓库中），因此无法确认 C-2 是否影响 NPA3。
- 长时间运行（本次仿真最长只有数秒），内存与句柄的长期增长；实验室电脑上的 CPU 负载。
- 报告前端的 JS 测试（`tests/*.cjs`、`*.mjs`），以及真实实验数据（没有读取任何实验数据或 `Nanolipid Tube-015 实验报告.html`）。
- 被 `.gitignore` 排除的本机目录（`tools/npa_report/`、`legacy/private/`、`tools/test_nikon_twain.py`）。
- 测试环境的 numpy 为 2.5.5，与锁定的 2.5.4 有小差异。

---

## 附录 A：验证脚本

脚本均在隔离副本上运行，第一个参数为仓库路径，不写入仓库。`harness.py` 使用临时目录作为数据根和配置目录（`LDA_HOME`）。

<details><summary>harness.py</summary>

```python
import os, sys, tempfile, time
from pathlib import Path
REPO = sys.argv[1]
sys.path.insert(0, REPO)
TMP = Path(tempfile.mkdtemp())
os.environ["LDA_HOME"] = str(TMP / "cfg")
from lda.core.workstation import Workstation, RecordOptions
from lda.hardware.config import default_profile

def make_ws(**profile_changes):
    p = default_profile()
    for k, v in profile_changes.items():
        setattr(p, k, v)
    return Workstation(p, data_root=TMP / "data", library_dir=TMP / "lib")

def pump(ws, seconds):
    end = time.time() + seconds
    while time.time() < end:
        ws.poll(); time.sleep(0.02)

def wait_idle(ws, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        ws.poll()
        if ws.recording.idle and ws.recording.active is None:
            return True
        time.sleep(0.05)
    return False
```
</details>

<details><summary>V1：Calibrated 组二次缩放（C-1）</summary>

```python
import sys, tempfile, json
from pathlib import Path
import numpy as np
sys.path.insert(0, sys.argv[1])
from lda.storage.tdms_writer import TdmsSessionWriter
from lda.storage.tdms_reader import RecordingFile
from lda.hardware.config import default_profile
p = default_profile(); ai = p.inputs(); ao = p.outputs()
cur = next(c for c in ai if c.role == "Current")
d = Path(tempfile.mkdtemp())
calib = {c.id: [c.scale, c.offset] for c in ai + ao}
w = TdmsSessionWriter(d / "a.tdms", {"sample_rate": 50000.0, "start_sample": 0,
                      "calibration_json": json.dumps([[None, calib]])}, ai, ao, 50000.0, store_calibrated=True)
w.open(); w.write(np.full((len(ai) + len(ao), 100), 0.02), None, [(0, calib)]); w.finalize({"file_status": "completed"})
with RecordingFile(d / "a.tdms") as r:
    raw, cal = r.channel(f"Raw/{cur.name}"), r.channel(f"Calibrated/{cur.name}")
    print(r.read(raw, 0, 3), r.read(cal, 0, 3, physical=False), r.read(cal, 0, 3))
```
</details>

<details><summary>V2：分段录制中途改增益（C-2）</summary>

```python
import sys; sys.path.insert(0, "<harness 目录>")
from harness import *
from lda.storage.tdms_reader import RecordingFile
ws = make_ws(); ws.record_options = RecordOptions(mode="segmented", duration_s=1.0, repeat_count=3)
ws.start_monitoring(); pump(ws, 0.6); ws.start_recording("IV"); pump(ws, 0.5)
ws.set_amplifier(alpha=10.0); pump(ws, 3.2); wait_idle(ws); ws.stop_monitoring()
for f in sorted((TMP / "data").rglob("*.tdms")):
    with RecordingFile(f) as r:
        cur = next(c for c in r.channels if c.group == "Raw" and c.props.get("role") == "Current")
        print(f.name, cur.props["scale"], r.json_prop("calibration_json"),
              r.read(cur, 0, 1)[0] / r.read(cur, 0, 1, physical=False)[0])
ws.shutdown()
```
</details>

<details><summary>V3：协议段取整（C-12）</summary>

```python
import sys; sys.path.insert(0, sys.argv[1])
from lda.protocols.models import cycling
from lda.protocols.waveform_generator import WaveformStream
ws = WaveformStream(cycling("ao_cmd", [(100, 0.00003), (0, 0.00001)], cycles=1000), 50_000)
print(ws.total, len(ws.items))                     # 2000 个样本，只剩 1000 段（0 mV 段全部丢失）
ws2 = WaveformStream(cycling("ao_cmd", [(100, 0.10001), (0, 0.10001)], cycles=5000), 50_000)
print((5000 * 0.20002 * 50_000 - ws2.total) / 50_000 * 1000, "ms")   # 100 ms
```
</details>

<details><summary>V4：事件日志静默失败（C-3）</summary>

```python
import sys, logging, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from lda.storage.file_manager import ExperimentManager
records = []
class H(logging.Handler):
    def emit(self, r): records.append(r)
logging.getLogger().addHandler(H()); logging.getLogger().setLevel(logging.DEBUG)
root = Path(tempfile.mkdtemp()); m = ExperimentManager(root / "data")
(root / "data").write_text("not a directory")            # 数据根不可用
m.add_event("Membrane formed", "test"); m.log_protocol_run({"run_id": "x"})
print(len(m.events), len(records), any(root.rglob("events.jsonl")))   # 1 0 False
```
</details>

<details><summary>V5：锁内 I/O 阻塞采集（C-4、C-5）</summary>

```python
import sys, time; sys.path.insert(0, "<harness 目录>")
from harness import *
import lda.storage.tdms_writer as tw
orig = tw.TdmsSessionWriter.open
def slow_open(self): time.sleep(float(sys.argv[2])); orig(self)
tw.TdmsSessionWriter.open = slow_open
ws = make_ws(); ws.start_monitoring(); pump(ws, 0.8)
ws.start_recording("IV"); pump(ws, 0.5)
st = ws.acquisition.stats
print(st["min_ao_backlog_ms"], st["max_gap_ms"], ws.acquisition.error)
ws.shutdown()
```
</details>

<details><summary>V6：GIL 竞争下的采集循环延迟（D-1）</summary>

```python
import sys, threading; sys.path.insert(0, "<harness 目录>")
from harness import *
ws = make_ws(); ws.start_monitoring(); pump(ws, 1.0)
ws.acquisition.stats.update(max_gap_ms=0.0, min_ao_backlog_ms=float("inf"))
stop = threading.Event()
def burn():
    x = 0
    while not stop.is_set():
        for i in range(10000): x += i * i % 7
for _ in range(int(sys.argv[2])): threading.Thread(target=burn, daemon=True).start()
pump(ws, 5.0); stop.set()
print(ws.acquisition.stats["max_gap_ms"], ws.acquisition.stats["min_ao_backlog_ms"], ws.acquisition.error)
ws.shutdown()
```
</details>

## 附录 B：复现测试的命令

```bash
git checkout a810f7a        # v4.1.0-alpha.11
python -m venv .venv && .venv/bin/pip install -r requirements-lock.txt pytest-timeout
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q --timeout=300 tests/test_recording_logic.py tests/test_regressions.py
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q --timeout=300 tests/test_ui_geometry.py   # 约 8 分钟
```
