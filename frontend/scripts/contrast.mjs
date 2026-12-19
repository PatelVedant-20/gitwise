// Checks the colour tokens in app/globals.css against WCAG AA. Run: pnpm run contrast
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

export function readTokens(css) {
  const tokens = {};
  for (const [, name, value] of css.matchAll(
    /--([a-z-]+):\s*(#[0-9a-f]{6})\s*;/gi,
  )) {
    tokens[name] = value.toLowerCase();
  }
  return tokens;
}

function luminance(hex) {
  const [r, g, b] = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function ratio(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const TEXT = 4.5;
const UI = 3;

/** [foreground, background, minimum ratio, what it is used for] */
export const PAIRS = [
  ["ink", "bg", TEXT, "body text on the page"],
  ["ink", "code", TEXT, "code text"],
  ["ink", "paper", TEXT, "input text"],
  ["ink", "marker", TEXT, "text on a cited line"],
  ["ink", "marker-hover", TEXT, "text on a hovered citation"],
  ["muted", "bg", TEXT, "secondary text on the page"],
  ["muted", "code", TEXT, "line numbers"],
  ["muted", "paper", TEXT, "placeholder text"],
  ["muted", "marker", TEXT, "line numbers on a cited line"],
  ["paper", "ink", TEXT, "text on the primary button"],
  ["warn", "bg", TEXT, "amber text on the page"],
  ["ok", "bg", TEXT, "green check marks"],
  ["bad", "bg", TEXT, "red text on the page"],
  ["control", "bg", UI, "input and secondary button borders on the page"],
  ["control", "paper", UI, "input border against its white fill"],
  ["ink", "bg", UI, "focus outline"],
  ["ok", "bg", UI, "status dot"],
  ["warn", "bg", UI, "status dot and notice rule"],
  ["bad", "bg", UI, "status dot and notice rule"],
];

export function checkContrast(tokens) {
  return PAIRS.map(([fg, bg, min, use]) => {
    const value = ratio(tokens[fg], tokens[bg]);
    return { fg, bg, min, use, value, pass: value >= min };
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const css = readFileSync(
    new URL("../app/globals.css", import.meta.url),
    "utf8",
  );
  const results = checkContrast(readTokens(css));
  for (const r of results) {
    const status = r.pass ? "PASS" : "FAIL";
    console.log(
      `${status}  ${r.value.toFixed(2).padStart(5)}:1  (min ${r.min})  ${r.fg} on ${r.bg}  ${r.use}`,
    );
  }
  if (results.some((r) => !r.pass)) process.exit(1);
}
