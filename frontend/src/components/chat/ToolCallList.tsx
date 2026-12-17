import type { ToolCallState } from "@/types";
import { cn } from "@/lib/utils";
import { getToolMeta } from "@/lib/constants";
import {
  AlertCircleIcon,
  CheckIcon,
  CloudSunIcon,
  DatabaseIcon,
  RouteIcon,
  SearchIcon,
  SpinnerIcon,
} from "@/components/ui/icons";

function ToolIcon({ tool, size = 12 }: { tool: string; size?: number }) {
  const meta = getToolMeta(tool);
  switch (meta.icon) {
    case "weather":
      return <CloudSunIcon size={size} />;
    case "database":
      return <DatabaseIcon size={size} />;
    case "route":
      return <RouteIcon size={size} />;
    default:
      return <SearchIcon size={size} />;
  }
}

/** Agent 工具调用状态列表：Tavily / 心知天气 / Qdrant / 高德路线。 */
export function ToolCallList({ toolCalls }: { toolCalls: ToolCallState[] }) {
  if (toolCalls.length === 0) return null;

  return (
    <div
      className="mt-2 flex flex-wrap gap-1.5"
      aria-live="polite"
      aria-label="Agent 工具调用状态"
    >
      {toolCalls.map((tool) => {
        const meta = getToolMeta(tool.tool);
        const statusText =
          tool.status === "running"
            ? meta.running
            : tool.status === "failed"
              ? meta.failed
              : meta.completed;
        const text = tool.status === "running" && tool.label ? tool.label : statusText;

        return (
          <span
            key={tool.id}
            title={tool.detail}
            className={cn(
              "inline-flex max-w-full items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] leading-4",
              tool.status === "running" &&
                "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
              tool.status === "completed" &&
                "border-border bg-muted/60 text-muted-foreground",
              tool.status === "failed" &&
                "border-destructive/30 bg-destructive/10 text-destructive",
            )}
          >
            {tool.status === "running" ? (
              <SpinnerIcon size={11} />
            ) : tool.status === "failed" ? (
              <AlertCircleIcon size={11} />
            ) : (
              <CheckIcon size={11} />
            )}
            <ToolIcon tool={tool.tool} size={11} />
            <span className="truncate">{text}</span>
          </span>
        );
      })}
    </div>
  );
}
