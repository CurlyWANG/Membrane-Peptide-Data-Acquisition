# Hardware validation checklist (PCI-6281 + Axopatch 200B)

Use this checklist to qualify the acquisition setup on the lab PC. For routine startup on an already qualified setup, follow the [operator guide](USER_GUIDE.md). Keep the sample disconnected for steps 1–6. Record the date, operator, LDA version, profile, channel order, sampling rate, AO lead, expected and measured values, and the test TDMS filename. Mark AI/AO synchronization verified only for a configuration covered by a passing step 3.

1. **Discovery.** Hardware configuration → Backend NI-DAQmx → Scan. Device name, product (PCI-6281), serial and
   channel lists appear. Without the driver an explicit message is shown and Simulation is not substituted.
2. **Channel check.** Configure inputs/outputs to match the actual wiring; Check must report no problems.
3. **AI/AO loopback (synchronization).** Disconnect the amplifier. Use AO0 → AI0 loopback, record AI0, and use a dedicated profile with scale 1, offset 0 and unit V for both channels. Run three 0.1 s holds at 0 V, 1 V and 0 V, in order, at 50 kS/s with **Save** on.
   - Open the completed TDMS and check for gaps. In file-relative sample coordinates, let `s` be the `protocol_start` marker's `file_sample`. The **Command** rising edge should be at `s + 5000` and the falling edge at `s + 10000`. The first 5,000 samples of the protocol are the initial 0 V hold.
   - For each edge, find the first sample across the 0.5 V midpoint in the direction of travel on **Command** and **Raw**. Record `Raw index − Command index` separately for rise and fall. The lab checklist expects a stable 0–1 sample offset over ten runs. Repeat for AI1 and record each input's offset and scan order. An out-of-range or varying result leaves synchronization unverified.
4. **Output return.** In loopback, arm and set 1 V. Use F12 and observe the return to the configured safe value with the monitor still running. Use an independent measurement with a time reference to measure request-to-output latency. The acceptance target is the configured safe value within one configured AO lead. Log the lead, observed delay and steady value. Repeat with Disarm during a protocol. Finally stop monitoring and check the steady output with a meter after the tasks close. Treat a **Safe output not confirmed** message as requiring an independent check.
5. **Voltage scaling.** Restore the amplifier profile and model cell. With zero offsets and the 100 mV/V external-command input selected, a +100 mV command corresponds to +1.0 V at AO0. For a voltage monitor configured as 10×, a +1.0 V monitor signal converts to +100 mV in LDA. Record the raw voltages, displayed values, port labels and gains separately. If the rig uses the 20 mV/V command input, the same command requires +5.0 V at AO0. The monitor conversion still follows its own gain.
6. **Current scaling.** Model cell or known resistor (e.g. 1 GΩ): 100 mV step → 100 pA. Check at α = 1, 10, 100
   and β = 1, 0.1.
7. **Protocol sample boundaries.** With no active manual recording, pre/post-record both zero and **Save** on, a 2 s step at 50 kS/s produces exactly 100,000 samples per
   channel and the Command channel matches the protocol preview.
8. **Multichannel sampling.** 4 inputs at 50 kS/s (200 kS/s aggregate) run 10 min without errors.
9. **Long recording.** 1 h continuous recording at 50 kS/s: `file_status = completed`, `integrity = ok`,
   sample count = duration × rate, no "Output buffer margin" warnings. Check disk throughput.
   If `AO command missing` occurs, collect the main log (`lda-YYYYMMDD.log`), hang log (`lda-YYYYMMDD-hang-PID.log`), the recording's `events.jsonl`, and the Windows Event Viewer **System** log for the same time interval.
10. **Error handling.** Unplug nothing; instead use a bad configuration (e.g. wrong device name) and confirm an
    explicit error. Fill a small USB disk during recording to confirm the disk-error path.

For the 4.1.0-alpha.6 stop/restart check, repeat steps 3 and 4 across monitoring sessions. Confirm each new session starts disarmed, the measured output reaches the configured safe level after stopping, and the new file's command steps match its input edges. If a hang recurs, retain the matching `lda-YYYYMMDD.log`, `lda-YYYYMMDD-hang-PID.log` and the affected recording. The progress counters in the hang log are software observations. Verify the output voltage independently.

Simulation mode never counts as validation of steps 3–10.

<a id="ao-stop"></a>

## 4.2.0-alpha.9 AO 停止操作验收

仅在实验室 Windows 电脑进行。断开样品和放大器，按第 3 项接 AO0 → AI0 回环并确认同步。使用独立回环配置，取消放大器设置中的 **Derive linked channel scales from these settings**。保存后重新打开，确认 AO0 和 AI0 均为单位 V、比例 1、偏移 0。核对 AO0 输出上下限覆盖 0 至 1.00 V，Safe value 为 0 V。设 50 kS/s、AO lead 500 ms。用独立示波器同时观察 AO0，记录操作时刻、到达安全值的延迟和稳态电压。保留 TDMS、运行日志、示波器轨迹和软件版本。第 4 项的延迟是验收目标，软件不能保证固定延迟。

下表每行重新准备一份手动连续录制。开启 Monitor，Arm，手动设 0.60 V，确认回环稳定。运行单段 1.00 V、持续 3 s、defined 结束值 0.25 V 的协议，关闭协议自建录制。除明确要求停止外，保持监测和手动录制至结束后至少 1 s，再按 F9。逐行检查 Command、Raw、标记和 `protocol_runs.jsonl`。以协议开始样本加 150000 作为自然结束边界。

