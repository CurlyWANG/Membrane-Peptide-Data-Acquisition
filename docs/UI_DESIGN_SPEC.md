# LDA 桌面 UI 设计规范

**文档 1.1 · 2026-12-05**。桌面基线为 LDA 4.1.0-alpha.5（`e1dab68`），沿用 4.0 的工作台布局。图中现场 Note 属于 4.1 预发布功能。HTML 版式见[实验报告 1.0](EXPERIMENT_REPORT_1.0.md)。

## 布局与信息层级

![Experiment 工作台。图中标注 1 至 8 对应下表。](images/experiment-simulation.png)

Mac 上以 Qt Simulation 运行的实际窗口，1536 × 824 逻辑像素。Demo-001 已完成并保存一次 I–V，F12 后仍在监测。图中顶部同时显示 **Next file** 和 **Note · Last 0000**，前者预告下一份文件，后者标明正在编辑的备注属于上一份。

| 图号 | 区域 | 实验人员在这里做什么 |
|---|---|---|
| 1 | 全局导航 | 在 Experiment、Devices、Data 之间切换。采集中换页后仍须看到运行状态并能 Stop all。 |
| 2 | 采集控制条 | 看输入是否在监测、输出是否 Armed、哪个协议正在运行、哪份文件正在写。Stop all 单独固定在最右。 |
| 3 | 实验与命名 | 从左至右确认 Experiment、Pipette、Trial type、Trial、Label、Note。长文件名在提示中显示全名。 |
| 4 | 波形 | 同一时间轴阅读电压、电流与协议事件。Live、History、Fit Y、通道开关和时间窗都在图旁。 |
| 5 | Measured Values | 读当前数值和单位，对照波形。Motor Z、Piezo Z 无有效观测时显示缺失状态。 |
| 6 | Microscope / Event Log | 上方核对 Cell 和显微镜画面，下方查操作及其发生顺序。二者共用右列。 |
| 7 | 下方操作区 | 在 Quick Control 调参和执行，在 Protocols 编辑或选择协议，在 Recording 看文件，在 Metadata 编辑实验条件。 |
| 8 | 全局状态栏 | 查设备、模拟标志、采样率、缓冲、Dropped、磁盘及外设状态。复现实验问题时保留这里的读数。 |

- **Experiment** 是实验期间的主工作台。常用操作不藏进菜单；波形是最大的阅读区，Measured Values 和右侧事件／显微镜辅助判断。下方 Quick Control 是高频区域，不压缩成只能偶尔访问的抽屉。
- **Devices** 集中设备与采集设置：DAQ、放大器、SICM、相机。改接线、profile 或采样设置的操作与实时读数区分；路径和真实设备状态不要只用图标表示。
- **Data** 左边按实验／Pipette 找文件，右边看波形与记录。导出报告显式使用 Data 页选择的实验；不要借用 Experiment 页当前 Pipette。Devices 和 Data 都必须能直接 Stop all。
- 主入口保留顶部导航，少加新层级。新增功能先找现有任务区；同一个字段尽量只有一个主编辑入口，跨页同一状态同步显示。

## 控制、图表和记录

| 区域 | 规范 |
|---|---|
| 采集控制 | Monitor、Arm、Zero、Run 与 Record 含义不同。开始、运行、停止、禁用切换不得把相邻按钮推移；Run Protocol 的主体与下拉箭头各自可点、文字不截断。Stop all 固定在右边，不随其他控件横向滚走。保留 **F5 / F9 / F12** 的语义。 |
| 实验字段 | Experiment、Pipette、试验类型、编号、Label 与 Note 同行且易辨认。Label 是命名信息，Note 是现场记录；Recording 列表只留一处有效的 Note 编辑入口，不重复一列 Label。 |
| 波形、PSD | Live / History / PSD 模式区分清楚；PSD 可与 Live 并排，不抢 Quick Control。轴需写单位，电压与电流配色一致；不能把命令／放大器读回标成经确认的跨膜电压。Fit Y 立即对可见数据重新缩放并回到自动模式。 |
| Quick Control | Manual Bias、I–V、EP、Function 等面板并排，输入、预览、动作区尽量对齐。增加 Cycling 等面板后单行横向滚动，通过标签侧跳转，不挤成两排。Bias 的 Apply 保持可见；Zero 或 Return to zero 后读数应更新。 |
| 实时设备与事件 | Measured Values 指明量和单位，Motor Z / Piezo Z 区分；离线、过期、未知和零值不能混用。Microscope 标题和状态栏显示一致的预览／录像状态。故障与输出风险须有可读提示，不能只换颜色。 |

### 新控件放在哪里

- **决定整次采集状态的操作**放在顶部控制条。Run 主体执行 Builder 中的协议，箭头提供已保存协议；运行时同一位置换成 Stop Protocol。F5、F9、F12 与可见控件调用同一动作。点击状态标题或周围留白时，一次点击只能触发一次当前动作。
- **反复调节某条输出的参数**放在对应 Quick Control 卡片。通道、输入值和单位在上，预览与返回值可检查，运行和 Save 在本卡片内完成。Manual Bias 的预设只填值，Apply 或回车提交，± Step 和 Return 直接提交。面板齿轮的 Set as default 明确保存下次启动的默认值。
- **设备接线与采样率**放在 Devices，归档路径放在 Settings。Experiment 保留实验中需要随时读到的数值。修改接线或采样率时应提示先停止监测。Experiment → Metadata 编辑当前采集条件；Data → Metadata 显示所打开文件保存的属性。导出报告以 Data 所选实验为准。

