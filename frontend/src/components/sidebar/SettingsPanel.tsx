import { useEffect, useMemo, useState } from "react";
import type {
  KnowledgeDocKind,
  KnowledgeState,
  ProviderId,
  TravelConfig,
} from "@/types";
import { cn } from "@/lib/utils";
import {
  fieldTabForError,
  firstErrorTab,
  validateConfig,
} from "@/lib/config-validation";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/toast";
import {
  CheckIcon,
  ChevronLeftIcon,
  DatabaseIcon,
  KeyIcon,
  ServerIcon,
  SpinnerIcon,
} from "@/components/ui/icons";
import { ProviderSettingsSection } from "./ProviderSettings";
import { ServiceSettingsSection } from "./ServiceSettings";
import { KnowledgeSettingsSection } from "./KnowledgeSettings";

type TabId = "provider" | "services" | "knowledge";

const TABS: Array<{ id: TabId; label: string; icon: typeof ServerIcon }> = [
  { id: "provider", label: "模型", icon: ServerIcon },
  { id: "services", label: "服务", icon: KeyIcon },
  { id: "knowledge", label: "知识库", icon: DatabaseIcon },
];

export interface SettingsPanelProps {
  config: TravelConfig;
  onSaveConfig: (config: TravelConfig) => Promise<void>;
  onBack: () => void;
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
}

/**
 * 侧边栏系统配置面板：
 * - Tab1 模型供应商（Ollama / SiliconFlow）
 * - Tab2 第三方服务密钥 + Qdrant 配置
 * - Tab3 Qdrant 旅游资料知识库管理
 * 全部字段最终通过 onSaveConfig 保存到 localStorage。
 */
export function SettingsPanel({
  config,
  onSaveConfig,
  onBack,
  modelOptions,
  onRefreshModels,
  knowledge,
  backendConfigured,
  onRefreshKnowledge,
  onUploadDoc,
  onDeleteCollection,
}: SettingsPanelProps) {
  const { toast } = useToast();
  const [draft, setDraft] = useState<TravelConfig>(config);
  const [tab, setTab] = useState<TabId>("provider");
  const [showErrors, setShowErrors] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setDraft(config);
  }, [config]);

  const errors = useMemo(
    () => (showErrors ? validateConfig(draft) : {}),
    [draft, showErrors],
  );

  const dirty = useMemo(
    () => JSON.stringify(draft) !== JSON.stringify(config),
    [config, draft],
  );

  const handleSave = async () => {
    setShowErrors(true);
    const nextErrors = validateConfig(draft);
    if (Object.keys(nextErrors).length > 0) {
      setTab(firstErrorTab(nextErrors) as TabId);
      toast({
        variant: "error",
        title: "请完善系统配置",
        description: `${Object.keys(nextErrors).length} 个字段未填写或格式不正确`,
      });
      return;
    }

    setSaving(true);
    try {
      await onSaveConfig(draft);
      setShowErrors(false);
      toast({
        variant: "success",
        title: "配置已保存到本地",
        description: "密钥与 Provider 设置仅存储在当前浏览器 localStorage。",
      });
    } catch (error) {
      toast({
        variant: "error",
        title: "保存配置失败",
        description: error instanceof Error ? error.message : "请稍后重试",
      });
    } finally {
      setSaving(false);
    }
  };

  const tabHasError = (tabId: TabId) =>
    Object.keys(errors).some((field) => {
      const mapped = fieldTabForError(field);
      if (tabId === "knowledge") return false;
      return mapped === tabId;
    });

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-11 shrink-0 items-center gap-1 border-b border-border/60 px-2">
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onBack}
          aria-label="返回会话列表"
        >
          <ChevronLeftIcon size={16} />
        </Button>
        <div className="min-w-0">
          <p className="truncate text-xs font-semibold text-foreground">系统配置</p>
          <p className="truncate text-[10px] text-muted-foreground">
            Provider / API Key / 知识库
          </p>
        </div>
      </div>

      <div
        role="tablist"
        aria-label="系统配置分组"
        className="mx-2.5 mt-2.5 grid shrink-0 grid-cols-3 gap-0.5 rounded-lg bg-muted/70 p-0.5"
      >
        {TABS.map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setTab(item.id)}
              className={cn(
                "relative flex items-center justify-center gap-1 rounded-md px-1 py-1.5 text-[11px] font-medium transition-colors",
                active
                  ? "bg-background text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Icon size={12} />
              {item.label}
              {tabHasError(item.id) ? (
                <span className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-destructive" />
              ) : null}
            </button>
          );
        })}
      </div>

      <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto px-2.5 py-3">
        {tab === "provider" ? (
          <ProviderSettingsSection
            value={draft.providers}
            onChange={(providers) => setDraft({ ...draft, providers })}
            errors={errors}
            modelOptions={modelOptions}
            onRefreshModels={(provider) => onRefreshModels(provider, draft)}
          />
        ) : null}

        {tab === "services" ? (
          <ServiceSettingsSection
            services={draft.services}
            qdrant={draft.qdrant}
            errors={errors}
            onChangeServices={(services) => setDraft({ ...draft, services })}
            onChangeQdrant={(qdrant) => setDraft({ ...draft, qdrant })}
          />
        ) : null}

        {tab === "knowledge" ? (
          <KnowledgeSettingsSection
            knowledge={knowledge}
            backendConfigured={backendConfigured}
            onRefresh={onRefreshKnowledge}
            onUploadDoc={onUploadDoc}
            onDeleteCollection={onDeleteCollection}
          />
        ) : null}
      </div>

      <div className="shrink-0 border-t border-border/70 bg-sidebar px-2.5 py-2.5">
        <div className="mb-1.5 flex items-center justify-between px-0.5">
          <span
            className={cn(
              "text-[10px]",
              dirty ? "text-amber-600 dark:text-amber-300" : "text-muted-foreground",
            )}
          >
            {dirty ? "有未保存的修改" : "无未保存修改"}
          </span>
          <span className="text-[10px] text-muted-foreground/60">localStorage</span>
        </div>
        <Button className="w-full" onClick={() => void handleSave()} disabled={saving}>
          {saving ? <SpinnerIcon size={14} /> : <CheckIcon size={14} />}
          {saving ? "正在保存…" : "保存配置"}
        </Button>
        <p className="mt-1.5 text-center text-[9px] leading-3.5 text-muted-foreground/60">
          仅做本地非空 / 格式校验，不发起连通性测试
        </p>
      </div>
    </div>
  );
}
