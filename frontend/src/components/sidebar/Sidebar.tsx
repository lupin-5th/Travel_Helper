import type {
  KnowledgeDocKind,
  KnowledgeState,
  ProviderId,
  TravelConfig,
  TripSession,
} from "@/types";
import { APP_NAME, APP_TAGLINE } from "@/lib/constants";
import { Button } from "@/components/ui/button";
import {
  ChevronRightIcon,
  CloseIcon,
  CompassIcon,
  PlusIcon,
  SettingsIcon,
} from "@/components/ui/icons";
import { SessionList } from "./SessionList";
import { SettingsPanel } from "./SettingsPanel";

export interface SidebarProps {
  sessions: TripSession[];
  activeSessionId: string | null;
  streamingSessionId: string | null;
  onNewSession: () => void;
  onSelectSession: (id: string) => void;
  onDeleteSession: (id: string) => void;

  settingsOpen: boolean;
  onOpenSettings: () => void;
  onCloseSettings: () => void;

  config: TravelConfig;
  onSaveConfig: (config: TravelConfig) => Promise<void>;
  modelOptions: Record<ProviderId, string[]>;
  onRefreshModels: (
    provider: ProviderId,
    config?: TravelConfig,
  ) => Promise<string[]>;
  knowledge: KnowledgeState;
  backendConfigured: boolean;
  onRefreshKnowledge: () => Promise<void>;
  onUploadDoc: (
    file: File,
    cityName: string,
    kind: KnowledgeDocKind,
  ) => Promise<boolean>;
  onDeleteCollection: (collectionId: string) => Promise<boolean>;

  onCloseMobile?: () => void;
}

/**
 * 左侧侧边栏：
 * - 会话列表 + 新建 / 删除
 * - 可折叠展开的系统配置面板（Provider / 第三方密钥 / 知识库）
 */
export function Sidebar({
  sessions,
  activeSessionId,
  streamingSessionId,
  onNewSession,
  onSelectSession,
  onDeleteSession,
  settingsOpen,
  onOpenSettings,
  onCloseSettings,
  config,
  onSaveConfig,
  modelOptions,
  onRefreshModels,
  knowledge,
  backendConfigured,
  onRefreshKnowledge,
  onUploadDoc,
  onDeleteCollection,
  onCloseMobile,
}: SidebarProps) {
  return (
    <aside className="flex h-full w-full flex-col border-r border-border bg-sidebar">
      <div className="flex h-14 shrink-0 items-center gap-2.5 px-3">
        <div className="brand-gradient flex h-8 w-8 shrink-0 items-center justify-center rounded-xl text-white shadow-sm">
          <CompassIcon size={17} />
        </div>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold leading-5 text-foreground">
            {APP_NAME}
          </p>
          <p className="truncate text-[10px] leading-4 text-muted-foreground">
            {APP_TAGLINE}
          </p>
        </div>
        {onCloseMobile ? (
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={onCloseMobile}
            aria-label="关闭侧边栏"
            className="md:hidden"
          >
            <CloseIcon size={16} />
          </Button>
        ) : null}
      </div>

      {settingsOpen ? (
        <SettingsPanel
          config={config}
          onSaveConfig={onSaveConfig}
          onBack={onCloseSettings}
          modelOptions={modelOptions}
          onRefreshModels={onRefreshModels}
          knowledge={knowledge}
          backendConfigured={backendConfigured}
          onRefreshKnowledge={onRefreshKnowledge}
          onUploadDoc={onUploadDoc}
          onDeleteCollection={onDeleteCollection}
        />
      ) : (
        <>
          <div className="px-3 pb-2">
            <Button
              className="w-full justify-start gap-2"
              onClick={onNewSession}
              variant="primary"
            >
              <PlusIcon size={15} />
              新建行程
            </Button>
          </div>

          <SessionList
            sessions={sessions}
            activeSessionId={activeSessionId}
            streamingSessionId={streamingSessionId}
            onSelect={onSelectSession}
            onDelete={onDeleteSession}
          />

          <div className="shrink-0 border-t border-border/70 p-2.5">
            <button
              type="button"
              onClick={onOpenSettings}
              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <SettingsIcon size={14} />
              <span className="flex-1 text-left">系统配置</span>
              <ChevronRightIcon size={13} />
            </button>
            <p className="px-2.5 pt-0.5 text-[10px] leading-4 text-muted-foreground/60">
              Provider / 密钥 / 知识库配置 · 密钥保存在本地浏览器
            </p>
          </div>
        </>
      )}
    </aside>
  );
}
