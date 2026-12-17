import { useCallback, useMemo, useState } from "react";
import type { ExportType, TravelAgentApi } from "@/types";
import { API_BASE_URL, createTravelAgentApi } from "@/lib/agent";
import { getProviderMeta } from "@/lib/constants";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useTheme } from "@/hooks/useTheme";
import { useTravelWorkspace } from "@/hooks/useTravelWorkspace";
import { useViewRoute } from "@/router/useViewRoute";
import type { ViewId } from "@/router/useViewRoute";
import { useToast } from "@/components/ui/toast";
import { NavRail } from "@/components/layout/NavRail";
import { MobileTabBar } from "@/components/layout/MobileTabBar";
import { Sidebar } from "@/components/sidebar/Sidebar";
import { ChatPanel } from "@/components/chat/ChatPanel";
import { TripPanel } from "@/components/trip/TripPanel";
import { ItineraryView } from "@/components/itinerary/ItineraryView";
import { BudgetView } from "@/components/budget/BudgetView";
import { MapView } from "@/components/map/MapView";
import { KnowledgeView } from "@/components/knowledge/KnowledgeView";
import { SettingsView } from "@/components/settings/SettingsView";

export interface AppProps {
  /** 可注入自定义后端适配器（默认使用真实 HTTP/SSE 适配器） */
  api?: TravelAgentApi;
}

/**
 * 应用外壳：
 * - 桌面：左侧导航栏（对话 / 行程 / 预算 / 地图 / 知识库 / 设置） + 视图区
 * - 移动：视图区 + 底部标签栏，侧边栏与行程面板以抽屉形式出现
 * - 所有业务数据与回调来自 useTravelWorkspace → TravelAgentApi
 * - 不包含任何硬编码行程、预算、地图点位或知识库数据
 */
