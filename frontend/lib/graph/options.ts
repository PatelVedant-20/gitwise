import type { GraphOptions } from "@/lib/api/endpoints";

export type GraphView = "dependencies" | "architecture";

export const MAX_DEPTH = 3;

export type GraphSettings = {
  view: GraphView;
  depth: number;
  external: boolean;
  expand: string[];
};

/** Reads the address, ignoring anything out of range, so a hand-edited link cannot break the page. */
export function readSettings(params: URLSearchParams): GraphSettings {
  const depth = Number(params.get("depth"));
  return {
    view:
      params.get("view") === "architecture" ? "architecture" : "dependencies",
    depth:
      Number.isInteger(depth) && depth >= 1 && depth <= MAX_DEPTH ? depth : 1,
    external: params.get("external") === "1",
    expand: [
      ...new Set(
        params.getAll("expand").filter((p) => p !== "" && p.length <= 1024),
      ),
    ].slice(0, 20),
  };
}

/** The address for a set of settings. Defaults are left out so the plain page has a plain link. */
export function settingsQuery(settings: GraphSettings): string {
  const params = new URLSearchParams();
  if (settings.view === "architecture") params.set("view", "architecture");
  if (settings.depth !== 1) params.set("depth", String(settings.depth));
  if (settings.external) params.set("external", "1");
  for (const path of settings.expand) params.append("expand", path);
  const query = params.toString();
  return query ? `?${query}` : "";
}

export function toGraphOptions(settings: GraphSettings): GraphOptions {
  return {
    depth: settings.depth,
    expand: settings.expand,
    external: settings.external,
  };
}
