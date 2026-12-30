// Numbers and text, as every part of the page writes them.

export const $ = (id) => document.getElementById(id);
export const MHZ = 1e6;

export const signed = (value, digits) => (value < 0 ? "−" : "+") + Math.abs(value).toFixed(digits);
export const minus = (text) => String(text).replace("-", "−");
export const mhz = (hz, digits = 3) => (hz / MHZ).toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits });
export const plainMhz = (hz) => String(Number((hz / MHZ).toFixed(6)));

export function offsetText(hz) {
  const size = Math.abs(hz);
  if (size >= 1e6) return `${signed(hz / 1e6, 3)} MHz`;
  return size >= 1e3 ? `${signed(hz / 1e3, 2)} kHz` : `${signed(hz, 0)} Hz`;
}
export function bandText(hz) {
  return hz >= 1e6 ? `${hz / 1e6} MHz` : hz >= 1e3 ? `${hz / 1e3} kHz` : `${hz} Hz`;
}

// Accepts MHz, or a number followed by G, M or k.
export function parseFrequency(text) {
  const match = /^([\d.,]+)\s*([gmk]?)(hz)?$/i.exec(text.trim());
  if (!match) return null;
  const value = Number(match[1].replaceAll(",", ""));
  const scale = { g: 1e9, m: 1e6, k: 1e3, "": MHZ }[match[2].toLowerCase()];
  return Number.isFinite(value) ? Math.round(value * scale) : null;
}

// Accepts microseconds, or a number followed by ms or us. Returns seconds.
export function parseDuration(text) {
  const match = /^([\d.]+)\s*(us|µs|ms)?$/i.exec(text.trim());
  if (!match || !(Number(match[1]) > 0)) return null;
  return Number(match[1]) * (match[2]?.toLowerCase() === "ms" ? 1e-3 : 1e-6);
}

export function element(tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

export function fillReadings(list, rows) {
  list.replaceChildren(...rows.flatMap(([name, value]) => [element("dt", name), element("dd", value)]));
}
