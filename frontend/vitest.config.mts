import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./", import.meta.url)) },
  },
  test: {
    environment: "jsdom",
    include: ["tests/unit/**/*.test.{ts,tsx}"],
    setupFiles: ["tests/setup.ts"],
    coverage: {
      provider: "v8",
      // Everything that ships, whether or not a test imports it, so an untested file counts.
      include: [
        "app/**/*.{ts,tsx}",
        "components/**/*.{ts,tsx}",
        "lib/**/*.{ts,tsx}",
        "auth.ts",
        "proxy.ts",
      ],
      // Generated or declaration-only files have nothing to test.
      exclude: ["**/*.d.ts"],
      reporter: ["text-summary", "text", "json-summary"],
      // Measured on 20 December 2026: statements 95.8, branches 91.8, functions 95.5, lines
      // 96.3. The gate sits a few points below so an honest change does not trip it, and above
      // the roadmap's 70%. The 0% files are Next.js page and layout wrappers, which the browser
      // tests cover and this runner cannot. Lower a number only on purpose.
      thresholds: { statements: 90, branches: 85, functions: 90, lines: 90 },
    },
  },
});
