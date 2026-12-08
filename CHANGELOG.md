# 更新记录（CHANGELOG）

- 版本号规则、发布步骤、回退方法见 [docs/VERSIONING.md](docs/VERSIONING.md)。
- 日期为美东时间。每个版本都有对应的 git 标签 `v<版本号>`。git 历史从 1.0.0-alpha.3 开始，alpha.1 和 alpha.2 只有文字记录。
- 每个版本的"验证情况"写明这一版实际测试过什么。用户已在实验室 Windows 电脑上运行 alpha.33。各版本的真机验收以对应版本记录为准。

## [4.1.0-alpha.10] — 2026-12-08

- 实验报告按 Pipette 汇总 I–V 电阻、标记击穿和 EP 1 nA 阈值，可从估计值定位到录制。
- 实验与处理事件栏随正文定位。连续 Motor Z 更新折叠显示，支持展开查看完整位移序列。

## [4.1.0-alpha.9] — 2026-12-07

- Voltage Cycling 编辑器可将当前草稿按名称保存到协议库，保存每级电压和时长、循环次数、输出通道、结束行为和录制设置。已保存的循环可载回编辑器，或在 Run Protocol 下拉菜单中运行。

## [4.1.0-alpha.8] — 2026-12-07

- 重排 Voltage Cycling 大表格编辑器。表格上方可增删或粘贴 Level，下方按当前草稿预览一个周期的命令波形。初始窗口高度随序列长度和可用屏幕空间调整。

## [4.1.0-alpha.7] — 2026-12-07

- Voltage Cycling 齿轮设置中可放大编辑 Level 和 Duration，支持从电子表格粘贴多行。OK 更新当前循环，Set as default 同时保存为启动默认值。

## [4.1.0-alpha.6] — 2026-12-07

- 共享时钟下，AI 越过已提交的 AO 样本范围时，保留最后一块实测输入，标记 TDMS 的命令缺失区间，终止采集并尝试静态安全输出。
- 停止 Monitoring 后，上一会话的采集线程须完成任务释放与安全输出写入，才能重启。Disarm 事件记录安全输出请求，静态写入结果另记入程序日志。
- 状态栏使用采集线程缓存的缓冲区读数。AO 低余量告警写入日志。界面心跳延迟约 2 秒时，在同一日志目录的 `lda-日期-hang-进程号.log` 中记录 Python 线程堆栈及采集、输出和写盘进度。
- 验证范围为模拟采集、故障注入与 TDMS 回读。PCI-6281 实机验证待完成。

## [4.1.0-alpha.5] — 2026-12-05

- 实验报告顶部可选择中文或 English。页面记住语言偏好，切换时保留筛选、初筛标记和各项备注，并按所选语言显示新到的处理记录。
- Mac 本地报告在 NPA3 入口旁提供连接器设置说明。

## [4.1.0-alpha.4] — 2026-12-05

- Data 页的 Export experiment report 导出交互式实验报告 1.0。报告、现场事件和协议运行日志集中在本实验的 Reports 目录；导出旧实验时迁入已有日志。
- 版面、处理记录排序、备注保存位置和 Windows 操作见 [实验报告 1.0](docs/EXPERIMENT_REPORT_1.0.md)。

## [4.1.0-alpha.3] — 2026-12-04

- Recording 文件列表移除重复的 Label 列，Note 紧跟文件名。双击 Note 编辑现场备注，双击文件名打开录制。

## [4.1.0-alpha.2] — 2026-12-04

- 采集栏在 Label 后增加独立 Note。录制时对应当前物理 TDMS，停录后对应本实验最近的文件。回车或离开输入框保存；开始编辑后即使录制切卷，草稿仍保存到原文件。
- Recording 页列出实验期间备注，可修改或清空指定文件的备注。每次改动追加到该 Pipette 的 `events.jsonl`，重新生成报告后在文件旁显示最新备注，时间线保留修订。该字段专用于采集现场。
- 验证：Mac 模拟分卷时输入、停录后补写、旧文件修订与清空、重启恢复、写盘失败和报告回读。1536 与 1920 宽布局通过对齐检查。自动测试 119 项通过、1 项跳过。

## [4.1.0-alpha.1] — 2026-12-04

