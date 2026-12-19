import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { checkContrast, readTokens } from "../../scripts/contrast.mjs";

describe("design token contrast", () => {
  const css = readFileSync(resolve(process.cwd(), "app/globals.css"), "utf8");
  const results = checkContrast(readTokens(css));

  it.each(results)("$fg on $bg meets $min:1 ($use)", ({ pass, value }) => {
    expect(pass, `ratio was ${value.toFixed(2)}`).toBe(true);
  });
});
