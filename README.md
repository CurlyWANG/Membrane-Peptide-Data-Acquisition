# LDA 4.0

LDA is an electrophysiology acquisition workstation. The first three generations were built in LabVIEW.
Version 4.0.0 is the first stable release of the Python and Qt rewrite, with TDMS storage and NI-DAQmx and simulation backends.

**Version:** see Help → About (version and git commit) or `lda/__init__.py`. What changed in each version:
[CHANGELOG.md](CHANGELOG.md). Version numbers, releases, rollback and updating the lab PC:
[docs/VERSIONING.md](docs/VERSIONING.md). Every recorded file stores `app_version` and `app_commit`.

Complete the [hardware validation](docs/HARDWARE_VALIDATION.md) on the lab DAQ and amplifier before using that setup for experiments.

## Documentation

Start at [the documentation index](docs/README.md). For lab use see the [user guide](docs/USER_GUIDE.md); for maintenance see the [design specification](docs/DESIGN_SPEC.md). Report export is a **4.1.0 pre-release feature**, not part of the 4.0.0 stable tag. Historical local material is indexed in [legacy](legacy/README.md) and is not part of the public release.

## Get the code

Public GitHub repository https://github.com/CurlyWANG/Membrane-Peptide-Data-Acquisition (no login needed to download):
`git clone https://github.com/CurlyWANG/Membrane-Peptide-Data-Acquisition.git LDA`, or Code → Download ZIP.
Installing and updating on the lab PC: [docs/VERSIONING.md](docs/VERSIONING.md) §7.

## Start

macOS (Simulation): double-click `run_mac.command` (first start creates `.venv` and installs packages).
If macOS blocks it: right-click → Open, or run `bash run_mac.command` in Terminal.

Windows: `run_simulation.bat` (Simulation) or `run_windows.bat` (last used hardware profile).
For NI hardware install the NI-DAQmx driver first.

Manual:
```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip ...
.venv/bin/python main.py --simulation
.venv/bin/python -m pytest                     # automated tests
```
Python 3.11–3.13 (not the macOS system Python 3.9). Tested versions: `requirements-lock.txt`.

## Daily use

