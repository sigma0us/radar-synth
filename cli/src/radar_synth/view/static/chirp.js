// Chirp mode: one captured sweep at a time.

import { onColoursChange } from "./colours.js";
import { $, bandText, fillReadings, mhz, minus, offsetText, parseDuration, parseFrequency, plainMhz } from "./format.js";
import { Plot, TimeFrequencyMap, Waterfall, drawColourScale } from "./plots.js";

const RANGES_DB = [20, 30, 40, 50, 60, 80, 100]; // below the strongest point; the server sends 100
const USUAL_RANGE_DB = 60;
const RANGE_KEPT_AS = "radar-synth-range";
const PAST_SWEEPS = 60;
const PAST_RANGE = [-30, 0]; // dB from the highest
const MARGIN_FACTOR = 1.5; // the server shows this many bandwidths
const MOST_SPARE_HZ = 7.5e6; // or this much on either side of a sweep joined from several captures
const MIN_LEVEL_RANGE_DB = 6;

const NEW_CHIRP = { bandwidth_hz: 10e6, time_s: 100e-6, triangle: false };

const micros = (seconds, digits = 1) => `${(seconds * 1e6).toFixed(digits)} µs`;
const tidyMhz = (hz) => String(Number((hz / 1e6).toFixed(3)));
const wholeMhz = (hz) => (hz / 1e6).toFixed(2);
const tidyMicros = (seconds) => String(Number((seconds * 1e6).toFixed(3)));

// What to put in the chirp boxes, by element id.
export function chirpFormValues(settings) {
  const chirp = settings.chirp ?? { start_hz: settings.centre_hz, ...NEW_CHIRP };
  return {
    "chirp-start": plainMhz(chirp.start_hz), "chirp-bandwidth": plainMhz(chirp.bandwidth_hz),
    "chirp-time": tidyMicros(chirp.time_s), "chirp-shape": chirp.triangle ? "triangle" : "sawtooth",
    "chirp-average": settings.sweeps, "chirp-detail": settings.detail,
  };
}

// Returns the chirp in the boxes, or the problem with them.
export function readChirpForm() {
  const [start, bandwidth] = ["chirp-start", "chirp-bandwidth"].map((id) => parseFrequency($(id).value));
  const time = parseDuration($("chirp-time").value);
  if (start === null || bandwidth === null) return { problem: "Enter the start and bandwidth in MHz, for example 5800 and 10." };
  if (time === null) return { problem: "Enter the sweep time in microseconds, for example 100." };
  return {
    chirp: { start_hz: start, bandwidth_hz: bandwidth, time_s: time, triangle: $("chirp-shape").value === "triangle" },
    sweeps: Number($("chirp-average").value), detail: Number($("chirp-detail").value),
  };
}

function unpack(map) {
  const counts = Uint8Array.from(atob(map.levels), (c) => c.charCodeAt(0));
  return Float32Array.from(counts, (count) => map.low_db + map.db_per_count * count);
}

// Average power at each frequency over the sweep, relative to the highest.
function sweepSpectrum({ rows, columns, levels }) {
  const power = new Float64Array(columns);
  for (let i = 0; i < rows * columns; i++) power[i % columns] += 10 ** (levels[i] / 10);
  const highest = Math.max(...power);
  return Array.from(power, (p) => 10 * Math.log10(p / highest));
}

export class ChirpView {
  constructor() {
    this.latest = null; // the newest message, shown or not
    this.expected = null;
    this.progress = "";
    this.state = "running"; // or "waiting", for a single sweep, then "held"
    const across = { xLabel: "Frequency (MHz)", xFormat: tidyMhz };
    this.map = new TimeFrequencyMap($("chirp-map"), { ...across, yLabel: "Time into the sweep (µs)", yFormat: tidyMicros });
    this.past = new Waterfall($("chirp-past"), across, PAST_SWEEPS);
    this.level = new Plot($("chirp-level"), { ...across, yLabel: "Level (dBFS)", yFormat: minus });
    this.error = new Plot($("chirp-error"), {
      xLabel: "Time into the sweep (µs)", xFormat: tidyMicros, yLabel: "Error (kHz)", yFormat: (v) => minus(Number((v / 1e3).toPrecision(6))),
    });
    this.wireRange();
    $("chirp-run").addEventListener("click", () => this.enter("running"));
    $("chirp-single").addEventListener("click", () => this.enter("waiting"));
  }

