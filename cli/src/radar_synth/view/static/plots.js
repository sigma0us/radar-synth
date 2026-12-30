// Canvas plots. Each one is drawn whole from the data it is given.

import { colourTable, onColoursChange } from "./colours.js";

const MARGIN = { left: 58, right: 14, top: 10, bottom: 40 };
const FONT = '12px "Avenir Next", "Segoe UI", Roboto, system-ui, sans-serif';
const TICK_SPACING_PX = { x: 72, y: 34 };
const LABEL_CLEARANCE_PX = 26;

const darkMode = window.matchMedia("(prefers-color-scheme: dark)");

export function colour(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();
}

export function niceTicks(low, high, wanted) {
  const rough = (high - low) / Math.max(1, wanted);
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= rough);
  const ticks = [];
  for (let i = Math.ceil(low / step - 1e-9); i * step <= high + step * 1e-9; i++) ticks.push(i * step);
  return ticks;
}

function logTicks(low, high) {
  const ticks = [];
  for (let p = Math.ceil(Math.log10(low) - 1e-9); 10 ** p <= high; p++) ticks.push(10 ** p);
  return ticks;
}

export class Plot {
  // options: xLabel, yLabel, xFormat, yFormat, logX, onHover(x | null), onClick(x)
  constructor(canvas, options) {
    this.canvas = canvas;
    this.options = { xFormat: String, yFormat: String, ...options };
    this.ctx = canvas.getContext("2d");
    this.hoverX = null;
    this.paint = null;
    new ResizeObserver(() => this.redraw()).observe(canvas);
    darkMode.addEventListener("change", () => this.redraw());
    canvas.addEventListener("pointermove", (e) => this.hover(e));
    canvas.addEventListener("pointerleave", () => { this.hoverX = null; this.redraw(); });
    canvas.addEventListener("click", (e) => {
      if (this.x && this.options.onClick) this.options.onClick(this.valueAt(e));
    });
  }

  hover(event) {
    if (!this.x) return;
    this.hoverX = this.valueAt(event);
    this.redraw();
  }

  valueAt(event) {
    const { left, right } = this.area;
    const px = Math.min(right, Math.max(left, event.offsetX));
    const share = (px - left) / (right - left);
    const [low, high] = this.x;
    return this.options.logX ? low * (high / low) ** share : low + share * (high - low);
  }

  // paint(plot) does the drawing, so that a resize or hover can repeat it.
  show(x, y, paint) {
    [this.x, this.y, this.paint] = [x, y, paint];
    this.redraw();
  }

  redraw() {
    const { clientWidth: width, clientHeight: height } = this.canvas;
    if (!width || !height) return;
    const scale = Math.min(window.devicePixelRatio || 1, 2);
    const [w, h] = [Math.round(width * scale), Math.round(height * scale)];
    if (this.canvas.width !== w || this.canvas.height !== h) [this.canvas.width, this.canvas.height] = [w, h];
    this.ctx.setTransform(scale, 0, 0, scale, 0, 0);
    this.ctx.clearRect(0, 0, width, height);
    this.ctx.font = FONT;
    this.area = { left: MARGIN.left, right: width - MARGIN.right, top: MARGIN.top, bottom: height - MARGIN.bottom };
    if (!this.paint) return;
    this.drawAxes();
    this.paint(this);
  }

  px(value) {
    const [low, high] = this.x;
    const share = this.options.logX ? Math.log(value / low) / Math.log(high / low) : (value - low) / (high - low);
    return this.area.left + share * (this.area.right - this.area.left);
  }

  py(value) {
    const [low, high] = this.y;
    return this.area.bottom - ((value - low) / (high - low)) * (this.area.bottom - this.area.top);
  }

  drawAxes() {
    const { ctx, area, options } = this;
    const xTicks = options.logX ? logTicks(...this.x) : niceTicks(...this.x, (area.right - area.left) / TICK_SPACING_PX.x);
    const yTicks = options.yLabel ? niceTicks(Math.min(...this.y), Math.max(...this.y), (area.bottom - area.top) / TICK_SPACING_PX.y) : [];
    ctx.strokeStyle = colour("grid");
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (const t of xTicks) { ctx.moveTo(this.px(t), area.top); ctx.lineTo(this.px(t), area.bottom); }
    for (const t of yTicks) { ctx.moveTo(area.left, this.py(t)); ctx.lineTo(area.right, this.py(t)); }
    ctx.stroke();
    ctx.fillStyle = colour("quiet");
    ctx.textBaseline = "top";
    ctx.textAlign = "center";
    for (const t of xTicks) ctx.fillText(options.xFormat(t), this.px(t), area.bottom + 6);
    ctx.fillText(options.xLabel, (area.left + area.right) / 2, area.bottom + 23);
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (const t of yTicks) ctx.fillText(options.yFormat(t), area.left - 7, this.py(t));
    if (options.yLabel) this.drawYLabel();
  }