## 视觉语言

- 灰底、白卡片和浅色标题条；层级优先靠留白、对齐和字号／字重，而不是增添颜色和大块装饰。默认浅色，深色以同一语义调色。Windows 使用 Segoe UI；优先适配系统缩放，不能依赖像素相同的截图。
- 主题来源为 [theme.py](../lda/ui/theme.py)。浅色主强调蓝 `#1F5FC8`；波形电压蓝、电流紫 `#8E35CF`；绿色表示启动／正常，琥珀表示 Armed，红色用于录制／停止等显眼状态。用文字或形状辅助区分状态，红色不是唯一的停机提示。
- 相同动作使用统一按钮、图标和标签。仪器信息紧凑，但数值、符号、单位不能挤没；有风险的错误和边界状态应比装饰醒目。

| 新增或调整的元素 | 沿用的组件与尺度 |
|---|---|
| 卡片和表单 | 卡片复用 `Card`。主题中的卡片边框 1 px、圆角 6 px。卡片标题 13 px、字重 600，字段说明用 11 px 的 caption。 |
| 运行中会换文字的按钮 | 用 `StateButton` 为不同状态的文字预留宽度。带菜单的 Run 另为箭头和图标留位置，按当前字体量度。 |
| 采集条的分段按钮 | 整个分段（说明文字、留白和按钮）都是点击区，由 `ControlTile` 统一给出指针反馈：按钮可用时，鼠标移入约 130 ms 渐显一层底色，按下加深，光标变为手形；按钮禁用时没有任何反馈。底色取该按钮自己的颜色（Monitor 绿 `ok`，Arm 和 Zero 橙 `armed`，Run Protocol 蓝 `accent`，录制红 `rec`），不透明度 10%，按下 22%。反馈只改变底色，不改变位置和尺寸。 |
| Next file／录制按钮 | 基准宽度 145 个逻辑像素（1536 宽窗口恰好排满）。窗口更宽时 Note 先增至上限，其后的空余再加给该按钮，最多到 260，用于显示更完整的文件名；其他控件的宽度不变。 |
| 波形与读数 | 浅色主题的电压／电流复用 `trace_v` 和 `trace_i`，单位紧邻读数或轴名。仿真数值、历史记录与实时输入均须能辨认来源。 |

## 布局验收

- 实验室显示器 **1920×1080**。几何回归使用 **1536×824**（约对应 125% 缩放下的工作区）与 **1920×1040**（100% 下的参考工作区）；它们是 Qt 逻辑窗口大小，不是物理显示器规格。另测约 1024 宽及较大字体，允许内部滚动，但 Stop all 和主要入口保持可见可达。

| 在 Simulation 中怎么测 | 通过条件 |
|---|---|
| 在上述两种实验室窗口尺寸打开默认四面板 | Experiment 页、控制条和 Quick Control 无横向或纵向滚动。下方标签区高度 310–380；四张卡的预览可见，各高至少 56 个逻辑像素。 |
| 填较长的 Experiment 和 Label，再填写 Note | 六个字段同排等高。Experiment 和 Label 各宽至少 190，Note 至少 135 个逻辑像素。Note 位于 Label 右侧，其提示可查所属文件。 |
| 依次 Monitor、Arm、启动和停止协议、开始和结束录制 | 触发前后相邻按钮位置与尺寸一致。Run 主体的图标及文字与菜单箭头各有空间；在 18 和 22 像素字体下也能完整显示。Apply 在未 Arm 时可见且禁用，Arm 后原位启用。 |
| 在 Manual Bias 应用一个值，再将 Return to 设为 0 并按 Return | 输入框和程序保存的命令值同时回到 0。被限幅拒绝时保留上次成功应用的值并显示原因。 |
| 在缩放过的波形上点 Fit Y | X 窗口不动，Y 立即适配当前可见区间，Y Scale 恢复 Auto，后续数据继续自动缩放。 |
| 在 Quick Control 加入第五张 Cycling 卡，重排再跳转 | 保持单行，1536 宽时可横向滚动，纵向无滚动。切换旁侧噪声视图后，Quick Control 仍可操作。 |
| 缩到 1024 × 700，再分别进入 Devices 和 Data | 窄窗口可用局部滚动找到控件；Experiment 的 Stop all 保持可点击，Devices 和 Data 的页首仍可直接停止。 |

自动化入口为[几何测试](../tests/test_ui_geometry.py)和[界面冒烟测试](../tests/test_ui_smoke.py)。视觉改动要在相同逻辑尺寸、主题和状态下对照，再在实验室 Windows 上核对实际字体、系统缩放和点击区域。

历史参考：Mac 本机的 `legacy/private/Claude outputs/` 保留 Claude 设计原稿、九张分屏设计图和 alpha.33 截图。这些是设计来历和视觉参考，不是最新控件行为，也不会随公开 Git 发布。