- Data 页选择实验后可用 **Generate experiment report** 生成本地中文 HTML。报告读取已有的实验元数据、TDMS、操作与协议日志、PSD 分组和媒体索引，保存至该实验的 `Reports/experiment.html`。
- 验证：Mac 上从 35 份模拟 TDMS 生成报告，核对 70 个波形预览与全部文件和页内链接。新增的 3 项报告测试通过；已有套件 112 项通过、1 项跳过。

## [4.0.0] — 2026-12-04

- 正式名称改为 **LDA**。前三代使用 LabVIEW 开发，此次 Python / Qt 重写作为第四代的首个正式版发布。后续更新从 4.0.0 迭代。
- 窗口、About、启动日志和新录制的 TDMS 使用新名称。数据格式标识沿用 `LDA-Studio/1`，已有配置、协议和实验数据均可继续使用。
- 验证：模拟启动 4.0.0，分别用 alpha.37 和 4.0.0 录制 TDMS，并在 4.0.0 中读回。自动测试 112 项通过，1 项本地 UDP 测试受运行环境限制跳过。

## [1.0.0-alpha.37] — 2026-12-04

- Microscope 标题与底部 NIS 状态同步显示空闲、启动、预览、录像、暂停或预览出错。选择 NIS 目录和导入照片不会覆盖当前状态。目录路径可在 Devices 查看。
- 顶部 Run Protocol 的左右留白各增加 5 个逻辑像素，Run / Stop 使用同一宽度。
- Qt 模拟验证覆盖名为 WZ 的目录、录像期间导入照片、预览暂停与恢复，以及 1024、1536、1920 三种窗口宽度。NIS 真机效果待 Windows 采集机确认。

## [1.0.0-alpha.36] — 2026-12-04

- 顶部各操作块和 Experiment 至 Label 的五个字段按内容保持宽度。窗口加宽时只增加 Label 与最右侧 Stop all 之间的空白；窄窗口可横向滚动左侧控件。
- 导航栏和 Windows 程序图标改为三个高低不同的短促电流尖峰，中间带一小段平台。
- 修复 Metadata 页点击 Custom fields… 时的 Qt 信号异常。按钮和主菜单直接打开 Custom 页，元数据表单中正在编辑的值也会带入对话框。已通过模拟录制，从新生成的 TDMS 读回保存的自定义字段。
- Qt 模拟验证覆盖 1024、1536、1920 像素宽的窗口，Run 和 Stop 切换时宽度相同；已检查下拉箭头可独立打开菜单及 Windows 图标的九档尺寸。

## [1.0.0-alpha.35] — 2026-12-04

- 导航栏与 Windows 程序图标统一为蓝底单通道电流阶跃图形，包含一次短暂开放和一次具有两个电流水平的开放。
- 已用 Qt 离屏检查导航图标在 100%、125%、150%、200% 缩放下的渲染，并读取 Windows 图标的全部九档尺寸（16–256 像素）。Windows 任务栏的实际显示待现场确认。

## [1.0.0-alpha.34] — 2026-12-04

- Quick Control 点选跳转后高亮对应卡片。Panels → Reorder panels… 可以上下移动各卡并保存顺序，卡片标题取消拖动。
- 采集状态条的标题与空白处可触发该段当前可用的操作。Output 与 Zero 之间增加分隔线，Run Protocol 保留独立菜单箭头。
- Experiment 和 Label 加宽，顶栏五个字段按同一行对齐。Live / History / PSD 使用同一种按钮。设置入口统一为有齿轮廓图标。
- Manual Bias 设置新增命令历史窗口（1–600 秒，初始 60 秒）。OK 立即更新显示，Set as default 保存下次启动用的时长。
- Detection 新文件按“浓度、肽名、Label”排列。例：`0003-Detection 0.5 uM Alamethicin Inside Pipette-000.tdms`。文件夹与 TDMS 元数据保留原单位。

## [1.0.0-alpha.33] — 2026-12-04