  drawYLabel() {
    const { ctx, area } = this;
    ctx.save();
    ctx.translate(11, (area.top + area.bottom) / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.textAlign = "center";
    ctx.fillText(this.options.yLabel, 0, 0);
    ctx.restore();
  }

  clipped(draw) {
    const { ctx, area } = this;
    ctx.save();
    ctx.beginPath();
    ctx.rect(area.left, area.top, area.right - area.left, area.bottom - area.top);
    ctx.clip();
    draw(ctx);
    ctx.restore();
  }

  // xAt(i) gives the position of point i. A null value breaks the line.
  line(values, xAt, name, width = 1.5) {
    this.clipped((ctx) => {
      ctx.strokeStyle = colour(name);
      ctx.lineWidth = width;
      ctx.lineJoin = "round";
      ctx.beginPath();
      let pen = false;
      for (let i = 0; i < values.length; i++) {
        if (values[i] === null) { pen = false; continue; }
        const [x, y] = [this.px(xAt(i)), this.py(values[i])];
        if (pen) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        pen = true;
      }
      ctx.stroke();
    });
  }

  dashed(x1, y1, x2, y2, name = "quiet") {
    this.clipped((ctx) => {
      ctx.strokeStyle = colour(name);
      ctx.lineWidth = 1.5;
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(this.px(x1), this.py(y1));
      ctx.lineTo(this.px(x2), this.py(y2));
      ctx.stroke();
    });
  }

  text(content, x, y, align = "left") {
    const { ctx, area } = this;
    const inside = Math.max(area.top + 8, Math.min(area.bottom - 8, y));
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.strokeStyle = colour("surface"); // An outline keeps text readable over a trace.
    ctx.lineWidth = 4;
    ctx.lineJoin = "round";
    ctx.strokeText(content, x, inside);
    ctx.fillStyle = colour("ink");
    ctx.fillText(content, x, inside);
  }

  // rise lifts the label clear of the trace.
  marker(x, y, label, rise = 0) {
    const { ctx, area } = this;
    const [cx, cy] = [this.px(x), Math.max(area.top + 5, this.py(y))];
    if (cx < area.left || cx > area.right) return;
    ctx.beginPath();
    ctx.arc(cx, cy, 4, 0, 2 * Math.PI);
    ctx.fillStyle = colour("marker");
    ctx.strokeStyle = colour("surface");
    ctx.lineWidth = 2;
    ctx.fill();
    ctx.stroke();
    const onRight = cx + 12 + ctx.measureText(label).width < area.right;
    this.text(label, cx + (onRight ? 10 : -10), cy - rise, onRight ? "left" : "right");
  }

  // Spur ticks: labelled strongest first, skipping any label that would overlap another.
  ticks(points) {
    const { ctx } = this;
    const taken = [];
    for (const { x, y, label } of points) {
      const [cx, cy] = [this.px(x), this.py(y)];
      if (taken.some((t) => Math.abs(t - cx) < LABEL_CLEARANCE_PX)) continue;
      taken.push(cx);
      ctx.strokeStyle = colour("quiet");
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(cx, cy - 4);
      ctx.lineTo(cx, cy - 12);
      ctx.stroke();
      this.text(label, cx, cy - 20, "center");
    }
  }

  crosshair(describe) {
    if (this.hoverX === null) return;
    const found = describe(this.hoverX);
    if (!found) return;
    const { ctx, area } = this;
    const cx = this.px(found.x);
    ctx.strokeStyle = colour("quiet");
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx, area.top);
    ctx.lineTo(cx, area.bottom);
    ctx.stroke();
    const width = ctx.measureText(found.label).width + 14;
    const left = cx + 8 + width > area.right ? cx - 8 - width : cx + 8;
    ctx.fillStyle = colour("surface");
    ctx.strokeStyle = colour("line");
    ctx.fillRect(left, area.bottom - 30, width, 24);
    ctx.strokeRect(left, area.bottom - 30, width, 24);
    this.text(found.label, left + 7, area.bottom - 18);
  }
}

