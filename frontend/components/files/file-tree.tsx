"use client";

import { useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { TreeNode } from "@/lib/api/types";
import { ancestorsOf, visibleRows } from "@/lib/files/tree";
import { cn } from "@/lib/utils";

type Props = {
  root: TreeNode;
  selected: string | null;
  /** True while a search is active: every folder shown is open. */
  openAll: boolean;
  label: string;
  onSelect: (path: string) => void;
};

/**
 * The folder tree, using the WAI-ARIA tree pattern: one tab stop, arrow keys to move, Right and
 * Left to open and close folders, Enter or Space to open a file. Rows are a flat list with their
 * level, so it stays cheap for large repositories.
 */
export function FileTree({ root, selected, openAll, label, onSelect }: Props) {
  const [open, setOpen] = useState<ReadonlySet<string>>(
    () => new Set(selected ? ancestorsOf(selected) : []),
  );
  const [focused, setFocused] = useState<string | null>(null);
  const container = useRef<HTMLUListElement>(null);

  // A file chosen from outside (a link) opens the folders above it.
  const [seen, setSeen] = useState(selected);
  if (selected !== seen) {
    setSeen(selected);
    if (selected)
      setOpen((prev) => new Set([...prev, ...ancestorsOf(selected)]));
  }

  const rows = useMemo(
    () => visibleRows(root, open, openAll),
    [root, open, openAll],
  );
  const paths = rows.map((r) => r.node.path);
  const current =
    focused !== null && paths.includes(focused)
      ? focused
      : selected !== null && paths.includes(selected)
        ? selected
        : (paths[0] ?? null);

  function focusRow(path: string) {
    setFocused(path);
    container.current
      ?.querySelector<HTMLElement>(`[data-path="${CSS.escape(path)}"]`)
      ?.focus();
  }

  function toggle(path: string, to: boolean) {
    setOpen((prev) => {
      const next = new Set(prev);
      if (to) next.add(path);
      else next.delete(path);
      return next;
    });
  }

  function onKeyDown(event: KeyboardEvent<HTMLUListElement>) {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const index = rows.findIndex((r) => r.node.path === current);
    const row = rows[index];
    if (!row) return;
    const isOpen = openAll || open.has(row.node.path);
    let handled = true;
    switch (event.key) {
      case "ArrowDown":
        if (rows[index + 1]) focusRow(rows[index + 1].node.path);
        break;
      case "ArrowUp":
        if (rows[index - 1]) focusRow(rows[index - 1].node.path);
        break;
      case "Home":
        focusRow(rows[0].node.path);
        break;
      case "End":
        focusRow(rows[rows.length - 1].node.path);
        break;
      case "ArrowRight":
        if (row.node.kind === "dir") {
          if (!isOpen) toggle(row.node.path, true);
          else if (rows[index + 1]?.parent === row.node.path)
            focusRow(rows[index + 1].node.path);
        }
        break;
      case "ArrowLeft":
        if (row.node.kind === "dir" && isOpen && !openAll)
          toggle(row.node.path, false);
        else if (row.parent !== null) focusRow(row.parent);
        break;
      case "Enter":
      case " ":
        if (row.node.kind === "dir") {
          if (!openAll) toggle(row.node.path, !isOpen);
        } else onSelect(row.node.path);
        break;
      default:
        handled = false;
    }
    if (handled) event.preventDefault();
  }

  return (
    <ul
      ref={container}
      role="tree"
      aria-label={label}
      onKeyDown={onKeyDown}
      className="font-mono text-sm"
    >
      {rows.map(({ node, depth, posInSet, setSize }) => {
        const isDir = node.kind === "dir";
        const isOpen = openAll || open.has(node.path);
        const isSelected = node.path === selected;
        return (
          <li
            key={node.path}
            role="treeitem"
            data-path={node.path}
            tabIndex={node.path === current ? 0 : -1}
            aria-level={depth}
            aria-setsize={setSize}
            aria-posinset={posInSet}
            aria-expanded={isDir ? isOpen : undefined}
            aria-selected={isDir ? undefined : isSelected}
            onFocus={() => setFocused(node.path)}
            onClick={(event) => {
              event.stopPropagation();
              if (isDir) {
                if (!openAll) toggle(node.path, !isOpen);
              } else onSelect(node.path);
            }}
            style={{ paddingLeft: `${(depth - 1) * 1.25 + 0.75}rem` }}
            className={cn(
              "flex min-h-9 cursor-pointer items-center gap-2 border-l-[3px] py-1 pr-2 outline-offset-[-2px]",
              isSelected
                ? "border-ink bg-rule/40"
                : "border-transparent hover:bg-rule/25",
            )}
          >
            <span aria-hidden="true" className="w-3 shrink-0 text-muted">
              {isDir ? (isOpen ? "▾" : "▸") : ""}
            </span>
            <span className="min-w-0 break-all">
              {isDir ? `${node.name}/` : node.name}
            </span>
          </li>
        );
      })}
    </ul>
  );
}