export default function App({ api }: AppProps) {
  const agentApi = useMemo(() => api ?? createTravelAgentApi(), [api]);
  const workspace = useTravelWorkspace({ api: agentApi });
  const { toast } = useToast();
  const { theme, resolvedTheme, setTheme, toggleTheme } = useTheme();
  const { view, navigate } = useViewRoute();

  const isDesktop = useMediaQuery("(min-width: 768px)");
  const isWide = useMediaQuery("(min-width: 1280px)");

  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [sidebarSettingsOpen, setSidebarSettingsOpen] = useState(false);
  // 桌面常驻面板与移动端抽屉分开管理，避免窗口缩放时把桌面状态误当成移动端打开。
  const [desktopTripPanelOpen, setDesktopTripPanelOpen] = useState<boolean>(() =>
    typeof window === "undefined"
      ? true
      : window.matchMedia("(min-width: 1280px)").matches,
  );
  const [mobileTripPanelOpen, setMobileTripPanelOpen] = useState(false);
  const isChatView = view === "chat";
  const tripPanelOpen = isWide ? desktopTripPanelOpen : mobileTripPanelOpen;

  const providerLabel = useMemo(() => {
    const { active, ollama, siliconflow } = workspace.config.providers;
    const meta = getProviderMeta(active);
    const model = active === "ollama" ? ollama.model : siliconflow.model;
    return model ? `${meta.name} · ${model}` : null;
  }, [workspace.config.providers]);

  const navBadges = useMemo<Partial<Record<ViewId, number>>>(
    () => ({
      knowledge: workspace.knowledge.items.length || undefined,
      itinerary: workspace.activeSession?.itinerary?.days.length || undefined,
    }),
    [workspace.activeSession, workspace.knowledge.items.length],
  );

  /** 统一导航：切换视图时收起移动端抽屉。 */
  const handleNavigate = useCallback(
    (next: ViewId) => {
      setMobileSidebarOpen(false);
      setMobileTripPanelOpen(false);
      navigate(next);
    },
    [navigate],
  );

  /** 打开完整设置页（侧边栏内仍保留紧凑配置面板）。 */
  const openSettingsPage = useCallback(() => {
    handleNavigate("settings");
  }, [handleNavigate]);

  const toggleTripPanel = useCallback(() => {
    if (isWide) {
      setDesktopTripPanelOpen((open) => !open);
    } else {
      setMobileTripPanelOpen((open) => !open);
    }
  }, [isWide]);

  const closeTripPanel = useCallback(() => {
    if (isWide) {
      setDesktopTripPanelOpen(false);
    } else {
      setMobileTripPanelOpen(false);
    }
  }, [isWide]);

  const handleSend = useCallback(
    (prompt: string): boolean => {
      if (workspace.streaming) return false;
      if (workspace.providerIssue) {
        toast({
          variant: "error",
          title: "模型供应商未配置",
          description: workspace.providerIssue,
        });
        openSettingsPage();
        return false;
      }
      void workspace.sendMessage(prompt);
      return true;
    },
    [openSettingsPage, toast, workspace],
  );

  const handleNewSession = useCallback(() => {
    workspace.createSession();
    setMobileSidebarOpen(false);
    setSidebarSettingsOpen(false);
    if (!isChatView) navigate("chat");
  }, [isChatView, navigate, workspace]);

  const handleSelectSession = useCallback(
    (id: string) => {
      workspace.selectSession(id);
      setMobileSidebarOpen(false);
      setSidebarSettingsOpen(false);
      if (!isChatView) navigate("chat");
    },
    [isChatView, navigate, workspace],
  );

  const handleExport = useCallback(
    (type: ExportType): Promise<void> => workspace.exportTrip(type),
    [workspace],
  );

  const sidebarProps = {
    sessions: workspace.sessions,
    activeSessionId: workspace.activeSessionId,
    streamingSessionId: workspace.streaming?.sessionId ?? null,
    onNewSession: handleNewSession,
    onSelectSession: handleSelectSession,
    onDeleteSession: workspace.deleteSession,
    settingsOpen: sidebarSettingsOpen,
    onOpenSettings: () => setSidebarSettingsOpen(true),
    onCloseSettings: () => setSidebarSettingsOpen(false),
    config: workspace.config,
    onSaveConfig: workspace.saveConfig,
    modelOptions: workspace.modelOptions,
    onRefreshModels: workspace.refreshModels,
    knowledge: workspace.knowledge,
    backendConfigured: workspace.backendConfigured,
    onRefreshKnowledge: workspace.refreshKnowledge,
    onUploadDoc: workspace.uploadKnowledge,
    onDeleteCollection: workspace.deleteKnowledge,
  } as const;

  const renderView = () => {
    switch (view) {
      case "itinerary":
        return (
          <ItineraryView
            session={workspace.activeSession}
            refreshing={workspace.itineraryLoading}
            onRefresh={() => void workspace.refreshItinerary()}
            onSaveItinerary={workspace.saveItinerary}
            savingItinerary={workspace.savingItinerary}
            trips={workspace.trips}
            onRefreshTrips={workspace.refreshTrips}
            onOpenTrip={workspace.openTrip}
            onDeleteTrip={workspace.deleteTrip}
            backendConfigured={workspace.backendConfigured}
            onGoChat={() => handleNavigate("chat")}
          />
        );
      case "budget":
        return (
          <BudgetView
            session={workspace.activeSession}
            onExport={(type) => void handleExport(type)}
            onGoChat={() => handleNavigate("chat")}
          />
        );
      case "map":
        return (
          <MapView
            session={workspace.activeSession}
            amapKey={workspace.config.services.amapKey}
            resolvedTheme={resolvedTheme}
            onOpenSettings={openSettingsPage}
            onGoChat={() => handleNavigate("chat")}
          />
        );
      case "knowledge":
        return (
          <KnowledgeView
            knowledge={workspace.knowledge}
            backendConfigured={workspace.backendConfigured}
            onRefresh={workspace.refreshKnowledge}
            onUploadDoc={workspace.uploadKnowledge}
            onDeleteCollection={workspace.deleteKnowledge}
          />
        );
      case "settings":
        return (
          <SettingsView
            config={workspace.config}
            onSaveConfig={workspace.saveConfig}
            modelOptions={workspace.modelOptions}
            onRefreshModels={workspace.refreshModels}
            theme={theme}
            onSetTheme={setTheme}
            onClearLocalData={workspace.clearLocalData}
            backendConfigured={workspace.backendConfigured}
            apiBaseUrl={API_BASE_URL}
          />
        );
      default:
        return null;
    }
  };

  return (
    <div className="flex h-dvh w-full overflow-hidden bg-background text-foreground">
      {isDesktop ? (
        <NavRail
          view={view}
          onNavigate={handleNavigate}
          badges={navBadges}
          resolvedTheme={resolvedTheme}
          onToggleTheme={toggleTheme}
          backendConfigured={workspace.backendConfigured}
          showTripPanelToggle={isChatView}
          tripPanelOpen={tripPanelOpen}
          onToggleTripPanel={toggleTripPanel}
        />
      ) : null}

      <div className="flex min-w-0 flex-1 pb-14 md:pb-0">
        {isDesktop && isChatView ? (
          <div className="h-full w-[300px] shrink-0">
            <Sidebar {...sidebarProps} />
          </div>
        ) : null}

        <main className="flex min-w-0 flex-1">
          {isChatView ? (
            <ChatPanel
              activeSession={workspace.activeSession}
              streaming={workspace.streaming}
              providerId={workspace.config.providers.active}
              providerLabel={providerLabel}
              providerIssue={workspace.providerIssue}
              config={workspace.config}
              backendConfigured={workspace.backendConfigured}
              resolvedTheme={resolvedTheme}
              tripPanelOpen={tripPanelOpen}
              onSend={handleSend}
              onStop={workspace.stopStreaming}
              onOpenItinerary={() => handleNavigate("itinerary")}
              onOpenSidebar={() => setMobileSidebarOpen(true)}
              onOpenSettings={openSettingsPage}
              onToggleTripPanel={toggleTripPanel}
              onToggleTheme={toggleTheme}
            />
          ) : (
            <div key={view} className="flex min-w-0 flex-1 animate-view-in">
              {renderView()}
            </div>
          )}

          {isChatView && isWide && desktopTripPanelOpen ? (
            <div className="h-full w-[360px] shrink-0">
              <TripPanel
                activeSession={workspace.activeSession}
                amapKey={workspace.config.services.amapKey}
                resolvedTheme={resolvedTheme}
                onOpenItinerary={() => handleNavigate("itinerary")}
                onExport={handleExport}
                onClose={closeTripPanel}
              />
            </div>
          ) : null}

          {isChatView && !isWide && mobileTripPanelOpen ? (
            <div className="fixed inset-0 z-[60] xl:hidden">
              <div
                className="absolute inset-0 bg-zinc-950/45 animate-overlay-in"
                onClick={closeTripPanel}
                aria-hidden="true"
              />
              <div className="absolute right-0 top-0 h-full w-[90vw] max-w-[380px] animate-slide-in-right shadow-2xl">
                <TripPanel
                  activeSession={workspace.activeSession}
                  amapKey={workspace.config.services.amapKey}
                  resolvedTheme={resolvedTheme}
                  onOpenItinerary={() => handleNavigate("itinerary")}
                  onExport={handleExport}
                  onClose={closeTripPanel}
                />
              </div>
            </div>
          ) : null}
        </main>
      </div>

      {!isDesktop ? (
        <MobileTabBar
          view={view}
          onNavigate={handleNavigate}
          badges={navBadges}
        />
      ) : null}

      {!isDesktop && mobileSidebarOpen ? (
        <div className="fixed inset-0 z-[60] md:hidden">
          <div
            className="absolute inset-0 bg-zinc-950/45 animate-overlay-in"
            onClick={() => setMobileSidebarOpen(false)}
            aria-hidden="true"
          />
          <div className="relative h-full w-[86vw] max-w-[320px] animate-slide-in-left shadow-2xl">
            <Sidebar
              {...sidebarProps}
              onCloseMobile={() => setMobileSidebarOpen(false)}
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}
