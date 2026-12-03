# TDMS format "LDA-Studio/1"

One file per recording. Time of sample *k* in a file = (`start_sample` + *k*) / `sample_rate` seconds since
monitoring started; `wf_start_time` / `start_time_estimate` give the wall-clock estimate of sample 0.

## Root properties
| Property | Meaning |
|---|---|
| schema | `LDA-Studio/1` |
| file_status | `incomplete` while writing (stays so after a crash); `completed` or `completed_with_issues` |
| integrity | `ok`, `incomplete`, `data_lost`, `write_error` |
| sample_rate, start_sample, end_sample, sample_count | sample bookkeeping (indices of the acquisition stream) |
| recording_owner / recording_mode | `manual` / `protocol`; `continuous`, `timed`, `repeated`, `protocol` |
| simulated | true for Simulation data (also for NI MAX simulated devices) |
| app_version, app_commit, app_commit_dirty, app_describe, app_commit_source | code that wrote the file (see docs/VERSIONING.md) |
| calibration_json | `[[abs_sample or null, {channel_id: [scale, offset]}], ...]`: scaling in force from each sample on |
| metadata_json | experiment, pipette, solutions, custom fields + acquisition settings at file creation |
| protocols_json | snapshots of every protocol run that touched this file |
| markers_json | protocol start/end/abort, output changes, amplifier changes, user events (absolute `sample` and `file_sample`) |
| hardware_json | full hardware profile (channels, scaling, amplifier) |
| sync_method, sync_status | how AI/AO alignment is achieved; `simulated`, `unverified` or `verified` |
| gaps_json, issues, stop_reason | data-integrity details |

## Groups
- **Raw**: recorded inputs, DAQ volts (float64). Properties: `channel_id`, `physical_channel`, `role`,
  `physical_unit`, `scale`, `offset`, `hw_range`, `wf_increment`, `wf_start_time`.
  Physical value = raw × scale + offset.
- **Command**: every analog output, DAQ volts actually written for the same samples (same scaling properties).
- **Calibrated** (optional): physical units.

Reading in Python: `from nptdms import TdmsFile; f = TdmsFile.read(path); f["Raw"]["Membrane Current"][:]`
or `lda.storage.tdms_reader.RecordingFile`.

### XE Z Stage

On the XE Windows PC start the existing LCD reader, or use **Acquisition → XE Z Stage → Start XE reader on this PC**. Select the verified 27116.2 PNG and point at the Motors display when prompted. Keep the display visible. In the acquisition app choose **Connect to trace.csv** and select the file in the reader's newly printed evidence directory. A second PC can open the same live CSV through a shared folder. Synchronize the two Windows clocks before recording. A copied CSV is historical data and will not update. Select the new trace whenever the reader restarts.

Check the live Z value in the status bar before recording. Stale, invalid and read-error states are displayed. Each finalized TDMS file includes only available observations with capture times in its half-open recording interval. The optional **XE Stage** group contains Elapsed (seconds relative to estimated DAQ start), Unix time, Z (µm), Status and Image (filename relative to the source CSV). Invalid reads carry NaN. No interpolation or hardware synchronization is applied. The Data Viewer shows the observations as points on the waveform time axis. Root properties xe_stage_source, xe_stage_count, xe_stage_valid_count and xe_stage_read_error document the source and coverage, including a connected run with zero observations. Keep the source CSV and PNGs for audit and recovery of late or unavailable observations. The TDMS group is added at file finalization.
