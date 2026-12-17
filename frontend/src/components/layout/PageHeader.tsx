import type { ReactNode } from "react";

export interface PageHeaderProps {
  icon: ReactNode;
  title: string;
  description?: string;
  badge?: ReactNode;
  actions?: ReactNode;
}

/** 非对话页面的统一页头：图标 + 标题 + 描述 + 操作区。 */
export function PageHeader({
  icon,
  title,
  description,
  badge,
  actions,
}: PageHeaderProps) {
  return (
    <header className="sticky top-0 z-20 flex min-h-14 shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-border/70 bg-background/85 px-4 py-2.5 backdrop-blur sm:px-6">
      <span className="brand-gradient flex h-8 w-8 shrink-0 items-center justify-center rounded-xl text-white shadow-sm">
        {icon}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <h1 className="truncate text-sm font-semibold text-foreground">{title}</h1>
          {badge}
        </div>
        {description ? (
          <p className="truncate text-[11px] text-muted-foreground">{description}</p>
        ) : null}
      </div>
      {actions ? (
        <div className="flex w-full shrink-0 items-center justify-end gap-1.5 sm:w-auto">
          {actions}
        </div>
      ) : null}
    </header>
  );
}

/** 页面主体滚动容器。 */
export function PageBody({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`scrollbar-thin min-h-0 flex-1 overflow-y-auto${className ? ` ${className}` : ""}`}
    >
      <div className="mx-auto w-full max-w-6xl px-4 py-5 sm:px-6 sm:py-6">
        {children}
      </div>
    </div>
  );
}
