# LDA TDMS format

One file per recording. For a contiguous recording at a known rate, stored row *k* is at
(`start_sample` + *k*) / `sample_rate` seconds since monitoring started.
Do not apply that equation to compacted rows after a recorded gap: check `gaps_json`, indices and row counts, and flag unknown alignment if it cannot be recovered.
`wf_start_time` / `start_time_estimate` give a wall-clock estimate for the start of the file.

<a id="sample-time"></a>

### Checking a recording's time axis

The recording interval is half-open, `[start_sample, end_sample)`. A marker's `sample` uses the monitoring session's coordinates. Its `file_sample` is relative to the physical file's start. An end marker may point just beyond the last stored sample. For a gap-free file with pre/post-record both zero, a 2 s protocol at 50 kS/s spans 100,000 samples. The protocol marker interval identifies the waveform when a recording also contains baseline or post-record data.

Check `file_status`, `integrity`, `issues` and `gaps_json` alongside the stored channel lengths. A writer-queue gap is recorded as `[absolute_start_sample, missing_sample_count]`. After such a gap, a marker's `file_sample` can differ from its row index in a stored channel. A file may contain no samples: a recording stopped after arming but before its first sample is `completed` / `ok`, and one whose acquisition ended before the file was ready, or failed before the first sample was recorded, is `completed_with_issues` / `incomplete`, with the reason in `issues`. In both cases the file has no **Raw**, **Command** or **Calibrated** group and no data channels, because these are written together with the first samples; only the root properties are present. Check that the group and channel exist, then check the channel length, before reading data.

The viewer plots compacted rows. In a contiguous file, a legacy marker uses `file_sample` when present, even if its two coordinates disagree. Otherwise it uses `sample - start_sample`. A point inside a gap has no row and cannot be jumped to. An exclusive protocol end at the first missing sample still marks the preceding interval's end. CSV `time_s` uses the original session sample divided by the rate, so time advances across missing samples without inserting rows. `time_s` is written with up to 15 significant digits and data columns with 9. Before 4.2.0-alpha.21 `time_s` also had 9, so neighbouring rows recorded more than about 10,000 s after monitoring started can share one time; for such a file, rebuild the time from the row number and the sampling rate.

For a `calibration_json` switch at session sample *s*, subtract from *s* − `start_sample` the number of missing samples in [`start_sample`, *s*). The new scale and offset apply from the first stored sample at or after *s*. A switch inside a gap takes effect on the first row after it. A null switch or one at or before the file start applies from row zero. Switches after the last stored sample and gaps beginning at `end_sample` have no effect.

**Legacy and external TDMS in 4.1.0-alpha.5.** The Data viewer reads the root `sample_rate`, then uses a positive channel `wf_increment` (seconds per sample) when the root rate is missing. Without either, the reader substitutes 1 S/s and the viewer still labels the axis in seconds. Until the recording rate can be recovered, cite stored sample indices and label timing as unknown. This also applies to duration readouts and the time column in a viewer CSV export.