|准备条件|操作|预期结果|
|---|---|---|
|协议已开始约 1 s，距末端大于一次 lead|点 Stop Protocol。另以 hold 结束策略重复|结束边界提前，标记为 protocol_aborted，日志 Aborted。defined 转至 0.25 V，hold 转至 0 V。Arm、手动录制和监测继续|
|协议仍为 Running，距自然结束约 0.2 s|点 Stop Protocol。另以 zero 重复|波形完整时在自然边界记 protocol_end，日志 Completed，随后至少 5000 点保持 0.25 V 或 0 V，不能回到 0.60 V。若边界提前，记录为早停并更晚重试|
|长阶跃已稳定约 1 s|点 Disarm，立即再 Arm，另做一次在两步之间点 Stop Protocol|解除权限后可重新 Arm，协议中止，手动文件持续。排队数据之后切到 0 V，安全变更标记与 Command 切换一致。原协议和 0.60 V 均不恢复|
|长阶跃已稳定，手动文件正在增长|按 F12（Stop All），随后点 Stop Protocol 并重新 Arm|文件停止，stop_reason 为 stop all，监测继续，运行日志 Aborted。文件可能只有开始标记。用示波器确认后续回到 0 V 且不恢复|
|长阶跃已稳定，手动文件正在增长|按 F9 停止录制，继续观察至自然结束后 1 s|文件结束，Arm 和监测保留，阶跃继续到自然边界后保持 0.25 V，日志 Completed。用独立轨迹核对停录后的输出|

### 末块安全切换

按上表的单段协议，在末尾约 0.2 s 内分别重复 Disarm 和 F12。LDA 已提交该块的结束状态时，保留正常结束和 Completed。若在最后一块生成后、LDA 提交结束状态前按下（含驱动刚确认写入、尚未提交的瞬间）且该块写成功，日志写 Aborted。两种情况都应播完整段波形，尾部可能还有 0.25 V，下一可写块回到 0 V。核对仍在录制的文件中的输出变更和示波器轨迹。记录实际命中的窗口，不能从点击时间推断提交时刻。

### 安全值待提交提示

每轮开始时均保持 Monitor 开启、**无活动协议、已 Arm、手动保持 0.60 V**。确认 Apply 和 Run 可用。分别用 Disarm 和 F12 做以下两轮，轮间重新建立上述条件。

1. 预填 0.40 V，先不点 Apply。解除输出后立即重新 Arm 并点 Apply。
2. 预选上表的单段协议，先不运行。解除输出后立即重新 Arm 并点 Run。

命中安全块待提交窗口时，两轮均应提示 **Safe output pending**。用回环确认回到 0 V，既没有延迟出现的 0.40 V，也没有自动启动协议。等安全块确认后再主动重试，应能设值或运行。若手动操作未命中短窗口，记为未覆盖，不能凭控件灰显或重试成功判通过。每轮结束后解除 Arm 并核对 0 V。

### F12 取消后续任务

以下两项分别执行，保持 Monitor 开启。先记录文件列表和运行日志末项。每次按 F12 后确认输出回到 0 V，再重新 Arm，不手动启动任何任务，以免解除权限掩盖意外重启。

|准备条件|操作|预期结果|
|---|---|---|
|无活动协议。选 **Repeated**，每文件 2 s、共 3 个文件、文件间暂停 5 s，按 F9 开始|第一份文件自然结束后，在 5 s 暂停期内按 F12。等到第一份文件结束至少 7 s 后再查|监测继续，目录只增加第一份 TDMS，没有第二份文件或新的录制开始事件|
|无手动录制。在 **EP Step / Sweep** 选 Pulse、Automatic，起点 0.2 V、终点 0.6 V、步长 0.2 V、每项 2 s、Return 0 V，面板选项设间隔 5 s。从第一项点 **Run All**|第一项正常结束后，在 5 s 间隔内按 F12。等到第一项结束至少 7 s 后再查|监测继续，自动扫描停止。运行日志只新增第一项，回环没有第二项的 0.4 V 阶跃，也没有新的运行开始事件|

每项结束后解除 Arm，核对 0 V，并恢复测试前的录制模式。

## 相机直连诊断（2a）

仅由操作者在 Windows 实验电脑执行。确认已安装 Nikon DS-U2 SDK，激活项目 64 位虚拟环境，使用测试视野。完整参数和输出字段见[相机直连](DIRECT_CAMERA.md)。

1. 退出 NIS，检查任务管理器“详细信息”中的 DsU2.exe。若已有进程，先确认占用来源，记录 PID，程序不会自动结束已有进程。关闭其他相机客户端。
2. 从项目根目录运行 `python -m lda.hardware.cameras.direct_camera --check --seconds 60`，等到输出 cleanup。检查 `direct_camera_check/<时间>/summary.json`，型号应为 DS-Qi1Mc-U2，分辨率 1280×1024，直播 Y8。核对两张 TIFF 的尺寸、灰度和位深，Y16 应保留原始 16 位值，低 4 位预计为零。记录曝光、增益、帧率、读取耗时、帧间隔分布和无效帧数。对照 NIS 核验 `--check` 中 `exposure_display`、`exposure_raw` 与换算的 `exposure_ms`，例如档位 40（raw 30）应为 25 ms，档位 60 应约为 17 ms。确认 `event_errors` 为 0。档位 40 时参考约 12 fps、读取约 17 ms，帧间隔可波动，预期 gaps 和 missing 均为 0。异常时保留日志及 CSV。
3. 核对 cleanup 和任务管理器，确认无新增 DsU2.exe 残留。打开 NIS，确认无需重启即可 Live。保持 NIS 打开再执行同一命令，应明确拒绝、退出码非零、NIS Live 不受影响。
4. 再退出 NIS，每次在第 2 步命令末尾分别追加一个参数，逐次核对回读和清理结果。
   - `--exposure-ms 100` 应切到 Manual，回读最接近 100 ms 的档位，帧间隔预计比档位 40（25 ms）时长。
   - `--gain G` 中 G 替换为首次回读范围或枚举内的另一数值。固定照明和手动曝光，确认回读及亮度变化。若显示“不支持”，记录参数形态待核查，不算增益验收通过。
   - `--auto` 应回读自动模式。分别在两种照明条件下重复诊断，比较曝光回读和快照亮度并记录可用性，若设置失败记录错误。
5. 确认服务释放和 NIS Live 均恢复，按需恢复原参数。记录实际模式和参数、异常、日期和软件版本。诊断输出仅保存在实验电脑。

## Microscope 相机直连（2b）

仅由操作者在实验室 Windows 电脑上验收，先完成 2a。记录 LDA 和 SDK 版本、曝光、增益、实测帧率、异常及日志。

