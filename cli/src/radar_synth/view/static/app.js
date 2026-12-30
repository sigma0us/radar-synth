import { ChirpView, chirpFormValues, readChirpForm } from "./chirp.js";
import { wireColourMenu } from "./colours.js";
import { $, MHZ, bandText, element, fillReadings, mhz, minus, offsetText, parseFrequency, plainMhz, signed } from "./format.js";
import { Plot, Waterfall } from "./plots.js";

const LEVEL_RANGE = [-130, 0];
const NOISE_RANGE = [-140, -40];
const WATERFALL_RANGE = [-120, -20];
const TRACK_SECONDS = 120;
const MIN_TRACK_RANGE_HZ = 20;
const STALE_MS = 4000;
const RETRY_MS = 1500;
const NOTICE_MS = 6000;
const NARROW_PX = 420;
const GAINS_DB = [0, 10, 20, 30, 40, 50, 60, 70];
const MARKS = { PASS: "✓ Pass", WARN: "! Marginal", INCONCLUSIVE: "? Unclear", FAIL: "✕ Fail" };
const VERDICTS = { PASS: "✓ Pass", WARN: "! Marginal", INCONCLUSIVE: "? Inconclusive", FAIL: "✕ Fail" };

// What the server last said, and what this page alone has chosen.
const model = {
  state: null, frame: null, canControl: false, socket: null,
  average: null, hold: null, viewKey: "", track: [], marker: null,
  frozen: false, maxHold: false, lastFrameAt: 0, refusedUntil: 0, refused: "",
};

const OFFSET_LABELS = {
  off: "Offset from the expected frequency (kHz)", on: "Offset from the signal (kHz)",
  lost: "Offset from the last signal (kHz)",
};

const spectrumPlot = new Plot($("spectrum"), {
  xLabel: OFFSET_LABELS.off, yLabel: "Level (dBFS)",
  xFormat: (v) => minus(Math.round(v / 1e3)), yFormat: minus, onClick: placeMarker,
});
const noisePlot = new Plot($("noise"), {
  xLabel: "Offset from the carrier (Hz)", yLabel: "dBc/Hz", logX: true,
  xFormat: (v) => (v >= 1e6 ? `${v / 1e6}M` : v >= 1e3 ? `${v / 1e3}k` : v), yFormat: minus,
});
const trackPlot = new Plot($("track"), {
  xLabel: "Seconds ago", yLabel: "Change (Hz)", xFormat: (v) => Math.abs(v), yFormat: (v) => minus(Number(v.toPrecision(6))),
});
const waterfall = new Waterfall($("waterfall"), {
  xLabel: OFFSET_LABELS.off, xFormat: (v) => minus(Math.round(v / 1e3)),
});
const sweepPlot = new Plot($("sweep"), {
  xLabel: "Frequency (MHz)", yLabel: "Level (dBFS)", xFormat: (v) => Math.round(v / MHZ), yFormat: minus,
});

const chirpView = new ChirpView();
const inChirpMode = () => model.state?.settings.mode === "chirp";
const heard = () => { model.lastFrameAt = Date.now(); showLink(); };

/* Connection */