- 采集控制条改为一个整体的分段控件：Inputs、Output、Zero、Protocol、Recording 共用外框和分隔线，状态只用底色区分（绿＝监测、橙＝已 Arm、蓝＝协议运行、红＝记录中）。Zero 并入输出段；Run Protocol 不再被截断。命名字段的标签简化为 Experiment / Pipette / Trial type / Trial / Label。
- 数字输入框去掉上下箭头，滚轮和方向键仍可步进。
- Measured Values 的数值与单位分两列对齐，空值统一显示 —，不再出现 −0.00。放大器 α / Filter 小条加底色，滤波显示为 "5 kHz"。
- Quick Control：波形预览只标最高、最低和 0，零线为虚线；Presets 改为按钮；EP 的上一级 / 下一级 / 重复移到底栏左侧；标签栏右侧的面板跳转按钮高亮当前看到的面板。
- 曲线上的事件标签加底色，"Recording started" 用红色，不再与曲线混在一起。
- Devices 页卡片按内容高度排列，放大器设置改为“名称 · 下拉 · 说明”三列。Data 页文件列表分两行显示文件名和详情，未打开文件时显示提示。
- Protocols 的 "Record with Protocol" 改为 "Save"，运行按钮显示 "Run + Save" / "Run (no file)"，与 Quick Control 一致。Recording 文件表头左对齐，去掉网格线。
- 只改界面，采集、命令输出和 TDMS 文件格式沿用 alpha.32。
- 验证情况：模拟采集 + Qt offscreen，1536×824 与 1920×1040、浅色与深色主题截图检查；pytest 结果见提交说明。未在 Windows 采集机或 PCI-6281 真机上运行。

## [1.0.0-alpha.32] — 2026-12-04

- 按设计图调整全局导航、实验状态条、读数、事件行和 Quick Control。手动偏置预览显示最近 60 秒按界面刷新采样的命令值。I–V 的起始保持和扫描方向、函数发生器的相位可在卡内编辑。
- 调整 Devices、Data、Protocols、Recording、Metadata、主菜单和 Settings 的布局与操作层级。NIS 原图导入、录像和文件命名沿用现有流程。
- 通过模拟模式检查 1536×824 和 1920×1040 窗口。Windows 采集机及 NIS 真机留待实测。

## [1.0.0-alpha.31] — 2026-12-04

- Data 页按 pipette 分组浏览实验文件，支持切换实验和过滤文件，状态栏显示已打开文件的采集版本。
- Recording 页在后台读取文件头，显示类型、标签、时长、大小和时间。定时记录显示进度。当前实验目录和其他旧文件可通过 Open file 打开。
- 此版沿用 alpha.30 的实验操作布局、硬件接口和 TDMS 格式。

## [1.0.0-alpha.30] — 2026-12-04

- 实验、设备和数据改为顶栏三页。实验页固定采集操作、命名字段和 Stop all，文件名可悬停查看。协议运行和停止使用同一位置。
- Quick Control 单行横滚，拖动标题可调整并保存排序。波形使用协议生成器的实际段参数。PSD 默认关闭，可并排或独立查看。
- NIS 原图列表、监听归档、实时预览和录像沿用现有接口。设备页集中原始端口、放大器读数换算、SICM 连接和相机设置。
- Data 页随当前 pipette 列出文件，后台读取波形，概览区可拖动。设置对话框增加命名预览和占位符插入。
- 主界面布局使用独立的 v2 保存键。采集、命令输出和 TDMS 文件格式沿用 alpha.29。验证范围为 Qt offscreen 与模拟采集。

## [1.0.0-alpha.29] — 开发版

- 实时和历史 PSD 图增加跟随鼠标的十字游标，显示实际频点和功率谱密度。

## [1.0.0-alpha.28] — 开发版

- PSD 主面板精简为实时谱图、通道和操作入口；噪声检查参数集中到弹窗，运行时可在主面板查看进度、停止检查。

## [1.0.0-alpha.27] — 开发版

- PSD 噪声检查可设置组数、逐组电压和有效时长。默认依次测 0、+150、−150 mV，每组 10 秒，另留可调的稳定时间。
- 同步保存原始 TDMS 和各组 PSD，可叠加上次同条件实验和指定基准，比较分频段 RMS。
- 实时 PSD 可切换 4096 / 16384 点，恒定信号和样本编号断点不再产生假谱。已用模拟采集验证默认三组和回零。

## [1.0.0-alpha.26] — 开发版

- 点击 Fit Y 立即刷新图形并恢复 Auto，纵轴继续跟随可见时间段的数据。

## [1.0.0-alpha.25] — 开发版

- Metadata 旁新增实时 PSD 标签页，可选采集输入通道，默认显示电流的 Welch 功率谱密度。

## [1.0.0-alpha.24] — 开发版

- 数据图工具栏增加 Fit Y，按当前时间窗口内的可见曲线调整一次纵轴并保持范围。

## [1.0.0-alpha.23] — 开发版

