import { cn } from "@/lib/utils";
import type { ViewId } from "@/router/useViewRoute";
import { NAV_ITEMS } from "./NavRail";

export interface MobileTabBarProps {
  view: ViewId;
  onNavigate: (view: ViewId) => void;
  badges?: Partial<Record<ViewId, number>>;
}

/** 移动端底部标签栏（< 768px 显示）。 */
export function MobileTabBar({ view, onNavigate, badges }: MobileTabBarProps) {
  return (
    <nav
      aria-label="主导航"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-border bg-background/95 backdrop-blur md:hidden"
    >
      <div className="grid grid-cols-6">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = view === item.id;
          const badge = badges?.[item.id];
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onNavigate(item.id)}
              aria-current={active ? "page" : undefined}
              className={cn(
                "relative flex h-14 flex-col items-center justify-center gap-0.5 text-[10px] font-medium transition-colors",
                active ? "text-primary" : "text-muted-foreground",
              )}
            >
              {active ? (
                <span
                  className="absolute inset-x-4 top-0 h-0.5 rounded-b-full bg-primary"
                  aria-hidden="true"
                />
              ) : null}
              <Icon size={19} />
              <span>{item.label}</span>
              {badge && badge > 0 ? (
                <span className="absolute right-3 top-1.5 flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-primary px-1 text-[8px] font-semibold leading-none text-primary-foreground">
                  {badge > 99 ? "99+" : badge}
                </span>
              ) : null}
            </button>
          );
        })}
      </div>
      <div style={{ height: "env(safe-area-inset-bottom)" }} />
    </nav>
  );
}
