import type { Metadata } from "next";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Graph" };

export default function Page() {
  return (
    <TabGate section="graph" title="Graph">
      <h2 className="font-heading text-section">Graph</h2>
      <p className="mt-3 max-w-xl text-muted">
        The dependency graph is built in a later step.
      </p>
    </TabGate>
  );
}
