# LDA 使用说明

**文档 1.4 · 2026-12-24**。适用于 Windows 采集和 Mac 仿真／报告复核。正式基线为 4.0.0，Voltage Cycling 大表格从 4.1.0-alpha.7 起提供，拖动排序和已存协议列表从 4.2.0-alpha.20 起提供。采集栏 Note 从 4.1.0-alpha.2 起提供，报告各版的导出入口见第 4 节。实验室采集配置按[硬件验收清单](HARDWARE_VALIDATION.md)核对。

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

**调整级别顺序（4.2.0-alpha.20 起，仅齿轮窗口的表格）。** 按住行号格左侧的六点手柄上下拖动，蓝线标出放下的位置，松开后电压和持续时间整行移动，波形预览随即更新。也可选中一格后点表格上方的 **↑ ↓**，或按 Alt+↑／Alt+↓，选中的格子跟着移动。正在输入的格子会先确认再移动。放回原位不算修改。卡片上的小表格不能拖动。

要保留多套循环，在齿轮窗口点 **Save protocol…** 并命名。当前表格、Cycles、输出通道、After cycle、录制开关和试验类型会立即写入本机协议库。名称不能为空、不能超过 60 个字符、首尾不能有空格，也不能与任何已存协议（包括 I–V 等其他类型，不分大小写）重名或对应同一个文件名。需要直接执行时，从顶部 **Run Protocol** 下拉菜单选择已保存的名称。跨电脑使用可在 **Protocols → Actions → Export…** 导出 JSON，再到另一台电脑的 **Protocols → Import…** 导入。

**管理已存的循环（4.2.0-alpha.20 起）。** 齿轮窗口左侧 **Saved protocols** 列出所有 Voltage Cycling 协议，每行显示级数、单周期时长和周期数。

| 操作 | 方法 |
|---|---|
| 载入 | 选中后点 **Load**、双击或按 Enter。单击只选中。当前表格有未保存的修改时会先询问，默认按钮是 Cancel。 |
| 改名 | F2 或铅笔按钮，在列表里直接改，Enter 确认、Esc 放弃。名称不合规时提示原因，输入框保持打开。只改大小写的改名不允许，请先改成别的名称。 |
| 复制 | Ctrl+D 或复制按钮，副本紧跟在原协议下面。 |
| 删除 | Delete 键或垃圾桶按钮，确认框默认 Cancel。删除后无法撤销，需要时先 Export 备份。删除当前已载入的协议时，表格内容保留，只是不再关联该协议。 |
| 排序 | 拖动，或用 **↑ ↓**、Alt+↑／Alt+↓。 |

标题旁的标签显示当前表格来自哪个协议，有未保存的修改时显示 “· edited”。点 **OK** 才把表格应用到卡片，列表中的改名、复制、删除和排序则立即写入协议库，与 OK／Cancel 无关。正在运行的循环不受这些操作影响：运行开始时程序已经取出一份独立副本。

无法读取的协议文件不出现在列表中。能读取但不是有效级别表的 Voltage Cycling 协议显示为灰色，不能载入，但可以删除。

列表顺序保存在协议库文件夹中的 `cycle-order.txt`，每行一个协议 `id`（协议 JSON 中已有的字段），用临时文件替换写入。文件中列出的协议按文件顺序排在前面，其余按原有顺序接在后面。已删除协议的行会被忽略。文件缺失或损坏时回到原有顺序，不报错。多个协议共用同一个 `id`（例如同一个文件导入两次）时，第 k 个该 `id` 的行对应原有顺序中第 k 个这样的协议。这个文件只影响本列表：协议 JSON 的字段不变，**Protocols** 页、**Run Protocol** 菜单仍按原来的顺序。旧版本程序会忽略这个文件。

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

### 导出到备份盘（4.2.0-alpha.18）

只有 Windows 能执行复制。其他平台可以查看实验和备份设置。仿真与硬件模式分别保存备份位置。

1. 打开 **Settings → Export**，点 **Add backup location…**，命名后选择两个已有的最终文件夹。**Experiment data goes to** 接收实验目录和归属于它的平铺 Pipette 目录，**Photos go to** 接收当前媒体目录中该实验的照片、视频和索引。例如选 `E:/Backup/Data` 和 `E:/Backup/Photos` 后，实验 20261218 通常会落在 `E:/Backup/Data/20261218` 和 `E:/Backup/Photos/20261218`。核对下方示例。勾选表示默认导出，保存时会写入盘符定位标记。**Remove** 只移除设置，保留盘上文件。
2. 从旧版升级后先核对换算出的两条路径，点 **Got it** 关闭提醒。无法自动换算的位置需要重新选两个不同的文件夹，否则会跳过。原设置保留供回退使用。回退期间改过备份位置的，升级后请在 **Settings → Export** 重新核对。
3. 停止 Monitoring，等录制、照片、视频和报告写完。打开 **Data → Export…**，按需要勾选实验和备份位置。默认勾选本机今天写过 TDMS 或媒体的实验。未连接或无法用标记识别的位置会跳过，接回盘后点 **Refresh**。先确认备份盘空间足够。
4. 若提示元数据损坏，请先修复并刷新，归属不明的顶层目录会被跳过。若曾更换媒体目录，当前目录以外的照片不会复制，请在 **Settings → Data & naming → Media folder** 临时选回原媒体根目录，分别导出并核对。跨盘的绝对路径仍指向源盘，改变数据和照片的相对位置也可能使副本里的链接失效。
5. 点 **Export**。LDA 先生成缺失的报告，更新早于最新 TDMS 的报告。只有媒体、尚无实验目录时只复制媒体。报告失败会指出实验并停止导出。生成报告时确认退出，当前报告可以完成，剩余报告和复制都不会启动。准备复制时只检查勾选实验的媒体链接，提醒显示在对应实验行，不会阻止复制。若备份中仍有同号 Pipette 的旧名子目录，确认提示后会继续，旧目录保留。平铺布局请手动检查旧名。
6. 依次向每个目标复制，每个实验先数据后照片。进度、同名文件的替换或跳过、取消均在 Windows 窗口操作。确认退出 LDA 后，本批仍可能继续，后续批次不会启动。等系统复制结束后再安全弹出备份盘。
7. 查看状态栏的完成位置、部分已完成批次及错误。中止后已复制文件会保留，检查备份后按需重导。LDA 不再检查剩余空间、断点续传、逐文件校验或写部分导出清单。移交或清理原件前请在接收电脑逐项核对实验、日志、TDMS、照片和视频，打开副本报告检查链接。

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
