import type { Metadata } from "next";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Analysis" };

export default function Page() {
  return (
    <TabGate section="analysis" title="Analysis">
      <h2 className="font-heading text-section">Analysis</h2>
      <p className="mt-3 max-w-xl text-muted">
        Analysis is built in a later step.
      </p>
    </TabGate>
  );
}
