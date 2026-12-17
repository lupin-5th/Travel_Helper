import type { ComponentType } from "react";
import { cn } from "@/lib/utils";
import { APP_NAME } from "@/lib/constants";
import type { ViewId } from "@/router/useViewRoute";
import {
  CalendarIcon,
  CompassIcon,
  DatabaseIcon,
  MapIcon,
  MessageSquareIcon,
  MoonIcon,
  PanelRightIcon,
  SettingsIcon,
  SunIcon,
  WalletIcon,
} from "@/components/ui/icons";

export interface NavItem {
  id: ViewId;
  label: string;
  description: string;
  icon: ComponentType<{ size?: number; className?: string }>;
}

/** 主导航（桌面左侧导航栏与移动端底部标签栏共用）。 */
export const NAV_ITEMS: NavItem[] = [
  {
    id: "chat",
    label: "对话",
    description: "与旅行助手对话，实时生成行程",
    icon: MessageSquareIcon,
  },
  {
    id: "itinerary",
    label: "行程",
    description: "按天查看行程安排",
    icon: CalendarIcon,
  },
  {
    id: "budget",
    label: "预算",
    description: "门票 / 酒店 / 餐饮 / 交通明细",
    icon: WalletIcon,
  },
  {
    id: "map",
    label: "地图",
    description: "景点点位与路线",
    icon: MapIcon,
  },
  {
    id: "knowledge",
    label: "知识库",
    description: "Qdrant 城市旅游资料知识库",
    icon: DatabaseIcon,
  },
  {
    id: "settings",
    label: "设置",
    description: "模型供应商、密钥与外观",
    icon: SettingsIcon,
  },
];

export interface NavRailProps {
  view: ViewId;
  onNavigate: (view: ViewId) => void;
  badges?: Partial<Record<ViewId, number>>;
  resolvedTheme: "light" | "dark";
  onToggleTheme: () => void;
  backendConfigured: boolean;
  showTripPanelToggle: boolean;
  tripPanelOpen: boolean;
  onToggleTripPanel: () => void;
}

/** 桌面端左侧导航栏。 */
export function NavRail({
  view,
  onNavigate,
  badges,
  resolvedTheme,
  onToggleTheme,
  backendConfigured,
  showTripPanelToggle,
  tripPanelOpen,
  onToggleTripPanel,
}: NavRailProps) {
  return (
    <nav
      aria-label="主导航"
      className="flex h-full w-[74px] shrink-0 flex-col items-center gap-1 border-r border-border bg-sidebar px-2 py-3"
    >
      <button
        type="button"
        onClick={() => onNavigate("chat")}
        title={APP_NAME}
        aria-label={APP_NAME}
        className="brand-gradient mb-3 flex h-10 w-10 items-center justify-center rounded-2xl text-white shadow-sm transition-transform hover:scale-[1.03]"
      >
        <CompassIcon size={20} />
      </button>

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
            title={item.description}
            className={cn(
              "relative flex w-full flex-col items-center gap-1 rounded-xl px-1 py-2 text-[10px] font-medium transition-colors",
              active
                ? "bg-accent text-accent-foreground"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            {active ? (
              <span
                className="absolute left-0 top-1/2 h-5 w-1 -translate-y-1/2 rounded-r-full bg-primary"
                aria-hidden="true"
              />
            ) : null}
            <Icon size={19} />
            <span>{item.label}</span>
            {badge && badge > 0 ? (
              <span className="absolute right-1.5 top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[9px] font-semibold leading-none text-primary-foreground">
                {badge > 99 ? "99+" : badge}
              </span>
            ) : null}
          </button>
        );
      })}

      <div className="mt-auto flex w-full flex-col items-center gap-1">
        {showTripPanelToggle ? (
          <button
            type="button"
            onClick={onToggleTripPanel}
            aria-pressed={tripPanelOpen}
            title={tripPanelOpen ? "收起行程辅助面板" : "打开行程辅助面板"}
            className={cn(
              "flex w-full flex-col items-center gap-1 rounded-xl px-1 py-2 text-[10px] font-medium transition-colors",
              tripPanelOpen
                ? "bg-accent text-accent-foreground"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            <PanelRightIcon size={18} />
            <span>面板</span>
          </button>
        ) : null}

        <button
          type="button"
          onClick={onToggleTheme}
          title={resolvedTheme === "dark" ? "切换到浅色主题" : "切换到深色主题"}
          aria-label={resolvedTheme === "dark" ? "切换到浅色主题" : "切换到深色主题"}
          className="flex w-full flex-col items-center gap-1 rounded-xl px-1 py-2 text-[10px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          {resolvedTheme === "dark" ? <SunIcon size={18} /> : <MoonIcon size={18} />}
          <span>{resolvedTheme === "dark" ? "浅色" : "深色"}</span>
        </button>

        <button
          type="button"
          onClick={() => onNavigate("settings")}
          title={
            backendConfigured
              ? "后端服务已配置"
              : "尚未配置后端服务地址（VITE_API_BASE_URL）"
          }
          aria-label="后端连接状态"
          className="mt-1 flex h-7 w-7 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted"
        >
          <span
            className={cn(
              "h-2 w-2 rounded-full",
              backendConfigured ? "bg-emerald-500" : "bg-amber-500",
            )}
          />
        </button>
      </div>
    </nav>
  );
}