function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/ws`);
  model.socket = socket;
  socket.onmessage = (event) => {
    const { kind, data } = JSON.parse(event.data);
    handlers[kind]?.(data);
  };
  socket.onclose = () => {
    model.socket = null;
    showControls();
    showLink();
    setTimeout(connect, RETRY_MS);
  };
}

function send(command) {
  if (isConnected()) model.socket.send(JSON.stringify(command));
}

const handlers = {
  welcome(data) {
    model.canControl = data.can_control;
    fillSelect($("span"), data.spans_hz.map((v) => [v, bandText(v)]));
    fillSelect($("rbw"), data.rbws_hz.map((v) => [v, bandText(v)]));
    fillSelect($("gain"), [["", "Auto"], ...GAINS_DB.map((v) => [v, `${v} dB`])]);
    if (model.state) showSettings(model.state.settings);
    showControls();
    showLink();
  },
  state(data) {
    model.state = data;
    document.body.dataset.mode = data.settings.mode;
    if (inChirpMode()) chirpView.expect(data.settings);
    suggestRanges(data);
    showSettings(data.settings);
    $("source").textContent = data.simulated ? `Simulated synth and ${data.radio}` : data.radio;
    showControls();
    showLink();
    showNotice();
  },
  chirp(data) {
    if (!inChirpMode()) return;
    heard();
    chirpView.receive(data);
    showNotice();
  },
  chirp_progress: (data) => { if (inChirpMode()) { heard(); chirpView.receiveProgress(data); } },
  frame(data) {
    if (inChirpMode()) return;
    heard();
    if (!model.frozen) showFrame(data);
  },
  check: showCheck,
  sweep: showSweep,
  steps: showSteps,
  refused(data) {
    model.refused = data.message;
    model.refusedUntil = Date.now() + NOTICE_MS;
    if (model.state) showSettings(model.state.settings, true);
    showNotice();
    setTimeout(showNotice, NOTICE_MS);
  },
};

function showLink() {
  const connected = isConnected();
  const link = $("link");
  link.classList.toggle("down", !connected);
  if (!connected) link.textContent = "Connection lost. Reconnecting";
  else if (model.state?.busy) link.textContent = "Live view paused while measuring";
  else if (Date.now() - model.lastFrameAt > STALE_MS) link.textContent = "Waiting for the radio";
  else link.textContent = model.canControl ? "Live" : "Live, view only";
}

/* Settings */

function fillSelect(select, options) {
  select.replaceChildren(...options.map(([value, text]) => new Option(text, value)));
}

const filled = {}; // what the page last put in each box

function fill(id, value) {
  $(id).value = filled[id] = String(value);
}

function isUntouched(id) {
  return $(id).value === (filled[id] ?? "");
}

function showSettings(settings, force = false) {
  const values = { centre: plainMhz(settings.centre_hz), span: settings.span_hz, rbw: settings.rbw_hz, gain: settings.gain_db ?? "" };
  Object.assign(values, chirpFormValues(settings));
  for (const [id, value] of Object.entries(values)) {
    // Typing is kept, but a box that merely has focus must not hold on to an old value.
    if (force || document.activeElement !== $(id) || isUntouched(id)) fill(id, value);
  }
  toggle($("follow"), settings.follow);
  for (const mode of ["cw", "chirp"]) toggle($(`mode-${mode}`), settings.mode === mode);
}

function suggestRanges({ settings, rf_min_hz: low, rf_max_hz: high }) {
  const centre = settings.centre_hz;
  const ranges = {
    "sweep-start": plainMhz(Math.max(low, centre - 200e6)),
    "sweep-stop": plainMhz(Math.min(high, centre + 200e6)),
    "steps-freqs": [-10e6, 0, 10e6].map((d) => plainMhz(centre + d)).join(", "),
  };
  for (const [id, value] of Object.entries(ranges)) if (isUntouched(id)) fill(id, value);
}

function readFrequency(id) {
  const hz = parseFrequency($(id).value);
  if (hz === null) handlers.refused({ message: `"${$(id).value}" is not a frequency. Enter MHz, for example 5800.` });
  return hz;
}

function configure({ follow, mode } = {}) {
  const { settings } = model.state;
  const next = { ...settings, follow: follow ?? settings.follow, mode: mode ?? settings.mode };
  if (next.mode === "chirp") {
    const { chirp, sweeps, detail, problem } = readChirpForm();
    if (problem) return handlers.refused({ message: problem });
    Object.assign(next, { chirp, sweeps, detail, centre_hz: Math.round(chirp.start_hz + chirp.bandwidth_hz / 2) });
  } else {
    next.centre_hz = readFrequency("centre");
    if (next.centre_hz === null) return;
  }
  Object.assign(next, {
    span_hz: Number($("span").value), rbw_hz: Number($("rbw").value), gain_db: $("gain").value === "" ? null : Number($("gain").value),
  });
  send({ action: "configure", settings: next });
}

const isConnected = () => model.socket?.readyState === WebSocket.OPEN;

// Controls work only while connected, so that no click is lost.
function showControls() {
  const busy = model.state?.busy ?? null;
  const usable = model.canControl && model.state !== null && isConnected();
  for (const control of document.querySelectorAll(".control")) control.disabled = !usable || busy !== null;
  const buttons = { check: ["check", "Run lock check"], sweep: ["sweep-run", "Start sweep"], steps: ["steps-run", "Start step test"] };
  for (const [job, [id, label]] of Object.entries(buttons)) {
    const mine = busy === job;
    $(id).textContent = mine ? "Cancel" : label;
    if (mine) $(id).disabled = !usable;
  }
  $("steps-next").disabled = !usable;
}

function runOrCancel(job, command) {
  if (model.state?.busy === job) return send({ action: "cancel" });
  const message = command();
  if (message) send({ action: job, ...message });
}

function showNotice() {
  const { state } = model;
  const frame = inChirpMode() ? chirpView.latest : model.frame;
  let text = "";
  if (Date.now() < model.refusedUntil) text = model.refused;
  else if (state?.error) text = `The radio reported a problem: ${state.error}. Trying again.`;
  else if (frame?.clipped) text = "The signal is clipping, so readings are wrong. Lower the gain or add attenuation.";
  else if (frame?.found === false || frame?.note) text = frame.message ?? frame.note;
  else if (frame?.carrier?.own_clock) text = "This line is the receiver's own clock, not the synth. Check that the synth is connected and on.";
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

/* Live view */

function resetTraces(key) {
  Object.assign(model, { viewKey: key, average: null, hold: null, track: [] });
  waterfall.clear();
}

function updateAverage(db) {
  const power = db.map((v) => 10 ** (v / 10));
  const weight = 1 / Number($("average").value);
  const old = model.average;
  model.average = old?.length === power.length ? old.map((v, i) => v + weight * (power[i] - v)) : power;
  return model.average.map((v) => 10 * Math.log10(v));
}

function showFrame(frame) {
  const key = [frame.centre_hz, frame.span_hz, frame.rbw_hz, frame.gain_db, frame.following !== "off"].join();
  if (key !== model.viewKey) resetTraces(key);
  model.frame = frame;
  const { db } = frame.trace;
  model.shown = updateAverage(db);
  if (model.maxHold) model.hold = model.hold ? model.hold.map((v, i) => Math.max(v, db[i])) : [...db];
  if (frame.carrier) model.track.push([frame.time, frame.carrier.freq_hz]);
  model.track = model.track.filter(([t]) => t > frame.time - TRACK_SECONDS);
  waterfall.add(db, [-frame.span_hz / 2, frame.span_hz / 2], WATERFALL_RANGE);
  drawSpectrum();
  drawNoise();
  drawTrack();
  showReadings();
  showSpurs();
  showNotice();
}

function levelAt(offset) {
  const { trace } = model.frame;
  const i = Math.max(0, Math.min(model.shown.length - 1, Math.round((offset - trace.start_hz) / trace.step_hz)));
  return { x: trace.start_hz + i * trace.step_hz, y: model.shown[i] };
}

function drawSpectrum() {
  const { frame, shown, hold } = model;
  if (!frame) return;
  const { trace, carrier, spurs } = frame;
  const signalAt = carrier ? carrier.freq_hz - frame.display_hz : null;
  spectrumPlot.options.xLabel = waterfall.plot.options.xLabel = OFFSET_LABELS[frame.following];
  const at = (i) => trace.start_hz + i * trace.step_hz;
  spectrumPlot.show([-frame.span_hz / 2, frame.span_hz / 2], LEVEL_RANGE, (plot) => {
    drawTolerance(plot, frame);
    if (hold) plot.line(hold, at, "second", 1.25);
    plot.line(shown, at, "trace");
    if (carrier) {
      plot.ticks(spurs.map((s) => {
        const x = signalAt + s.offset_hz;
        return { x, y: carrier.level_dbfs + s.dbc, label: minus(s.dbc.toFixed(0)) };
      }).filter((s) => Math.abs(s.x) < frame.span_hz / 2));
      const level = `${minus(carrier.level_dbfs.toFixed(1))} dBFS`;
      const roomy = plot.area.right - plot.area.left > NARROW_PX;
      plot.marker(signalAt, carrier.level_dbfs, roomy ? `${mhz(carrier.freq_hz)} MHz, ${level}` : level);
    }
    if (model.marker !== null) {
      const { x, y } = levelAt(model.marker);
      plot.marker(x, y, "Marker", 16);
    }
    plot.crosshair((x) => {
      const point = levelAt(x);
      return { x: point.x, label: `${offsetText(point.x)}, ${minus(point.y.toFixed(1))} dBFS` };
    });
  });
  const keys = [element("span", "Now", "key")];
  if (hold) keys.push(element("span", "Highest", "key second"));
  if (toleranceEdges(frame).some((x) => Math.abs(x) < frame.span_hz / 2)) keys.push(element("span", "Allowed error", "key limit"));
  $("spectrum-legend").replaceChildren(...keys);
  showFollowing(frame);
  showMarker();
}

// How far off a healthy synth may be, given both references.
function toleranceEdges(frame) {
  const allowed = (frame.centre_hz * model.state.tolerance_ppm) / 1e6;
  return [-allowed, allowed].map((edge) => frame.centre_hz + edge - frame.display_hz);
}

function showFollowing(frame) {
  const offset = offsetText(frame.display_hz - frame.centre_hz);
  const messages = {
    off: "", on: `Following, ${offset} from expected`, lost: `Signal lost, holding at ${offset} from expected`,
  };
  const text = messages[frame.following];
  if ($("follow-text").textContent !== text) $("follow-text").textContent = text;
}

function drawTolerance(plot, frame) {
  for (const edge of toleranceEdges(frame)) plot.dashed(edge, LEVEL_RANGE[0], edge, LEVEL_RANGE[1]);
}

function placeMarker(offset) {
  model.marker = offset;
  drawSpectrum();
}

function showMarker() {
  const { marker, frame } = model;
  $("clear-marker").hidden = marker === null;
  if (marker === null) {
    $("marker-text").textContent = "Click the trace to place a marker";
    return;
  }
  const { x, y } = levelAt(marker);
  const parts = [`Marker ${minus(y.toFixed(1))} dBFS`];
  if (frame.carrier) {
    parts.push(`${offsetText(x + frame.display_hz - frame.carrier.freq_hz)} and ${minus((y - frame.carrier.level_dbfs).toFixed(1))} dB from the peak`);
  }
  $("marker-text").textContent = parts.join(", ");
}

function drawNoise() {
  const noise = model.frame.phase_noise;
  if (!noise) {
    $("noise-text").textContent = "Phase noise needs a signal at least 20 dB above all the noise in the band, without clipping.";
    noisePlot.show([1e3, 1e6], NOISE_RANGE, () => {});
    return;
  }
  const spots = noise.spots.map((s) => `${minus(s.dbc_hz)} at ${bandText(s.offset_hz)}`).join(", ");
  const count = noise.snapshots === 1 ? "1 snapshot" : `${noise.snapshots} snapshots`;
  $("noise-text").textContent = `${spots} (dBc/Hz, ±${noise.uncertainty_db.toFixed(1)} dB from ${count}). Includes the receiver's own noise, so the synth is at least this good.`;
  const last = noise.offset_hz.length - 1;
  noisePlot.show([noise.offset_hz[0], noise.offset_hz[last]], NOISE_RANGE, (plot) => {
    const { close_in_band_hz: band, close_in_pass_dbc: pass } = model.state.limits;
    plot.line(noise.dbc_hz, (i) => noise.offset_hz[i], "trace");
    plot.dashed(band[0], pass, band[1], pass);
    plot.text("Limit", plot.px(band[1]) + 6, plot.py(pass));
    plot.crosshair((x) => {
      const i = noise.offset_hz.findIndex((v) => v >= x);
      return i < 0 ? null : { x: noise.offset_hz[i], label: `${bandText(Number(noise.offset_hz[i].toPrecision(3)))}, ${minus(noise.dbc_hz[i])} dBc/Hz` };
    });
  });
}

