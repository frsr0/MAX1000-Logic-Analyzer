# Capture Side Panels

**Directory:** `frontend/src/panels/`

The Capture page exposes these tabs:

| Panel | Purpose |
|---|---|
| `CaptureControls` | Source/acquisition/rate/depth/compression, validation findings, capture jobs |
| `ChannelPanel` | Visibility, names/colors, row height, physical mapping, buses |
| `TriggerPanel` | Hardware/post-capture trigger builder, search, auto-scope, navigation; the event sequence is a list of steps (`SequenceEditor`) with a JSON view |
| `DecoderPanel` | Add/configure/run/cancel/remove decoders; quality and event counts |
| `MeasurementPanel` | Create scoped measurements and compute cursor results |
| `AnalogPanel` | Spectrum, spectrogram, correlation, envelope, threshold, event-correlation analysis; charts open as main-view tabs, tables stay in the panel |
| `MarkerPanel` | Named markers: add, jump, note, remove; **Edit** changes label, note, colour, kind and position |
| `ExportPanel` | CSV, JSON, VCD, PulseView-VCD, NPZ, HTML, and PDF downloads |
| `RawInspector` | Bounded raw sample/value/hex inspection |
| `DashboardPanel` | Protocol activity, event/error density, decoder summaries, and unusual pulse widths per shown digital channel |
| `ChecksPanel` | Rules on decoded events, verdict per rule with a jump to the event, JUnit XML, copy the spec |
| `EyePanel` | Folded eye diagram of digital lines or analog voltage (optional differential subtract and threshold), with eye height and width; a folded "Eye settings" section adjusts window (UI), bins, max traces and (analog) hysteresis, trigger edge and holdoff, with a hint when settings change after a result; the chart opens as a main-view tab |
| `PersistencePanel` | Channel, trigger channel and edge, level, window and fade of the persistence display |
| `ReplayPanel` | Preview and play one or two captured digital channels out of a pin, once or looping ([guide](user-guide.md#replay-a-captured-waveform)) |

`PersistenceView` draws that display as a main-view tab of its own. It asks the
backend once for a finished capture, and while Live again after each answer
(a quarter of the Live window later, 20 to 250 ms; never two at once); it stops when the tab is left or closed, the
session changes, or Live ends. The accumulated picture stays with the tab.

### Analysis tabs in the main view

Charts are drawn full size in the big main area of the Capture page, not in the
~330 px side panel. A **Main view** tab strip (`role="tablist"`) sits above the
waveform: **Waveform** first, then one closable tab per computed analysis
(accessible names such as `Eye: a3 − a1` and `Close Eye: a3 − a1`; the strip
scrolls sideways on a phone). Computing in the Eye diagram or Analog panel opens
or replaces the tab for that analysis (one tab per kind and channel set, for
example `spectrum:a3`) and selects it. The panel keeps the numbers as text and a
**Show … in main view** button that re-opens a closed tab.

- Kinds: eye diagram, spectrum, spectrogram, envelope, XY scope and event
  correlation. Correlation and the threshold sweep are tables and stay in the
  Analog panel.
- Each tab shows its title, the key result lines as text (so an agent reading the
  page sees the numbers, not just pixels), and a chart canvas labelled
  `<title> chart` that fills the area and redraws on resize.
- The spectrum has a **Max frequency** control: Auto (four times the highest peak,
  so a 9600 baud signal is visible), Nyquist, or a fixed limit.
- The waveform and packet table stay mounted but hidden behind other tabs, so zoom,
  rows and selection survive; it redraws when shown again.
- Tabs belong to the session: they are dropped when another session opens. On a
  phone the setup panel closes itself when a result opens.
- State: `state/analysisViews.ts` (`useAnalysisViews`: `views`, `active`, `show`,
  `close`, `setActive`, `clearForSession`, `clear`). Drawing is in
  `panels/charts/` (`drawEye`, `drawAnalog`, `drawView`), shown by
  `panels/AnalysisView.tsx`.

Panels store small configuration/metadata in Zustand and leave waveform arrays
in the shared `WaveformView`. Actions that mutate hardware honor the current
control lock; analysis and navigation remain available in read-only mode.

Representative screenshots:

![Trigger builder](../../../frontend/test-results/screenshots/trigger-builder.png)

![Analog spectrum](../../../frontend/test-results/screenshots/analog-spectrum.png)

![Protocol dashboard](../../../frontend/test-results/screenshots/session-dashboard.png)

![Eye diagram in the main view](../../../frontend/test-results/screenshots/eye-main-view.png)

![Spectrogram in the main view](../../../frontend/test-results/screenshots/analog-spectrogram.png)

![Eye diagram on a phone](../../../frontend/test-results/screenshots/phone-eye-main-view.png)

![Export panel](../../../frontend/test-results/screenshots/exports.png)

![Persistence in the main view, Live on the board](../../../frontend/test-results/screenshots/persistence-live.png)

![Checks on decoded events](../../../frontend/test-results/screenshots/checks-panel.png)

![Replay](../../../frontend/test-results/screenshots/waveform-replay.png)
