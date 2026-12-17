import { useState } from "react";
import type { ChatMessage } from "@/types";
import { cn, formatRelativeTime } from "@/lib/utils";
import {
  CheckIcon,
  CompassIcon,
  CopyIcon,
  RouteIcon,
} from "@/components/ui/icons";
import { Markdown } from "./Markdown";
import { MessageStatus, ThinkingDots } from "./MessageStatus";
import { ToolCallList } from "./ToolCallList";

function CopyMessageButton({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(content);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1600);
        } catch {
          // 剪贴板不可用时保持原样，不提示虚假成功
        }
      }}
      className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
    >
      {copied ? <CheckIcon size={12} /> : <CopyIcon size={12} />}
      {copied ? "已复制" : "复制"}
    </button>
  );
}

function UserMessage({ message }: { message: ChatMessage }) {
  return (
    <div className="flex justify-end animate-message-in">
      <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-muted px-4 py-2.5 text-[14px] leading-6 text-foreground">
        {message.content}
      </div>
    </div>
  );
}

interface AssistantMessageProps {
  message: ChatMessage;
  isStreaming: boolean;
  /** 跳转到行程页（编辑在行程页的完整编辑器里完成） */
  onOpenItinerary: () => void;
}

function AssistantMessage({
  message,
  isStreaming,
  onOpenItinerary,
}: AssistantMessageProps) {
  const phase =
    message.phase ?? (message.content.trim() ? "completed" : "cancelled");
  const hasContent = message.content.trim().length > 0;
  const showThinking = !hasContent && (phase === "thinking" || phase === "tool");
  const showCaret = isStreaming && phase === "streaming" && hasContent;
  const showFooter =
    hasContent &&
    (phase === "completed" || phase === "cancelled" || phase === "error");

  return (
    <div className="group flex gap-3 animate-message-in">
      <div className="brand-gradient mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-white shadow-sm">
        <CompassIcon size={15} />
      </div>

      <div className="min-w-0 flex-1">
        <div className="mb-1.5 flex flex-wrap items-center gap-2">
          <span className="text-xs font-semibold text-foreground">旅行助手</span>
          <MessageStatus phase={phase} />
          <span className="text-[10px] text-muted-foreground/70 opacity-0 transition-opacity group-hover:opacity-100">
            {formatRelativeTime(message.createdAt)}
          </span>
        </div>

        {message.toolCalls && message.toolCalls.length > 0 ? (
          <ToolCallList toolCalls={message.toolCalls} />
        ) : null}

        <div className={cn("min-w-0", message.toolCalls?.length ? "mt-2.5" : "mt-1")}>
          {hasContent ? <Markdown content={message.content} /> : null}

          {showThinking ? (
            <ThinkingDots
              label={
                phase === "tool" ? "正在等待工具返回结果" : "正在规划你的行程"
              }
            />
          ) : null}

          {showCaret ? <span className="stream-caret" aria-hidden="true" /> : null}

          {phase === "completed" && !hasContent && !message.error ? (
            <p className="text-xs text-muted-foreground">后端没有返回内容。</p>
          ) : null}

          {message.error ? (
            <div className="mt-2 rounded-lg border border-destructive/25 bg-destructive/5 px-3 py-2 text-xs leading-5 text-destructive">
              {message.error}
            </div>
          ) : null}
        </div>

        {showFooter ? (
          <div className="mt-2 flex flex-wrap items-center gap-1">
            <CopyMessageButton content={message.content} />
            {phase === "completed" ? (
              <button
                type="button"
                onClick={onOpenItinerary}
                title="打开行程页编辑行程"
                className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <RouteIcon size={12} />
                编辑行程
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

export interface MessageItemProps {
  message: ChatMessage;
  isStreaming: boolean;
  onOpenItinerary: () => void;
}

export function MessageItem({
  message,
  isStreaming,
  onOpenItinerary,
}: MessageItemProps) {
  if (message.role === "user") {
    return <UserMessage message={message} />;
  }
  return (
    <AssistantMessage
      message={message}
      isStreaming={isStreaming}
      onOpenItinerary={onOpenItinerary}
    />
  );
}