  // Changes only how the sweep on show is drawn, so it works on a held one too.
  wireRange() {
    const select = $("chirp-range");
    select.replaceChildren(...RANGES_DB.map((db) => new Option(`${db} dB`, db)));
    const kept = Number(localStorage.getItem(RANGE_KEPT_AS));
    select.value = RANGES_DB.includes(kept) ? kept : USUAL_RANGE_DB;
    const update = () => {
      $("scale-low").textContent = `−${select.value} dB`;
      drawColourScale($("scale-strip"));
    };
    select.addEventListener("change", () => {
      localStorage.setItem(RANGE_KEPT_AS, select.value);
      if (this.peak !== undefined) this.map.setRange(this.range());
      update();
    });
    onColoursChange(update);
    update();
  }

  range() {
    return [this.peak - Number($("chirp-range").value), this.peak];
  }

  enter(state) {
    this.state = state;
    $("chirp-run").setAttribute("aria-pressed", state === "running");
    $("chirp-single").setAttribute("aria-pressed", state !== "running");
    this.showStatus();
  }

  showStatus(frame = null) {
    if (frame) [this.shownAt, this.averaged, this.slices] = [new Date(frame.time * 1000).toLocaleTimeString(), frame.averaged, frame.slices ?? 1];
    const several = [this.averaged > 1 && `average of ${this.averaged} sweeps`, this.slices > 1 && `joined from ${this.slices} captures`].filter(Boolean).join(", ");
    const newest = several ? several[0].toUpperCase() + several.slice(1) : "Newest whole sweep";
    const texts = { running: newest, waiting: "Waiting for the next sweep", held: `Held from ${this.shownAt}${several ? `, ${several}` : ""}` };
    const text = texts[this.state] + (this.state === "held" ? "" : this.progress);
    if ($("chirp-status").textContent !== text) $("chirp-status").textContent = text;
  }

  // A sweep too wide for one capture takes a while, so show how far it has come.
  receiveProgress({ done, count }) {
    this.progress = done < count ? `. Next: capture ${done + 1} of ${count}` : ". Joining";
    this.showStatus();
  }

  // A different chirp makes everything on show out of date.
  expect({ chirp, sweeps, detail }) {
    const key = JSON.stringify(chirp);
    const drawing = `${sweeps},${detail}`;
    const redraw = drawing !== this.drawing;
    this.drawing = drawing;
    if (key === this.key) {
      if (redraw && this.state === "held") this.enter("waiting"); // hold one made the new way
      return;
    }
    [this.key, this.expected, this.latest] = [key, chirp, null];
    [this.averaged, this.slices, this.progress] = [1, 1, ""];
    this.past.clear();
    this.clear("Looking for a sweep");
    this.enter("running");
  }

  clear(title) {
    const { start_hz: start, bandwidth_hz: bandwidth, time_s: time, triangle } = this.expected;
    const spare = Math.min(((MARGIN_FACTOR - 1) / 2) * bandwidth, MOST_SPARE_HZ);
    const [x, duration] = [[start - spare, start + bandwidth + spare], triangle ? 2 * time : time];
    this.map.clear(x, duration);
    this.error.show([0, duration], [-1e5, 1e5], () => {});
    this.level.show(x, [-60, 0], () => {});
    $("chirp-title").textContent = title;
    $("chirp-title").classList.add("none");
    $("error-text").textContent = "";
    fillReadings($("chirp-readings"), []);
  }

  receive(frame) {
    // Ignore what is left over from the previous settings.
    if (JSON.stringify(frame.chirp) !== this.key || `${frame.sweeps},${frame.detail}` !== this.drawing) return;
    this.latest = frame;
    this.progress = "";
    if (this.state === "held") return;
    if (!frame.found) {
      if (this.state === "running") this.clear("No sweep found");
      return;
    }
    this.show(frame);
    if (this.state === "waiting") this.enter("held");
    this.showStatus(frame);
  }

