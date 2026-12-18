# LDA 文档入口

LDA 4.0.0 是 Python / Qt 第四代首个正式版。报告、现场备注和日志集中归档属于 4.1 系列预发布功能，并非 4.0.0 自带。版本以 **Help → About** 和 [CHANGELOG](../CHANGELOG.md) 为准。

| 要做什么 | 看哪份 |
|---|---|
| 在 Windows 准备实验、运行 I–V／EP、核对 TDMS | [使用说明](USER_GUIDE.md) · [单次采集示例](USER_GUIDE.md#routine-run) |
| 判断 Zero、Disarm、停协议、停录制和 F12 的区别 | [停止动作对照表](USER_GUIDE.md#stop-actions) |
| 维护或扩展程序，判断什么可以改、怎么验收 | [设计规范](DESIGN_SPEC.md) |
| 对照工作台标注图、决定新控件的位置、检查布局 | [UI 设计规范](UI_DESIGN_SPEC.md) |
| 读取 TDMS、日志、双机位置或媒体索引 | [数据格式](DATA_FORMAT.md) |
| 导出、阅读或验收实验报告 | [实验报告 1.0](EXPERIMENT_REPORT_1.0.md) |
| 新接线或变更硬件后验收 | [硬件验收清单](HARDWARE_VALIDATION.md) |
| 核对放大器档位编码、接线与自动标定设计（待实施） | [Axopatch 200B telegraph 接入方案](AXOPATCH_TELEGRAPH_PLAN.md) |
| 单独诊断 Nikon DS-U2 相机直连 | [相机直连](DIRECT_CAMERA.md) |
| 安装指定版本、升级、发布和回退 | [版本管理](VERSIONING.md) |
| 了解后续归档、跨实验检索与论文追溯方案（待实施） | [数据追溯设计](DATA_TRACEABILITY_DESIGN.md) |
| 查每版变更及其验证记录 | [CHANGELOG](../CHANGELOG.md) |
| 当前状态、路线图、重要决策；开发环境与 Agent 规范 | [项目交接](HANDOFF.md) · [AGENTS.md](../AGENTS.md) |
| 查本机旧稿和原位置 | [legacy 归档索引](../legacy/README.md) |

规范边界：数据格式以《数据格式》为准，报告版式及保存行为以《实验报告 1.0》为准；这两份不在总说明里复制维护。实验报告的“1.0”是文档格式版本，与 LDA 软件版本分开。
