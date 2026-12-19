# LDA 实验报告 1.0

**定稿日期**　2026-12-05　　**首次实现**　LDA 4.1.0-alpha.4

这是一份实验对应一份的交互式 HTML 报告。版面依据审定的 Tube-015 样稿。实验结束后先在 Windows 导出，初筛时从 Pipette 总览入手，沿录制记录查看数据，最后回到顶部填写结论。报告中的数值和链接取自当前选择的实验。

## 一、导出与目录

在 LDA 的 **Data** 页选择实验，点击 **Export experiment report**。导出在后台完成，成功后用系统默认浏览器打开。无论当时工作台选中了哪个 Pipette，按钮都使用 Data 页选中的实验。默认文件名为完整实验名加空格和 `Report.html`，例如 `Nanolipid Tube-016 Report.html`。Data 页同时更新同目录的独立兼容入口 `experiment.html`，两个入口的 HTML 内容相同。已有书签或批注可继续使用原路径。Windows 文件名禁用字符沿用 LDA 的下划线替换规则。

```text
本次实验/
  experiment.json
  Pipette-01…/                 TDMS、pipette.json、PSD 等采集数据
  Pipette-02…/
  Reports/
    本次实验 Report.html       Data 页默认打开
    experiment.html           原路径兼容入口
    curation.json             可选，实验者确认的条件、来源与逐文件历史判读
    Logs/
      Pipette-01…/
        events.jsonl          现场事件和现场备注修订
        protocol_runs.jsonl   已登记的协议运行
      Pipette-02…/
    Processing/               首次从本报告联动处理后创建
      results.json            成功的处理保存和导出
      processing-events.json    载入和已应用的处理步骤
      results.js              供本地浏览器刷新读取
```

日志按实际 Pipette 目录名分开，所以不同 Pipette 下的同名 TDMS 仍可追溯。使用自定义平铺命名时，LDA 在数据根下为实验单设同名目录存放报告，采集数据沿用设置的路径。移动这类实验时，也要携带相邻的 Pipette 目录。

**旧实验升级。** 在新版中导出该实验时，原先散落在各 Pipette 目录中的两种 JSONL 原样移至各自的 `Reports/Logs/<Pipette>/legacy/<迁入批次>/`。保留原始字节、事件 ID 和文件名，已有的新日志继续追加。重复导出不会为同一份旧文件再造一个副本。导出前后，Recording 页和报告都会读取旧、新两处已有的现场备注。日志里的录制文件名和媒体相对路径始终按原 Pipette 数据目录解释。

## 二、版面与使用顺序

在报告顶部选择 **中文 / English** 可即时切换界面。浏览器在本地保存语言偏好。文件名、现场和分析备注、本次结论及原始实验记录保留录入语言，筛选和 Pipette 标记在切换时继续生效。已有 HTML 需从新版 LDA 重新导出一次才能显示语言选项。

| 区域 | 展示与交互 |
| --- | --- |
| 实验与结论 | 实验名、日期和有证据的时间范围与 NPA3 同行。结论下方依次列出四栏条件和八格统计，包括 Cells、可读时长和处理保存次数。 |
| Pipette 总览 | 每行一个 Pipette，包含关联的 Cell、Lipid Membrane 种类、分两行显示的电阻和肽、文件总数及 IV / EP / DT 计数。可选“待初筛”“优先回看”“保留”“可跳过”，并填写一句简述。 |
| 待核实 | 集中列出缺失、数据截断和历史记录冲突。可定位的问题有录制跳转链接。 |
| 记录与时间线 | 按 Pipette 展开录制行，显示时间、试验类型、文件名、波形、时长、大小、采样率和已有信息。筛选支持只看重点、IV、EP、检测、照片、待核实、有备注和已处理。逐文件重点取自该条录制的校订记录。Pipette 级建议在“实验条件与来源”中显示。按实际数据附上协议状态、PSD 分组清单和 CSV。 |
| 处理与分析 | 按原始数据文件分组。组按**首次保存结果的时间从早到晚**排列，组内按每次保存时间顺排。每个输出独立显示文件名、小字文件信息和分析备注；再次保存追加在原组末尾。 |
| 全部照片与录像 | 按 Cell 和 Pipette 分组，组内按拍摄时间排列。照片缩略图与录像首帧嵌入 HTML，离线可看。点击缩略图或文件名打开原文件。悬停时间可查看完整时间戳和来源。缺少原文件或无法生成预览时，卡片显示对应状态。 |
| 右栏 | 采集时间线可跳到对应录制；“实验事件”和“处理事件”分别显示。处理事件按实验当地日期分组，组内由新到旧。文件名或备注原文在前，载入、处理和保存分别用蓝灰、紫和绿色。正文和右栏移动同一份列表。窄屏将事件日志放到正文。 |