## Root properties
| Property | Meaning |
|---|---|
| schema | `LDA-Studio/1` |
| app | `LDA` from 4.0.0 onward, `LDA Studio` in earlier Python releases |
| file_status | `incomplete` while writing (stays so after a crash); `completed` or `completed_with_issues` |
| integrity | `ok`, `incomplete`, `data_lost`, `write_error`, `command_missing` |
| command_missing_start_sample, command_missing_end_sample | Present on a file affected by an AO stall. Absolute half-open interval in which AI was read beyond the submitted command. Raw inputs are retained and Command contains NaN. Each file in a timed series reports its own overlap. |
| sample_rate, start_sample, end_sample, sample_count | sample bookkeeping (indices of the acquisition stream) |
| recording_owner / recording_mode | Owner is `manual` or `protocol`. Modes include `continuous`, `timed`, `repeated`, `segmented` (timed series), and `protocol`. |
| simulated | true for Simulation data (also for NI MAX simulated devices) |
| app_version, app_commit, app_commit_dirty, app_describe, app_commit_source | code that wrote the file (see docs/VERSIONING.md) |
| calibration_json | `[[abs_sample or null, {channel_id: [scale, offset]}], ...]`: scaling in force from each sample on. Use this, not the channel `scale` property, when a gain change falls inside the file. From 4.1.0-alpha.14 every file of a timed series holds the whole history from the moment it is created |
| metadata_json | experiment, pipette, solutions, custom fields, full amplifier profile (amplifier) and acquisition settings at recording creation (from 4.1.0-alpha.14, later files of a timed series: at that file's first sample) |
| protocols_json | snapshots of every protocol run that touched this file |
| markers_json | protocol start/end/abort, output changes, amplifier changes, user events (absolute `sample` and `file_sample`) |
| hardware_json | full hardware profile (channels, scaling, amplifier) |
| sync_method, sync_status | how AI/AO alignment is achieved; `simulated`, `unverified` or `verified` |
| gaps_json, issues, stop_reason | data-integrity details |

报告导出时将 metadata_json、由 markers_json 和 Command 得出的分段及现场事件写入 [recording-conditions](EXPERIMENT_REPORT_1.0.md#recording-conditions)。这是 **1.0 格式的增补修订**，HTML 的 `data-lda-report="1.0"` 保持不变，块内 `report_revision` 为 "1.1"。同一次监测会话中可按 session_start_sample、session_end_sample 与事件 sample_index 排序。跨会话坐标会从 0 重新开始，只能按 start_time 和 wall_time 排序。段内下标为存储行号。

### Interpreting AO markers and Command

From 4.2.0-alpha.9, the engine publishes output changes and protocol boundaries after the driver accepts the entire block. A short write can confirm a prefix without producing these markers. For multiple manual requests on one channel before the block is generated, only the last request that takes effect has an `output_change`. A protocol can supersede a pending manual request.

The `sample` of `protocol_end` or `protocol_aborted` is the exclusive waveform boundary. A safety request before the final block commits can result in `protocol_aborted` even when the full waveform was accepted. A later request leaves the committed marker intact. When present, `final_value` is the hold target chosen at that boundary in channel physical units. The first safe sample may come later, after a queued tail. A fault abort can carry only a `reason` alongside the run ID.

Check Command for the actual transition within the recording. It contains raw DAQ voltage commands and provides no port readback. Stop All may end recording before the terminal notification, leaving only `protocol_start`. Check `stop_reason` and the run log. In earlier versions failed writes could leave markers beyond confirmed commands even if Command contains no NaNs.

## Groups
- **Raw**: recorded inputs, DAQ volts (float64). Properties: `channel_id`, `physical_channel`, `role`,
  `physical_unit`, `scale`, `offset`, `hw_range`, `wf_increment`, `wf_start_time`.
  Physical value = raw × scale + offset.
- **Command**: every analog output, DAQ volts actually written for the same samples (same scaling properties).
- **Calibrated** (optional): physical units.

Reading in Python: `from nptdms import TdmsFile; f = TdmsFile.read(path); f["Raw"]["Current"][:]`
or `lda.storage.tdms_reader.RecordingFile`.
Channel names can change between versions (before 4.1.0-alpha.13 the default inputs were named
"Membrane Voltage" and "Membrane Current"; now "Voltage" and "Current"). Scripts should select channels by
the `role` property (`Voltage`, `Current`, `Command`) rather than by name.

### Pipette journals

The first recording creates the Pipette folder. Earlier events wait in memory until the next recording in the same experiment or the next write to an already recorded pipette in that experiment, whichever comes first. LDA appends them to that destination's `Reports/Logs/<pipette folder>/events.jsonl` before any new event, preserving order, `pipette` and `wall_time`. Protocol runs follow the same rule in `protocol_runs.jsonl`.

Waiting entries are also copied to the application log and the local `unsaved-journal-entries.jsonl`. In the latter, `pending` names the journal awaiting a recording destination. It does not imply a disk error. The `unsaved` key identifies a failed write to a known path. Both use `entry` for the original serialized line. LDA does not automatically replay these copies after exit.

From 4.2.0-alpha.18, `Metadata changed` includes `fields`, the full ordered array of changed `group.key` names. The comma-separated `description` still lists only the first 12. Older events may lack `fields`.

### Folder corrections

After a recording, correcting metadata that changes the Pipette suffix renames the data folder and its matching `Reports/Logs` folder. A change during recording waits for writer finalization and open readers. Switching experiments or pipettes does not rename a folder. The change preserves all TDMS bytes and filenames (including sequence numbers and the original Detection conditions), file notes and the recording ledger. The media index remains at the same relative depth. Its TDMS references follow the new directory.

A `Folder renamed` event records `old_name`, `new_name`, `reason = "correction"` and `description = "<old_name> → <new_name>"`. On failure, `error` explains the problem, `requested_name` records the attempted destination and `new_name` is the actual data folder name, normally unchanged. If a save leaves the calculated name unchanged, LDA retries a rename only when the latest `Folder renamed` event in that folder’s `events.jsonl` has an `error` and its `requested_name` matches the calculated name, even after a restart. If the journal move and the data rollback both fail, `split_logs = true` records the mismatch in the original journal. LDA uses that journal until it can rejoin the directories on reopening. A later event journal mtime invalidates an earlier report even if all TDMS mtimes stayed the same.

### Acquisition file notes

A change from the acquisition toolbar or Recording tab appends an event to the experiment's
`Reports/Logs/<pipette folder>/events.jsonl`. The event has `type = "Acquisition file note"`, `note_kind = "acquisition"`,
the experiment and pipette, the physical TDMS basename in `recording`, and the full note in
`description`. Replay entries in file order. Each edit replaces the previous text for that file,
including an empty string for a cleared note. The event wall time records when the edit was saved.
Older user `Note` events with an explicit recording contribute individual observations until the
next file-note edit. General observations without a recording stay on the experiment timeline.

### XE Z Stage

On the XE Windows PC start the existing LCD reader, or use **Acquisition → SICM connection → Start XE reader on this PC**. Select the verified 27116.2 PNG and point at the Motors display when prompted. Keep the display visible. In the acquisition app choose **Connect to trace.csv** and select the file in the reader's newly printed evidence directory. A second PC can open the same live CSV through a shared folder. Synchronize the two Windows clocks before recording. A copied CSV is historical data and will not update. Select the new trace whenever the reader restarts.

Check the live Z value in the status bar before recording. Stale, invalid and read-error states are displayed. Each finalized TDMS file includes only available observations with capture times in its half-open recording interval. The optional **XE Stage** group contains Elapsed (seconds relative to estimated DAQ start), Unix time, Z (µm), Status and Image (filename relative to the source CSV). Invalid reads carry NaN. No interpolation or hardware synchronization is applied. The Data Viewer shows the observations as points on the waveform time axis. Root properties xe_stage_source, xe_stage_count, xe_stage_valid_count and xe_stage_read_error document the source and coverage, including a connected run with zero observations. Keep the source CSV and PNGs for audit and recovery of late or unavailable observations. The TDMS group is added at file finalization.

### 两台 Windows 电脑通过局域网同步（alpha.8）

1. 将新版 tools 文件夹放在运行 XE 的 SICM 电脑上，双击 run_sicm_reader.bat。按原流程选 27116.2 参考 PNG，指向 Motors 的绿色 Z Stage 数字。读数器需要运行在能看见 XE 的 Windows 桌面。看到“SICM reader ready”后可回到采集电脑。SICM 电脑无需安装 Python。
2. 两机接在允许 IPv4 广播的同一局域网；SICM 电脑需要允许来自采集电脑的 UDP 48271 入站。统一两台电脑的 Windows 时间。采集程序中点 Measured Values → SICM → Connect by IP，输入 SICM 实验室网卡地址。也可以从同一菜单选择自动发现。下次启动采集程序时会按上次方式自动重连。Acquisition → SICM connection → Disconnect 可取消自动连接。
3. Motor Z 是屏幕上的 Z Stage，Piezo Z 是通过 UI Automation 从同一 XE 进程内的 Z Scanner 读到的 µm 显示值。第一次使用请将两行分别与各自的 XE 窗口对照。Z Servo 和无标签数值不能代替 Z Scanner。没有确认的位置显示为 —。如果 Piezo Z 一直空白，可用 run_sicm_reader.bat -PickScanner 重启，按提示指向 Z Scanner 数值并确认。
4. 同一局域网预期运行一个 SICM 读数端。发现使用固定的识别请求，随后向响应电脑单播读取。每次读取有采集时间、会话号和序号，短时中断后从上一序号继续，远端内存保留最近 512 条。已完成的 TDMS 文件不会追写迟到的读数。完整 trace.csv 和 motor Z 截图在 SICM 的 Windows 文档目录中保留。已接收的位置按各自名称和 µm 单位写进 XE Stage 组，缺失值保留空缺；从未收到过的轴没有对应通道。轴值是软件读数时间附近的快照，没有共同的硬件触发。


### 简化 SICM 端启动

在 SICM 电脑上打开新版脚本所在目录的 PowerShell，执行以下命令即可为当前用户安装桌面快捷方式并启用登录自启。只需要桌面快捷方式时，去掉最后的 `-StartAtLogin`。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\xe_stage_preview.ps1" -InstallShortcut -StartAtLogin
```

安装将脚本复制到用户本机的 LocalAppData。首次双击桌面上的 SICM Z Reader，选择经过验证的 PNG，读数器将缓存并检查这张图。此后登录启动的读数器会等待 XE 的 Motors 窗口显示并尝试定位 Z Stage。若一直等待，关闭该读数器后双击桌面快捷方式，可按提示手动指向一次。可用 -Recalibrate 重新选图及指定数字。升级读数器时用新版本脚本重新执行安装命令。若要取消自启，在 Windows 的 shell:startup 文件夹中删除 SICM Z Reader 快捷方式。

### alpha.12 双机时间对齐、位置刷新和事件

新版联网读数端支持带请求标识的双向授时。用采集机发送/接收时刻和 SICM 机接收/响应时刻估算 SICM 时钟减采集机时钟的偏差，选用最近 15 秒内往返延迟较小的有效估计。先校正截图时间，再按录制文件的时间范围取样。该方法不修改 Windows 时间。TDMS 的 XE Stage 组中，Elapsed 和 Unix time 使用采集机时间轴，SICM Unix time 保留截图原始时间，SICM minus DAQ clock、Clock half delay 分别记录秒单位偏移和网络半往返延迟估计。后者不包含 XE 屏幕刷新、图像读取、同帧 Scanner 文本读取及 DAQ 首样本估时延迟。旧网络端不支持授时，其偏差和半往返延迟字段为 NaN；直接读取 CSV 仍使用来源文件时间。

Acquisition → Refresh rates 可选择 SICM 实际读取目标 1、2.5、5、10 Hz（默认 5 Hz）；Measured Values 界面刷新可设 2、5、10、20 Hz。状态栏显示最近可用读数的采集频率，悬停可查看偏差与半往返延迟估计。只有新版联网读数端会应用采集目标。Target capture period 为毫秒；比较连续序号对应的 SICM Unix time 可复算实际采集间隔。屏幕上相同数值可能被采到多次。

Event Log 和 Reports/Logs 下对应 Pipette 的 events.jsonl 按有效观测值记录 Motor Z / Piezo Z 的变化。每个轴的首个有效值建立基线；连续相同值、失效值及重复网络包不会产生位置变化事件。事件包括旧值、新值和观测时间；联网时同时保存读数会话和序号，已授时时保存原始时间、偏差和网络延迟估计。事件表示首次观测到新位置的时刻。

### Cell, pipette and media lookup

Choose **Settings → Data → Media folder** to set the archive for new photos and videos. Existing files and their indexes stay at their original paths. The setting is saved separately for hardware and simulation. By default, new captures use a sibling of the data root named `<data-root-name>-Media`.
Under each experiment, photos and movies share `Cell1/Pipette-01/` (for example).
Select the Cell in the Microscope panel when changing cells. The selection is independent
of the pipette number. Changing either during a movie ends that clip.

New TDMS files include a `media` object in `metadata_json` with the starting Cell,
pipette, experiment and path to the experiment's `media_index.sqlite` relative to the
TDMS directory. A Cell change during recording adds a sample-indexed `cell` marker.
Completed TDMS files, photos and movies are listed in the SQLite table `files`.
Paths in the table are relative to the index directory when on the same drive.
Keep the data and media roots together when transferring an experiment.

For example, to get all associated files for Cell2 on pipette 1:

```sql
SELECT kind, path, start_time, end_time FROM files
WHERE cell = 'Cell2' AND pipette = 1 ORDER BY start_time;
```

Times are Unix seconds. Imported photos use file modification time, movies use host start and
stop times, and TDMS uses estimated acquisition times. The shared group also links
photos taken before or after electrical recording. It does not imply simultaneous
exposure. Older files retain their original layout and have no automatic Cell labels.

### Direct camera photos

Snapshot writes a full 1280×1024 8-bit grayscale TIFF. The `files` row uses `kind=photo` and identical `start_time` and `end_time` values for estimated host frame arrival. The **Image captured** event retains the media paths, Cell, experiment and pipette. Its `image_file` is the saved path and `signature` contains file size in bytes and modification time in Unix seconds. There is no external source file.

The event's top-level fields and TIFF ImageDescription (tag 270, JSON object) share these values. Exposure and gain come directly from the latest readback at request time and may lag a parameter change.

| Field | Meaning |
|---|---|
| `source` | `camera-direct` |
| `exposure_ms` | Milliseconds converted from the camera setting (bare DS-Qi1Mc x means 1000/x ms, so "40" gives 25 ms), or null for unparseable text |
| `exposure_display` | Original camera exposure text, or null if unavailable |
| `gain` | Camera gain step number, retained as an alias of `gain_step` for compatibility |
| `gain_step` | SDK Gain.RawValue step number, or null if unsupported |
| `gain_display` | Original camera gain text, or null if unavailable |
| `gain_multiplier` | Gain factor, present only when explicitly marked in the camera text (e.g. 1.4x) |
| `contrast` | Read-only camera Contrast display string, or null if the parameter cannot be identified or read |
| `frame_number` | Camera frame number of the saved pixels |
| `arrival_ns` | Host monotonic clock in nanoseconds at frame arrival, meaningful within the same boot |
| `frame_arrival` | Local ISO 8601 timestamp with UTC offset and millisecond precision, estimated by subtracting frame age from host wall time at the request |

The NIS table estimate is for display only. When camera text does not explicitly specify a factor, both the TIFF and the event omit `gain_multiplier`. Event `wall_time` records registration. Neither time measures exposure or establishes synchronization with TDMS samples. NIS imports retain their existing fields.

### Direct camera video events

In `events.jsonl`, **Video started** records a direct recording request after filename reservation. **Video saved** confirms encoder completion and retains the existing media fields. Both carry the same top-level camera settings captured at the start.

| Field | Meaning |
| --- | --- |
| `source` | `camera-direct` for direct camera movies, including simulation |
| `exposure_ms` | Milliseconds converted from the camera setting (bare DS-Qi1Mc x means 1000/x ms), or null for unparseable text |
| `exposure_display` | Original camera exposure text, or null if unavailable |
| `gain` | Camera gain step number, retained as an alias of `gain_step` for compatibility |
| `gain_step` | SDK Gain.RawValue step number, or null if unsupported |
| `gain_display` | Original camera gain text, or null if unavailable |
| `gain_multiplier` | Gain factor, present only when explicitly marked in the camera text (e.g. 1.4x) |
| `contrast` | Read-only camera Contrast display string, or null if the parameter cannot be identified or read |

Diagnostic Y8 and Y16 TIFF ImageDescription JSON also includes the gain fields and `contrast`. The provisional NIS gain table is never used to populate `gain_multiplier`.

These fields are optional for readers of older or NIS events. Video presentation timestamps use the frame-number difference from the first submitted frame times the period fixed at recording start (median of recent arrival intervals normalized by frame-number gaps, with exposure + 60 ms as a startup estimate). Missing numbers leave gaps. MP4 encoder time-base rounding applies. Media index times remain host times. The timestamps do not establish hardware synchronization with DAQ samples.

## Runtime diagnostics in the main log

From 4.2.0-alpha.17, `Resource usage` includes `allocated_blocks`, the Python interpreter's allocated block count. After monitoring stops and DAQ cleanup succeeds, `Object census` gives the GC-tracked object count (`tracked`), up to 15 type names with counts (`top`), and elapsed milliseconds (`took`). These process diagnostics do not change TDMS or the experiment journals. See the [long-run checks](HARDWARE_VALIDATION.md#alpha17-long-run).

## lda-export/1

**自 4.2.0-alpha.18 起停用，旧备份里已有的保留不动。** 新导出不创建或更新 `.lda-export/`，也不再读取历史清单判断副本是否最新。以下清单说明仅适用于旧版。独立的 `.lda-export-target.json` 仍用于盘符变化后的定位。旧设置沿用原目标根目录的标记，新选的两个最终文件夹分别使用各自的标记。Windows 复制不改写报告内的链接。更换数据和照片的相对位置后，需人工检查副本链接。

Internal copy manifest introduced in 4.2.0-alpha.11. It records a local verified copy, without a transfer receipt. It does not define the future experiment package. TDMS, media databases, reports and journals retain their original bytes. Ignore `.lda-export/` when importing a report. Keep the original experiment ID, report-root and file identities.

- The chosen target contains `.lda-export-target.json` with a random `id`, initial `name` and timezone-aware `created_at`. The settings label may change independently. A target is identified by ID and directory path within its volume.
- Paths mirror the children of the common ancestor of the current data and media roots. If the roots are on different Windows drives, use each root's basename. Copy the experiment directory, sibling pipette directories with matching `experiment_id`, and the configured experiment media directory. Exclude temporary reports, `*.lda-part` and export bookkeeping.
- Each exported experiment directory holds `.lda-export/export-YYYYMMDD-HHMMSS-ffffff.json` and `.lda-export/latest.json` (atomic replacement per file). `pending.json` retains both scheduled writes and previously pending paths across repeated interruptions. After writing the manifest, remove only paths recorded as `copied` or `unchanged` in this run. An older `verified` entry cannot clear a new interrupted write. Remove the pending file once the set is empty. If the volume becomes unavailable even the failure manifest may be unwritable. Check the dialog result and the manifest timestamp.
- The UTF-8 JSON envelope contains `contract_version` (`lda-export/1`), random `submission_id`, ISO 8601 `created_at` with UTC offset, `producer` (LDA version), `operator`, `experiment_id`, `source` with local absolute `data` and `media` roots, `status` (`complete`, `partial`, `failed`, `cancelled`), `warnings`, `planned_files`, `files`, `verified` and the optional `skipped_folders`. Review local paths and operator information before sharing.
- Each attempted file has `path` relative to the selected target, using forward slashes, `bytes`, source `mtime_ns` (Unix epoch, both size and time may be null if stat failed), `sha256` (hex or empty if unavailable), `result` (`copied`, `unchanged`, `changed-during-copy`, `conflict`, `failed`) and optional `error`. A cancelled or failed run may stop before processing every planned file. Warnings about missing or old reports, unavailable media or absolute links can coexist with a complete byte copy.
- `verified` maps each previously verified path to `[destination bytes, destination mtime_ns, sha256]`. Destination timestamps can have lower resolution than source timestamps. Incremental checks trust the size and timestamp of previously verified target files and compare the current source digest. They cannot detect edits that preserve both target size and timestamp. New writes use 4 MiB blocks, flush, fsync and full SHA-256 read-back before replacement.

An invalid nested `pipette.json` produces a warning and the folder is still copied. A corrupt top-level manifest can prevent assigning a sibling to its experiment. In that case, `skipped_folders` lists the unassigned folder names relative to the data root for each potentially affected flat-layout experiment. These omissions yield `partial` even if every planned file succeeded. Older manifests may omit this field.

A complete run verified or reused all planned files without known skipped folders, including when cancellation arrived after the last verification. Conflicts or changes during copying yield `partial` even when every file conflicts. A run with both verified files and errors is also `partial`. A run with only failures is `failed`. Cancellation before completion yields `cancelled`. A source read failure, an overlong destination path or a file blocking a required subdirectory marks the affected file failed and allows subsequent files to proceed. Target write, space and read-back errors stop work on that target. Other targets remain independent.

For existing files without a matching verification record, including manual copies and shifted timestamps, LDA requires equal size and a full target SHA-256 match before recording `unchanged`. If the source has changed and the destination timestamp no longer matches, a full read matching the previous verified size and SHA-256 allows replacement of the old copy. If neither the current source nor the prior verification matches, report a conflict.

Ordinary read-back after fsync may hit the Windows or macOS page cache. It checks the bytes visible to the program and cannot establish physical USB media integrity. A regular incremental export can reuse prior verification even after remounting. See the [remount and read-back procedure](HARDWARE_VALIDATION.md#alpha11-export).
