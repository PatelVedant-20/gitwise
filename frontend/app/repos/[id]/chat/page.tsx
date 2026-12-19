import type { Metadata } from "next";
import { ChatView } from "@/components/chat/chat-view";
import { TabGate } from "@/components/repos/tab-gate";

export const metadata: Metadata = { title: "Chat" };

export default function ChatPage() {
  return (
    <TabGate section="chat" title="Chat">
      <h2 className="sr-only">Chat</h2>
      <ChatView />
    </TabGate>
  );
}
