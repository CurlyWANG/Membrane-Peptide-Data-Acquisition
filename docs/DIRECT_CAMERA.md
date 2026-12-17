# Nikon DS-U2 相机直连（2a / 2b / 2c）

Microscope 默认使用相机直连，保留 NIS 窗口抓取作为备用。相机直连需要 Windows、已安装并注册的 Nikon DS-U2 SDK、64 位 Python 和项目的 Windows 依赖。一次只运行一个客户端。**先退出 NIS，直至释放完成都不要重新打开。**

## Microscope 面板

在 Microscope 菜单的 Source 切换来源，本机分别记住来源及两个框选区域。非 Windows 或缺 SDK 时直连置灰。仿真配置直接使用仿真后端，不访问相机或检查系统进程。

只有按下 Camera Live 才连接。若 NIS 正在运行，先关闭 NIS 再重试，或选 Use NIS window 后按 NIS Live。已有 DsU2.exe 时核对 PID 和占用者，取消则不连接。同意后程序再次检查 NIS 和 PID，仅结束确认过的服务。Pause Live 或查看旧照片时只停流、解锁，保留同一子进程和相机连接。Camera Live 再次加锁启流，无需重连。选择 ≡ → Disconnect camera、切到 NIS window 或退出才主动释放。Releasing camera… 期间不能重连或切源，等待 Camera released. You can open NIS. 后再打开 NIS。关闭 LDA 时先等相机正常释放最多 4 秒。超时后强制结束相机子进程，中断服务退出等待，并再给清理线程最多 2.5 秒处理新增的 DsU2.exe。若系统进程查询或清理超时，重新使用前检查 DsU2.exe。