function drawTrack() {
  const { track, frame } = model;
  if (track.length < 2) {
    $("track-text").textContent = "Collecting frequency readings.";
    trackPlot.show([-TRACK_SECONDS, 0], [-100, 100], () => {});
    return;
  }
  const values = track.map(([, f]) => f);
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const [low, high] = [Math.min(...values) - mean, Math.max(...values) - mean];
  const reach = 1.2 * Math.max(MIN_TRACK_RANGE_HZ, -low, high);
  const seconds = Math.round(track.at(-1)[0] - track[0][0]);
  $("track-text").textContent = `Average ${mhz(mean, 6)} MHz. Moved ${(high - low).toFixed(1)} Hz peak to peak in ${seconds} s, including the receiver's own drift.`;
  trackPlot.show([-TRACK_SECONDS, 0], [-reach, reach], (plot) => {
    plot.line(values.map((v) => v - mean), (i) => track[i][0] - frame.time, "trace");
    plot.crosshair((x) => {
      const i = track.findIndex(([t]) => t - frame.time >= x);
      return i < 0 ? null : { x: track[i][0] - frame.time, label: `${mhz(values[i], 6)} MHz, ${signed(values[i] - mean, 1)} Hz` };
    });
  });
}

function showReadings() {
  const { carrier, phase_noise: noise, spurs, gain_db: gain, span_hz: span } = model.frame;
  $("frequency").textContent = carrier ? `${mhz(carrier.freq_hz, 6)} MHz` : "No signal";
  $("frequency").classList.toggle("none", !carrier);
  const rows = [["Receive gain", `${gain.toFixed(0)} dB`]];
  if (carrier) {
    rows.unshift(
      ["Error", `${offsetText(carrier.offset_hz)} (${signed(carrier.ppm, 2)} ppm)`],
      ["Level", `${minus(carrier.level_dbfs.toFixed(1))} dBFS`],
      ["Above noise", `${carrier.snr_db.toFixed(0)} dB`],
      ["Phase jitter", noise ? `${noise.jitter_deg.toFixed(2)}° rms` : "Signal too weak"],
      ["Strongest spur", spurs.length ? `${minus(spurs[0].dbc.toFixed(1))} dBc` : "None found"],
    );
  } else {
    rows.unshift(["Looked within", `${bandText(span)} span`]);
  }
  fillReadings($("readings"), rows);
}

