import { Table, Td, Th } from "@/components/ui/table";
import { CHART_HEIGHT, weeklyBars } from "@/lib/analysis/derive";

const WIDTH = 600;

type Props = {
  weekly: readonly { week_start: string; commits: number }[];
  windowWeeks: number;
};

/** Commits per week as bars. The latest week is dark. A table under it has the exact numbers. */
export function WeeklyChart({ weekly, windowWeeks }: Props) {
  if (weekly.length === 0)
    return <p className="text-muted">No commits were found in this period.</p>;
  const bars = weeklyBars(weekly, WIDTH);
  const busiest = weekly.reduce((a, b) => (b.commits > a.commits ? b : a));
  const latest = weekly[weekly.length - 1];
  const summary = `Commits per week over ${weekly.length} weeks. The busiest week, starting ${busiest.week_start}, had ${busiest.commits}. The latest week had ${latest.commits}.`;

  return (
    <div>
      <svg
        role="img"
        aria-label={summary}
        viewBox={`0 0 ${WIDTH} ${CHART_HEIGHT + 2}`}
        preserveAspectRatio="none"
        className="block h-40 w-full max-w-2xl"
      >
        {bars.map((bar) => (
          <rect
            key={bar.x}
            x={bar.x}
            y={bar.y}
            width={bar.width}
            height={bar.height}
            className={bar.latest ? "fill-ink" : "fill-control"}
          />
        ))}
        <line
          x1="0"
          x2={WIDTH}
          y1={CHART_HEIGHT + 1}
          y2={CHART_HEIGHT + 1}
          stroke="var(--color-ink)"
          strokeWidth="1.5"
        />
      </svg>
      <div className="mt-1 flex max-w-2xl justify-between text-sm text-muted">
        <span>{windowWeeks} weeks ago</span>
        <span>This week</span>
      </div>
      <details className="mt-3">
        <summary className="inline-block cursor-pointer py-1 text-sm underline underline-offset-4">
          Show the numbers as a table
        </summary>
        <div className="mt-3 max-w-md">
          <Table caption="Commits per week" className="text-sm">
            <thead>
              <tr>
                <Th>Week starting</Th>
                <Th numeric>Commits</Th>
              </tr>
            </thead>
            <tbody>
              {[...weekly].reverse().map((w) => (
                <tr key={w.week_start}>
                  <Th
                    scope="row"
                    className="border-b border-rule font-normal text-ink"
                  >
                    {w.week_start}
                  </Th>
                  <Td numeric>{w.commits}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </div>
      </details>
    </div>
  );
}