连接时保存原始格式和分辨率，释放时尝试恢复。曝光、增益和 Auto 的设置与回读仍需在 Windows 真机验证。这三项使用设备回读，修改直接写入相机，不写 LDA 设置，释放时不恢复。手动曝光仅从设备返回的 exposure_options 选择，按时长排列。Auto 期间禁用曝光选择。若曝光值无法解析，保留原文。录像期间禁用三个控件。Record 保存原尺寸 Y8 框选区域，经独立进程编码成 MP4。若编码器拒绝灰度帧，录像进程将该帧转换为 RGB32，保留时间戳重试一次。Live 以最近最多 9 组到达时间差除以帧号差，取中位数估算帧周期。有曝光值但不足 3 组时暂用曝光加 60 ms（2026-12-14 单点观测，25 ms 曝光对应约 84 ms 周期）。无曝光值时至少需要一组间隔。开始录像后固定周期，跳号保留时间间隔。Auto 变化及实际设备读出延迟可能使时长有偏差。详见[录像事件](DATA_FORMAT.md#direct-camera-video-events)。

界面通过 `lda.ui.camera_feed.camera_feed()` 共享一个 CameraFeed。控制线程串行执行连接、参数设置及释放，Qt 主线程接收 `changed`，通过 `latest_frame()` 取得独立的像素、帧号和单调时钟到达时间。第二个消费者应复用该实例。面板的 `pause_drawing(message)` 只暂停绘制，断开和重连保留暂停文案，调用 `pause_drawing()` 恢复。

### 中断和恢复

Live 中回调或 ReadBuffer 异常、心跳超时、子进程退出，以及超过 max(3 秒，3 × 帧周期，3 × 曝光时长) 没有新帧时，显示 Connection lost，停止录像并后台释放。暂停期间不检查帧超时，后端错误仍然有效。恢复时从启流重新计时，忽略旧缓存。日志记录检测方式、距上帧或开始的时间和释放结果。断线本身不能说明原因。

释放中禁用重连和切源。清理范围限定在连接期间新增的服务，不处理之后另行启动的服务。释放失败时检查占用情况，按 Retry release。成功后可选 Reconnect 或 Use NIS window，不会自动重连。重连前先停止 NIS Live 并关闭 NIS。录像中断时等待保存结果并核对 MP4。

## 直连拍照（2c）

Camera Live 时点击首行的 **Snapshot** 或按 **F7**。照片取共享内存中最新可读的完整 Y8 帧，保存为 1280×1024 单通道 8 位 TIFF（`.tif`）。框选、缩放和显示叠加均不影响文件。拍照不调用设备快照接口，不切换格式，录像仍按原区域继续。尚无可用帧时提示等待。保存期间按钮禁用，重复 F7 忽略，不排队。

按下时固定 Cell、Pipette、脂质和 Note，按现有照片规则命名、编号并存入对应媒体目录。后台写入成功后更新 Recent photos，显示实际保存名并将新条目高亮约 2 秒。写入失败查看状态栏。事件与 TIFF 字段见[照片元数据](DATA_FORMAT.md#direct-camera-photos)。其他视图可调用 `MicroscopePanel.snapshot()`，无需另绑快捷键。暂停面板绘制不影响拍照。

面板和大窗口右下方同步显示最近 20 张照片。能容纳三行时直接显示列表，否则点击 **Recent photos ▾** 展开。文件名中间省略时，悬停可看完整路径。单击照片暂停 Live 并预览，从菜单选择时先收起菜单，再暂停并加载照片。点击菜单外或按 Esc 只关闭菜单，Live 继续。双击常驻列表中的照片可用系统应用打开。录像中不能浏览旧照片，已打开的照片弹窗会关闭，仍可用 F7 拍照。

大窗口置顶时，从大窗口打开的照片列表、Cell 编号、录像命名、≡ 菜单和连接提示均归属大窗口。关闭大窗口不结束相机会话。

## 诊断

从仓库根目录使用当前虚拟环境。无硬件时必须显式选仿真。

```sh
python -m lda.hardware.cameras.direct_camera --check --backend simulated --seconds 2
```

仅限实验电脑由操作者运行以下命令。省略后端默认选 Nikon，省略时长默认 60 秒。可用 `--out DIR` 指定空目录，同名文件会覆盖。

```sh
python -m lda.hardware.cameras.direct_camera --check --seconds 60
python -m lda.hardware.cameras.direct_camera --check --exposure-ms 100
python -m lda.hardware.cameras.direct_camera --check --gain 2
python -m lda.hardware.cameras.direct_camera --check --gain-table
python -m lda.hardware.cameras.direct_camera --check --auto
```

先查看第一次的参数回读，再按实际增益范围或枚举替换示例值。曝光切到 Manual，按显示文字找最近档位，DS-Qi1Mc 的裸数字 x 表示 1/x 秒，例如档位 `40` 为 25 ms，`1.5` 约为 666.7 ms。`s`、`ms`、`us` 和分数秒按明示单位换算。面板按曝光时长选择，悬停查看档位原文。增益范围值会限制在上下限内，枚举按最近数值选择。组合使用时依次设置曝光、增益、Auto，最后的 Auto 可能改变前两项。没有指定的参数沿用设备设置。退出不恢复原曝光和增益。

命令行增益输入整数档位（实测范围 0–22），按回读值显示。只有 `1.4x`、`x1.4`、`1.4×` 等带明确标记的文字才表示倍数。默认检查不写增益。可选的 `--gain-table` 在其他设置前逐档写入，记录 `gain_table` 中的请求档位、回读档位和显示原文，最后恢复并核对原档位，恢复失败会报错。仿真增益文字仅用于测试。仅当范围为 [0,22] 且相机未明确给出倍数时，面板显示 2026-12-14 实验电脑 NIS 档位表的候选值，标注待核实，不写入照片或录像倍数。`gain_table` 逐档给出 `nis_candidate` 和 `nis_match`，`gain_table_matches_nis` 为 true 表示全部一致，false 表示至少一档不符，null 表示信息不足或范围不适用。

`--check` 在连接时列出 controller、ImageStream、Exposure、Levels 和 Effects 的属性名（`sdk_properties`），只读探查名称含 contrast、lut、tone、gamma、curve 或名称恰为 Transform 的参数（`contrast_candidates`）。子串匹配可能包含 Resolution 等无关项。只有明确的 Contrast 或 ContrastMode 显示文字才作为 `contrast` 写入录像事件及诊断 TIFF，无法确认时为 null。LDA 不设置 Contrast。

`probe_params` 按路径记录 ImageStream.Transform、Exposure.DetailedGain、Exposure.DetailedTime 和 Levels、Effects 下可能是参数的子属性。每项包含 DisplayString、RawValue，枚举可读时给出 EnumSet.Count 和 EnumSet.items（每项为显示文字、原始值组成的二元组）。枚举为空或读取失败时尝试读取 Range 上下限。失败保留 error 或对应的 *_error，COM 枚举错误保留错误码和文字。缺失读数为 null。增益表每行另有 DetailedGain、DetailedTime 两项，记录该档的显示文字和原始值。这些探查不写参数，Transform 与 NIS Contrast 的对应关系、详细增益单位和详细曝光含义均待真机核对。

### 连接计时

主进程在收到首个有效帧的通知、连接失败或未出帧即停止时写一行 `Camera connect_timing (ms)`。诊断命令也将 `connect_timing` 写到 summary.json。所有时长来自单调时钟，单位为毫秒，未执行或未收到回报的步骤可能缺失。

- `total` 从 CameraFeed.start 接受请求（命令行从 connect 开始）到主进程收到结果，含线程调度和通信。依次看 `request_to_connect`、`guard`（其中 `nis_check` 为历次 NIS 检查合计，其余包括 DsU2 检查和处理）、`process_start`（含共享内存准备）、`worker_ready`（启动后等子进程就绪）、`ready_to_connected` 和 `connected_to_start`。最后一项在 --check 中包含拍照和可选的增益遍历。
- 子进程就绪前记录 `worker_init`、`comtypes_import`、`get_module`。连接阶段记录 `backend_connect`、`create_object`、`select_device`、`device_connect`、`pump_after_connect`（保留原 0.5 s）、`format_resolution`、`attach_events` 和 `read_info`。这些细分时间与主进程等待重叠，不能重复相加。仿真跳过 SDK 步骤。
- `start_live` 是启动调用耗时，`first_frame_wait` 是调用返回至首个有效帧回调入口的等待。同步出帧记 0。总耗时还包括首帧读出、发布及主进程接收通知的延迟。

默认目录为 `direct_camera_check/<时间>/`，请勿提交诊断输出。检查以下文件。

- `log.txt` 与 `summary.json` 记录参数回读、统计、错误及清理结果。检查 `live.frames`、`fps`、`invalid`、跳号次数 `gaps` 和估算缺帧数 `missing`。无效帧可能同时表现为跳号。帧率用首尾有效帧之间的间隔计算。
- 顶层 `event_errors` 为本次连接的事件回调异常次数，`first_event_error` 保存首次异常的完整堆栈，无异常时为空字符串。取事件首个非布尔整数。`live.first_frame_numbers` 记录前五次事件的帧号，实机起点和连续性尚未确认。缺少整数仍读帧，按事件序号代替，`frame_number_source` 从 event 改为 counter，整段 `gaps` 和 `missing` 为 null（不适用）。
- `live.invalid_reasons` 中的 `frame_number_minus_one`（跳过读取）、`read_error`、`short_buffer` 计入 invalid，`no_integer_argument` 仅统计回退次数。`first_invalid_reason` 记录首次无效原因。有效帧为零或 invalid / (frames + invalid) 超过 10% 时检查失败。读取或发布图像失败会终止 Live。
- `intervals.csv` 按有效帧记录帧号、主机单调时钟纳秒、相邻间隔和读取耗时（毫秒，含字节还原，仿真时含生成耗时）。诊断在子进程保存每帧统计至停流，长时间运行会增加内存占用。到达间隔可显著抖动，时间戳不能直接作为曝光时刻。保留帧号便于后续推算。
- `Y8.tiff` 和 `Y16.tiff` 来自两次独立快照。TIFF 的 ImageDescription 保存拍摄前最近一次回读的曝光原文、原始值与毫秒值，以及与录像一致的增益字段。Y16 保留原值，DS-Qi1Mc 实测有效 12 位在高位。失败时可能仅有部分文件。

## 数据流与生命周期

`lda/hardware/cameras/direct_camera/` 中的 `client.py` 在主进程管理子进程和共享内存。用 `if __name__ == "__main__"` 保护启动代码。控制调用同步等待，应放在界面线程之外，始终在 finally 中调用 `release()`。`protocol.py` 定义带编号和超时的命令、回复、状态、错误和心跳。默认每条命令限时 20 秒，空闲时心跳中断超过 3 秒判定卡死。错误通过异常、`state` 和 `last_error` 报告。

`worker.py` 用 spawn 启动，子进程检查 64 位与 UTF-8 模式。仅 `nikon_backend.py` 延迟加载 comtypes，在子进程主线程建立 STA，循环短时泵送消息，连接后和断开前后也泵送。类型库依次全部加载成功才写完成标记。缺标记时仅清理当前虚拟环境 comtypes/gen 内的生成模块和子目录。设备按地址跳过 DEMO，找不到实体设备就报错。改参数在锁内执行，Live 全程持锁，退出依次停流、解锁、恢复格式与分辨率、断开。`simulated_backend.py` 不访问设备或系统进程，按曝光加 60 ms 生成带帧号的移动亮斑。

`start_live()` 后，新图事件记录帧号与到达时间，跳过 -1，读取 Y8 字节并去掉尾部附加信息。`frames.py` 将像素和元数据写入三个轮换的 1280×1024 槽。每槽独立加锁，`latest_frame()` 按序号取最新可读槽，返回含独立 NumPy 副本的 Frame，尚无帧时返回 None。慢速显示可以跳过旧帧。诊断接口 `snapshot(bits)` 通过管道回复，直播期间调用会暂停、拍摄、恢复 Y8 直播，帧序列可能中断。

### 大窗口与清晰度

从 4.2.0-alpha.10 起，**Microscope view – LDA** 是独立窗口，默认置顶。最小化主窗口不影响它。Win+D 收起两者后，可从任务栏或 Alt+Tab 单独找回。LDA 有焦点时按 F8 打开或叫回大窗口，已在大窗口操作时按 F8 则关闭。退出确认框出现时置顶暂时取消，取消退出后恢复原选择。确认退出会一并关闭大窗口。

大窗口共用面板唯一的 CameraFeed、30 ms 检查周期和最新完整 QImage。显示时立即检查最新帧，面板暂停小图绘制，继续计数和按原区域录像。只有新帧才换图，帧龄按主机单调时钟更新。关闭时取消画面和电流图订阅，恢复小图。打开和关闭都不发起相机连接或断开。

子进程在写入共享槽前对 Y8 横纵每隔 4 像素取样，计算内部像素四邻域离散 Laplacian 的均方 E。清晰度为 E / (E + 32)，32 为控制显示灵敏度的经验常数。槽的扩展帧头按槽号放在原三槽区末尾，每槽一个小端 float32，与像素共用槽锁。原帧头、步长和像素偏移保持不变，旧读取端可忽略扩展。Frame.sharpness 默认 0，主进程直接显示数值和条形指示，不重复计算。

LDA 不控制调焦机构。固定视野、曝光和增益，手动转动旋钮寻找局部峰值。噪声、纹理和照明变化都会影响这个相对指标，不宜跨视野比较。

## 服务进程保护

SDK 会另起占用相机的 DsU2.exe。强制结束 Python 子进程后服务仍可能存在。`guard.py` 在连接前检查进程名（忽略大小写，完整匹配 `^nis_[a-z0-9]+\.exe$`）及标题包含 NIS-Elements 的可见窗口，任一命中即拒绝。NisSrv.exe、nisds.exe、nisvcloc.exe 不匹配。检查只反映当时状态。

- 独立诊断将连接前已有的 DsU2.exe PID 记为 baseline，只报告。面板另有上述确认流程。
- 正常释放最多等 10 秒让新增服务自行退出。面板在连接成功时记录唯一新增的服务 PID，若当时已有 NIS 或出现多项新增服务则不认领。确认归属后只清理该 PID，之后新开的 NIS 不改变清理范围。结束前核实进程名。独立诊断在 NIS 运行时保留服务。
- 卡死时强制结束子进程，立即清理新增服务，即使 NIS 已启动也执行。独立诊断以基线差集判断，不能区分期间由其他程序启动的同名服务。
- 查看 `cleanup` 的 baseline、terminated、retained 或 error。进程路径无法核实时不结束。主进程自身被强制结束时无法保证执行清理。

真机操作见[硬件验收](HARDWARE_VALIDATION.md)。
