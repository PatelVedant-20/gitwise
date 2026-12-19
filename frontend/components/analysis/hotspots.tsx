import Link from "next/link";
import { Table, Td, Th } from "@/components/ui/table";
import type { Analysis } from "@/lib/api/types";
import { filePageHref } from "@/lib/files/hash";

type Props = { analysis: Analysis; repoId: number };

const filePath = (path: string, repoId: number) => (
  <Link
    href={filePageHref(repoId, path)}
    className="inline-block break-all py-1 font-mono underline-offset-4 hover:underline"
  >
    {path}
  </Link>
);

/** Files that change often and are complex, ranked by a combined score. */
export function Hotspots({ analysis, repoId }: Props) {
  const report = analysis.hotspots;
  if (!report) return <NotComputed what="Hotspots have" />;
  if (report.hotspots.length === 0) {
    return <p className="text-muted">No hotspots were found.</p>;
  }
  const notes = analysis.notes ?? {};
  return (
    <div>
      {!report.churn_available ? (
        <p className="mb-3 text-sm text-muted">
          Change history was not available, so changes are shown as a dash and
          the ranking uses complexity only.
        </p>
      ) : null}
      <Table caption="Tech debt hotspots" className="min-w-[34rem] text-sm">
        <thead>
          <tr>
            <Th>File</Th>
            <Th numeric>Changes</Th>
            <Th numeric>Max complexity</Th>
            <Th numeric>Score</Th>
          </tr>
        </thead>
        <tbody>
          {report.hotspots.map((h) => (
            <tr key={h.path}>
              <Th
                scope="row"
                className="border-b border-rule align-top font-normal text-ink"
              >
                {filePath(h.path, repoId)}
                {notes[`hotspot:${h.path}`] ? (
                  <span className="mt-1 block font-sans text-muted">
                    {notes[`hotspot:${h.path}`]}
                  </span>
                ) : null}
              </Th>
              <Td numeric className="align-top">
                {report.churn_available ? h.churn : "–"}
              </Td>
              <Td numeric className="align-top">
                {h.max_ccn}
              </Td>
              <Td numeric className="align-top font-semibold text-ink">
                {h.score.toFixed(2)}
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
    </div>
  );
}

const REASON: Record<string, string> = {
  complex_function: "complex function",
  large_file: "large file",
};

/** Files over the size or complexity limits. */
export function FlaggedFiles({ analysis, repoId }: Props) {
  const report = analysis.complexity;
  if (!report) return <NotComputed what="Complexity figures have" />;
  if (report.flagged.length === 0) {
    return (
      <p className="text-muted">
        No files are over the size or complexity limits.
      </p>
    );
  }
  const notes = analysis.notes ?? {};
  const { function_ccn, file_lines } = report.thresholds;
  return (
    <div>
      <p className="mb-3 text-sm text-muted">
        Flagged when a function&apos;s complexity is over {function_ccn} or a
        file has more than {file_lines.toLocaleString("en")} lines.
      </p>
      <Table caption="Large or complex files" className="min-w-[36rem] text-sm">
        <thead>
          <tr>
            <Th>File</Th>
            <Th numeric>Lines</Th>
            <Th numeric>Max complexity</Th>
            <Th>Why</Th>
          </tr>
        </thead>
        <tbody>
          {report.flagged.map((f) => (
            <tr key={f.path}>
              <Th
                scope="row"
                className="border-b border-rule align-top font-normal text-ink"
              >
                {filePath(f.path, repoId)}
                {notes[`complexity:${f.path}`] ? (
                  <span className="mt-1 block font-sans text-muted">
                    {notes[`complexity:${f.path}`]}
                  </span>
                ) : null}
              </Th>
              <Td numeric className="align-top">
                {f.loc.toLocaleString("en")}
              </Td>
              <Td numeric className="align-top">
                {f.max_ccn ?? "–"}
              </Td>
              <Td className="align-top">
                {f.reasons.map((r) => REASON[r] ?? r).join(", ")}
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
      {report.flagged_total > report.flagged.length ? (
        <p className="mt-2 text-sm text-muted">
          Showing {report.flagged.length} of {report.flagged_total} flagged
          files.
        </p>
      ) : null}
    </div>
  );
}

export function NotComputed({ what }: { what: string }) {
  return <p className="text-muted">{what} not been computed yet.</p>;
}
