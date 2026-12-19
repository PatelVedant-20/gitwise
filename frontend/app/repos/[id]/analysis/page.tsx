import type { Metadata } from "next";
import { AnalysisView } from "@/components/analysis/analysis-view";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Analysis" };

export default function Page() {
  return (
    <TabGate section="analysis" title="Analysis">
      <h2 className="sr-only">Analysis</h2>
      <AnalysisView />
    </TabGate>
  );
}