1. 关闭 NIS。启动 LDA、切换来源均不应连接。按 Camera Live 后核对设备原参数，连续预览 30 分钟，检查帧号持续递增、帧龄正常、画面不中断。每 5 分钟记录主程序、相机子进程和 DsU2.exe 的内存，确认预热后无持续增长。
2. 修改曝光、增益及可用的 Auto，断开再连接，核对设备回读。框选区域录制 MP4，检查录像时参数锁定、尺寸、亮度、时长以及事件字段。比较不同曝光下的实测帧周期与界面估算。
3. 录制电生理时保持 Camera Live，期间开始及结束 MP4。确认采集不中断、无 -200290，检查 TDMS 完整性和输出缓冲日志。
4. 切回 NIS 窗口。等到Camera released. You can open NIS.，确认 NIS 无需重启电脑即可 Live。核对两种来源分别恢复各自的框选区域。
5. 保持 NIS 打开，切回直连按 Camera Live，应拒绝连接并提示Close NIS first.。选择Use NIS window，确认 NIS Live 不受影响。若发现已有 DsU2.exe，取消时不得结束进程，仅在确认无其他客户端使用后测试同意路径。

## 直连拍照（2c）

仅由操作者在实验室 Windows 电脑上执行，先完成 2b。

1. 实验中开启 Camera Live，框选局部，用 Snapshot 和 F7 各拍几张。核对 Recent photos、边框闪烁和实际保存名。检查 TIFF 为 1280×1024、8 位灰度，无裁剪和叠加。核对事件和 TIFF 中的帧号、到达时间、曝光及增益。
2. 修改 Cell、Pipette 勾选和 Note，检查目录、文件名和重名编号与已有照片规则一致。保存中连按 F7 不排队。录制 MP4 和电生理时再拍照，检查预览恢复、录像连续性和采集日志。关闭 Live 或切到 NIS 后 F7 不生成文件。
3. 导出实验报告，确认照片分组、缩略图和原图链接正确。在 Notebook 导入该报告，核对照片可见。
4. 在 Windows 本机直接操作和通过 Chrome Remote Desktop 远程操作各做一轮。仅打开主窗口，保持 Camera Live，缩短显微镜面板至显示 Recent photos ▾，拍一张照片。每次从 Live 打开菜单，分别单击照片、单击菜单外、按 Esc。每次都应立即关闭，无需右键点标题栏或菜单栏。单击照片应暂停并预览，另两种操作应继续刷新画面。每次关闭后点击 Note 并键入字符，验证鼠标和键盘均可用。记录缩放、帧率、操作方式及失败步骤。
5. Windows 本机和 Chrome Remote Desktop 各测试一次。打开 Recent photos 菜单后，点击其他程序（如 Chrome）或用 Alt+Tab 切换。确认菜单收起，目标程序持续接收鼠标和键盘输入，LDA 不抢回焦点。返回 LDA 后重新打开菜单，确认仍可选照片。

## 显微镜大窗口（2d）

仅由操作者在实验室 Windows 电脑上执行，先完成 2b 和 2c。

1. 1920×1080、125% 缩放下从直连 Live 用 F8、双击和角按钮打开，确认瞬时出图（目标 0.2 s 内），左侧 Monitoring、Arm 和 Manual Bias 可见。检查电流区开合、最小尺寸、置顶、缩放、平移、关闭再开及跨屏恢复，无溢出或横向滚动条。
2. 录像时用 F8、Esc 和关闭按钮分别关闭，确认小画面立即恢复，Live、帧号和同一 MP4 录像连续，焦点回主窗口。在两边拍照并核对完整帧。切到 NIS 后三个入口均不可用。
3. 大窗口打开时录制电生理，核对读数、输出命令、协议、录制状态和 5 s 电流图，检查日志无 -200290。断开或停止更新的 Z 不显示旧值。确认 F5、F9、F12 与主窗口一致。
4. 固定视野、曝光和增益，手动缓慢转动调焦旋钮越过焦点，再反向复查。确认清晰度随调焦变化，在目视焦点附近达到峰值，取帧速度无明显下降。

<a id="alpha10-view"></a>
## 4.2.0-alpha.10 大窗口与诊断日志

仅由实验室操作者在 Windows 上验收。直连相机进入 Live，打开大窗口并按下 On top。每步记下时间，最后一并发回日志。输出测试使用前述安全回环配置。

1. 最小化主窗口，大窗口应留在屏幕上，任务栏有 **Microscope view – LDA** 按钮。恢复主窗口，大窗口不变。核对主窗口最小化、恢复两行日志。
2. 按 Win+D 收起两窗，从任务栏单独叫回大窗口。再按 Win+D，点主窗口任务栏按钮让 LDA 获得焦点，按 F8 叫回大窗口。
3. 保持 On top，打开并点击 NIS 窗口，不连接或抢占相机。大窗口应保持在前。如果被盖住，记录准确时间和操作以便对照日志。
4. 关闭 On top，再点 NIS，此时允许被盖住。在主窗口按 F8 叫回大窗口，并分别试任务栏和 Alt+Tab。核对 On top 请求和实际标志日志。
5. 大窗口在主窗口后面或最小化时，按 F8 叫回。大窗口在前且有焦点时，按 F12 确认 Stop all 生效，协议停止、输出回安全值、DAQ 录制停止、Monitoring 继续。分别用 F8、Esc、Close、× 关闭大窗口，确认焦点回主窗口、小画面恢复、日志注明各关闭来源。
6. 重新置顶，录制 TDMS 时触发退出确认。若可安全触发 DAQ fault 提示也检查一次。对话框应可见、可操作，大窗口不能操作采集、输出或录制，提示结束后 On top 与原选择一致。确认提示框关闭后焦点在主窗口，大窗口恢复置顶但不抢焦点。
7. 有录制时先取消退出，大窗口仍在。再次退出并确认，大窗口关闭，任务栏无残留，进程正常结束。
8. 若日常使用远程桌面或切换显示器，断开重连或变更显示设置，核对屏幕变化日志。确认任务栏和 F8 仍可找回大窗口。
9. 按平时方式运行至少 3 小时，发回当天的 `lda-YYYYMMDD.log` 和 hang 日志。检查启动及每 10 分钟的 Resource usage，比较事件条数、表格行数及内存趋势。Windows 的 rss、private 分别是工作集和私有提交字节数，Mac 的 peak_rss 为常驻内存峰值。对照 Slow GC gen2 的开始时间与 Scheduler jitter 警告，记录停顿行的 refill_ms 和 read_ms。