1. In **Experiment**, set Experiment, Pipette, Trial type and Label. Check **Next file**.
2. **Monitor** (F5) starts the input stream and live plots. Outputs start disarmed. Choose **Record** (F9) to save the input stream according to the mode in **Recording**. Recording alone leaves the output command unchanged.
3. For a voltage protocol, check the output channel, preview, end value and **Save** checkbox, then arm the output. Use **Run** on the Quick Control panel you edited. The top **Run Protocol** button runs the Protocol Builder contents. Its arrow opens a menu that can run a saved protocol directly.
4. With **Save** selected and no manual recording active, LDA creates a protocol recording including any configured pre- and post-record intervals. With **Save** cleared and no active recording, only the waveform runs. A manual recording already in progress receives the protocol markers and continues according to its own recording mode.
5. **Stop all** (F12) requests a protocol and recording stop, disarms the outputs and queues their configured safe values. Monitoring continues. For the differences between Zero, Disarm, stopping a protocol and stopping monitoring, see the [operator guide](docs/USER_GUIDE.md#stop-actions).

**Note** beside **Label** saves an acquisition note for the recording shown above the field.
Press Enter or leave the field to save. Between recordings it targets the last file in the experiment.
In **Recording**, double-click a file's Note cell to revise or clear it. Each edit is appended to the
pipette event log. Regenerating the experiment report displays the latest acquisition note beside its waveform.

Files: `<data folder>/<experiment>/Pipette-01__Program 38__150 mM KCl__DPhPC__Alamethicin 0.5 µM/0000-IV bare-000.tdms` (+ `pipette.json`, `../experiment.json`, and `.recording-order.sqlite` for numbering across restarts). Simulated files end in `-SIM` and default to `~/LDA-Data/Simulated`.
Existing files are never overwritten.

**Experiment report 1.0 (4.1.0-alpha.4 and newer).** In **Data**, choose an experiment and click **Export experiment report**.
The browser opens `<experiment>/Reports/<experiment name> Report.html`. Acquisition and protocol logs are in
`Reports/Logs/<pipette folder>/`. Exporting an older experiment relocates its original journals into the same archive.
See the [report format and Windows workflow](docs/EXPERIMENT_REPORT_1.0.md).

New installations store settings, hardware profiles, protocols and logs in `~/Library/Application Support/LDA`
(macOS) or `%APPDATA%\LDA` (Windows). Upgrades reuse the existing `LDA Studio` directory. Help → About shows the active path.

## Channels: which AI/AO is what

Stop monitoring and open **Devices → Hardware profile and channels…** to configure the rig:
- **Device**: backend (Simulation or NI-DAQmx), Scan, device name (e.g. Dev1), sampling rate.
- **Inputs**: one row per analog input. *Name* is free text. *Physical* is the DAQ terminal (ai0…).
  *Role* says what the signal is (Voltage, Current, Position, Custom): it sets the V/I label and which
  input Measured Values uses. *Unit*, *Scale* (units per DAQ volt) and *Offset* convert DAQ volts to
  physical units. *Range* and *Terminal* (RSE / NRSE / Differential) must match the wiring. *Plot* puts
  channels with the same number in one plot. *Record* decides whether the channel is saved.
- **Outputs**: one row per analog output (ao0, ao1). Role *Command* = membrane voltage command.
  *Min/Max* are hard limits in physical units; *Safe value* is what the output returns to.
- **Amplifier**: which input is the current output and the voltage monitor, which output drives the
  command, and α / β / command scale (mV per V) / Vm gain. "Apply scaling to channels" writes the scales.
- **Check**, then **Apply**. "Save profile as…" keeps a named profile (e.g. one per rig).

Default profile: AI0 Voltage (Voltage, mV, 100 mV/V), AI1 Current (Current, pA,
1000 pA/V at α=1, β=1), AO0 Voltage Command (Command, mV, 100 mV/V, limits ±1000 mV, safe 0 mV).

## Architecture

```
lda/hardware   DAQ backends (base interface, simulated, NI-DAQmx), channel/amplifier/profile config
lda/core       acquisition, output, recording, protocol engine, ring buffer, event bus, workstation facade
lda/protocols  protocol model, sample-exact streaming waveform generator, library, parameter sweep
lda/storage    TDMS writer/reader, metadata schema, experiment/file manager
lda/analysis   statistics, noise, step resistance, display decimation
lda/ui         main window, panels, dialogs, theme (no hardware or file I/O in button callbacks)
```
Changing DAQ hardware means adding a backend in `lda/hardware` and registering it in `lda/hardware/__init__.py`.

Data flow: one acquisition thread reads hardware-timed AI blocks, tags each with its absolute sample index and
the AO samples written for the same indices, and hands it to the ring buffer (display), recorder and protocol
engine. A separate thread writes TDMS. The UI only reads copies.

### Timing model (important)
AO is a continuous stream clocked by the AI sample clock, written a fixed **lead time** ahead (default 250 ms,
Hardware configuration). Protocol samples are placed at known AO indices, so protocol start/end sample numbers
are exact by construction and recordings can be cut to exactly those samples. Consequences:
- while the DAQ stream is running, queued AO samples can still play after a bias change, Disarm or F12. The configured lead is a buffering parameter. Measure the physical output latency on the rig;
- stopping **Monitoring** ends the tasks and attempts a static write of each configured safe value. If the write cannot be confirmed, LDA reports **Safe output not confirmed**;
- on NI hardware the AI↔AO relationship is **unverified** until the loopback test passes; every file stores
  `sync_method` and `sync_status`.

## Known limitations (current version)
- The PCI-6281 samples AI channels sequentially. Recordings retain the multiplexing skew between channels.
- Legacy LDA V3 TDMS files open in the generic Data viewer. In 4.1.0-alpha.5 a channel missing both a root sampling rate and a valid waveform increment falls back to 1 S/s. Treat its displayed seconds and time-based exports as unverified until the acquisition rate is established. See [TDMS timing and sample indices](docs/DATA_FORMAT.md#sample-time).
- Camera (Windows): start NIS-Elements F, enable Live, then click **Microscope → NIS Live**.
  Keep NIS open and unminimized. The panel displays a read-only window preview; click again to stop it. Use the native NIS exposure controls and **Auto** to save TIFFs.
  On 64-bit Windows, install the cursor-free preview dependency with
  `.venv\Scripts\python -m pip install windows-capture==2.0.1` and restart the application.
  Set **Settings → Data → Media folder** to choose where the program archives photos and videos.
  Select the Cell, then press **Auto** in NIS. Photo names and suggested movie names use
  the Cell and the lipid type from experiment metadata (e.g. `Cell1_E.coli`).
  Toggle **Pipette** on to append the current number, and enter an optional **Note**
  such as `in water` or `Approached`. The media index always records the actual pipette.
  **Recent photos** lists the last 20 photos imported this session, newest first. Click a filename
  to view the saved image, then click **NIS Live** to resume live preview.
  Select the preview rectangle in the Microscope menu under **Live preview** after starting Live.
  With Live updating, click **Record**, enter a file name and click **Stop** to finish the MP4.
  The video uses the current preview crop, before scaling to the panel. With no crop it records the
  full NIS window. Photos and videos share the selected Cell and pipette media folder. Recording requires
  PySide6 6.8+ and an available MP4 encoder. Keep NIS unminimized during recording.
  Set the NIS auto-save folder and **Microscope → menu → Photos → Watch NIS save folder** to the same
  dedicated input folder, separate from the media archive. New files are copied unchanged after
  they stabilize. Pipette attribution uses the file modification time during this application session.
  Camera exposure timestamps and a calibrated scale bar are unavailable. Live preview requires the Qt Multimedia FFmpeg backend and
  validation on the lab Windows workstation. The folder import also works with NIS in a separate window.
- Amplifier telegraphs are not read; α/β/filter are entered manually. A gain change during a recording is stored
  by sample index in `calibration_json` and applied piecewise by the Data Viewer; the channel `scale` property is
  the value at the start of the file (from 4.1.0-alpha.14 also for the later files of a timed series).
- Automatic EP-step and repeated-recording intervals are software-timed (each trial/file itself is sample-exact).
- The output stream must be refilled within the lead time. Long operating-system stalls cause an underflow error,
  which stops acquisition, closes the recording and sets outputs safe. The status bar warns when margin is low.
- Software cannot guarantee safe outputs after power loss or a driver crash; true fail-safe needs hardware.
- Windows executable packaging (PyInstaller) not yet prepared.

Further documents: `docs/HARDWARE_VALIDATION.md`, `docs/DATA_FORMAT.md`, `docs/VERSIONING.md`, `CHANGELOG.md`.
