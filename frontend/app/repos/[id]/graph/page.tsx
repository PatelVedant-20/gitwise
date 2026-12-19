import type { Metadata } from "next";
import { GraphView } from "@/components/graph/graph-view";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Graph" };

export default function Page() {
  return (
    <TabGate section="graph" title="Graph">
      <h2 className="sr-only">Graph</h2>
      <GraphView />
    </TabGate>
  );
}
