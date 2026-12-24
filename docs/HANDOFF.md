# 项目状态与交接

## 当前状态（2026-12-24）

`main` 为 `4.2.0-alpha.20`，已推送，未打标签，实验室 Windows 尚未验证。用户 12-24 凌晨要求 Voltage Cycling 允许拖动调整顺序、管理已存项目，并要求推送后由用户在实验电脑上测试。改动：
- 齿轮窗口左侧新增 Saved protocols 列表，只列 kind=cycle，可载入、改名、复制、确认后删除、拖动排序；
- 级别表可拖动、可用 ↑ ↓ 或 Alt+↑/↓ 移动行；
- 列表顺序存在协议库文件夹的 `cycle-order.txt`，每行一个 id，旧版本看不到这个文件，协议 JSON 不变；
- 名称校验更严格（重名不分大小写、文件名冲突、Windows 保留名、60 字以内）。
设计由 Fable 5.2 出 A（左栏）和 B（弹出层）两版，PM 选 A；Astra 6.3 额度未恢复，缺稿未补。样图在主检出目录被忽略的 `.lda-home/alpha20-design/`，不入库。实现用 Claude Opus 5.5。验证：
- Gemini 4 Hydrogen 审查一轮、复审一轮；
- Fable 5.2 另开会话做仿真实测，179/181 通过，2 项失败同源（同 id 协议无提示），已修；
- 修复后 macOS 全量 2971 全部通过。
运行安全已核实：引擎开始时深拷贝协议，有测试证明运行中改界面或库不改变仿真输出。已知限制：
- 同一 id 的协议（导出后又导入）之间顺序不能改，列表底部会说明，需先复制；
- 主界面卡片上的小表不能拖动；
- 拖到表格边缘时，自动滚动要晃动鼠标才继续；
- 旧问题：手写协议 JSON 的 name 为数字时主窗口启动失败（alpha.20 之前就有，未处理）。
**未在 Windows 真机验证**：拖动手感、150% 缩放布局、列表真实鼠标拖放、改名时焦点切换。

保留的工作区：`brant`（常驻开发）、`telegraph-第一步`（第一步待实验室 D.5 接线验证，远端测试分支 telegraph-step1）。alpha.20 的设计、实现、审查、实测工作区在推送后移除，分支保留。之后从“等实验室验收”接。

alpha.19（已含在 main）只改报告页面：顶部电解液、脂质、肽、放大器四栏改按各 TDMS 的 metadata_json 统计（叠加 curation.json 的条件更正），只有 1 种照旧显示，多种显示“多个（N 种）”并指向 Pipette 总览，配制日期不同时不显示日期，没有可读 TDMS 才退回 experiment.json；Pipette 总览一栏改为“电阻 / 肽”，时间线在脂质后补肽；日期显示为 YYYY-MM-DD，浓度单位以文本内单位为准。隐藏的条件数据和 TDMS 不变。Claude 审查一轮加两轮复审后合并，未经 Hydrogen。合并后 macOS 全量 2932 通过、4 项失败：显微镜布局 `test_live_readout_geometry` 三个宽度（已知，合并前后配对重跑失败频率相同），以及 `test_video_encoder_runs_in_child_process_without_stalling_acquisition`（界面等待编码器实测 0.124 秒，门槛 0.1 秒，单独重跑 9 次全过；合并未涉及视频和采集代码，记为负载下偶发失败，原因未完全证实，门槛不放宽）。已知限制：新旧混合实验里旧格式文件不参与表头汇总；“1:100”会被补上单位、自由文本里 µ/μ 混用算作两种，两项并入界面批次。同批推送新应用图标（db9102d，Hydrogen 审查通过），**Windows 任务栏、窗口和安装包里的图标未验证**；标准 wheel 构建因 lda 与 legacy 两个顶层包失败，图标改动前已存在，未处理。