- Quick Control 每张卡片的选项可将当前参数保存为下次启动的默认值。

## [1.0.0-alpha.22] — 开发版

- Manual Bias 的返回命令成功后，Command voltage 同步显示返回值。

## [1.0.0-alpha.21] — 开发版

- Metadata 的 Amplifier 与其余五张卡片并排，按行显示各项只读参数。
- Quick Control 根据可用宽度排列卡片，对齐输出选择、录制选项和运行按钮。

## [1.0.0-alpha.20] — 开发版

- 将命令电压标为 Command voltage，区分原始 DAQ 输出和实测膜电压。

## [1.0.0-alpha.19] — 开发版

- Metadata 新增只读 Amplifier 卡片，参数来自 Hardware Configuration；TDMS 和 experiment.json 保存完整放大器配置。

## [1.0.0-alpha.18] — 开发版

- Experiment ID 信息栏改为单行，缩减上下留白。

## [1.0.0-alpha.17] — 开发版

- 为 Run Protocol 下拉箭头预留独立宽度，避免挤占按钮文字。

## [1.0.0-alpha.16] — 开发版

- 添加 LDA Studio 应用图标和 Windows 任务栏应用标识。

- 压低顶部工具栏，把采样率和显示窗口移到电压控制旁；刷新率通过 Acquisition → Refresh rates 调整。

## [1.0.0-alpha.15] — 开发版

- 整理顶部采集、协议和输出工具栏；刷新率与采样率并排显示。实验信息栏按字段分组并扩展 Trial label。

## [1.0.0-alpha.14] — 开发版

- Acquisition → Refresh rates 可直接切换 SICM 读取和 Measured Values 显示频率，勾选项显示当前设置。

## [1.0.0-alpha.13] — 开发版

- Measured Values 的 Z 读数下方显示时钟对齐状态、偏差、实测与目标采集频率和面板刷新率；SICM 菜单可直接打开刷新率设置。

## [1.0.0-alpha.12] — 开发版

- 联网 SICM 读数支持双机时钟校正；TDMS 保存源时间、偏移与半往返延迟。设置可选位置读取目标频率和 Measured Values 显示频率；两个 Z 的有效变化逐条写入 Event Log。

## [1.0.0-alpha.11] — 开发版

- Motor Z、Piezo Z 合入 Measured Values，Axopatch 增益与滤波移入 Metadata。
- SICM 读数端支持桌面快捷方式、可选登录启动、缓存参考 PNG 和自动定位 Motor Z 显示。

## [1.0.0-alpha.10] — 开发版

- SICM 面板支持按 IPv4 地址直接连接，重启时恢复上次连接方式。

## [1.0.0-alpha.9] — 开发版

- SICM 读数端可根据 Z Scanner 标题下方的数值文本定位 Piezo Z，支持 Unicode 负号。

## [1.0.0-alpha.8] — 开发版

- 采集端支持局域网发现 SICM 读数端、显示并记录 Motor Z 与 Piezo Z。

## [1.0.0-alpha.7] — 开发版

### XE Z Stage 记录
- 可连接 XE 读数程序持续更新的 trace.csv，在采集状态栏查看 Z 位置，并在每个 TDMS 文件中保存对应时段的读数和识别状态。Data Viewer 按实际读取时间显示位置点。

### 常用膜电压协议
- EP 面板新增 Step，可直接设置起点、终点、步长、每档时长及结束电压。Run Steps 将所有台阶作为一条连续协议输出。
- Protocol Library 增加 0 至 1000 mV 的连续 50 mV 阶梯，以及 0 至 500 / 1000 mV 的单次 Ramp。Ramp 到达终点后保持，点击 Return to 0 mV 才从当前设定电压扫回零。

### 连续定时分文件
- Recording 页新增 Timed series (no gaps)，按每个文件的时长和数量连续录制。分段依据采样点，手动电压、协议和事件标记可以跨文件边界，提前结束会保存最后一段。

### Pipette 与记录命名
- 新 Pipette 的目录名包含 Program、溶液浓度和组成、Lipid、Peptide 及其浓度。已有数据的 Pipette 继续写入同一目录。
- 每根 Pipette 的记录按四位流水号排序，各 Trial Type 分别从 000 计数。Trial Type 旁可填写文件标签，例如 `0000-IV bare-000.tdms`。AP、LT、DT 在文件名中分别展开为 Approach、Lift、Detection，Detection 附带当次的肽浓度。
- 日期旁的 Notes 已移除，实验和 Pipette 的备注仍在 Metadata 中编辑。

