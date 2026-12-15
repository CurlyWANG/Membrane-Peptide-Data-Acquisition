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
