import type { Metadata } from "next";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Chat" };

export default function Page() {
  return (
    <TabGate section="chat" title="Chat">
      <h2 className="font-heading text-section">Chat</h2>
      <p className="mt-3 max-w-xl text-muted">Chat is built in a later step.</p>
    </TabGate>
  );
}