### 电压与显示
- 电压控制以目标膜电压（mV）输入。Hardware → Amplifier 提供 100 和 20 mV/V 两个后面板接口选项。启用自动换算时，保存配置即应用所选倍率。AI 电压监视器按自身增益换算。
- 右侧显示各启用端口的最新原始电压（V）。AO 显示写给采集卡的命令样本，AI 显示采集样本。实时图默认等高，可拖动图间分隔条调整。

### UI 修复
- 修复 Manual Bias 的 Apply 在 Arm 后底色透明、文字与卡片背景重合的问题。
- Monitor、Record、Arm 和 EP Step 按最长状态文本预留空间，随字体和 DPI 计算，不固定按钮像素宽度。AO 读数按配置的输出范围预留空间，避免电压变化推移相邻按钮。
- Quick Control 根据内容决定最小宽度，空间不足时滚动，避免 Run Current 等按钮文字被压缩。
- 主内容支持滚动访问；首次显示及恢复窗口时适配当前屏幕可用区域；横向分区不再允许拖动至完全折叠。
- 新增亮色／暗色主题的按钮几何、文字空间、小窗口、字体放大及模拟操作回归测试。Monitoring、Recording、Protocol 的独立逻辑未变；未进行真实硬件或 Windows 实机验证。

### 文档
- 代码上传到 GitHub 公开仓库 https://github.com/CurlyWANG/Membrane-Peptide-Data-Acquisition 。README 和 `docs/VERSIONING.md` §7、§9 改为新地址；下载不需要登录，原来关于登录和 token 的说明已删除。程序代码没有改动，版本号不变。

---

## [1.0.0-alpha.6] — 2026-12-02

从 GitHub 下载 ZIP 安装的程序，也能在数据文件里记录代码提交号。采集、输出、记录的行为没有变化。

### 新增
- 新增 `lda/_archive_info.txt`。GitHub 的 "Download ZIP"（以及 `git archive`）打包时，会自动把提交号和版本标签写进这个文件；ZIP 里没有 `.git` 文件夹时，程序就从这里读取提交号。
- 数据文件新增 `app_commit_source`，表示提交号的来源：`git checkout`（从 `.git` 读取）、`downloaded archive`（从下载的 ZIP 读取）或 `unknown`。
- Help → About 显示提交号的来源。
- `docs/VERSIONING.md` 增加从 GitHub 获取和更新程序的方法（git clone 或下载 ZIP），以及在共用电脑上的注意事项。

### 升级注意
- 用 ZIP 安装时，`app_commit_dirty` 为 `unknown`，因为程序无法判断下载后文件有没有被改过。要检测本地修改，请用 git clone 安装。

### 验证情况
- 自动测试 54 项通过（新增 2 项）。
- 在 Mac 上用 `git archive` 生成 ZIP（与 GitHub "Download ZIP" 使用同一机制），解压到没有 `.git` 的文件夹中运行，确认程序读到的提交号和版本标签与仓库一致。

---

## [1.0.0-alpha.5] — 2026-12-02

版本管理和数据可追溯性。采集、输出、记录的行为没有变化。

### 新增
- 项目纳入 git 版本管理，主分支为 `main`，每个发布版本打标签（如 `v1.0.0-alpha.5`）。alpha.3 和 alpha.4 已按当时安装的代码补录为历史提交。
- 每个 TDMS 文件的根属性新增：
  - `app_commit`：代码提交号（前 12 位）；
  - `app_commit_dirty`：记录时代码是否有未提交的修改（`no` / `yes` / `unknown`）；
  - `app_describe`：`git describe` 的结果，例如 `v1.0.0-alpha.5`。
  
  原有的 `app_version` 保留。由此可以从任何一个数据文件找回记录它的那份代码。
- 启动日志、窗口标题和 Help → About 显示版本号和提交号。
- 没有安装 git 的电脑上，只要 `.git` 文件夹随程序一起拷贝，也能读出提交号；此时"是否有修改"显示 `unknown`。
- `tests/test_version.py`：检查 `lda/__init__.py`、`pyproject.toml`、`CHANGELOG.md` 三处版本号一致，并检查数据文件写入了版本信息。
- `docs/VERSIONING.md`：版本号规则、发布流程、回退方法，以及如何把程序带到实验室电脑。
- `.gitignore`（排除 `.venv`、缓存和 TDMS 数据）和 `.gitattributes`（Windows 脚本保持 CRLF 行尾）。

