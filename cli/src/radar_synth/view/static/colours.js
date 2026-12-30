// Colours for levels, from weakest to strongest.

const darkMode = window.matchMedia("(prefers-color-scheme: dark)");
const KEPT_AS = "radar-synth-colours";

// The dataviz blue ramp; the end nearest the page colour means no signal.
const BLUE = "ffffff cce3fd 9dc8f7 6aabf1 338ced 2370cd 1757ac 0e3d7e";
const BLUE_DARK = "191919 0e3d7e 1757ac 2370cd 338ced 6aabf1 9dc8f7 cce3fd";

// Sampled from Matplotlib: viridis and magma (CC0), and Google's turbo (Apache 2.0).
const VIRIDIS = `440154 470d60 48186a 482374 472d7b 453781 424086 3e4989 3b528b 375b8d 33638d
  2f6b8e 2c728e 297a8e 26828e 23898e 21918c 1f988b 1fa088 22a785 28ae80 32b67a
  3fbc73 4ec36b 5ec962 70cf57 84d44b 98d83e addc30 c2df23 d8e219 ece51b fde725`;
const MAGMA = `000004 030312 0a0822 130d34 1d1147 29115a 36106b 440f76 51127c 5d177f 6a1c81
  762181 832681 902a81 9c2e7f aa337d b73779 c43c75 d0416f dc4869 e75263 ef5d5e
  f56b5c f9795d fc8961 fd9869 fea772 feb67c fec488 fed395 fde2a3 fcf0b2 fcfdbf`;
const TURBO = `30123b 392a73 4040a2 4456c7 466be3 4680f6 4294ff 37a8fa 28bceb 1ccdd8 18ddc2
  1fe9af 32f298 4ef97d 6dfe62 8bff4b a4fc3c b9f635 cdec34 dfdf37 eecf3a f8be39
  fdac34 fe962b fb7e21 f46617 eb500e df3f08 d02f05 be2102 a91601 920b01 7a0403`;

function rampTable(stops) {
  const colours = stops.split(/\s+/).map((hex) => [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16)));
  return Array.from({ length: 256 }, (_, i) => {
    const at = (i / 255) * (colours.length - 1);
    const k = Math.min(colours.length - 2, Math.floor(at));
    return colours[k].map((c, j) => c + (at - k) * (colours[k + 1][j] - c));
  });
}

const same = (stops) => ({ light: rampTable(stops), dark: rampTable(stops) });
const MAPS = {
  blue: { light: rampTable(BLUE), dark: rampTable(BLUE_DARK) },
  viridis: same(VIRIDIS), magma: same(MAGMA), turbo: same(TURBO),
};
const NAMES = [["blue", "Blue"], ["viridis", "Viridis"], ["magma", "Magma"], ["turbo", "Turbo"]];

const listeners = [];
let chosen = localStorage.getItem(KEPT_AS);
if (!Object.hasOwn(MAPS, chosen ?? "")) chosen = "blue";

// 256 [red, green, blue] entries.
export const colourTable = () => MAPS[chosen][darkMode.matches ? "dark" : "light"];

export function wireColourMenu(select) {
  select.replaceChildren(...NAMES.map(([name, title]) => new Option(title, name)));
  select.value = chosen;
  select.addEventListener("change", () => {
    chosen = select.value;
    localStorage.setItem(KEPT_AS, chosen);
    for (const listener of listeners) listener();
  });
}

export function onColoursChange(listener) {
  listeners.push(listener);
  darkMode.addEventListener("change", listener);
}
