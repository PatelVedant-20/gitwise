import { describe, expect, it } from "vitest";
import type { TreeNode } from "@/lib/api/types";
import { clampRange, filePageHref, parseLineHash } from "@/lib/files/hash";
import {
  ancestorsOf,
  countFiles,
  filterTree,
  findNode,
  visibleRows,
} from "@/lib/files/tree";

const file = (path: string): TreeNode => ({
  name: path.split("/").pop()!,
  path,
  kind: "file",
  loc: 1,
});
const dir = (path: string, children: TreeNode[]): TreeNode => ({
  name: path.split("/").pop() ?? "",
  path,
  kind: "dir",
  loc: 1,
  children,
});
const root = dir("", [
  dir("app", [file("app/main.py"), file("app/service.py")]),
  dir("web", [dir("web/ui", [file("web/ui/Button.tsx")])]),
  file("README.md"),
]);

describe("parseLineHash", () => {
  it("reads one line and ranges", () => {
    expect(parseLineHash("#L12")).toEqual({ start: 12, end: 12 });
    expect(parseLineHash("#L8-L13")).toEqual({ start: 8, end: 13 });
    expect(parseLineHash("L8-13")).toEqual({ start: 8, end: 13 });
    expect(parseLineHash("#L12-L12")).toEqual({ start: 12, end: 12 });
  });
  it("rejects anything else", () => {
    for (const hash of [
      "",
      "#",
      "#section",
      "#L0",
      "#L9-L3",
      "#L1-",
      "#La",
      "#L1-L2-L3",
      "#l5",
    ]) {
      expect(parseLineHash(hash)).toBeNull();
    }
  });
});

describe("clampRange and links", () => {
  it("keeps the range inside the file", () => {
    expect(clampRange({ start: 5, end: 99 }, 10)).toEqual({
      start: 5,
      end: 10,
    });
    expect(clampRange({ start: 11, end: 12 }, 10)).toBeNull();
    expect(clampRange(null, 10)).toBeNull();
  });
  it("encodes a path for the address", () => {
    expect(filePageHref(3, "src/a b/c&d.ts")).toBe(
      "/repos/3/files?path=src%2Fa%20b%2Fc%26d.ts",
    );
  });
});

describe("tree helpers", () => {
  it("shows a folder's children only when it is open", () => {
    expect(visibleRows(root, new Set(), false).map((r) => r.node.path)).toEqual(
      ["app", "web", "README.md"],
    );
    const rows = visibleRows(root, new Set(["app", "web"]), false);
    expect(rows.map((r) => r.node.path)).toEqual([
      "app",
      "app/main.py",
      "app/service.py",
      "web",
      "web/ui",
      "README.md",
    ]);
    expect(rows[1]).toMatchObject({
      depth: 2,
      posInSet: 1,
      setSize: 2,
      parent: "app",
    });
    expect(visibleRows(root, new Set(), true)).toHaveLength(7);
  });

  it("filters by path, keeping the folders that lead to a match", () => {
    const found = filterTree(root, "button")!;
    expect(countFiles(found)).toBe(1);
    expect(visibleRows(found, new Set(), true).map((r) => r.node.path)).toEqual(
      ["web", "web/ui", "web/ui/Button.tsx"],
    );
    expect(countFiles(filterTree(root, "nothing")!)).toBe(0);
    expect(filterTree(root, "  ")).toBe(root);
    expect(countFiles(filterTree(root, "APP/")!)).toBe(2);
  });

  it("finds the folders above a file and a node by path", () => {
    expect(ancestorsOf("web/ui/Button.tsx")).toEqual(["web", "web/ui"]);
    expect(ancestorsOf("README.md")).toEqual([]);
    expect(findNode(root, "web/ui/Button.tsx")?.name).toBe("Button.tsx");
    expect(findNode(root, "nope")).toBeNull();
  });
});