有现场或分析备注的录制用浅蓝底，有处理结果的录制用浅暖色，两者都有时叠加显示。电压使用蓝色，电流使用紫色。每个波形时间分段取极小值和极大值，以细轮廓和浅色填充显示；处理缩略图从**该次保存的结果**生成。各通道独立缩放，定量比较使用文件中的物理量。中止、损坏或缺少可读波形的文件保留记录并说明状态。

顶部电解液、脂质、肽、放大器四栏按各次 LDA TDMS 录制的 `metadata_json` 汇总。没有可读的 LDA TDMS 时沿用 `experiment.json` 和原有历史资料。`Reports/curation.json` 的条件校订仍按字段优先应用，逐管校订的肽优先显示在该管的总览和折叠标题中。每栏按显示文字去重，多种值显示“多个（N 种）”和总览链接。单一值且配制日期一致时显示日期，可识别的日期统一为 YYYY-MM-DD。浓度与单位间留空格。放大器栏仍列出所有不同的采样率。

I–V 的末阶跃电阻估计只在已校准的命令电压和电流通道、有效阶跃及无饱和等条件满足时显示。EP 有现场击穿标记时，按该标记所在的采集流样本号扣除本文件起始样本号，读取记录的电压通道值；其含义以接线与校准为准，不能自动视为真实跨膜电压。特殊 EP、IV 和 DT 可另行处理。Cell、膜种类或分析值缺少依据时显示空值。

### 历史实验与校订

旧 LabVIEW 录制支持直接放在 Pipette 内或其 `Data/` 内。无有效采样率时展示样本点数；有历史采样率时展示出处。无采集时刻的录制按序号保留。显微镜 OME 拍摄时间、TDMS 采集起点与文件修改时间分别标注。截断文件的时长和双通道波形使用共同可读区间。

011、015 和 016 的校订按实验全名和原 Pipette 目录匹配，本机的历史转录放在私有目录 `legacy/private/report-curation/`。正式 HTML 内嵌已用的校订；把它放入另一台电脑对应实验的 `Reports/` 后，重新导出会沿用。实验自己的 `Reports/curation.json` 可覆盖校订。以下字段示例适用于新的实验。已登记的历史判读与 NPA3 实际保存和输出分别计数。

```json
{
  "experiment": "Tube-020",
  "timezone": "America/New_York",
  "conditions": {"lipid": {"type": "DPhPC"}},
  "sources": {"实验者校订 · 2026-12-06": "../notes.pdf"},
  "reviewed_files": {"P1/Data/0001.tdms": {"highlight": true}}
}
```

从 Mac 与 Windows 交替导出时，随实验携带原来的 `Reports/`。导出器沿用报告中登记的 Notebook 实验根目录。首次在另一台机器从裸数据回填时，可在 `curation.json` 的 `notebook_root` 填入 Notebook 已登记的完整原路径。本机文件定位仍优先使用打开报告所在的实验目录。

## 三、备注与保存

| 内容 | 录入位置 | 保存范围 |
| --- | --- | --- |
| 实验期间备注 | 采集栏 Note 或 Recording 文件列表 | LDA 将修订追加到对应 Pipette 的现场事件日志。报告在文件旁显示最新文本，清空同样是一条修订。 |
| 分析备注 | 报告中原始录制或处理输出下的“备注” | 按原始文件或“保存事件 ID + 输出序号”独立记录。一个源文件的两次截取可以写不同判断。 |
| Pipette 标记、简述、本次结论 | 报告中的相应输入框 | 与分析备注一起作为当前浏览器的本地草稿自动保存。 |

