import type { Metadata } from "next";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Overview" };

export default function Page() {
  return (
    <TabGate section="overview" title="Overview">
      <h2 className="font-heading text-section">Overview</h2>
      <p className="mt-3 max-w-xl text-muted">
        The overview is built in the next step.
      </p>
    </TabGate>
  );
}
