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