### 修正
- `pyproject.toml` 的版本号一直停在 `1.0.0a1`，现改为 `1.0.0a5`，并由测试保证和程序版本一致。
- README 的标题和"已知限制"仍是 alpha.1 时的内容（例如写着相机功能未实现），已更新为当前状态。

### 升级注意
- 不需要迁移。旧文件没有 `app_commit` 等属性，Data Viewer 照常打开。

### 验证情况
- 自动测试 52 项通过（新增 5 项），在 Linux 和你的 Mac 上各运行一次。
- 在 Mac 上确认：数据文件写入的 `app_commit` 与仓库 HEAD 一致。

---

## [1.0.0-alpha.4] — 2026-12-02

修复代码审查（alpha.3）发现的安全和数据完整性问题。每一项都有回归测试，见 `tests/test_regressions.py`。

### 修正
- **输出安全：** 取消 Arm 后，所有输出一律回到安全值。此前协议的"结束电压"会覆盖安全值，实测取消 Arm 后输出停在 50 mV。
- **协议通道：** Protocol Builder 的加载、运行、保存使用同一个输出通道。协议指定的通道在当前硬件配置中不存在时，直接拒绝运行；从 Protocol Library 运行同样如此。此前会静默改用 AO0。
- **写盘线程：** 所有写盘路径都有异常保护，写入出错不会再让线程退出。出错的录制标记为 `error`、关闭文件并弹窗，之后的录制照常工作。此前线程退出后，录制状态仍显示进行中，之后的所有录制都会无声丢失。
- **通道换算：** 每个文件冻结开始录制时的通道换算参数。录制中改变 α/β 时，新的换算按样本号写入 `calibration_json`；读取和导出按段换算，不会改动之前的样本。此前写盘前修改换算会把旧数据算错（1000 pA 存成 100 pA）。
- **文件名规则：** 必须包含 `{n}`，查找空闲编号设有上限。此前规则不含 `{n}` 时程序会无限循环，界面卡死。
- **自动 EP Sweep：** 运行时使用冻结的序列副本，期间锁定参数和 Prev/Next；完成标记登记的是实际执行的那一项。此前运行中点 Next 会漏掉一项，完成标记也会出错。
- **相机文件夹导入：** 文件大小和修改时间连续 3 秒不变才导入；复制后核对大小；源文件之后变化会再导入一份新副本；导入失败会重试（最多 5 次）。此前可能导入写了一半的文件，而且不再更新。
- 退出程序时等待全部数据写完，取消了原来 5 秒的上限。
- 预录制回填不会超过录制的结束点。
- 修复"协议结束"与"手动接管录制"同时发生时的竞争问题。
- 起始样本号和起始时间随第一段数据写入文件，程序崩溃留下的文件也能在时间轴上定位。
- NI MAX 模拟设备产生的文件标记为模拟数据（`simulated = True`）。
- 停止后如果无法确认输出已回到安全值，会弹窗报警并写入事件记录。此前这种失败会被忽略。
- `run_windows.bat` 能识别从 Mac 拷来的 Python 环境，并自动重建。

### 改变的行为（升级注意）
- 协议运行中取消 Arm，会中止协议，输出回到安全值。
- 协议的输出通道在当前硬件配置中不存在时，会拒绝运行并提示，需要在 Protocol Builder 里重新选择通道。
- 设置里的文件名规则必须包含 `{n}`。旧设置中不合法的规则启动时会被忽略，恢复默认 `{trial}-{n:03d}`。
- 新文件多了 `calibration_json` 属性。旧版软件读取新文件时只会使用文件头里的换算参数。
- 自动 EP Sweep 运行期间，面板参数和 Prev/Next 不可操作。
- 退出程序时会等待数据写完，耗时可能比以前长。

### 验证情况
- 自动测试 47 项通过（新增 13 项），在 Linux 和你的 Mac 上各运行一次；用你现有的设置启动程序并开始监测，无报错。
- 第 2 项（取消 Arm）和第 5 项（文件名死循环）修复前在旧代码上复现过；其余回归测试是针对新代码写的，没有逐项在旧代码上确认会失败。

---

## [1.0.0-alpha.3] — 2026-12-02

