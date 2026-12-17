import { useCallback, useEffect, useRef, useState } from "react";
import type { ProviderId, TravelConfig, TripSession } from "@/types";
import { Button } from "@/components/ui/button";
import { ArrowDownIcon } from "@/components/ui/icons";
import { cn } from "@/lib/utils";
import { ChatHeader } from "./ChatHeader";
import { Composer } from "./Composer";
import type { ComposerHandle } from "./Composer";
import { MessageList } from "./MessageList";
import { WelcomeEmpty } from "./WelcomeEmpty";

export interface ChatPanelProps {
  activeSession: TripSession | null;
  streaming: { sessionId: string; messageId: string } | null;
  providerId: ProviderId;
  providerLabel: string | null;
  providerIssue: string | null;
  config: TravelConfig;
  backendConfigured: boolean;
  resolvedTheme: "light" | "dark";
  tripPanelOpen: boolean;
  onSend: (prompt: string) => boolean;
  onStop: () => void;
  /** 跳转到行程页（编辑行程不再走旧回调） */
  onOpenItinerary: () => void;
  onOpenSidebar: () => void;
  onOpenSettings: () => void;
  onToggleTripPanel: () => void;
  onToggleTheme: () => void;
}

export function ChatPanel({
  activeSession,
  streaming,
  providerId,
  providerLabel,
  providerIssue,
  config,
  backendConfigured,
  resolvedTheme,
  tripPanelOpen,
  onSend,
  onStop,
  onOpenItinerary,
  onOpenSidebar,
  onOpenSettings,
  onToggleTripPanel,
  onToggleTheme,
}: ChatPanelProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<ComposerHandle>(null);
  const autoScrollRef = useRef(true);
  const [draft, setDraft] = useState("");
  const [showScrollButton, setShowScrollButton] = useState(false);

  const messages = activeSession?.messages ?? [];
  const activeSessionKey = activeSession?.id ?? "none";
  const streamingHere =
    streaming !== null && streaming.sessionId === activeSession?.id;
  const streamingMessageId = streamingHere ? streaming?.messageId ?? null : null;
  const isStreaming = streaming !== null;

  const scrollToBottom = useCallback((behavior: ScrollBehavior = "smooth") => {
    const element = scrollRef.current;
    if (!element) return;
    element.scrollTo({ top: element.scrollHeight, behavior });
    autoScrollRef.current = true;
    setShowScrollButton(false);
  }, []);

  // 切换会话：重置草稿、回到顶部状态并滚动到底部
  useEffect(() => {
    setDraft("");
    autoScrollRef.current = true;
    setShowScrollButton(false);
    const frame = window.requestAnimationFrame(() => {
      const element = scrollRef.current;
      if (!element) return;
      // 空会话展示欢迎页，从顶部开始；已有消息则回到最新一条
      element.scrollTop =
        (activeSession?.messages.length ?? 0) > 0 ? element.scrollHeight : 0;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [activeSession, activeSessionKey]);

  // 消息 / 流式内容变化时保持滚动（用户主动上滑后停止自动跟随）
  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    const lastMessage = messages[messages.length - 1];
    const shouldStick = autoScrollRef.current || lastMessage?.role === "user";
    if (!shouldStick) return;
    const frame = window.requestAnimationFrame(() => {
      if (element) element.scrollTop = element.scrollHeight;
    });
    return () => window.cancelAnimationFrame(frame);
  }, [messages]);

  const handleScroll = () => {
    const element = scrollRef.current;
    if (!element) return;
    const distance = element.scrollHeight - element.scrollTop - element.clientHeight;
    const atBottom = distance < 96;
    autoScrollRef.current = atBottom;
    setShowScrollButton(!atBottom && messages.length > 0);
  };

  const handlePickPrompt = (prompt: string) => {
    setDraft(prompt);
    window.requestAnimationFrame(() => composerRef.current?.focus());
  };

  const handleSend = (text: string) => {
    const accepted = onSend(text);
    if (accepted) {
      autoScrollRef.current = true;
      setShowScrollButton(false);
    }
    return accepted;
  };

  return (
    <section className="chat-surface flex min-w-0 flex-1 flex-col bg-background">
      <ChatHeader
        title={activeSession?.title ?? "新的行程"}
        isStreamingHere={streamingHere}
        providerLabel={providerLabel}
        providerIssue={providerIssue}
        onOpenSidebar={onOpenSidebar}
        onOpenSettings={onOpenSettings}
        onToggleTripPanel={onToggleTripPanel}
        tripPanelOpen={tripPanelOpen}
        resolvedTheme={resolvedTheme}
        onToggleTheme={onToggleTheme}
      />

      <div className="relative min-h-0 flex-1">
        <div
          ref={scrollRef}
          onScroll={handleScroll}
          className="scrollbar-thin h-full overflow-y-auto"
        >
          <div className="mx-auto w-full max-w-3xl px-4 pt-6 sm:px-6">
            {messages.length === 0 ? (
              <WelcomeEmpty
                onPickPrompt={handlePickPrompt}
                providerIssue={providerIssue}
                providerLabel={providerLabel}
                config={config}
                onOpenSettings={onOpenSettings}
                backendConfigured={backendConfigured}
              />
            ) : (
              <MessageList
                messages={messages}
                streamingMessageId={streamingMessageId}
                onOpenItinerary={onOpenItinerary}
              />
            )}
          </div>
        </div>

        {showScrollButton ? (
          <Button
            variant="outline"
            size="sm"
            onClick={() => scrollToBottom()}
            className="absolute bottom-4 left-1/2 -translate-x-1/2 rounded-full bg-card/95 shadow-md backdrop-blur animate-overlay-in"
          >
            <ArrowDownIcon size={13} />
            回到底部
          </Button>
        ) : null}
      </div>

      <div className={cn("relative shrink-0 bg-gradient-to-t from-background via-background to-background/0 pt-1.5")}>
        <Composer
          ref={composerRef}
          value={draft}
          onChange={setDraft}
          onSend={handleSend}
          onStop={onStop}
          isStreaming={isStreaming}
          streamingElsewhere={isStreaming && !streamingHere}
          providerLabel={providerLabel}
          providerId={providerId}
          providerIssue={providerIssue}
          onOpenSettings={onOpenSettings}
          backendConfigured={backendConfigured}
        />
      </div>
    </section>
  );
}
