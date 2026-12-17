import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
} from "react";
import type { KeyboardEvent } from "react";
import type { ProviderId } from "@/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  AlertCircleIcon,
  ArrowUpIcon,
  CloudIcon,
  ServerIcon,
  SettingsIcon,
  StopIcon,
} from "@/components/ui/icons";

export interface ComposerHandle {
  focus: () => void;
}

export interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  /** 返回 true 表示消息已被接受（用于清空输入框） */
  onSend: (value: string) => boolean;
  onStop: () => void;
  isStreaming: boolean;
  streamingElsewhere?: boolean;
  providerLabel: string | null;
  providerId: ProviderId;
  providerIssue: string | null;
  onOpenSettings: () => void;
  backendConfigured: boolean;
}

export const Composer = forwardRef<ComposerHandle, ComposerProps>(
  function Composer(
    {
      value,
      onChange,
      onSend,
      onStop,
      isStreaming,
      streamingElsewhere = false,
      providerLabel,
      providerId,
      providerIssue,
      onOpenSettings,
      backendConfigured,
    },
    ref,
  ) {
    const textareaRef = useRef<HTMLTextAreaElement>(null);
    const composingRef = useRef(false);

    useImperativeHandle(ref, () => ({
      focus: () => textareaRef.current?.focus({ preventScroll: true }),
    }));

    // textarea 自适应高度（最多 180px）
    useEffect(() => {
      const element = textareaRef.current;
      if (!element) return;
      element.style.height = "auto";
      element.style.height = `${Math.min(element.scrollHeight, 180)}px`;
    }, [value]);

    useEffect(() => {
      textareaRef.current?.focus({ preventScroll: true });
    }, []);

    const canSend = value.trim().length > 0 && !isStreaming;

    const submit = () => {
      const text = value.trim();
      if (!text || isStreaming) return;
      const accepted = onSend(text);
      if (accepted) onChange("");
    };

    const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
      if (event.key !== "Enter" || event.shiftKey) return;
      if (composingRef.current || event.nativeEvent.isComposing) return;
      event.preventDefault();
      submit();
    };

    return (
      <div className="mx-auto w-full max-w-3xl px-3 pb-3 sm:px-6 sm:pb-5">
        <div
          className={cn(
            "rounded-2xl border border-border bg-card shadow-[0_10px_30px_-18px_rgba(15,23,42,0.45)] transition-shadow",
            "focus-within:border-primary/45 focus-within:ring-2 focus-within:ring-ring/20",
          )}
        >
          <textarea
            ref={textareaRef}
            value={value}
            rows={1}
            onChange={(event) => onChange(event.target.value)}
            onKeyDown={handleKeyDown}
            onCompositionStart={() => {
              composingRef.current = true;
            }}
            onCompositionEnd={() => {
              composingRef.current = false;
            }}
            placeholder="描述你的旅行需求：目的地、日期、偏好、预算…"
            aria-label="输入旅行需求"
            className="scrollbar-thin block max-h-[180px] min-h-[54px] w-full resize-none bg-transparent px-4 pb-1 pt-3.5 text-[14px] leading-6 text-foreground outline-none placeholder:text-muted-foreground/65"
          />

          <div className="flex items-center justify-between gap-2 px-2.5 pb-2.5">
            <div className="flex min-w-0 items-center gap-1 px-1">
              {providerIssue ? (
                <button
                  type="button"
                  onClick={onOpenSettings}
                  title={providerIssue}
                  className="flex max-w-full items-center gap-1.5 rounded-md px-1.5 py-1 text-[11px] text-amber-600 transition-colors hover:bg-amber-500/10 dark:text-amber-300"
                >
                  <AlertCircleIcon size={12} />
                  <span className="truncate">模型未配置 · 去配置</span>
                </button>
              ) : (
                <span className="flex min-w-0 items-center gap-1.5 px-1 py-1 text-[11px] text-muted-foreground">
                  {providerId === "ollama" ? (
                    <ServerIcon size={12} />
                  ) : (
                    <CloudIcon size={12} />
                  )}
                  <span className="truncate">{providerLabel}</span>
                </span>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-2">
              {isStreaming ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={onStop}
                  className="h-8 rounded-full"
                >
                  <StopIcon size={11} />
                  停止生成
                </Button>
              ) : (
                <Button
                  variant="primary"
                  size="icon"
                  onClick={submit}
                  disabled={!canSend}
                  aria-label="发送消息"
                  className="h-8 w-8 rounded-full"
                >
                  <ArrowUpIcon size={16} />
                </Button>
              )}
            </div>
          </div>
        </div>

        <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-1 text-[10px] leading-4 text-muted-foreground/75">
          <span>
            {isStreaming
              ? streamingElsewhere
                ? "正在其他会话生成回复…"
                : "正在生成回复，可随时停止"
              : "Enter 发送 · Shift + Enter 换行"}
          </span>
          <span className="flex items-center gap-2">
            {!backendConfigured ? (
              <span
                className="inline-flex items-center gap-1 text-amber-600/90 dark:text-amber-300/90"
                title="未配置 VITE_API_BASE_URL，发送消息前需要先接入后端服务"
              >
                <SettingsIcon size={10} />
                后端未接入
              </span>
            ) : null}
            <span>AI 生成内容请核对门票、营业时间与交通信息</span>
          </span>
        </div>
      </div>
    );
  },
);
