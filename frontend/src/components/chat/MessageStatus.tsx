import type { AssistantPhase } from "@/types";
import { cn } from "@/lib/utils";
import { SpinnerIcon } from "@/components/ui/icons";

const PHASE_META: Record<AssistantPhase, { label: string; className: string }> = {
  thinking: {
    label: "生成中",
    className:
      "bg-accent text-accent-foreground border-primary/20",
  },
  streaming: {
    label: "生成中",
    className:
      "bg-accent text-accent-foreground border-primary/20",
  },
  tool: {
    label: "调用工具中",
    className:
      "bg-amber-500/10 text-amber-700 border-amber-500/25 dark:text-amber-300",
  },
  completed: {
    label: "已完成",
    className:
      "bg-emerald-500/10 text-emerald-700 border-emerald-500/20 dark:text-emerald-300",
  },
  error: {
    label: "生成失败",
    className:
      "bg-destructive/10 text-destructive border-destructive/25",
  },
  cancelled: {
    label: "已停止",
    className: "bg-muted text-muted-foreground border-border",
  },
};

export function MessageStatus({ phase }: { phase: AssistantPhase }) {
  const meta = PHASE_META[phase];
  const active = phase === "thinking" || phase === "streaming" || phase === "tool";

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-4",
        meta.className,
      )}
    >
      {active ? (
        phase === "streaming" ? (
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />
        ) : (
          <SpinnerIcon size={11} />
        )
      ) : null}
      {meta.label}
    </span>
  );
}

/** 等待首个 token 时的三点加载动画（真实等待状态，不是假内容）。 */
export function ThinkingDots({ label = "正在规划行程" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 py-1 text-xs text-muted-foreground">
      <span className="flex items-end gap-1">
        <span className="thinking-dot" />
        <span className="thinking-dot" />
        <span className="thinking-dot" />
      </span>
      <span>{label}</span>
    </div>
  );
}
