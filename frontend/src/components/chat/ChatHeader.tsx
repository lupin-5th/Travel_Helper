import { Button } from "@/components/ui/button";
import {
  AlertCircleIcon,
  CloudIcon,
  MapIcon,
  MenuIcon,
  MoonIcon,
  PanelRightIcon,
  ServerIcon,
  SunIcon,
} from "@/components/ui/icons";

export interface ChatHeaderProps {
  title: string;
  isStreamingHere: boolean;
  providerLabel: string | null;
  providerIssue: string | null;
  onOpenSidebar: () => void;
  onOpenSettings: () => void;
  onToggleTripPanel: () => void;
  tripPanelOpen: boolean;
  resolvedTheme: "light" | "dark";
  onToggleTheme: () => void;
}

export function ChatHeader({
  title,
  isStreamingHere,
  providerLabel,
  providerIssue,
  onOpenSidebar,
  onOpenSettings,
  onToggleTripPanel,
  tripPanelOpen,
  resolvedTheme,
  onToggleTheme,
}: ChatHeaderProps) {
  return (
    <header className="flex h-14 shrink-0 items-center gap-1.5 border-b border-border/70 bg-background/85 px-2.5 backdrop-blur sm:px-4">
      <Button
        variant="ghost"
        size="icon-sm"
        onClick={onOpenSidebar}
        aria-label="打开侧边栏"
        className="md:hidden"
      >
        <MenuIcon size={17} />
      </Button>

      <div className="flex min-w-0 items-center gap-2">
        <h1 className="truncate text-sm font-semibold text-foreground">{title}</h1>
        {isStreamingHere ? (
          <span className="hidden items-center gap-1.5 rounded-full border border-primary/20 bg-accent px-2 py-0.5 text-[10px] font-medium text-accent-foreground sm:inline-flex">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary" />
            生成中
          </span>
        ) : null}
      </div>

      <div className="ml-auto flex items-center gap-1">
        <button
          type="button"
          onClick={onOpenSettings}
          title={providerIssue ? `模型供应商未配置：${providerIssue}` : "打开系统配置"}
          className="hidden max-w-[220px] items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground sm:flex"
        >
          {providerIssue ? (
            <AlertCircleIcon size={12} className="text-amber-500" />
          ) : providerLabel?.startsWith("Ollama") ? (
            <ServerIcon size={12} />
          ) : (
            <CloudIcon size={12} />
          )}
          <span className="truncate">{providerIssue ? "模型未配置" : providerLabel}</span>
        </button>

        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onToggleTheme}
          aria-label={resolvedTheme === "dark" ? "切换到浅色主题" : "切换到深色主题"}
          title={resolvedTheme === "dark" ? "浅色主题" : "深色主题"}
        >
          {resolvedTheme === "dark" ? <SunIcon size={16} /> : <MoonIcon size={16} />}
        </Button>

        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onToggleTripPanel}
          aria-label={tripPanelOpen ? "收起行程辅助面板" : "打开行程辅助面板"}
          aria-pressed={tripPanelOpen}
          title={tripPanelOpen ? "收起行程辅助面板" : "打开行程辅助面板"}
          className={
            tripPanelOpen
              ? "bg-accent text-accent-foreground hover:bg-accent/80"
              : undefined
          }
        >
          {tripPanelOpen ? <MapIcon size={16} /> : <PanelRightIcon size={16} />}
        </Button>
      </div>
    </header>
  );
}
