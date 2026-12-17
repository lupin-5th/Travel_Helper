import type { ChatMessage } from "@/types";
import { MessageItem } from "./MessageItem";

export interface MessageListProps {
  messages: ChatMessage[];
  streamingMessageId: string | null;
  onOpenItinerary: () => void;
}

export function MessageList({
  messages,
  streamingMessageId,
  onOpenItinerary,
}: MessageListProps) {
  return (
    <div className="space-y-7 pb-8">
      {messages.map((message) => (
        <MessageItem
          key={message.id}
          message={message}
          isStreaming={message.id === streamingMessageId}
          onOpenItinerary={onOpenItinerary}
        />
      ))}
    </div>
  );
}