// Colours a grid of levels. levelAt(row, column) is in the units of range, which is [lowest, highest].
function shade(image, width, rows, levelAt, [low, high]) {
  [image.width, image.height] = [width, rows];
  const ctx = image.getContext("2d");
  const pixels = ctx.createImageData(width, rows);
  const table = colourTable();
  for (let row = 0; row < rows; row++) {
    for (let i = 0; i < width; i++) {
      const level = levelAt(row, i);
      if (level === undefined) continue;
      const step = Math.max(0, Math.min(255, Math.round((255 * (level - low)) / (high - low))));
      const at = 4 * (row * width + i);
      pixels.data.set(table[step], at);
      pixels.data[at + 3] = 255;
    }
  }
  ctx.putImageData(pixels, 0, 0);
}

function placeImage(image, { ctx, area }) {
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(image, area.left, area.top, area.right - area.left, area.bottom - area.top);
}

// Shrinks a map to the pixels it will cover, keeping the strongest level in each, so that no part
// of a thin line is skipped.
function shrink({ rows, columns, levels }, { left, right, top, bottom }) {
  const down = Math.min(rows, Math.max(1, Math.floor((bottom - top) * devicePixelRatio)));
  const across = Math.min(columns, Math.max(1, Math.floor((right - left) * devicePixelRatio)));
  if (down === rows && across === columns) return { rows, columns, levels };
  const kept = new Float32Array(down * across).fill(-Infinity);
  for (let row = 0; row < rows; row++) {
    const start = Math.floor((row * down) / rows) * across;
    for (let i = 0; i < columns; i++) {
      const at = start + Math.floor((i * across) / columns);
      kept[at] = Math.max(kept[at], levels[row * columns + i]);
    }
  }
  return { rows: down, columns: across, levels: kept };
}

// Frequency across, time down, starting from zero at the top.
export class TimeFrequencyMap {
  constructor(canvas, options) {
    this.plot = new Plot(canvas, options);
    this.image = document.createElement("canvas");
    this.map = null;
    onColoursChange(() => this.repaint());
  }

  // map: rows, columns, levels, range, x and duration. describe(x) labels the crosshair.
  show(map, describe) {
    [this.map, this.describe] = [map, describe];
    this.repaint();
  }

  setRange(range) {
    if (this.map) this.map.range = range;
    this.repaint();
  }

  clear(x, duration) {
    this.map = null;
    this.plot.show(x, [duration, 0], () => {});
  }

  repaint() {
    const { map } = this;
    if (!map) return;
    let shadedFor = null; // moving the crosshair draws again, at the same size
    this.plot.show(map.x, [map.duration, 0], (plot) => {
      const size = JSON.stringify(plot.area);
      if (size !== shadedFor) {
        const { rows, columns, levels } = shrink(map, plot.area);
        shade(this.image, columns, rows, (row, i) => levels[row * columns + i], map.range);
        shadedFor = size;
      }
      placeImage(this.image, plot);
      plot.crosshair(this.describe);
    });
  }
}

export class Waterfall {
  constructor(canvas, options, rows = 240) {
    this.plot = new Plot(canvas, options);
    this.rows = rows;
    this.image = document.createElement("canvas");
    this.clear();
    onColoursChange(() => this.repaint());
  }

  clear() {
    this.history = [];
  }

  // Keeps history even while hidden, so opening the tab shows the recent past.
  add(levels, x, range) {
    if (this.history.length && this.history[0].length !== levels.length) this.clear();
    this.history.unshift(levels);
    this.history.length = Math.min(this.history.length, this.rows);
    [this.x, this.range] = [x, range];
    if (this.plot.canvas.clientWidth) this.repaint();
  }

  repaint() {
    if (!this.history.length) return;
    shade(this.image, this.history[0].length, this.rows, (row, i) => this.history[row]?.[i], this.range);
    this.plot.show(this.x, [0, 1], (plot) => placeImage(this.image, plot));
  }
}

// A strip of the colours in use, weakest first.
export function drawColourScale(canvas) {
  shade(canvas, 256, 1, (_row, i) => i, [0, 255]);
}