/* Tables */

// The first column is text or a frequency; the rest are numbers unless the heading is "Note".
function fillTable(table, headings, rows, caption = "") {
  const cells = (tag, values) => {
    const row = document.createElement("tr");
    row.append(...values.map((v, i) => element(tag, v, i > 0 && headings[i] !== "Note" ? "number" : "")));
    return row;
  };
  table.replaceChildren();
  if (caption) table.append(element("caption", caption));
  if (rows.length) table.append(cells("th", headings), ...rows.map((r) => cells("td", r)));
}

function showSpurs() {
  const { spurs, carrier, clipped } = model.frame;
  const rows = spurs.map((s) => [offsetText(s.offset_hz), `${minus(s.dbc.toFixed(1))} dBc`]);
  const none = !carrier ? "No signal to compare with." : clipped ? "Not measured while clipping." : "None above −70 dBc in the captured band.";
  fillTable($("spurs"), ["From carrier", "Level"], rows, rows.length ? "From the synth or the receiver" : none);
}

/* Measurements on request */

function showCheck(result) {
  const verdict = $("verdict");
  const done = result.status === "done";
  verdict.className = `verdict ${done ? result.verdict : ""}`;
  verdict.textContent = done ? VERDICTS[result.verdict] : "";
  const running = "Checking. This takes a few seconds, longer if there is no signal.";
  const messages = { running, cancelled: "Cancelled.", failed: `Could not check: ${result.message}` };
  $("verdict-text").textContent = messages[result.status] ?? checkSummary(result);
  $("checks").replaceChildren(...(result.checks ?? []).map((check) => {
    const item = element("li", "", check.verdict);
    const name = check.name[0].toUpperCase() + check.name.slice(1);
    item.append(element("b", name), element("span", MARKS[check.verdict], "mark"), element("small", check.detail), element("small", `Limit: ${check.limit}`));
    return item;
  }));
}

