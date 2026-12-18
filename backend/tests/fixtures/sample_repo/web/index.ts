import { fetchJson } from "./api";
import { missing } from "./not-there";
import { render } from "./render";

export function start(): void {
  void fetchJson("/api");
  void render;
  void missing;
}