同一路径重新导出保留原有字段键。首次使用新文件名时，在浏览器允许共享本地文件存储的条件下读取同目录旧 `experiment.html` 的草稿，并兼容 Tube-015 试稿的字段和命名空间。隔离本地文件存储的浏览器可打开同目录的 `experiment.html`，在原路径继续编辑。复制 HTML 到另一台电脑、换浏览器或清除浏览器数据时，这些浏览器草稿不会随实验文件迁移。页面顶部显示草稿保存状态。现场备注与处理事件则随实验目录保存。

## 四、两类事件和结果联动

直连 Snapshot 沿用照片索引和缩略图，时间取索引中的主机帧到达时间估计值。曝光和帧号见[事件与 TIFF 元数据](DATA_FORMAT.md#direct-camera-photos)。报告和 Notebook 导入格式不变。

**实验事件**按采集顺序排列。每条事件关联到对应的录制、照片或 Pipette。同一事件 ID 只显示一次。

展开 Pipette 总览下的「查看 I–V 电阻和 EP 击穿估计」，可按管查看裸管电阻、成膜后电阻、现场标记的 EP 击穿和自动估计的 1 nA 阈值。多次测量按采集顺序逐项保留，点击数值可跳到对应录制。裸管登记值单独标注，缺少膜状态依据的 I–V 可在「逐文件估计」中查看。历史校订表沿用原有列名和数值。

滚动录制或照片时，实验事件列表会定位到当前记录。切到处理事件可查看当前录制最近的处理。宽屏浏览处理结果时，侧栏会定位到对应的保存事件。可单独滚动侧栏查前后事件。连续 Motor Z 更新若属于同一录制或 Pipette、同一 Cell，且相邻更新间隔不超过 5 秒，会折叠为一行，显示起止时间、更新次数和可用的起止位置。点击可逐条查看。其他实验事件会将这段移动分开。

| 记录 | 报告如何显示 |
| --- | --- |
| Pipette 与膜 | 折叠标题在膜材料后列出该管用过的肽，保留管阻和击穿数据。总览的“电阻 / 肽”列上行只列电阻，下行列肽，缺项显示“—”。两处都按首次录制顺序用“、”分隔多种肽，录制时间缺失时按文件编号排序。Metadata 中的 Bare pipette resistance (MΩ) 对应登记的裸管电阻，早期管阻保留其原有含义。 |
| IV | 显示校准波形的线性拟合或末阶跃电阻。若录制前已有成膜标记，且 IV 结束前没有更换 Cell、Pipette 或标记破膜，报告可关联这次膜后电阻。 |
| EP | 现场标记的击穿电压取自对应采样点的电压监测通道。对符合条件的单向阶梯另列稳态电流绝对值首次超过 1 nA 时的指令电压或未达阈值。历史判读沿用来源中的名称。 |
| 换管、换 Cell 与位移 | 显示现场变更的时间、Motor Z 与 Piezo Z 的前后位置，以及记录到的电压变化。根据照片或录制推断的首次使用时刻附“推断”标记。 |
| 时间间隔 | 从上一段已知活动结束算到下一条记录，严格超过 30 分钟才显示。旧文件缺少采集时刻时显示“—”。 |

原始日志保留事件 ID、已有样本位置，以及未关联录制或中止的协议记录。

**处理事件**由数据处理程序通过报告连接器登记。打开数据、接受处理和成功保存是不同事件。处理与实验事件采用相同的 12 px 字号和行距。事件行优先显示文件名、输出名或备注原文。动作文字、圆点和分钟时间使用同一类别色；截取区间、滤波截止频率、输出时长和来源作为补充。悬停可查看完整时间与来源，键盘展开详情也能读取时间。输出关联原始来源；已登记前序事件、参数或直接输入时，展开“处理详情”即可追溯。没有登记的历史步骤保持未知。报告只嵌入小图和元数据，TDMS、H5、PSD CSV 和原媒体继续由文件链接访问。

Windows 采集机可直接导出、浏览和编辑报告。LDA 从 Data 页导出时在当前 Windows 用户下登记文件定位入口，点击处理区的文件名可让资源管理器选中该文件。

### 在 Mac 上从报告打开 NPA3

**每台 Mac 首次设置一次。** 解压 `LDA-Report-Mac-1.1.zip`，把 `LDA Report.app` 放进当前用户的“应用程序”文件夹（`~/Applications/`），在访达中双击打开一次。看到“连接器已就绪”后关闭提示。连接器使用 `~/Desktop/NPA3/main.py` 和 `~/Desktop/NPA3/venv/bin/python`，请将 NPA3 保留在这个位置。

**日常使用，包括重启之后。** 在 Mac 上复制或挂载整个实验目录，打开 `Reports/<实验名称> Report.html`，点击报告顶部的 **打开 NPA 处理数据**。如果 Safari 询问是否允许打开连接器，选择“允许”。正常关机、重启、退出 Safari 或切换到新实验后，都按这一步操作。连接器由 macOS 按需启动，无需加入开机启动项。

旧版 Mac 连接器只识别 `experiment.html`。使用新文件名或独立副本时，先用 1.1 版替换旧应用并打开一次。原位打开优先定位当前实验目录，单独复制的 HTML 使用报告登记的原目录。Notebook 内由 Notebook 管理数据卷连接与处理。NPA3 会定位到当前报告所属的实验。保存结果后，处理记录写入该实验的 `Reports/Processing/`。实验内的文件优先按相对路径定位。若数据在外置盘上，先连接数据盘。

| 遇到的情况 | 怎么处理 |
| --- | --- |
| Safari 提示 “the address is invalid” | 在访达中再打开一次已安装的 `LDA Report.app`，看到就绪提示后回到原报告重试。可以继续使用同一份 HTML。 |
| 换了 Mac，或删除了连接器 | 在该 Mac 上安装 NPA3 和报告连接器，按首次设置步骤打开连接器一次。已有 NPA3 时只需补装连接器。 |
| 移动或改名了桌面的 NPA3 文件夹 | 将文件夹恢复为 `~/Desktop/NPA3/`。如要长期使用新位置，需要更新连接器中的程序和 Python 环境路径。 |

## 五、验收场景

1. Windows 的 Data 页选择实验 B，导出后打开 B 的 `Reports/B Report.html`；另一个实验的日志和数据保持独立。
2. 含有旧日志的实验导出两次。旧文件移入对应 Pipette 的日志区，字节不变；事件、协议和备注均可回读，没有重复计数。
3. 同一 TDMS 分别保存两个 H5。两个结果出现在同一来源组，按时间顺排，各有波形、链接和备注。点击事件和结果可双向定位。
4. 在原浏览器填写结论、Pipette 标记和文件备注，重新导出到原路径，再次打开后验证草稿。实验期间的 Note 仍从事件日志读取。
5. 数据文件名带中文、空格、井号或与号时，检查报告内链接。媒体卷离线或某个文件损坏时，其余实验记录仍可查看。

回归测试可在临时目录或报告副本上运行。Python 测试覆盖 Data 按钮、两种旧 TDMS 目录、截断录制、媒体索引和重导出。

```sh
python -m pytest -q tests/test_experiment_report.py
```

浏览器测试读取一份正式报告，在临时实验内写入测试用的 NPA3 日志。设置 `PLAYWRIGHT_CORE` 为已安装的 Playwright Core 模块路径，`CHROMIUM` 为 Chromium 可执行文件。Notebook 测试使用指定版本的 Notebook 源码及其依赖，在临时资料库中先后导入旧、新报告。以下两个脚本均在 LDA 仓库根目录运行。

```sh
node tests/report_interactions.cjs "<实验名> Report.html"
node --experimental-strip-types tests/report_notebook.mjs "<Notebook>/app" "旧报告.html" "<实验名> Report.html"
```

<a id="recording-conditions"></a>

## 六、报告格式 1.0 的增补修订 1.1

LDA 4.2.0-alpha.13 起增加 `<script type="application/json" id="recording-conditions">`。这是 **1.0 格式的增补修订**。Notebook 的 `isFormalLdaReport` 和 LDA 的 `file_action.py` 按 `data-lda-report="1.0"` 识别正式报告，HTML 属性保持 "1.0"。新块内 `report_revision` 为 "1.1"。保留原六块和同内容的 `experiment.html`。读取方检查块是否存在及其 `format`，忽略未知字段。仅增加字段时不变更 format。缺少的值用 null，清单为空用 []。所有文字按 JSON 解码。metadata 里的 NaN、Infinity 和 −Infinity 输出为 null，键仍保留。

| 路径 | 含义 |
| --- | --- |
| format、report_revision、generated_by | `lda-report-conditions/1`、`1.1`、导出时的 LDA 版本 |
| experiment.id、metadata | 实验标识、原始 experiment.json 对象，不包含报告推断或校订 |
| pipettes[] | label、number、folder 分别为行标签、管号和目录名。experiment_id、metadata 来自 pipette.json 的 experiment_id、pipette |
| events[] | 各管 events.jsonl 按读取顺序、按现有 ID 规则去重，保留全部字段（包括 id、wall_time、sample_index、type、description、cell、previous_um、position_um 和扩展字段）。Metadata changed 的 fields 数组保留完整变更字段。未录制的管的事件在同一实验下次录制或下次写入已录制管的日志时先按原顺序写入，以较早者为准，原管号见 pipette。增加日志所在管的 pipette_label 和 recording_origin，后者按 recording 相对该管目录解析，没有关联时为 null。含现场文件备注，note_kind 为 analysis 的备注仍在 trace-seed |
| recordings[] | 每个录制行一项，见下表 |

| 录制字段 | 取值与使用 |
| --- | --- |
| origin、id、pipette、pipette_folder、filename | 报告内以 origin 为主键，即相对实验根的 POSIX 路径，对应行 data-origin。id、pipette 分别等于行 id、data-pip。另给管目录名和文件名 |
| file_sequence、key_status、created | 文件名起首至少四位连续数字转整数。同管目录中唯一为 ok，缺号为 missing，重号各项均为 duplicate。created 取 TDMS 根属性 |
| start_time、session_start_sample、session_end_sample | 根属性 start_time_estimate、start_sample、end_sample。后两者为监测会话坐标，结束点不含 |
| sample_rate、n_samples | 根属性采样率（S/s）、所选 Raw 通道共同可读行数，旧文件取所选通道共同长度 |
| trial、trial_label、protocol | 根属性 trial_type、trial_label、protocol_name。旧文件可取 15_Trial Type |
| simulated、app_version、schema、recording_mode、series_id、series_file、file_status、integrity | 同名 TDMS 根属性，app_version 为写文件时的版本 |
| source、metadata、recorded、legacy_header | tdms 的 metadata 是完整 metadata_json 对象，含 media、acquisition、amplifier、custom 等。recorded 按字母排序，对象组列 group.key，其余列顶层键，空字符串也列入。legacy-tdms 保留原报告提取的头字段。legacy-tdms 和 unreadable 的 metadata 为 null，recorded 为 [] |
| command_channel、command_range_mv、has_gaps | Command 通道名、全部有限指令的 [最小值, 最大值]（mV）、gaps_json 是否非空 |
| protocol_bounds、segments、iv_fit | 协议边界来源、覆盖文件的段清单、IV 结果，见下文 |

跨报告一律用实验编号（pipette.json 的 experiment_id）+ Pipette 号 + file_sequence 识别录制，不用文件夹名。检查 key_status，缺号或重号时用 created 加 session_start_sample，证据不足时保留歧义。同一次监测会话内，录制与 events[].sample_index 可按会话坐标排序。跨会话坐标会从 0 重新开始，只能按 start_time 和 wall_time 排序。条件以录制自己的 metadata 为准，更正 metadata 时文件夹名会跟着改，报告内的 origin 路径也会改变。各管下根据成功的 Folder renamed 事件列出更正时间和新旧名称。此前录制的 TDMS 内部和文件名仍记原条件。

### 电压段

每段有从 0 开始的 index、文件内存储行号的半开区间 [start_sample, end_sample)，连续覆盖 [0, n_samples)，与 NPA 的行号一致。duration_s 为行数除以采样率，无根采样率时可用所选通道一致的正 wf_increment，未知时为 null。缺口不插行。n_samples 为 0 时 segments 为 []，不产生空段。根采样率为非有限值时按未知处理，sample_rate 和 duration_s 均为 null。采样率未知时无法应用 20 ms 门槛，只要求平台至少 2 个样本，单样本平台按短段处理。

- basis 为 command 时，选 Command 组首个 role 为 Command（忽略大小写，缺省 Command）、单位 mV 的通道。按百万行分块读经 calibration_json 换算的物理值。连续非有限值为 unknown。有限值与本段首值相差不超过 0.01 mV 视为同一平台，容差用于吸收 DAQ 浮点误差。达到 2 个样本且至少 20 ms 为 hold，command_mv 取带符号中位数，舍入至 0.001 mV。相邻短平台合成 sweep，仅 sweep 给 min_mv、max_mv。其他类型的对应数值为 null。
- IV、EP 同 run_id 的 protocol_start 至 protocol_end 或 protocol_aborted 为 sweep，非有限区间仍保留 unknown，前后独立切段。protocol_bounds 为 markers 时，使用 file_sample，遇缺口扣除其前已缺失的行数。缺口按 [会话起点, 缺失数] 解释，核对区间顺序、重叠和已知会话跨度。定时分段录制中，起点等于根属性 end_sample 的尾部缺口在文件范围之外，保留 has_gaps，不从已存行数中再扣除。结束或中止标记指向不含端点的边界，恰在缺口起点时换算成缺口前的行数。其他落入缺口的标记不能换算。data_lost 文件末尾丢弃块内的标记超出已存数据范围，跳过后不影响此前各段的 markers_agree 判断。协议标记无法换算、坐标冲突或无成对标记时，尝试由连续有限 Command 的变化推断（detected）。两端有稳定基线时取中间变化区，单次阶跃保留两侧电平。无法确定时为 null。
- 仅对 4.2.0-alpha.9 起的非首段 hold 核对起点。依据为同通道 output_change 的 value，或 protocol_end、protocol_aborted 的 final_value。两者均为通道物理单位，在所选 Command 上为 mV，不再换算。协议标记未写通道时，可用同 run_id 的协议快照排除其他输出通道。布尔值不作为电压。换算行号在 [0, n_samples] 之外的标记直接忽略，不影响文件内其他边界的核对。此核对不移动边界。
- 旧格式或无 Command 时只给一段 unknown，basis 为 none，不从测量电压推断。unreadable 的 n_samples 为 null，segments 为 []。条件提取失败时保留已读到的根属性和文件身份，只将该条条件标记为 unreadable，原有页面照常显示。若已知 trial 为 IV，iv_fit 记录 failed 和 unreadable。

| markers_agree | 含义 |
| --- | --- |
| true | 找到可换算的标记，距段起点不超过 2 行，目标值与 command_mv 相差不超过 0.01 mV。其他标记无法换算不影响已找到的匹配 |
| false | 具备核对条件，但未找到同时满足行号和电压要求的标记 |
| null | 不适用（首段、非 hold、老版本或版本未知），或无法可靠核对（例如缺口表不可靠、相关标记落入缺口、坐标冲突或缺少通道标识且没有已确认的匹配） |

### IV 结果

只对 IV 给 iv_fit，沿用报告的电阻估计。status 为 ok 时 reason 为 null，resistance_ohm 以 Ω 计。method 为 linear 时 r2、points 和 v_min_mv、v_max_mv 来自去掉端点后实际参与拟合的窗口中位数。final_step 给末阶跃估计窗口的电压范围、delta_v_mv 和 delta_i_pa。无关字段为 null。status 为 failed 时仅用 reason 说明失败分支，如 gaps、missing current、current saturated 或 no command step in view。此块不判定裸管或成膜状态。

### 已知限制

分块读取限制了每次读取的样本数，段数没有上限。审查时的合成样例中，10 分钟、每 25 ms 切换一次的脉冲串产生约 2.4 万段，报告约 4.9 MB。无协议标记的长缓坡需要逐个平台按段首值判断，导出可能明显变慢。审查实测 10 分钟三角波约 6 秒，最坏的慢斜坡估计约 70 秒。后者是估算，不能视为耗时上限。

[合成报告与逐项说明](../tests/fixtures/report-conditions-v1/README.md)可供读取方回归。
