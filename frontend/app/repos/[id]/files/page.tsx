import type { Metadata } from "next";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Files" };

export default function Page() {
  return (
    <TabGate section="files" title="Files">
      <h2 className="font-heading text-section">Files</h2>
      <p className="mt-3 max-w-xl text-muted">
        The file browser is built in a later step.
      </p>
    </TabGate>
  );
}
