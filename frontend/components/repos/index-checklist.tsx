import type { ChecklistItem, StepState } from "@/lib/repos/overview";
import { cn } from "@/lib/utils";

const SPOKEN: Record<StepState, string> = {
  done: "Done:",
  active: "In progress:",
  pending: "Waiting:",
  paused: "Paused:",
  failed: "Failed:",
};

const MARK: Record<StepState, string> = {
  done: "✓",
  active: "…",
  pending: "○",
  paused: "‖",
  failed: "✕",
};
const COLOR: Record<StepState, string> = {
  done: "text-ok",
  active: "text-ink",
  pending: "text-muted",
  paused: "text-warn",
  failed: "text-bad",
};

/** The index steps with a mark, and a spoken prefix so state never depends on the mark alone. */
export function IndexChecklist({ items }: { items: readonly ChecklistItem[] }) {
  return (
    <ul role="list" className="mt-4 space-y-3">
      {items.map((item) => (
        <li key={item.id} className="flex gap-3">
          <span
            aria-hidden="true"
            className={cn(
              "w-4 shrink-0 text-center font-semibold",
              COLOR[item.state],
            )}
          >
            {MARK[item.state]}
          </span>
          <span className={item.state === "pending" ? "text-muted" : undefined}>
            <span className="sr-only">{SPOKEN[item.state]} </span>
            {item.label}
          </span>
        </li>
      ))}
    </ul>
  );
}
