import { axe } from "vitest-axe";

/** Runs axe on rendered DOM and returns every violation, so a clean result is `[]`. */
export async function axeViolations(container: Element) {
  // jsdom has no layout, so colour contrast is covered by scripts/contrast.mjs instead.
  return (
    await axe(container, { rules: { "color-contrast": { enabled: false } } })
  ).violations;
}
