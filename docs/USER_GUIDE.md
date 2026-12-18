# LDA 使用说明

**文档 1.3 · 2026-12-17**。适用于 Windows 采集和 Mac 仿真／报告复核。正式基线为 4.0.0，Voltage Cycling 大表格从 4.1.0-alpha.7 起提供。采集栏 Note 从 4.1.0-alpha.2 起提供，报告各版的导出入口见第 4 节。实验室采集配置按[硬件验收清单](HARDWARE_VALIDATION.md)核对。

## 1. 安装和先跑一次仿真

1. 从[版本管理 §7](VERSIONING.md#7-在实验室-windows-电脑上安装和更新程序)取指定版本。Windows 双击 `run_simulation.bat`；Mac 双击 `run_mac.command`，或在项目目录运行 `bash run_mac.command`。首次启动安装 Python 依赖。新环境优先 Python 3.12。
2. 看 **Help → About** 中的版本、提交号和设置路径。Windows 真机需安装 NI-DAQmx，再用 `run_windows.bat`；它加载上次配置，不保证默认是模拟。
3. 模拟标注与真实实验分开。Settings 的数据目录要可写、空间充足；确认媒体归档路径也可写。默认数据根 `~/LDA-Data`，模拟在其 `Simulated` 子目录；已有的 LDA Studio 设置目录可能被复用。

## 2. 开始一个实验和一支 Pipette

1. **核对采集设备。** 停止 Monitoring，打开 **Devices → Hardware profile and channels…**。在 Device 核对实际设备和采样率（本实验室常用 50 kS/s），在 Inputs 核对 AI0、AI1 的接线、量程、终端方式和 Record 勾选项，在 Outputs 核对 AO0 的单位、允许范围及 Safe value。Amplifier 页的外部命令档位、读回增益、α、β 应与仪器一致。点击 **Check → Apply**。首次接线或更换档位后，用模型电路复核。[换算示例与验收](HARDWARE_VALIDATION.md)
2. **设置归档位置。** 在 **Experiment** 选实验名和 Pipette 编号，在下方 **Metadata** 填 Program、溶液、脂质及适用的肽条件，点 **Save metadata**。更换 Pipette 时更新编号和条件。若沿用同一支 Pipette 改换 Cell，则在 **Microscope** 更改 Cell。Cell 和 Pipette 分别标识膜位置与电极。
3. **核对下一份文件。** 选择 **Trial type**，在 **Label** 填简短条件，如 `bare`。默认命名、第一支 Pipette 的首次 IV 可见 `0000-IV bare-000.tdms`，模拟文件会带 `-SIM`。前四位是该 Pipette 的文件顺序，末三位是该试验类型的编号。采集条 **Next file** 可悬停看全名，Quick Control 也显示该面板将使用的名字。若两处试验类型不同，检查面板齿轮中的 **Save recordings as**。
4. **开始看输入。** 到 **Experiment** 点 **Monitor**（F5）。先看状态栏的设备、采样率和 Dropped，再看 Live 波形及 Measured Values。此时可在输出未 Arm 的状态下用 F9 录一段基线。

<a id="routine-run"></a>

## 3. 从基线观察到一次 I–V 或 EP 录制

第一次可在 Simulation 用独立实验名走一遍。以下 I–V 示例用 −50 至 +50 mV、单程 1 s 演示如何核对结果。真实样本使用本次实验已选定的协议。

1. **决定文件从哪里开始。** 想把协议前后的基线与协议一起保存在同一份 TDMS，就在 **Recording** 选 **Continuous (until stopped)**，按 F9 开始手动录制。只想为这次协议单独建文件，就保持 **Next file** 状态，勾选协议面板的 **Save**。Recording 中设定的 pre/post-record 会扩展协议文件的首尾。
2. **预览再运行。** 在 **Quick Control → I–V Sweep** 选择 AO 通道，填 Start、End，选择 Duration 或 Rate，核对方向、Hold start、Return 和预览。**Arm** 后点这张卡上的 **Run + Save**。若用 **EP Step / Sweep**，先辨认 Shape：Pulse 或 Ramp 在手动模式下用 **Run Current** 执行当前一级，Step 的 **Run Steps** 执行整段连续阶梯。核对起止值、Increment、每级 Duration 和返回值。顶部 **Run Protocol** 主按钮执行 Protocol Builder 中的内容，下拉菜单点击协议名会直接运行已保存的版本。
3. **确认发生了什么。** 运行时看顶部协议进度、录制文件名和 Live 图。协议结束后，Event Log 应出现 **Protocol completed**，中止则查 **Protocol aborted**。协议自建文件在录制区间结束后关闭；手动连续录制会继续，可再观察基线，然后按 F9 收尾。
4. **写现场备注。** 在采集条 **Note** 上方确认文件号，再输入观察并回车或移开焦点。录制中对应当前文件，录完后可指向本实验最后一份文件，即使已切换 Pipette 也要看清目标。要改指定的旧文件，在 **Recording** 列表双击其 Note 单元格。Label 决定文件名中的文字，Note 可以后补、修订或清空。
5. **核对原始记录。** 在 **Data** 左侧选该实验、Pipette 和文件，按下表检查。再做下一次录制前，确认 **Next file** 的编号与条件。如果要结束本次输出并继续观察，使用 F12。

| Data 中的位置 | 如何核对这次模拟 I–V 录制 |
|---|---|
| **Channels** 与波形 | 找到保存的 Raw 电压、电流和 Command。查看器会对有换算的通道显示物理单位。核对指令方向、返回值和可用的读回。 |
| **Markers** | 双击 `protocol_start` 或 `protocol_end` 定位。精确样本号在 Metadata 的 `markers_json` 中。对 50 kS/s、单程 1 s、无起始停留的 I–V，两者应相差 50,000 个样本。手动文件可以在两侧多出基线。 |
| **Metadata** 与文件状态 | 核对 `sample_rate`、`simulated`、`recording_owner`、`file_status`、`integrity`。正常完成的本例应为 `completed`、`ok`。出现异常时一并看 `issues`、`gaps_json` 和 `stop_reason`。 |

### 编辑较长的 Voltage Cycling 序列

打开 **Quick Control → Voltage Cycling** 卡片右上角的齿轮，可以拖大或最大化窗口。表格按执行顺序列出每一级的电压和持续时间（秒）。可直接改数值、增删行，也可在 Excel 复制两列数据（不含表头），选中起始行后点 **Paste levels**。粘贴会从该行起覆盖，超出表尾的行会自动追加。

从 4.1.0-alpha.8 起，顶部显示当前编辑序列的单周期时长。修改 Level 或 Duration 后，可在表格下方核对更新的单周期命令波形，再点 **OK**。

点 **OK** 将编辑结果应用到当前卡片并更新预览。点 **Set as default** 还会把这套设置保存到下次启动。点 **Cancel** 放弃本次编辑。

要保留多套循环，在齿轮窗口点 **Save protocol…** 并命名。当前表格、Cycles、输出通道、After cycle、录制开关和试验类型会立即写入本机协议库。下次在 **Load protocol…** 选名称即可预览、修改，点 **OK** 应用到卡片。需要直接执行时，从顶部 **Run Protocol** 下拉菜单选择已保存的名称。跨电脑使用可在 **Protocols → Actions → Export…** 导出 JSON，再到另一台电脑的 **Protocols → Import…** 导入。

<a id="stop-actions"></a>

### 选哪个停止动作

| 操作 | 电压／协议 | TDMS | Monitor |
|---|---|---|---|
| 顶部 **Zero** | 已 Arm 时向可手动控制的通道请求 0。协议占用的通道会提示冲突。Arm 状态保留。 | 按原方式录制 | 继续 |
| **Disarm**（再点 Output） | 解除 Arm，所有输出后续使用各自的 Safe value，正在输出的协议请求中止。 | 手动文件继续；协议自建文件按中止边界及配置的 post-record 收尾 | 继续 |
| **Stop Protocol** | 可截短时中止协议，保留 Arm。结尾取协议的 zero、previous 或 defined 设置；选择 hold 时，用户中止会转到安全值。 | 手动文件继续；协议自建文件按中止边界及 post-record 收尾 | 继续 |
| **停止录制**（F9） | 当前协议可以继续运行至结束 | 结束当前录制，取消后续重复录制 | 继续 |
| **Stop all**（F12） | 请求停协议和自动序列，解除 Arm，将后续 AO 样本设为各通道的 Safe value | 请求结束当前录制 | 继续 |
| **停止 Monitoring**（F5） | 有活动协议或文件时先询问确认；确认后解除 Arm、停止采集任务，并尝试静态写入安全值 | 收尾当前文件 | 停止 |

单独点击 **Stop Protocol** 时，如果最后一块已经生成并成功写入，协议会按原设置正常结束。**Disarm** 和 **Stop All** 优先，重新 Arm 不会恢复原协议。

驱动会提前接收输出，所以你看到波形仍在播放时，最后一块可能已经写入。若最后一块已经生成并最终写入成功，按 Disarm 或 Stop All 的时机会影响运行记录。这个时间窗很短，不能靠点击时刻判断，以运行日志为准。

- **LDA 还没记下这次协议的结束状态**时按（包括驱动刚刚确认写入、LDA 尚未提交该块的一瞬间），记为中止（`protocol_aborted`），运行日志写 **Aborted**。
- **LDA 已经记下结束状态、波形仍在播放**时按，保留正常结束（`protocol_end`），运行日志写 **Completed**。随后切回安全值时，单独记录一次输出变更（`output_change`）。

这两种情况下，监测正常继续时，完整波形都会播完，然后回到安全值。已排队的末尾可能还有一小段原结束值，安全值从下一可写块开始。更早按下、最后一块尚未生成时，波形可以提前截短。

Stop All 还会停止录制，文件中可能只有开始标记。结合运行日志、`stop_reason` 和 Command 核对。若文件在切换前已结束，就无法从该文件确定切换点。

重新 Arm 后，请等安全值提交完成再设值或启动新协议。出现 **Safe output pending** 时，手动设值、Zero 或新协议请求没有排队，需要稍后重试。同一通道在同一块生成前多次设值，文件只记录实际生效的最后一次。

需要核对物理端口时，按[硬件验收](HARDWARE_VALIDATION.md)测量。若停止监测时报 **Safe output not confirmed**，用仪表核对端口读数。

### 找回显微镜大窗口

从 4.2.0-alpha.10 起，使用 Direct camera 时可在 LDA 内按 **F8** 打开大窗口。它有自己的 Windows 任务栏按钮 **Microscope view – LDA**，默认置顶，点 **On top** 可切换。最小化主窗口不会收起它。如果被遮挡或最小化，从主窗口按 **F8** 叫回，也可用任务栏或 Alt+Tab。Win+D 后可先点主窗口任务栏按钮再按 F8。

在大窗口第二行选择 Cell、勾选是否包含 Pipette，再填写可选的 Note。右侧一直显示照片名预览，文件名过长时中间用省略号，悬停可查看全名。重名保存时会追加序号。小画面右栏的 **Note (optional)** 与这里同步，悬停也可查看照片名。窗口变窄时，采集和协议摘要移到第三行。

Live 首次测得帧率后每秒更新一次显示。画面左上帧号和帧龄约每秒更新四次，长曝光时下方有倒计时。手动调焦可看逐帧变化的清晰度条，数字约每 150 ms 更新。确认退出后 Live 禁用，请等相机释放和录像保存完成。取消退出仍可继续使用 Live。

大窗口在前面且有焦点时，**F8**、Esc、Close 或 × 都会关闭它，Live 和录像继续。主窗口确认退出时两窗一起关闭。出现确认或错误提示时，先处理提示再操作大窗口。

遇到卡顿或窗口被遮挡，记下时间，从 Side panels → Open log folder 取当天的 `lda-YYYYMMDD.log` 和对应的 hang 日志。运行日志记录窗口和屏幕变化、超过 50 ms 的第 2 代垃圾回收、启动时和每 10 分钟的资源用量。采集延迟行里 `read_ms` 是读数耗时，`refill_ms` 是第二次 AO 补写耗时。

### 可选外设

- **NIS（Windows）**：原生 NIS 开 Live，保持可见；LDA 的 NIS Live 是窗口预览，不是 SDK 直驱。用 NIS 原生 Auto 保存照片，配置独立的监看目录；LDA 的录像使用当前预览。详见[项目 README 的相机限制](../README.md#known-limitations-current-version)。
- **SICM（双 Windows）**：先启动并校对 XE 读数端，再连采集端；确认 Motor Z、Piezo Z 未失效或过期。配置及对时含义见[数据格式的 SICM 部分](DATA_FORMAT.md#两台-windows-电脑通过局域网同步alpha8)。

偶尔检查噪声可在 Live 旁打开 PSD。**Noise check… → Run noise check** 会按对话框中的电压分组运行并录制。

## 4. 实验后：报告、处理与归档

1. 确认录制完成。在 **Data** 打开正确实验和回看文件。4.1.0-alpha.4 起可点 **Export experiment report**，打开 `<实验>/Reports/<实验名称> Report.html`；alpha.5 起有中英文切换，需要重新导出旧 HTML。
2. 从 **Pipette 总览**进入本次使用的 Pipette，按 TDMS 全名找到刚才的录制，核对波形旁的现场 Note 与实验时间线。只运行、未保存的协议可查协议运行日志。现场日志在 `Reports/Logs/<Pipette>/`，分析结果在 `Reports/Processing/`。旧实验首次导出会迁移已有日志，建议先备份实验目录。[报告规范](EXPERIMENT_REPORT_1.0.md)
3. 到 Mac 处理时应保留完整实验目录及需要的独立媒体目录；仅复制 HTML 不等于归档。要从报告启动 NPA3，按[连接器首次设置](EXPERIMENT_REPORT_1.0.md#在-mac-上从报告打开-npa3)安装一次。Windows 可导出和看报告；这里不承诺 Windows 通过该入口运行 Mac 上的 NPA3。
4. 浏览器里的初筛标记、分析备注和结论不会自动随文件搬机；重要判断另保存在随实验备份的文档中。复制后抽查至少一份 TDMS、关联日志和一张媒体／一个处理结果。

### 一键导出到外接盘（4.2.0-alpha.11）

1. 在 **Settings → Data & naming → Export targets** 点 **Add…**，输入名称并选已有文件夹。选择时会在该目录写入识别标记。可添加多个目标，勾选表示默认导出。选中一行后可改名、用 **Browse…** 重选文件夹或 **Remove** 移除设置（保留盘上文件）。Simulation 与硬件分别保存，初始列表为空。
2. 看每行预览的 **Experiment** 和 **Photos** 完整路径。目标接收数据根与媒体根的共同上级**下面**的内容。例如源为 `X:/Experiment/课题` 和 `X:/Experiment/Data-Media`，希望在 Mac 看到 `/Volumes/T7/Experiment/课题/实验名` 和 `/Volumes/T7/Experiment/Data-Media/实验名`，就选 T7 上的 **Experiment 文件夹**。媒体根在数据根里面时同样去掉共同上级。同一文件只复制一次。两根跨盘时分别用根目录名，同名须先解决冲突，绝对链接无法随副本迁移。
3. 停止 Monitoring，等 TDMS、快照、录像和报告写完。点 **Data → Export…**。默认勾选按本机时区今天写过 TDMS 或媒体的实验（按文件最后修改时间，跨夜录制按写完日期），可多选或改选。报告缺失或比最新 TDMS 旧时，可点 **Generate missing / outdated reports** 先生成，也可跳过更新。单独生成报告仍沿用原有报告流程，包括迁移旧日志。
4. 确认目标后点 **Export**。如有提示，点提示旁的 **Open settings…** 直达该目标，或点 **Continue export** 只处理可执行的项目。盘符变化会按标记自动查找。没插盘、标记丢失或重复、空间不足（另留 1 GB）时跳过相应目标。重新插盘后点 **Refresh**。重选文件夹后仍保留这次勾选。只复制当前 Media folder 中该实验的媒体。若曾换过目录，按提示临时选回原媒体根并重新导出。原始 TDMS 和报告中的绝对路径仍指向源端。
5. 复制时可以写备注。**Cancel** 或退出保留已完成文件。看每个目标和实验的汇总，`complete` 表示本次计划内文件已复制校验或沿用上次校验结果，仍需查看链接警告。遇到冲突先保留并移开盘上改过的文件，再重试。复制时源文件变化或中途拔盘也要重试。增量导出不删除多余文件。目标盘上实验目录的 `.lda-export/latest.json` 记录最近一次成功写入的清单，拔盘时可能仍是旧记录。原件与副本只需登记一次，移交前仍须在接收电脑核对报告、照片和 TDMS。

**元数据损坏**　实验目录内的 Pipette 即使 `pipette.json` 损坏也会连同 TDMS 一起复制，并显示警告。扁平布局下，顶层文件夹的元数据损坏时可能无法确认实验归属。程序会跳过该目录，在可能受影响的扁平实验清单中列出 `skipped_folders` 并标为 `partial`。**跳过的文件夹不在副本中**。请修复源端元数据，刷新后重新导出。以前导出的文件会保留。

已手工复制的文件或时间戳偏移的副本，内容与源文件相同就记为 `unchanged`。目标时间戳偏移且源文件已更新时，程序会完整回读目标文件。只有 SHA-256 和大小仍匹配上次校验记录的旧副本才会被更新。若目标内容与新源文件、旧记录都不同，会报冲突。所有文件都冲突时结果为 `partial`。

单个源文件读失败、目标文件路径过长或目标子目录被同名文件占用时，清单会记录该文件失败，其他文件继续。可选择更短的目标路径或移开占用目录位置的文件后重试。目标盘写入或回读失败会停止该目标并继续下一盘。

**回读限制**　写入后即使已执行 fsync，普通回读仍可能读到 Windows 或 macOS 的系统缓存。校验通过只说明程序读回的字节一致，无法证明 USB 介质无误。拔插后直接再导一次也可能复用旧清单。实盘复核见[硬件验收第 6 步](HARDWARE_VALIDATION.md#alpha11-export)。

## 5. 常见问题

| 现象 | 先看什么 |
|---|---|
| 停留在 Armed、不出波形 | 核对 Monitor、状态提示、输出接线及 profile；用诊断／模型电路复核，不反复盲试或随意加大上限 |
| 有波形但没文件 | 手动 Record 或协议的录制开关；核对目录权限／容量及 Event Log |
| 电流或电压倍率不对 | 比对 Raw 和缩放，核对实际后板接口与 α／β、命令 mV/V，不用单位标签代替校准 |
| 旧文件显示 1 S/s 或时长异常 | 先查 TDMS 的 `sample_rate` 和通道 `wf_increment`。alpha.5 的查看器在两者缺失时会用 1 S/s；此时只按样本序号记录观察。见[时间轴与样本号](DATA_FORMAT.md#sample-time)。 |
| 报告少了文件或切换语言不出现 | 先看 Data 选中的实验及 About 版本；确认目标文件可读，再重导出 |
| Safari 打不开 NPA3 链接 | 在 Finder 打开一次已安装的 LDA Report.app；确认 NPA3 路径，回原报告重试 |
| 崩溃／数据异常 | 保留原文件，不覆盖；记下 About 版本、步骤、错误、日志、文件状态及采集配置 |

升级或回退用[版本管理](VERSIONING.md)，从明确标签启动后在 About 确认，不在实验途中更新。
