import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export interface EmptyStateProps {
  icon: ReactNode;
  title: string;
  description: string;
  action?: ReactNode;
  className?: string;
}

/** 统一的空状态：只说明“等待后端数据”，不展示任何演示内容。 */
export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center gap-3 rounded-2xl border border-dashed border-border bg-muted/20 px-6 py-14 text-center",
        className,
      )}
    >
      <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-card text-muted-foreground shadow-sm ring-1 ring-border">
        {icon}
      </span>
      <div className="max-w-sm space-y-1">
        <p className="text-sm font-semibold text-foreground">{title}</p>
        <p className="text-xs leading-5 text-muted-foreground">{description}</p>
      </div>
      {action}
    </div>
  );
}

export interface SectionCardProps {
  title: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}

/** 通用卡片：标题 + 描述 + 操作区 + 内容。 */
export function SectionCard({
  title,
  description,
  actions,
  children,
  className,
  bodyClassName,
}: SectionCardProps) {
  return (
    <section
      className={cn(
        "overflow-hidden rounded-2xl border border-border bg-card",
        className,
      )}
    >
      <div className="flex items-start gap-3 border-b border-border/60 px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-xs font-semibold text-foreground">{title}</h2>
          {description ? (
            <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
              {description}
            </p>
          ) : null}
        </div>
        {actions ? (
          <div className="flex shrink-0 items-center gap-1.5">{actions}</div>
        ) : null}
      </div>
      <div className={cn("p-4", bodyClassName)}>{children}</div>
    </section>
  );
}

export interface StatTileProps {
  icon?: ReactNode;
  label: string;
  value: string;
  hint?: string;
}

/** 指标小卡片（全部由后端数据派生）。 */
export function StatTile({ icon, label, value, hint }: StatTileProps) {
  return (
    <div className="flex items-center gap-3 rounded-2xl border border-border bg-card px-4 py-3">
      {icon ? (
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-muted text-muted-foreground">
          {icon}
        </span>
      ) : null}
      <div className="min-w-0">
        <p className="text-[11px] text-muted-foreground">{label}</p>
        <p className="truncate text-sm font-semibold tabular-nums text-foreground">
          {value}
        </p>
        {hint ? (
          <p className="truncate text-[10px] text-muted-foreground/80">{hint}</p>
        ) : null}
      </div>
    </div>
  );
}

/** 顶部提示条（真实状态提示，如“未配置 Key”）。 */
export function NoticeBar({
  icon,
  children,
  action,
  tone = "warning",
}: {
  icon: ReactNode;
  children: ReactNode;
  action?: ReactNode;
  tone?: "warning" | "info";
}) {
  return (
    <div
      className={cn(
        "flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-[11px] leading-5",
        tone === "warning"
          ? "border-amber-500/25 bg-amber-500/[0.07] text-amber-700 dark:text-amber-300"
          : "border-border bg-muted/40 text-muted-foreground",
      )}
    >
      <span className="mt-0.5 shrink-0">{icon}</span>
      <div className="min-w-0 flex-1">{children}</div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  );
}