## alpha.6 诊断

仅由操作者在 Windows 实验电脑按 2a 准备并关闭 NIS。先运行 `python -m lda.hardware.cameras.direct_camera --check --seconds 60`，清理完成后再运行 `python -m lda.hardware.cameras.direct_camera --check --seconds 60 --gain-table`。第二次会逐档改变增益，核对结束时已恢复原档，检查两次 cleanup 和 DsU2 残留。

1. 在 summary.json 核对 `sdk_properties.Levels`、`sdk_properties.Effects` 和 `probe_params` 中的子参数、ImageStream.Transform、Exposure.DetailedGain、Exposure.DetailedTime。检查 DisplayString、RawValue、EnumSet 的 Count 和 items、失败时的错误码、文字和 Range。核对 Transform 仅列为候选，缺少明确 Contrast/ContrastMode 时 initial.contrast 仍为 null。
2. 对照 `gain_table` 每档的 DetailedGain、DetailedTime 与原档位、曝光读数。退出诊断后再打开 NIS，分别核对增益倍数、曝光单位及 Contrast 选项，记录无法确定的对应关系。
3. 关闭 NIS，在程序内重复连接并断开 Camera Live，比较程序日志的 `Camera connect_timing (ms)` 和两次 summary 的 `connect_timing`。重点比较 nis_check、worker_ready、device_connect、pump_after_connect、start_live、first_frame_wait 和 total。诊断的 connected_to_start 含拍照等操作。按 2a 测试 NIS 拒绝时也应有失败计时行。

## alpha.6 连接和中断验收

仅供操作者在实验室 Windows 电脑上使用测试视野验证。先记下服务 PID 和日志时间。

1. Camera Live 后按 Pause Live，核对 Connected · paused、子进程和服务仍在。再次按 Camera Live，确认无需重连即可出画面。查看旧照片后重复。
2. 选择 ≡ → Disconnect camera，等待释放完成，确认 NIS 可直接 Live。停止 NIS Live 并关闭 NIS。
3. 重新连接，保持 LDA Live，打开 NIS 并点 Live。确认 LDA 进入 Connection lost，释放期间 UI 和 DAQ 正常，释放完成后没有本会话残留的 DsU2.exe。记录实际回调、停帧时间和清理结果。先停 NIS Live、关闭 NIS，再按 Reconnect，核对恢复。暂停时重复，若未收到后端事件，恢复后无帧应触发超时。
4. 录像中重复中断步骤。检查保存提示、实际文件名、MP4 可播放、末尾帧和时长。长曝光时确认正常等待不会误报断线。

<a id="alpha11-export"></a>
## 4.2.0-alpha.11 一键导出（已被取代）

