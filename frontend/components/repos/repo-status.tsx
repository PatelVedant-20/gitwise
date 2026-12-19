import { StatusDot } from "@/components/ui/status-dot";
import { chunkText, stageLabel, type RepoState } from "@/lib/repos/status";

function ProgressBar({
  label,
  text,
  value,
}: {
  label: string;
  text: string;
  value: number;
}) {
  return (
    <div className="flex items-center gap-3">
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value}
        aria-valuetext={text}
        className="h-1 w-36 overflow-hidden rounded-full bg-rule"
      >
        <div className="h-full bg-ink" style={{ width: `${value}%` }} />
      </div>
      <span aria-hidden="true" className="tabular-nums font-medium">
        {value}%
      </span>
    </div>
  );
}

/** The Status cell: a dot and a word, or a progress bar while the repository is indexing. */
export function RepoStatus({
  state,
  name,
}: {
  state: RepoState;
  name: string;
}) {
  switch (state.kind) {
    case "ready":
      return <StatusDot tone="ok">Ready</StatusDot>;
    case "too_large":
      return <StatusDot tone="bad">Too large</StatusDot>;
    case "failed":
      return <StatusDot tone="bad">Failed</StatusDot>;
    case "waiting_for_quota":
      return (
        <div className="flex flex-col gap-2">
          <StatusDot tone="warn">Waiting for quota</StatusDot>
          <ProgressBar
            label={`${name} indexing progress`}
            text={`Embedding paused for quota, ${
              state.chunks ? `${chunkText(state.chunks)}, ` : ""
            }${state.progress}%`}
            value={state.progress}
          />
        </div>
      );
    case "working":
      return (
        <ProgressBar
          label={`${name} indexing progress`}
          text={`${stageLabel(state.stage)}, ${
            state.chunks ? `${chunkText(state.chunks)}, ` : ""
          }${state.progress}%`}
          value={state.progress}
        />
      );
  }
}