function checkSummary(result) {
  const time = new Date(result.time * 1000).toLocaleTimeString();
  const found = result.found_hz ? ` Strongest signal nearby: ${mhz(result.found_hz)} MHz.` : "";
  const meaning = result.meaning[0].toUpperCase() + result.meaning.slice(1);
  return `${meaning}.${found} Checked at ${mhz(result.commanded_hz)} MHz, ${time}.`;
}

function signalNote(signal) {
  if (signal.own_clock) return "Receiver's own clock";
  if (signal.own_copy) return "Receiver's copy of a stronger signal";
  if (signal.clipped) return "Near clipping";
  return signal.reference_spur ? "Multiple of 100 MHz from the synth" : "";
}

function showSweep(result) {
  const running = result.status === "running";
  const messages = {
    running: `${Math.round(100 * (result.progress ?? 0))}% done`, cancelled: "Cancelled.",
    failed: `Could not sweep: ${result.message}`, done: result.signals?.length ? "" : "No signals found.",
  };
  $("sweep-text").textContent = messages[result.status];
  if (!result.trace) return;
  const { freq_hz: freqs, db } = result.trace;
  sweepPlot.show([result.start_hz, result.stop_hz], LEVEL_RANGE, (plot) => {
    plot.line(db, (i) => freqs[i], "trace");
    plot.crosshair((x) => {
      const i = freqs.findIndex((f) => f >= x);
      return i < 0 ? null : { x: freqs[i], label: `${mhz(freqs[i])} MHz, ${minus(db[i].toFixed(1))} dBFS` };
    });
  });
  const rows = result.signals.map((s) => [`${mhz(s.freq_hz)} MHz`, `${minus(s.level_dbfs.toFixed(1))} dBFS`, `${minus(s.dbc.toFixed(1))} dB`, signalNote(s)]);
  fillTable($("sweep-signals"), ["Frequency", "Level", "From strongest", "Note"], running ? [] : rows);
}