按参考截图重建界面。核心引擎没有改动。

### 新增 / 改变
- **顶栏：** Monitor、Record、Stop（= Stop All）、Zero Output、Run Protocol（下拉列出已保存的协议）、Stop Protocol，AO 实时值和 Arm 按钮，采样率，显示窗口，以及监测、录制、协议三个状态指示。
- **左侧导航：** Experiment、Hardware、Protocols、Data Viewer、Settings。
- **会话栏：** Experiment ID、Pipette No.（加 1 即 New pipette）、Trial Type、Trial No.、Operator、Date、Notes。
- **波形区：** Live / History、缩放、框选、平移、双光标、Y Scale、通道显示开关。电压曲线为蓝色，电流曲线为紫色。
- **右侧：** Measured Values（附 α / β / Filter）、Statistics、Microscope（监视 NIS-Elements 保存文件夹，新图片复制到当前 pipette 的 images 文件夹并记录事件）、Event Log。
- **底部标签页：** Quick Control（Manual Bias、I–V Sweep、EP Step、Function Generator，可从 Panels 打开 Voltage Cycling）、Protocol Builder、Protocol Library、Recording、Metadata。
- 详细的状态栏、Settings 对话框；Data Viewer 嵌入主窗口。

### 已知问题
- 代码审查发现 13 项安全和数据完整性问题，全部在 alpha.4 中修复。

### 验证情况
- 34 项自动测试通过。
- 在你的 Mac 上用真实窗口实测：运行协议并录制时，界面延迟中位数 0.0 ms、最大 26 ms；采集线程最大间隔 13 ms；AO 缓冲余量保持 250 ms。

---

## [1.0.0-alpha.2] — 2026-12-01

修复 Mac 上监测时界面卡死。（源代码未保存在 git 中。）

### 问题与原因
- 在你的 M4 Max 上实测：单次绘制 41 ms，界面延迟中位数 127 ms、最大 532 ms，采集线程最长间隔 190 ms，接近 AO 缓冲余量（250 ms）。
- 原因是 1.2 / 1.6 px 线宽和虚线画笔在 Retina 屏上走了 Qt 的慢速绘制路径。

### 修改
- 所有曲线改为 1 px 实线（cosmetic pen）；刷新率改为 20 FPS，并跳过没有新数据的帧；网格少画一层细刻度；环形缓冲区读取改为切片；频繁变化的文字不会再撑大侧栏。

### 改变的行为
- 命令电压曲线由灰色虚线改为灰色实线；Record 按钮不再显示计时，计时移到状态栏。

### 验证情况
- 修复后界面延迟中位数 0.2 ms、最大 47 ms；采集线程最大间隔 15 ms。

---

## [1.0.0-alpha.1] — 2026-12-01

第一个可运行版本。（源代码未保存在 git 中。）

### 新增
- 模块化核心：硬件后端、Acquisition / Output / Recording / Protocol 引擎、Workstation。
- Simulation 后端：膜电阻、串联电阻、电容、随机孔道、Bessel 滤波、噪声、饱和、可注入的 DAQ 错误。与真实硬件共用同一套引擎、界面和文件格式。
- NI-DAQmx 后端：设备扫描；AI 连续采集，AO 由 `ai/SampleClock` 驱动。尚未在硬件上运行。
- 可配置通道：物理端口、名称、角色、单位、换算、量程、接线方式、绘图行、颜色、显示/记录、输出限值和安全值，并做冲突校验。Axopatch 200B / 通用放大器配置。
- 监测与录制、协议相互独立；手动、定时、重复、随协议录制；预录制和后录制；录制归属规则；协议起止标记。
- 协议：Bias、I–V、EP Step（手动 / 自动）、Voltage Cycling、Function Generator、分段协议编辑器、协议库，每次运行保存参数快照。
- TDMS 流式写入（原始 DAQ 电压 + 实际输出的命令），`incomplete` / `completed` 状态，从不覆盖已有文件。
- 实验元数据、New pipette、按类型的文件编号、事件记录。
- 实时测量：电压、电流、RMS 噪声、峰峰值、ΔI、电阻、表观电导。
- 界面：可停靠面板、保留峰值的降采样显示、冻结 / 历史浏览、光标、事件标记、深浅主题；Data Viewer，按需读取并可导出 CSV。

### 验证情况
- 34 项自动测试通过，仅 Simulation 模式。