自 alpha.18 起按[Windows 系统复制](#alpha18-export)验收。以下步骤仅供旧版本追溯。

由实验室操作员在 Windows 用可丢弃的测试数据、空闲备份盘和 T7 验证。拔盘测试只用专用测试盘，避免损坏其他文件。

1. 在 Settings → Data & naming 添加两个目标，记录两行完整预览路径并核对标记。重启看默认勾选和名称，切到仿真确认列表独立。用预览核对目标选在正确层级。
2. 录两次短实验，含照片、视频和备注，覆盖嵌套与并列 Pipette。确认 Monitoring、TDMS 写入、快照保存、录像收尾、报告生成期间不能开始导出。停 Monitoring 后检查当天实验的默认勾选。先生成一次报告，再录 TDMS，验证过期提示和未生成提示，分别试先生成和跳过。
3. 同一次导出勾选两盘。对照预览核实实际落点、文件数、大小、清单 complete、报告、日志、索引和媒体。打开副本报告点 TDMS 和照片。加一条备注重导，只更新变化的日志和清单。修改目标副本并另放一个文件，检查冲突未覆盖、多余文件未删除。
4. 拔下 T7 重试，检查未连接提示、跳过汇总及另一盘完成。换 USB 口或盘符后按 ID 自动找到。移动目标或临时移走标记时应拒绝写入，点各条目标提示旁的 Open settings… 直达对应行，重新选择后仍应勾选。使用剩余空间不足的小盘核对差额、拒绝和改法。跨盘媒体或旧 Media folder 应先提示链接风险，允许继续。
5. 大文件导出期间试写备注、取消、关闭程序及重试，核对界面响应、已完成文件和临时文件恢复。用专用盘模拟中途拔盘，核对部分完成或失败、另一盘继续。若已断开无法写清单，以界面为准。插回盘后重试至 complete。
6. 用第 5 步已完整导出的测试实验复核读盘。保持源文件不变，安全弹出外接盘、拔下再插上。仅在专用测试盘，将设置中 **Experiment →** 预览路径下的 `.lda-export/latest.json` 改名为尚不存在的 `before-remount.json` 留存，保留目标标记和历史清单。点 Refresh，再导一次。没有 latest 记录时，程序会对等长文件逐个读回并与源 SHA-256 比对。确认新清单 complete、所有文件 unchanged，并在资源监视器核对实际读盘。直接沿用 latest 可能跳过读盘，单看 unchanged 不足以证明已读盘。如有冲突，保留文件和两份清单排查。
7. 安全弹出 T7 并接到 Mac。断开源数据后用 Notebook 打开副本报告、查看照片和录像，用 NPA 打开副本 TDMS，确认同盘相对媒体链接可用，实验未重复登记。
8. 选一个层级很深的测试目标文件夹，使某个副本文件的完整路径超过 260 字符，导出一次。记录是只有该文件失败、其余继续，还是整个目标停止，以及提示文字。

<a id="alpha12-camera"></a>
## 4.2.0-alpha.12 相机界面

在实验室 Windows 电脑上使用 Segoe UI、1920×1080、125% 缩放，记录 Help → About 中的版本和提交号。下列宽高为逻辑像素。请发回三张大窗口截图、一张小画面截图和异常发生时的日志。

1. 选 Direct camera，按 F8 打开大窗口。依次调整到窄窗 760×460、默认 1218×778 和宽窗 1500×820。检查第二行一直显示 Cell、Pipette、Note 和照片名。Note 宽 220–520，默认和宽窗应伸展至约 520。填写长备注，确认文件名中间省略、悬停显示全名。在 1059 和 1060 附近往返调整，确认 DAQ 和协议摘要低于 1060 才移到第三行，无遮挡或重叠。
2. 关闭大窗口，在小画面右栏输入约 20 个字符，例如 `before peptide 50nM`。确认整行可读、清除按钮不遮字、悬停显示完整照片名。清空后可见灰色提示 Note (optional)，画面高度至少 135。
3. 接真实相机，先短曝光高帧率，再长曝光 ≥1 s。检查顶栏、左上说明条、底部帧龄、清晰度和主窗口状态栏的数字不会推动相邻控件。切换 Fit 和 1:1，帧号与帧龄更新时说明条边框保持稳定。长曝光时倒计时与进度条正常，清晰度条跟随新帧。
4. 录像超过一小时，观察 REC 从 59:59 进入 1:00:00 及主窗口 Video 计时，确认读数完整、相邻控件不移动。若继续到 100 分钟，核对三位分钟显示。
5. 在 Live 和录像中退出，先取消并确认 Live 仍可用，再确认退出。相机释放和视频保存期间小画面 Live 不可点。退出后用任务管理器确认相机子进程已结束，检查视频可播放。
6. 在 Data 查看器连续切换多份文件并勾选、取消多个通道，包含带位移数据的文件。检查曲线更新、右键菜单和退出均正常，无崩溃或卡死。
7. 主窗口最大化至 1920×1080、125% 缩放（逻辑宽 1536）。连接 SICM、DAQ、放大器和相机，使用较长的设备名并录像，让状态项同时显示。检查相机状态（Mac 仿真固定宽约 233，原 Live 约 151）、设备名、采样率、SICM、缓冲、掉样、磁盘、版本和 Video 计时是否都在窗口内，文字有无挤出、遮挡或截断。若遇到 Event log not saved 提示，也记录其影响。请发回完整状态栏截图。
8. 大窗口点 Collapse current 进入收起状态，在默认宽度下记录 Resistance 和 Current 读数的字号是否清楚可读（Mac 仿真为数字 12、单位 10 逻辑像素）。电流在 ±1000 pA 附近来回变化时字号不变、不截断。再展开，用六位数电流（如 -123456.7 pA）确认 17 像素读数不截断。

<a id="alpha13-report-conditions"></a>

## alpha.13 逐录制条件与现场事件（用户在实验室操作）

在 Windows 上确认版本，依次用 Data → Export experiment report 重新导出 018–020 实验。保留原报告副本以便对照。

1. 各抽若干 DT、IV、EP，按录制行 data-origin 查找 recording-conditions 中的记录。对照实验记录核实肽、浓度、Cell、现场备注、成膜和击穿事件，检查同一管中途换条件的录制。
2. 在 NPA 中按存储行号对照段起止、指令电压、正负号、时长、IV 电阻和拟合状态。记录缺口或中止时的边界来源，跨监测会话按时间核对顺序。
3. 用旧版 Notebook 导入新报告，确认识别实验、录制和原处理记录。记录版本、文件名、预期和实际差异。

<a id="alpha14-calibration-gaps"></a>

## alpha.14 缺口后的增益换算（用户在实验室操作）

1. 在 Windows 上确认 LDA 版本为 4.2.0-alpha.14。用 Data → Export experiment report 重新导出 018–020 及之后实验的报告，在“待核实”里搜索 `data_lost`，记录候选文件名。
2. 逐个确认候选文件不是定时分段录制，并对照 `gaps_json` 和 `calibration_json`，确认写入缺口之后同一文件内还有增益变化。若没有候选文件或筛查后没有符合条件的文件，记录“无受影响文件”。另外留意“待核实”里状态为 `incomplete`（程序崩溃或断电未写完）且中途换过增益的文件：这类文件没有写入 `gaps_json`，若崩溃前发生过写入缺口，LDA 和 NPA 都无法扣除，切换点同样会偏后，且无法从文件补救；记录文件名即可。
3. 对每个受影响文件，在 LDA 数据查看器与 NPA 中按相同通道和存储行号核对切换点前后的电流，预期两边一致。记录文件名、切换行和差异。以前用 LDA 数据查看器导出的相关 CSV 重新导出。

<a id="alpha15-logging"></a>

## 4.2.0-alpha.15 Windows 控制台阻塞验收

只用仿真模式，不需要连接硬件。在 Windows 的传统命令提示符中进行，保留原控制台设置。

1. 在程序目录运行 `.venv\Scripts\python.exe main.py --simulation`，确认版本为 4.2.0-alpha.15，显示 Simulation。开启 Monitor，确认曲线和采集计数持续更新。通过 Side panels → Open log folder 找到当天的 `lda-YYYYMMDD.log`，记下文件大小。
2. 点击黑色控制台窗口并拖选文字，确认标题出现“选择”。若没有进入选择状态，记录终端类型，本次无法确认阻塞场景。
3. 保持选择状态，最小化再恢复 LDA 窗口数次。确认界面可操作、曲线和采集计数继续更新，重新打开日志确认文件增长且出现新的 `Main window minimized` / `restored` 记录。
4. 回到控制台按 Esc，确认标题恢复、控制台继续输出。停止 Monitor 并正常退出 LDA，确认回到命令提示符，日志文件末尾有 `LDA exited normally (code 0)`。若后台线程在收尾期间还有日志，这些记录应排在退出标记之后。

若选择状态下界面仍卡住，先查看同次启动的 `lda-YYYYMMDD-hang-PID.log` 中主线程的调用栈。若停在 Qt 消息输出或 Python warnings，这两条路径仍可能直接写控制台，本次未处理，不能据此判定运行日志队列失效。

<a id="alpha16-camera"></a>

## 4.2.0-alpha.16 相机直连断帧诊断（实验室 Windows）

下次照常连接 Nikon 相机。先确认连接成功并持续出图，再从 Side panels → Open log folder 打开当天的 `lda-YYYYMMDD.log`，确认有同时包含 `CameraWorker` 和 `nikon_backend` 的行。若没有这类行，看黑色控制台里有没有 `Camera worker log channel unavailable`：有则表示日志转发没建立，相机仍照常工作，Nikon 消息只在控制台，请截图控制台发回。无论正常出图还是中途断开，等相机释放后发回当天主日志即可。**如果连接立即失败，请一并记下控制台和主日志中的报错发回。**

以下为示意值。可按连接时间查找这些行。

- `Camera original Format=7 (Y16) Resolution=8 (640 x 480) mode=Auto exposure=4 s (raw=17) gain=0 (1.00x)`。Format 和 Resolution 是 LDA 写入前的值，曝光和增益取自连接回读。可读文字无法取得时写 `unavailable`。连接未完成时可能没有这一行。
- `CameraWorker ...nikon_backend: OnNewImage event 1 frame_number=0`。相机后台进程的 Nikon 和 comtypes 消息带 `CameraWorker`。逐帧消息只记每次 Live 的前五个事件。若出现 `Camera worker dropped N log records`，表示转发时丢弃了 N 条日志，不能据此计算丢帧。
- `Camera connection lost: frame watchdog timeout` 后查找 `Camera lost Live OnNewImage=1 published=1 invalid_reasons={...} last_frame=0 age=4.520s`。前两个数分别是本次 Live 的回调数和成功发布数。最后两项是最后一帧的帧号和写摘要时距其到达的秒数，包含释放耗时。没有有效帧时两项均为 `none`，后台未返回统计或暂停后丢失连接时写 `stats unavailable`。

若回调多但发布少，查看 `invalid_reasons` 中的无效帧号、读取失败和短缓冲区计数。缺少整数帧号时会用计数器代替，仍可能成功发布。若两项都为 1，说明只收到且发布了一帧。对比正常连接时的原分辨率、曝光模式和曝光时间。自动曝光可能在连接后变化，单次回读或原分辨率为 640 × 480 均不足以确定原因。

<a id="alpha17-long-run"></a>

## 4.2.0-alpha.17 长时间采集与文件刷新（实验室 Windows）

SICM 历史观测是已确认的一个增长源。39.6 万条观测使本机仿真的 gen2 耗时增加约 48 ms，12 月 18 日实验室增加约 244 ms。按现有测量只能解释部分增长，跨平台耗时不能直接相减。还需核实当日 SICM 连接情况，并从以下日志定位其他增长源。

1. 在 PCI-6281 实验室电脑确认 About 显示本版本及提交号，记录采样率、通道、硬件设置里的 Output lead time、SICM 是否连接及观测周期。默认提前量仍为 250 ms。需要临时增加余量时可手动设为 1000 ms，输出响应也可能变慢。单独标注该次结果，不能据此判断 250 ms 是否通过。
2. 按平时方式连续监测和录制数小时，尽量覆盖此前约 11 小时的运行时长。连接 SICM 时核对早期和晚期录制的 XE Stage 数据与位置变化事件。记录切换到文件多的 Pipette、完成录制、查看在写文件的时间和文件数，检查这些操作是否伴随延迟、停止或选中行与备注错位。
3. 在 Side panels → Open log folder 打开主日志。按时间对照每 10 分钟的 `Resource usage`、`Slow GC gen2`（超过 50 ms 才记）及 `Scheduler jitter`。预期 gen2 耗时不持续升高，不出现 `Acquisition loop delayed`、`AO command missing` 或 `-200290`。若启动失败，核对弹窗原文和主日志 `Acquisition start failed` 后的异常栈。
4. 记录 `Resource usage` 中的 `allocated_blocks`（Python 内存块数）随时间的变化。结束 Monitor 后查看 `Object census` 的 `tracked`（GC 跟踪对象总数）、`top`（数量最多的 15 类）及 `took`（统计耗时）。手动停止和故障停采均在采集线程退出、DAQ 任务成功释放后统计。只结束录制而继续监测时不会统计。若有多次停采，请保留每次结果，便于比较类型数量。

请发回覆盖整个运行时段的 `lda-YYYYMMDD.log`（跨午夜含两天）及同次进程的 `lda-YYYYMMDD-hang-PID.log`，主日志请保留全部 `Resource usage` 和停采后的 `Object census`，附以上设置、操作时刻和现象。若意外停止，另附对应录制的 `events.jsonl`、文件名及同期 Windows 事件查看器的系统日志。

<a id="alpha18-metadata"></a>

## 4.2.0-alpha.18 实验编号、事件、缺口和消息队列（Windows）

在临时数据目录中用 Simulation 执行。使用合成 TDMS，不需要断开数据盘或制造写入故障。

1. 在实验 A 的 P07 录制一段并停止。在顶栏输入未使用的实验编号 B，确认 Pipette 为 01、下一序号为 000。未录制时应看不到 B 的数据目录。录制后，B 的首条 Metadata changed 应同时包含 experiment.id 和 pipette.number，pipette 为 1。检查 B 下没有 P07 的文件夹和日志。切回 A 应恢复 P07。
2. 在 A 改到 P08，修改条件并添加事件，再切到 P09。确认没有新增 Pipette 目录或 Reports/Logs 子目录，也没有未保存警告。首次录制 P09 后，核对其 events.jsonl 与主日志 Pending 行的 ID、顺序、wall_time 和原 pipette。生成报告，确认没有 P08 空项。再切到 P10 添加事件，直接回到 P09，不录制就加一条备注，核对 P10 的事件已在 P09 日志中且排在新备注之前。
3. 停止录制，记下 P09 的目录名和所有文件名。更正 lipid 类型并保存，确认数据目录和 Reports/Logs 下同名目录一起改名。检查所有文件原名不变，包括 Detection 名称中的浓度和肽种类。旧报告应提示过期。重新生成报告，在 P09 下核对更正时间、新旧名称和原条件说明。再次录制，确认编号接续。录制期间再改一次，确认停止且写盘完成后才改名。
4. 用资源管理器打开该目录内的文件，使用会锁定文件的程序保持打开。再次更正 lipid。若文件被锁定，确认弹窗给出占用位置、已保留原名和重试方法，两个目录保持原名。关闭占用程序，重启 LDA 后不改字段，再保存一次 metadata，确认改名成功。若外部程序允许改名，记录未复现锁定。若日志目录改名和数据目录回滚均失败，重启前报告中可能出现只有事件、没有录制文件的旧名条目。关闭占用程序并重启，确认日志移到实际数据目录的同名日志夹，原事件仍在。
5. 在查看器打开含已知缺口的合成文件。例如 1000 S/s、start_sample 为 100、gaps_json 为 [[104, 3]]。从文件起点导出 CSV，行号从零算，第 3、4 行的 time_s 应为 0.103、0.107。file_sample 为 9 的协议线和标记应在 0.006 s，放大后双击应对准该处。file_sample 为 6 的点应标明无法定位，双击不移动。
6. 用传统命令提示符运行以下命令，在 20 秒内拖选控制台文字，保持“选择”状态超过 30 秒。确认窗口可拖动、标题变为 done，日志文件在选择期间出现 lda.qt 和 py.warnings，两次 Qt 警告只写一次，5 秒后出现 suppressed 1 汇总。按 Esc 并关闭窗口。若终端无法进入选择状态，记录终端类型并将此项保留为未验证。

```bat
set "LDA_HOME=%TEMP%\lda-alpha18-check"
.venv\Scripts\python.exe -c "import warnings; from lda import paths; from PySide6.QtCore import QTimer,qWarning; from PySide6.QtWidgets import QApplication,QWidget; app=QApplication([]); print(paths.setup_logging()); w=QWidget(); w.show(); QTimer.singleShot(20000,lambda:(qWarning('alpha18'),qWarning('alpha18'),warnings.warn('alpha18'),w.setWindowTitle('done'))); app.exec(); paths.shutdown_logging()"
```

<a id="alpha18-export"></a>
## 4.2.0-alpha.18 导出与 Windows 系统复制

仅由实验室操作员在 Windows 上用可丢弃的合成实验和两块测试盘操作。准备含 TDMS、照片、视频和日志的实验，保留一份缺报告、一份报告早于 TDMS、一份报告最新。使用足够大的文件观察系统窗口。

1. 升级前记下两个旧目标预览中的实验和照片落点。升级后先打开 Data → Export，确认能看到迁移提醒且仍可勾选。再打开 Settings → Export，逐项核对两个最终文件夹、示例和默认勾选。关闭迁移提示，保存重开，确认不再提示。改动一个照片目标并核对示例。
2. 安全弹出一块测试盘。检查 Settings 和 Data → Export 都标出未连接，导出跳过该盘。接回后点 Refresh，换盘符也应能认出原目标。不要用同盘符其他盘代替。
3. 清空实验勾选，核对 “Tick at least one experiment above first.”。重新勾选实验及两盘，检查三种报告状态。点 Export，确认先出现 “Updating report i / n …”，最新报告未重写，随后 Windows 显示复制进度。检查两盘依次各自先复制实验再复制该实验的媒体。
4. 复制期间移动主窗口、切换可用面板，确认界面响应、导出窗口按钮禁用。完成后核对两盘文件夹、报告、TDMS、日志、媒体索引、照片和视频，检查未混入其他实验，未生成 `.lda-export/`。打开副本报告检查链接。
5. 在测试副本中修改同名文件，重导。确认 Windows 弹出冲突对话框，分别试替换和跳过，核对结果。记录进度窗口和冲突对话框是否被 LDA 遮挡。选择“跳过”后，记录 LDA 的实际状态文字、照片批和后续目标是否继续，勿预设 Windows 如何报告跳过。在大文件复制途中从 Windows 取消，检查“已取消或有项目被跳过”提示、已完成批次和按钮恢复情况。
6. 在备份实验中保留一个旧名 Pipette 文件夹，本地只留同号新名目录。另放一个不同编号目录作对照。再导出，确认只提示同号旧名，关闭提示后正常复制，新旧目录均在，已有旧清单未改写。
7. 准备完整路径超过 260 个字符的合成文件，记录源路径和备份路径长度、Windows 实际复制结果、LDA 状态及错误日志，核对后续批次是否继续。
8. 勾选两盘，在首个实验的数据批复制期间关闭 LDA 主窗口。第一次拒绝退出，确认复制和界面继续工作。再试一次并确认退出，允许当前 Windows 复制完成，确认不再弹出照片批或第二盘的复制窗口，进程在当前批结束后退出。等复制窗口关闭再检查测试盘。
9. 重新启动 LDA，至少成功导出一次，等复制结束后正常退出。确认退出时没有错误弹窗，主日志末行为 `LDA exited normally (code 0)`。如有异常，保留日志末尾和弹窗内容。

<a id="alpha21-operation"></a>
## 4.2.0-alpha.21 误操作与读数状态（实验室 Windows）

由实验室操作员进行。断开样品，接模型电路。先在硬件配置窗口用 **Save profile as…** 另存当前配置，再手工复制一份 `%APPDATA%\LDA\hardware\current.json`。

1. 鼠标停在 Rate、Gain α 等下拉框和 Manual Bias 输入框上滚动，选项和数值不变。点一下下拉框再滚动，仍不变；点开列表后可以滚动。点一下数字框再滚动，数值改变。在硬件配置窗口和 Settings 重复一次。相机 Exposure 和 Gain 仍可用滚轮调。
2. Monitor、Arm 后在 Manual Bias 填 50，不点 Apply。输入框为琥珀色，**Output now** 仍为 0.0 mV，仪表读数不变。点 Apply，琥珀色消失，仪表读数与命令相符。再填 100 不 Apply，把 Step size 设为 10，点 + Step，输出应为 60 mV。
3. 在模型电路上让电流输入削顶。Current 显示 **Saturated**，电导、电阻、噪声显示 “—”，状态栏写明削顶的输入。退出削顶后读数恢复。显微镜大窗口应一致。
4. 停止 Monitoring，标题变为 **Last values**，读数变灰。重新 Monitor 后恢复。
5. 在 Data 和 Devices 页 Arm 并施加 200 mV，页首以琥珀色显示 **AO0 ARMED 200.0 mV** 和下一份文件名。
6. Builder 中新建协议，不命名。Arm 后点 **Run Protocol**，只打开已存协议列表，输出不变。命名保存后，按钮上方显示该名字，再点即运行。在日常使用的系统缩放下，长名字以省略号结尾，按钮文字完整。
7. 不要为了检查而制造硬件故障。以后使用中如果自然出现 DAQ 故障，核对弹窗中的文件名、安全输出说明和 **Open log** 打开的位置，并保留日志和该文件。没有遇到就记为未验证。
8. 关闭程序，用 `run_simulation.bat` 启动，打开硬件配置窗口，保持 Simulation 点 Apply 后退出。再用 `run_windows.bat` 启动，设备、接线和量程应与原来一致。
9. 关闭程序，把 `current.json` 改成无效内容，再用 `run_windows.bat` 启动。应出现提示，并留有原文件的备份。关闭程序，用开始前手工复制的副本恢复 `current.json`，重新启动确认配置正确。
10. 模型电路上保持稳定的非零电流，开始 Monitor，时间窗设为 10 s 以上。把放大器增益和主窗口的 **Gain α** 一起换到相邻档位。切换前的波形应保持原来的 pA 数值，切换后的读数与原来相符，两次操作之间的短暂偏差属正常。停止 Monitoring，打开硬件配置窗口，在 Amplifier 页改 α 后点 **Apply**，之前画出的波形应全部按新系数重画。最后把 α 改回与放大器一致，再点 **Apply**。
11. 连续 Monitor 满 3 小时后（可与长时间运行检查一起做）录制约 2 s，在 Data 中点 **Export selection to CSV…**。用记事本打开，不要用 Excel，它会减少显示的位数。`time_s` 逐行增加，相邻两行相差 1 ÷ 采样率，50 kS/s 时为 0.00002 s。
12. **Hardware profile not saved** 只应在保存失败时出现。前面各步切换增益和点 Apply 时都不应弹出，重新启动后设置应保留。不要故意锁住或改权限来触发。以后如果出现，记录弹窗中的路径和原因，关掉占用该文件的程序，再点一次 **Apply**，确认不再弹出。
13. 用 `run_simulation.bat` 启动，不接触真实输出。在 Builder 新建只有一段 Hold 的协议，Level 填 10，命名保存。在 **Protocols → Actions → Export…** 导出，用记事本把 `"level"` 后面的数字加上引号（即 `"10"`），保存后用 **Import…** 导入，程序会在重名后加上 “(2)”。Monitor、Arm 后从 **Run Protocol** 下拉菜单选带 “(2)” 的那个，应弹出 **Run protocol**，写着 `Segment 1: Level must be a number.`，输出保持不变，没有新文件。检查后删除这两个协议。

## 4.2.0-alpha.22 Data 页快速翻看（实验室 Windows）

由实验室操作员进行。先断开样品，接模型电路，通过后再用于实验。alpha.22 包含 alpha.21 的全部改动，上一节的步骤仍要做，其中第 11 步的按钮现在是 **Export ▾ → Whole file to CSV…**。准备一个有 10 个以上录制的测试实验，至少含一份 I–V 和一份约 10 分钟的文件。

1. 启动后点 **Data**。应自动打开最近录完的文件。不点鼠标直接按 ↓，波形随之更换。再到 Experiment 页，在 Label 框里点一下，回到 Data 按 ↓，仍应换文件，实验下拉框不变。连续快按 10 下，只画最后停下的文件。记下换文件是否有可感的延迟，以及 10 分钟文件从选中到出图的时间。
2. 开始 Monitor，记下状态栏的 Dropped。按 F9 录制至少 3 分钟，期间在 Data 页持续按 ↑ ↓ 翻文件约 1 分钟，其中打开 10 分钟的大文件两次。再点开正在录的文件，应显示 **▲ opened while recording**。停止后 Dropped 应没有增加，新文件为 `completed`、`integrity = ok`。
3. 重复录制至少 3 分钟，期间把 10 分钟的文件用 **Whole file to CSV…** 导出，到录制结束前不要取消。这是本版重点，仿真中导出会让采集读数间隔变得不均匀。核对 Dropped 没有增加，当天的 `lda-YYYYMMDD.log` 中没有新的 `Low AO buffer margin` 或 `AO command missing`。记下 `Acquisition loop delayed` 的行数和各行数值。如出现 Dropped 或 AO 提示，停止使用录制中导出，保留日志和文件。
4. 不录制时再导出一次，中途点 **Cancel**。目标文件夹里不应留下 CSV 或 `.part` 文件。然后完整导出一次，用 Excel 打开并保持打开，再导出到同一个文件名。应提示该文件正在使用，Excel 中的文件不变，也没有 `.part` 留下。关掉 Excel 后再导出应成功。日志中不应有 `Could not change the priority of the CSV export`。
5. 在图上方的 Note 框用微软拼音输入，选词时按回车，只确认选词，不保存。再按一次回车才保存，焦点回到列表，按 ↓ 能换文件。会话栏（最近录完的文件）和 **Recording** 列表应显示相同的备注。再写几个字，不按回车，直接单击列表中的另一个文件，文字应存到原来的文件。
6. Arm 并给模型电路加电压，在 Data 页的 Note 框里打字时按 F12，输出应立即回到安全值。
7. 用日常的系统缩放（如 150%），把窗口缩到最窄。标题、异常标记、工具条和 **Stop all** 应完整可点。打开 **Details**，电流图仍看得见。切到深色主题，看 **Details → Channels** 中没勾选的框是否看得清。
8. 停止 Monitoring，在 Data 页打开一份文件，然后在 Experiment 页更正该实验或 Pipette 的条件，使文件夹改名。改名应成功，回到 Data 页仍能打开同一份文件。
9. 核对列表中两份 I–V 的电阻与 **Report** 生成的报告一致。带 `est.` 的，报告中应写明由最后一级估算。

没有做或没有遇到的步骤记为未验证。
