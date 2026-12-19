import type { Metadata } from "next";
import { FilesView } from "@/components/files/files-view";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Files" };

export default function Page() {
  return (
    <TabGate section="files" title="Files">
      <h2 className="sr-only">Files</h2>
      <FilesView />
    </TabGate>
  );
}
