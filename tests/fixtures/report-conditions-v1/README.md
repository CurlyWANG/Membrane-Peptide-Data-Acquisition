# Notebook 逐录制条件夹具

夹具固定使用 LDA 4.2.0-alpha.13，基于提交 `0f5efb61a41560c45a2592f33d9cd5c31bff8fc4`。在仓库根运行 `.venv/bin/python -m tools.dev.report_conditions`。生成器将合成 TDMS 的 app_version 和本夹具的 generated_by 固定为上述版本。应用升级后重建夹具仍使用该版本，正常导出仍写当前应用版本。生成器在临时目录写合成 TDMS 和日志，调用真实报告导出器，移除波形 SVG，将绝对路径映射到 `/Volumes/SIM/`，再从 report.html 抽取 recording-conditions.json。文件链接只用于测试解析。

这是 **1.0 格式的增补修订**。HTML 保持 `data-lda-report="1.0"`，新增块的 `report_revision` 为 "1.1"，`format` 为 `lda-report-conditions/1`。[完整字段说明](../../../docs/EXPERIMENT_REPORT_1.0.md#recording-conditions)。

报告内 origin 是相对实验根的 POSIX 主键，对应录制行 data-origin。每条的 pipette 等于录制行 data-pip，id 等于录制行 id。跨报告以 pipette.json 的 experiment_id 加管号识别文件夹，再按文件名起首至少四位的编号 file_sequence 识别录制。key_status 为 missing 或 duplicate 时，改用 created 加 session_start_sample。TDMS 不保存原文件名。本夹具的 trial_type 和 trial_label 在 metadata 和根属性里，实际读取以根属性为准，旧快照未必重复存储它们。

段内 [start_sample, end_sample) 是文件内存储行号的半开区间，与 NPA 一致。根属性 start_sample、end_sample 在录制项中叫 session_start_sample、session_end_sample。同一次监测内，录制和事件 sample_index 可按会话坐标排序。跨会话坐标会从 0 重新开始，只能按 start_time 和 wall_time 排序。

| P01 录制 | 覆盖情形 |
| --- | --- |
| 0001-DT-000-pulse.tdms | 带标签 pulse，编号仍为 1。0、+40、−30、0 mV 各 50 ms。markers_agree 含 null、true、false。custom.batch 非空，peptide.concentration 已记录为空字符串 |
| 0002-IV-000.tdms | 基线各 40 行，中间 640 行 sweep，linear 约 100 MΩ，r² 约 1，62 点 |
| 0003-EP-000.tdms | 整个文件为 sweep，−60 到 0 mV |
| 0004-IV-001.tdms | 第二次监测从 0 开始，final_step 为 20 mV / 200 pA，100 MΩ。本条起换为 SimB，浓度键不存在，recorded 也不含它 |
| 0005-DT-001.tdms | 第二次监测，重号，Command 中间 50 行 NaN 为 unknown |
| 0005-IV-002.tdms | 第二次监测，重号，缺失 10 行，has_gaps 为 true。协议中止，标记折算至 [50, 150)，IV 为 failed，原因 gaps |
| old.tdms | 无编号、legacy-tdms、旧头字段、采样率未知，整段 unknown |

同管后缀始终是 SimA。**以录制自己的 metadata 为准，不看文件夹名**。

recording-conditions.events 依次含 Membrane formed、Membrane breakdown、Cell changed、Metadata changed 和现场文件备注 Acquisition file note。重复 ID 只出现一次。分析备注在 trace-seed。