alpha.18 = B1（新实验从 P01 开始；Pipette 文件夹首次录制才建，之前的事件暂存后补写；Metadata changed 加完整 fields；Qt 消息和 Python warnings 走日志队列；缺口换算统一到查看器、CSV 和报告；录后更正 metadata 改变后缀时数据目录和 Reports/Logs 同名目录一起改名，文件名不变，失败可按原请求重试）+ B2（导出先更新报告再调用 Windows 系统复制窗口；每个备份位置填数据、照片两个最终文件夹，新设置键 `data/export_targets2_sim|real`，旧键只读保留供回退；停用 lda-export/1）。两部分各经 Claude 审查两轮加修订，未经 Hydrogen；合并后 macOS 全量 2910 通过、1 项显微镜布局用例失败（单独复跑通过）。**alpha.18 进实验室前须 Director 确认 Notebook 的录制主键兼容版本已装好；已导入 Notebook 的实验先不要改 metadata。**已知限制：平铺布局下 Pipette 目录改名不触发旧名提示；Windows 复制的跳过、窗口归属和长路径行为留待真机确认。

alpha.17（已含在 main）：Claude 审查一轮加修订，未经 Hydrogen。来由：12-18 实验三次采集停止（三次都未在录）为 AO 欠载，日志显示 gen2 垃圾回收停顿从约 56 ms 涨到约 300 ms，超过 250 ms 输出提前量；次因是录制文件表整表重建。已确认的一个增长源是 SICM 位置观测的 StageBuffer 保留全部历史，alpha.17 每 512 行压缩已处理部分，录制文件表改为增量刷新，开始 Monitoring 失败写完整异常，并加停采后对象类型统计（Object census）和 Resource usage 的 allocated_blocks。审查实测该源只解释实验室增长的约五分之一，可能还有其他来源，靠新日志定位。临时缓解：Output lead time 改 1000 ms，由用户决定。待实验室按 [alpha17-long-run](HARDWARE_VALIDATION.md#alpha17-long-run) 长时运行后发回日志。用户 12-19 报告一次约 35,800 秒（近 10 小时）运行没有报错、没有开相机；用户说用的是 alpha.18，Director 台账记为 alpha.17，**版本待用户核对**，日志未取回，不算验收通过。

alpha.16（相机断帧诊断日志，见开发待办相机一条）待 Hydrogen 补审。alpha.15：alpha.15 把日志改为文件、控制台两路队列写出，控制台进入“选择”状态时不再挡住采集和界面线程，经 Gemini 4 Hydrogen 与 Claude 两轮审查后合并，只做 macOS 验证。已知限制：强杀、关闭控制台或原生崩溃时队尾几条运行日志可能丢失（hang 文件不受影响）；Qt 消息和 Python warnings 已在 alpha.18 改走日志队列；在持有控制台锁时同一线程重入写日志（析构函数、信号处理器里写日志）会死锁，目前 lda 内没有这类写法，今后不要在 gc 回调、析构或信号处理器里直接写日志。

alpha.14 修复读取器在写入缺口后的增益换算，经 Gemini 4 Hydrogen 与 Claude 审查后合并，只做 macOS 合成数据验证；采集、TDMS 和报告结构不变。最近正式版为 `4.0.0`。逐版验证见 [CHANGELOG](../CHANGELOG.md)，历史审查进度见[未解决项](#2026-12-08-代码审查未解决项)。

`4.2.0-alpha.10` 加入显微镜独立窗口、F8 叫回和诊断日志，经 Gemini 4 Hydrogen 与 Claude 两轮审查后合并，待实验室按 [HARDWARE_VALIDATION](HARDWARE_VALIDATION.md) 的 alpha.10 一节验收。采集循环只增加第二次 AO 补写计时和日志字段，未更改数据格式。

审查抓到非界面线程回收 pyqtgraph 无父菜单时，Qt 信号锁和 Python GIL 互相等待。退出或重建绘图时，界面线程先禁用菜单、断开引用并销毁两个原生菜单，再删除旧控件。只有退出时主动收集循环引用，Monitoring 中重建不主动回收。退出时先隐藏大窗口并阻止重新打开，再释放相机，最后销毁大窗口。测试夹具逐例销毁两窗，避免累计部件后重套样式表时崩溃。重复验证见 [CHANGELOG](../CHANGELOG.md)。测试能验证旧菜单没有残留，无法证明低概率的锁互等今后绝不会发生。

常驻开发工作区“LDA·开发”的分支为 `CurlyWANG/brant`。

`4.2.0-alpha.11` 的多目标导出已被 alpha.18 取代，[lda-export/1](DATA_FORMAT.md#lda-export1) 停用，旧备份里的 `.lda-export/` 保留不动。

`4.2.0-alpha.12` 实现显微镜分层顶栏、满宽 Note、实时数字定宽和分频刷新，并修复退出等待期间相机重连、数据查看器切换文件或通道时遗留菜单的问题。经 Gemini 4 Hydrogen 与 Claude 三轮审查后合并，只做 macOS 仿真，待实验室验收。收起状态读数字号固定为能放下最长读数的大小（Mac 上 12 像素），较小；如需更大，可改为收起时 Current 和 Resistance 上下排列，待用户决定。未改依赖、数据或配置格式。

`4.2.0-alpha.13` 新增 [报告条件块](EXPERIMENT_REPORT_1.0.md#recording-conditions)和 [Notebook 合成夹具](../tests/fixtures/report-conditions-v1/README.md)。报告识别值仍为 1.0，新块修订号 1.1。未改采集和 TDMS。经 Gemini 4 Hydrogen 与 Claude 两轮审查后合并，只做 macOS 仿真与合成数据，待实验室验收；Notebook 在“数据分栏”阶段把夹具复制到其 contracts/fixtures/lda-report-conditions-v1/ 并运行 report_notebook.mjs。已知限制：段数无上限（密集脉冲串可使报告达数 MB），无协议标记的长慢斜坡导出可能需数十秒。

## 等实验室验收

- alpha.20 更新后先用仿真（run_simulation.bat）打开 Quick Control → Voltage Cycling 齿轮窗口，试拖动级别、左侧列表的载入／改名／复制／删除／排序，重启后看顺序是否保留；真机使用前断开样品和电极。
- alpha.19 更新后打开一份有多次录制、条件不同的实验报告，核对顶部四栏、Pipette 总览“电阻 / 肽”和时间线的肽；顺便看 Windows 任务栏和窗口左上角是否为新图标。
- **开相机的长时间运行仍未测**：按 [alpha17-long-run](HARDWARE_VALIDATION.md#alpha17-long-run) 运行数小时，全程连接 Nikon 相机并保持 Live，中间录一小段视频并留意录像时界面是否卡顿，同时按 [alpha.16 相机诊断](HARDWARE_VALIDATION.md#alpha16-camera) 留意断帧，结束后发回整个日志文件夹。
- alpha.18（等 Director 确认 Notebook 兼容后再用）按[实验编号、事件、缺口和消息队列](HARDWARE_VALIDATION.md#alpha18-metadata)和[导出与 Windows 系统复制](HARDWARE_VALIDATION.md#alpha18-export)在 Windows 上用临时数据目录和合成实验验收；导出一节需两块测试盘。
- alpha.17 按[长时运行](HARDWARE_VALIDATION.md#alpha17-long-run)开 SICM 连续运行数小时，发回当天全部日志（Side panels → Open log folder 整个文件夹打包），看 gen2 停顿是否仍增长及 Object census 指向什么。
- alpha.15 按[日志队列](HARDWARE_VALIDATION.md#alpha15-logging)在 Windows 仿真模式下点黑色控制台进入“选择”，确认界面和采集继续、日志增长，Esc 恢复，正常退出末行为 exited normally；不需要硬件。实验电脑 12-18 实验已用 alpha.15（用户更正）；控制台“选择”检查仍按此节补做。
- alpha.14 按[缺口后增益换算](HARDWARE_VALIDATION.md#alpha14-calibration-gaps)筛查 018–020 及后续实验，与 NPA 对照切换点电流。
- alpha.13 按[报告条件](HARDWARE_VALIDATION.md#alpha13-report-conditions)核验 018–020、NPA 与旧版 Notebook 导入。

- alpha.12 按[相机界面](HARDWARE_VALIDATION.md#alpha12-camera)核对 Windows 字体和布局、真实相机长短曝光、长录像、退出和数据查看器。
- alpha.10 按[大窗口与诊断日志](HARDWARE_VALIDATION.md#alpha10-view)验证 Windows 置顶、模态框、快捷键、退出和 3 小时以上运行日志。
- alpha.9 按[AO 停止操作验收](HARDWARE_VALIDATION.md#ao-stop)核对末块停止、重新 Arm、安全值等待、停录和实测端口。
- alpha.7 在本机和远程桌面分别验证 Live 时单击照片、点菜单外、按 Esc 关闭菜单，检查焦点、键鼠响应、布局和离线照片显示。
- alpha.6 运行[相机诊断](DIRECT_CAMERA.md) `--check` 和 `--gain-table`，验证 NIS 接管、MP4 中断恢复和 1 小时 AO 连续运行。记录见[硬件验收清单](HARDWARE_VALIDATION.md)。
- 验收通过后再决定打 `v4.2.0` 标签和移除 NIS 窗口画面来源。

## 开发待办

- 顶栏日期输入框改日期选择，留到界面批次。
- 批量 UI 调整（攒批）：报告条件汇总“1:100”不补单位、µ/μ 混用归一；报告行显示原管号、离线状态颜色、membrane.method 等未指定字段的显示；`tabs.py` 的 `_show_folder` 会 mkdir 出空目录，单独处理。
- 已知、不处理：Quick Control 未显示过的面板跳转按钮没有父对象，每次销毁主窗口残留一个隐藏按钮（`lda/ui/panels/quick_control.py` 的 `add_jump_buttons`）。两家审查判断不属于退出时菜单互等的风险，只在退出时发生。
- 已知限制（报告波形缩略图，用户 12-23 决定保持现状、不另开任务）：每个通道按自身极值撑满高度，没有零线和量程，饱和不标出；未完成、截断或丢数据的文件不出缩略图。
- 已知限制：崩溃未写完（incomplete）的文件没有 `gaps_json`，崩溃前若有缺口且之后换过增益，LDA 与 NPA 都无法正确定位切换点，无法补救。
- 相机直连只出一帧就被帧看门狗断开（12-18，alpha.15；12-16 alpha.9 已有 3 次），开关一次 NIS 后正常。只读调查已报 Director：SDK 首帧后不再送帧，非进程崩溃或旧 DsU2 残留；连接前控制器分辨率为 640x480（断开时恢复原设置打印）。推测 A 控制器残留状态、B 自动曝光过长而看门狗按连接时曝光计时。用户补充 12-18 失败时画面正常且亮，之后自行断开，是 B 的反证（亮场下自动曝光不会拉到秒级）；方向按 A 准备。第一步诊断已作为 4.2.0-alpha.16 合并（只加日志不改行为：连接时原设置、断帧统计、后台日志经有界共享内存进主日志），Claude 两轮审查通过；按用户 12-18 决定未等 Hydrogen，**待 Hydrogen 补审**（额度 12-20 02:23 UTC 恢复）。待实验室按 [alpha.16 验收](HARDWARE_VALIDATION.md#alpha16-camera) 下次连相机后发回主日志；Windows 共享内存转发及其回退未在真机验证。第二步按 A 准备（连接时显式设已知状态，或首次超时在后台停开一次连续出图），等诊断日志确认后再开工。
- INBOX #15 的 TDMS 完整性工具需考虑旧版写失败后标记超出已确认命令范围的情况。仅检查 Command 是否含 NaN 无法排除该问题。

## 待用户决定

- 实验总表（跨项目）：A 已作为 alpha.13 合并。其余待开工：B 元数据结构（新实验 P01、fields、一键导出已在 alpha.18 完成，导出改用 Windows 系统复制，下文“不改用 Windows 系统复制”及 lda-export/2 作废；以下为原需求记录：新实验 Pipette 回到 01：顶栏改成不存在的实验编号时同一次更新把 Pipette 设为 01、计数清零，回到已有实验保持编号，用户 12-18 确认，只做此项、不改记事件建文件夹，测试须证明首条事件记在 P01 且无旧编号文件夹和事件记录、已有实验编号不变，验收文档加人工检查；membrane.method、lipid.solutions、Size 隐藏、“无”的约定；Metadata changed 事件另加完整字段数组 fields，不截断，description 保持原样，Notebook 12-17 要求；一键导出（12-18 真机反馈，评估见给 Director 的回复）：目标改为每个备份位置填“数据目的地 + 照片目的地”两个最终路径并迁移旧目标（lda-export/2），检查、复制、生成报告三阶段都有进度，报告类文件冲突时旧文件改名保留，其余冲突提示改成大白话，Targets 为空时写明“先勾选上面的实验”，“Report missing — generate or continue”改直白；不改用 Windows 系统复制；合计约 5–7 人日；动手前先出设置页和导出进度的示意图给 Director 看，一眼能懂、不带术语）；C 每个 IV 文件保存拟合结果（电阻、拟合质量）进事件日志并在录制列表常驻，不写 Pipette 电阻、不判断状态，事件需带录制自身的样本区间和开始时间；D LDA 便签（events.jsonl 新 note_kind，快捷键 Ctrl+Alt+J，应用内快捷键）。录制主键定为“实验编号 + Pipette 号 + 文件名编号”（12-19 改：更正 metadata 时 Pipette 文件夹会跟着改名，不再用文件夹全名），后备为 TDMS 根属性 created + start_sample；编号只在文件名里，新 TDMS 根属性写入 file_sequence 和 recording_id，放在 C（Director 默认决定，A 保持只读 TDMS）。B–D 改采集操作，等 12-18 实验日志（alpha.15，含 alpha.10 诊断）回来确认无新问题后开工。
- Axopatch telegraph：用户已定 Gain、Frequency 两路各自可选，13–19 人日，方案见 [AXOPATCH_TELEGRAPH_PLAN](AXOPATCH_TELEGRAPH_PLAN.md) 开头的最小改动版；1 秒内跳档超过 5 次按断线处理；下拉电阻待现场开路测试后由用户定。第一步已完成（分支 CurlyWANG/telegraph-第一步，5e61cec，两家两轮审查通过，未合进 main，已报 Director），第二步暂不开工，条件是第一步在实验室按方案 D.5 接线验证过（Director 通知）；12-18 已 rebase 到 main 2ff7305（562d6e6），全量 2905 项与关闭对照通过，经 Director 核对后推为远端测试分支 telegraph-step1，供用户在实验室模型电路上测接线（现场步骤存私有审计目录，不进仓库）；未合并 main，合并前再跟上 main 并重做对照。顺序：日志引出的修补 → B、C → telegraph 合并；实验室验收等 alpha.6–14 通过且 alpha.10 日志有结论。
- 日志可能挡住采集（12-18 卡顿日志）：控制台 StreamHandler 写入被挡（推断为控制台快速编辑选择状态）时，主线程持有日志锁，采集线程写日志会被卡住。建议用 QueueHandler/QueueListener 修补，约 1.5–2 人日，已作为 alpha.15 合并推送。

- RD-S-605 后续建议：写入前检查 Command 的 NaN，提供只读 TDMS 完整性检查工具，在 [DATA_FORMAT](DATA_FORMAT.md) 补充如何核查 NaN 与已标记缺失区间是否一致。
- 4.1.0-alpha.16 候选：`RecordingEngine.create` 在锁外建文件后发布会话前复查采集是否仍正常，避免 `main.py` 启动时总是覆盖 `current.json`，退役浏览器端 LDA Report 连接器。
- `curation.py` 解除对私有目录的依赖，设计待批。

## 2026-12-08 代码审查未解决项

[原始审查快照](CODE_REVIEW_2026-12-08_v4.1.0-alpha.11.md)中的 C 项按本分支合并后的状态列出。

- C-5　4.2.0-alpha.9 已修。仿真后端在 AO 余量为负时拒绝读写，采集线程在生成前检查已知欠载并统计两处补写前余量。NI 欠载表现待真机确认。
- C-6　NI 实际采样率、量程和终端模式未回读并记录，未修。
- C-7　输入饱和只在运行时提示，未写入 TDMS，未修。
- C-8　更改硬件配置后同步验证标志不会自动失效，未修。
- C-9　Windows 启动脚本仍用未锁定的依赖安装，未修。
- C-11　TDMS 数据段只 flush，关闭时才 fsync，未修。
- C-12　协议各段独立取整可丢掉短段并累积时长误差，未修。
- C-13　同一版本可对应多个行为不同的提交，版本与标签仍缺少自动校验，未修。
- C-14　Record 按钮最小宽度仍为 145，Linux 大字体下是否仍截断，未核实。

## 重要决策

| 日期 | 决策 | 依据 |
|---|---|---|
| 2026-12-13 | 开发在 Orca worktree 中进行，每个 worktree 独立 `.venv`（按锁定版本）和独立 `.lda-home/` 设置目录；Agent 不运行硬件模式、不接触真实实验数据。规则见 [AGENTS.md](../AGENTS.md)。 | 保护 `main`、本机真实设置、实验数据和实验室硬件 |
| 2026-12-08 | 先修数据正确性与真机中断问题，再加报告类新功能 | 代码审查第 7 节 |