  show(frame) {
    const { map, readings } = frame;
    const levels = unpack(map);
    const x = [map.start_hz - map.step_hz / 2, map.start_hz + (map.columns - 0.5) * map.step_hz];
    this.peak = frame.peak_db;
    const { start_hz: start, stop_hz: stop, rate_hz_per_s: rate } = readings;
    const pausing = readings.pauses_s > 0; // so the frequency alone does not give the time
    this.map.show({ rows: map.rows, columns: map.columns, levels, range: this.range(), x, duration: map.duration_s }, (hz) => {
      const reached = !pausing && hz >= start && hz <= stop ? `, at ${micros((hz - start) / rate)}` : "";
      return { x: hz, label: `${mhz(hz)} MHz${reached}` };
    });
    this.past.add(sweepSpectrum({ rows: map.rows, columns: map.columns, levels }), x, PAST_RANGE);
    this.drawError(frame);
    this.drawLevel(frame, x);
    this.showReadings(frame);
  }

  drawError({ error, readings, map }) {
    if (!error) {
      $("error-text").textContent = "Only measured for a sweep that fits in one capture, up to about 10 MHz wide.";
      this.error.show([0, map.duration_s], [-1e5, 1e5], () => {});
      return;
    }
    const { settled_within_hz: within, settling_s: settling, straightness_hz: straightness, averaged_s: each } = readings;
    const settled = settling === null ? "" : ` Within ${bandText(Number(within.toPrecision(2)))} after ${micros(settling)}.`;
    $("error-text").textContent = `${(straightness / 1e3).toFixed(1)} kHz rms from a straight line once settled.${settled} Each point covers ${micros(each, 2)}.`;
    this.error.show([0, map.duration_s], [-3 * within, 3 * within], (plot) => {
      plot.line(error.hz, (i) => error.time_s[i], "trace");
      for (const edge of [-within, within]) plot.dashed(0, edge, map.duration_s, edge);
      plot.crosshair((t) => {
        const i = error.time_s.findIndex((v) => v >= t);
        return i < 0 ? null : { x: error.time_s[i], label: `${micros(error.time_s[i])}, ${offsetText(error.hz[i])}` };
      });
    });
  }

  drawLevel({ level }, x) {
    const [low, high] = [Math.min(...level.db), Math.max(...level.db)];
    const spare = Math.max(1, (MIN_LEVEL_RANGE_DB - (high - low)) / 2);
    this.level.show(x, [low - spare, high + spare], (plot) => {
      plot.line(level.db, (i) => level.freq_hz[i], "trace");
      plot.crosshair((hz) => {
        const i = level.freq_hz.findIndex((v) => v >= hz);
        return i < 0 ? null : { x: level.freq_hz[i], label: `${mhz(level.freq_hz[i])} MHz, ${minus(level.db[i].toFixed(1))} dBFS` };
      });
    });
  }

  showReadings({ readings: r, gain_db: gain, slices = 1 }) {
    const chirp = this.expected;
    const levels = [["Level", `${minus(r.level_dbfs.toFixed(1))} dBFS`], ["Receive gain", `${gain.toFixed(0)} dB`]];
    const rate = ["Rate", `${(r.rate_hz_per_s / 1e9).toFixed(2)} MHz/ms`];
    $("chirp-title").textContent = `${wholeMhz(r.start_hz)} to ${wholeMhz(r.stop_hz)} MHz`;
    $("chirp-title").classList.remove("none");
    if (slices > 1) {
      fillReadings($("chirp-readings"), [rate, [chirp.triangle ? "Up and down" : "Sweep", micros(r.period_s)], ["Pauses take", micros(r.pauses_s)], ...levels]);
      return;
    }
    const rows = [
      ["Start error", offsetText(r.start_hz - chirp.start_hz)],
      rate,
      [chirp.triangle ? "Up and down" : "Sweep", micros(r.period_s, 2)],
      ["Off a straight line", `${(r.straightness_hz / 1e3).toFixed(1)} kHz rms`],
    ];
    if (r.settling_s !== null) {
      rows.push([`Settles to ${bandText(Number(r.settled_within_hz.toPrecision(2)))}`, micros(r.settling_s)], ["Dips below start by", bandText(Number(r.dip_hz.toPrecision(2)))]);
    }
    rows.push(...levels);
    fillReadings($("chirp-readings"), rows);
  }
}
