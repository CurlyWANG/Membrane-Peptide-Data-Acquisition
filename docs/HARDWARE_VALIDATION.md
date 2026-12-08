# Hardware validation checklist (PCI-6281 + Axopatch 200B)

Use this checklist to qualify the acquisition setup on the lab PC. For routine startup on an already qualified setup, follow the [operator guide](USER_GUIDE.md). Keep the sample disconnected for steps 1–6. Record the date, operator, LDA version, profile, channel order, sampling rate, AO lead, expected and measured values, and the test TDMS filename. Mark AI/AO synchronization verified only for a configuration covered by a passing step 3.

1. **Discovery.** Hardware configuration → Backend NI-DAQmx → Scan. Device name, product (PCI-6281), serial and
   channel lists appear. Without the driver an explicit message is shown and Simulation is not substituted.
2. **Channel check.** Configure inputs/outputs to match the actual wiring; Check must report no problems.
3. **AI/AO loopback (synchronization).** Disconnect the amplifier. Use AO0 → AI0 loopback, record AI0, and use a dedicated profile with scale 1, offset 0 and unit V for both channels. Run three 0.1 s holds at 0 V, 1 V and 0 V, in order, at 50 kS/s with **Save** on.
   - Open the completed TDMS and check for gaps. In file-relative sample coordinates, let `s` be the `protocol_start` marker's `file_sample`. The **Command** rising edge should be at `s + 5000` and the falling edge at `s + 10000`. The first 5,000 samples of the protocol are the initial 0 V hold.
   - For each edge, find the first sample across the 0.5 V midpoint in the direction of travel on **Command** and **Raw**. Record `Raw index − Command index` separately for rise and fall. The lab checklist expects a stable 0–1 sample offset over ten runs. Repeat for AI1 and record each input's offset and scan order. An out-of-range or varying result leaves synchronization unverified.
4. **Output return.** In loopback, arm and set 1 V. Use F12 and observe the return to the configured safe value with the monitor still running. Use an independent measurement with a time reference to measure request-to-output latency. The acceptance target is the configured safe value within one configured AO lead. Log the lead, observed delay and steady value. Repeat with Disarm during a protocol. Finally stop monitoring and check the steady output with a meter after the tasks close. Treat a **Safe output not confirmed** message as requiring an independent check.
5. **Voltage scaling.** Restore the amplifier profile and model cell. With zero offsets and the 100 mV/V external-command input selected, a +100 mV command corresponds to +1.0 V at AO0. For a voltage monitor configured as 10×, a +1.0 V monitor signal converts to +100 mV in LDA. Record the raw voltages, displayed values, port labels and gains separately. If the rig uses the 20 mV/V command input, the same command requires +5.0 V at AO0. The monitor conversion still follows its own gain.
6. **Current scaling.** Model cell or known resistor (e.g. 1 GΩ): 100 mV step → 100 pA. Check at α = 1, 10, 100
   and β = 1, 0.1.
7. **Protocol sample boundaries.** With no active manual recording, pre/post-record both zero and **Save** on, a 2 s step at 50 kS/s produces exactly 100,000 samples per
   channel and the Command channel matches the protocol preview.
8. **Multichannel sampling.** 4 inputs at 50 kS/s (200 kS/s aggregate) run 10 min without errors.
9. **Long recording.** 1 h continuous recording at 50 kS/s: `file_status = completed`, `integrity = ok`,
   sample count = duration × rate, no "Output buffer margin" warnings. Check disk throughput.
10. **Error handling.** Unplug nothing; instead use a bad configuration (e.g. wrong device name) and confirm an
    explicit error. Fill a small USB disk during recording to confirm the disk-error path.

For the 4.1.0-alpha.6 stop/restart check, repeat steps 3 and 4 across monitoring sessions. Confirm each new session starts disarmed, the measured output reaches the configured safe level after stopping, and the new file's command steps match its input edges. If a hang recurs, retain the matching `lda-YYYYMMDD.log`, `lda-YYYYMMDD-hang-PID.log` and the affected recording. The progress counters in the hang log are software observations. Verify the output voltage independently.

Simulation mode never counts as validation of steps 3–10.