function showSteps(result) {
  const step = `Step ${result.index + 1} of ${result.count}.`;
  const messages = {
    waiting: `${step} Tune the synth to ${mhz(result.freq_hz ?? 0)} MHz, then measure.`,
    running: `${step} Measuring ${mhz(result.freq_hz ?? 0)} MHz.`,
    cancelled: "Cancelled. Tune the synth back to its usual frequency.",
    failed: `Could not finish: ${result.message}`,
    done: `${VERDICTS[result.verdict]}: ${result.detail}. Tune the synth back to its usual frequency.`,
  };
  $("steps-text").textContent = messages[result.status];
  $("steps-next").hidden = result.status !== "waiting";
  const rows = (result.measured ?? []).map((m) => [`${mhz(m.commanded_hz)} MHz`, m.error_hz === null ? "No signal" : offsetText(m.error_hz)]);
  fillTable($("steps-results"), ["Asked for", "Error"], rows);
}

/* Page controls */

function selectTab(tab) {
  for (const other of tab.parentElement.querySelectorAll('[role="tab"]')) {
    const chosen = other === tab;
    other.setAttribute("aria-selected", chosen);
    other.tabIndex = chosen ? 0 : -1;
    $(other.getAttribute("aria-controls")).hidden = !chosen;
  }
  if (tab.id === "tab-waterfall") waterfall.repaint();
  if (tab.id === "tab-past") chirpView.past.repaint();
}

function toggle(button, on) {
  button.setAttribute("aria-pressed", on);
  return on;
}

function wireControls() {
  wireColourMenu($("colours"));
  $("controls").addEventListener("submit", (e) => { e.preventDefault(); configure(); });
  const settings = ["centre", "span", "rbw", "gain", "chirp-start", "chirp-bandwidth", "chirp-time", "chirp-shape", "chirp-average", "chirp-detail"];
  for (const id of settings) $(id).addEventListener("change", () => configure());
  for (const mode of ["cw", "chirp"]) $(`mode-${mode}`).addEventListener("click", () => configure({ mode }));
  $("check").addEventListener("click", () => runOrCancel("check", () => ({})));
  $("follow").addEventListener("click", () => configure({ follow: !model.state.settings.follow }));
  $("noise-restart").addEventListener("click", () => send({ action: "restart_noise" }));
  $("maxhold").addEventListener("click", (e) => {
    model.maxHold = toggle(e.target, !model.maxHold);
    model.hold = null;
    drawSpectrum();
  });
  $("freeze").addEventListener("click", (e) => { model.frozen = toggle(e.target, !model.frozen); });
  $("clear-marker").addEventListener("click", () => { model.marker = null; drawSpectrum(); });
  $("steps-next").addEventListener("click", () => send({ action: "next_step" }));
  $("sweep-form").addEventListener("submit", (e) => {
    e.preventDefault();
    runOrCancel("sweep", () => {
      const [start, stop] = [readFrequency("sweep-start"), readFrequency("sweep-stop")];
      return start !== null && stop !== null && { start_hz: start, stop_hz: stop };
    });
  });
  $("steps-form").addEventListener("submit", (e) => {
    e.preventDefault();
    runOrCancel("steps", () => {
      const freqs = $("steps-freqs").value.split(/[\s,;]+/).filter(Boolean).map(parseFrequency);
      if (!freqs.includes(null)) return { freqs_hz: freqs };
      handlers.refused({ message: "Enter the step frequencies in MHz, separated by commas." });
      return null;
    });
  });
}

function wireTabs(list) {
  const tabs = [...list.querySelectorAll('[role="tab"]')];
  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (e) => {
      const move = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (!move) return;
      const next = tabs[(i + move + tabs.length) % tabs.length];
      selectTab(next);
      next.focus();
    });
  });
}

wireControls();
document.querySelectorAll('[role="tablist"]').forEach(wireTabs);
showControls();
connect();
setInterval(showLink, 1000);
