import { useEffect, useMemo, useState } from "react";
import type {
  ConfigFieldErrors,
  ProviderId,
  ThemeMode,
  TravelConfig,
} from "@/types";
import { cn } from "@/lib/utils";
import { validateConfig } from "@/lib/config-validation";
import { STORAGE_KEYS } from "@/lib/constants";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { useToast } from "@/components/ui/toast";
import { PageBody, PageHeader } from "@/components/layout/PageHeader";
import { SectionCard } from "@/components/layout/primitives";
import { ProviderSettingsSection } from "@/components/sidebar/ProviderSettings";
import { ServiceSettingsSection } from "@/components/sidebar/ServiceSettings";
import {
  CheckIcon,
  InfoIcon,
  KeyIcon,
  MoonIcon,
  MonitorIcon,
  ServerIcon,
  SettingsIcon,
  SparklesIcon,
  SpinnerIcon,
  SunIcon,
  TrashIcon,
} from "@/components/ui/icons";

type SectionId = "provider" | "services" | "appearance" | "about";

const SECTIONS: Array<{
  id: SectionId;
  label: string;
  description: string;
  icon: typeof ServerIcon;
}> = [
  {
    id: "provider",
    label: "模型供应商",
    description: "Ollama / 硅基流动",
    icon: ServerIcon,
  },
  {
    id: "services",
    label: "第三方服务",
    description: "地图、天气、搜索、Qdrant",
    icon: KeyIcon,
  },
  {
    id: "appearance",
    label: "外观与数据",
    description: "主题、本地会话与密钥",
    icon: SparklesIcon,
  },
  {
    id: "about",
    label: "关于",
    description: "接口约定与说明",
    icon: InfoIcon,
  },
];

const THEME_OPTIONS: Array<{
  id: ThemeMode;
  label: string;
  icon: typeof SunIcon;
}> = [
  { id: "light", label: "浅色", icon: SunIcon },
  { id: "dark", label: "深色", icon: MoonIcon },
  { id: "system", label: "跟随系统", icon: MonitorIcon },
];

const CALLBACK_CONTRACT: Array<[string, string]> = [
  ["onSendMessage(userPrompt, config, context)", "发送消息并开启 SSE 流式回复"],
  ["onStreamChunk(chunk)", "接收流式 Markdown 片段"],
  ["onMapRender(geoPoints, routeData)", "接收点位与路线 GeoJSON 并渲染地图"],
  ["onBudget(budget)", "接收结构化预算 JSON"],
  ["onItinerary(itinerary)", "接收结构化行程（按天 + 景点）"],
  ["onSaveConfig(config)", "保存 Provider / 密钥 / Qdrant 配置"],
  ["onKnowledgeUpload(file, cityName, kind?)", "上传攻略 / 心得资料到 Qdrant 知识库"],
  ["onDeleteCollection(collectionId)", "删除知识库条目"],
  ["onGetItinerary(sessionId)", "读取会话已生成的结构化行程"],
  ["onEditItinerary(action, spotId, context?)", "行程快捷编辑旧入口（删除 / 上下移）"],
  ["onListTrips(city?)", "读取按城市分组的行程列表"],
  ["onGetTrip(tripId)", "读取单个行程的详情（行程 / 预算 / 地图）"],
  ["onUpdateTrip(tripId, itinerary, config)", "保存完整行程，后端重算预算并重建地图"],
  ["onDeleteTrip(tripId)", "删除行程（对话记录保留）"],
  ["onExport(type, context?)", "导出 PDF / 图片，文件由后端生成"],
];

export interface SettingsViewProps {
  config: TravelConfig;
  onSaveConfig: (config: TravelConfig) => Promise<void>;
  modelOptions: Record<ProviderId, string[]>;
  onRefreshModels: (
    provider: ProviderId,
    config?: TravelConfig,
  ) => Promise<string[]>;
  theme: ThemeMode;
  onSetTheme: (theme: ThemeMode) => void;
  onClearLocalData: () => void;
  backendConfigured: boolean;
  apiBaseUrl: string;
}

/**
 * 系统配置页面：把侧边栏里的配置扩展为完整页面。
 * 表单与侧边栏共用同一套字段组件，保存后写入 localStorage。
 */
export function SettingsView({
  config,
  onSaveConfig,
  modelOptions,
  onRefreshModels,
  theme,
  onSetTheme,
  onClearLocalData,
  backendConfigured,
  apiBaseUrl,
}: SettingsViewProps) {
  const { toast } = useToast();
  const [section, setSection] = useState<SectionId>("provider");
  const [draft, setDraft] = useState<TravelConfig>(config);
  const [showErrors, setShowErrors] = useState(false);
  const [saving, setSaving] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);

  useEffect(() => {
    setDraft(config);
  }, [config]);

  const errors: ConfigFieldErrors = useMemo(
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
      const firstField = Object.keys(nextErrors)[0] ?? "";
      setSection(firstField.startsWith("providers.") ? "provider" : "services");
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

  const needsSaveBar = section === "provider" || section === "services";

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        icon={<SettingsIcon size={16} />}
        title="设置"
        description="模型供应商、第三方服务密钥、外观与本地数据"
      />

      <PageBody>
        <div className="grid gap-5 lg:grid-cols-[220px_minmax(0,1fr)]">
          <nav aria-label="设置分组" className="min-w-0 lg:sticky lg:top-4 lg:self-start">
            <ul className="flex gap-1 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0">
              {SECTIONS.map((item) => {
                const Icon = item.icon;
                const active = section === item.id;
                return (
                  <li key={item.id} className="shrink-0 lg:shrink">
                    <button
                      type="button"
                      onClick={() => setSection(item.id)}
                      aria-current={active ? "true" : undefined}
                      className={cn(
                        "flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-left transition-colors",
                        active
                          ? "bg-accent text-accent-foreground"
                          : "text-muted-foreground hover:bg-muted hover:text-foreground",
                      )}
                    >
                      <Icon size={15} className="shrink-0" />
                      <span className="min-w-0">
                        <span className="block whitespace-nowrap text-xs font-medium">
                          {item.label}
                        </span>
                        <span className="hidden text-[10px] opacity-80 lg:block">
                          {item.description}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </nav>

          <div className="min-w-0 space-y-4">
            {section === "provider" ? (
              <SectionCard
                title="模型供应商"
                description="当前对话使用的 LLM Provider。切换后保留双方已填写配置。"
              >
                <ProviderSettingsSection
                  value={draft.providers}
                  onChange={(providers) => setDraft({ ...draft, providers })}
                  errors={errors}
                  modelOptions={modelOptions}
                  onRefreshModels={(provider) => onRefreshModels(provider, draft)}
                  hideHeader
                />
              </SectionCard>
            ) : null}

            {section === "services" ? (
              <SectionCard
                title="第三方服务与向量库"
                description="Agent 工具调用凭证，仅做本地非空 / 长度校验，不发起连通性测试。"
              >
                <ServiceSettingsSection
                  services={draft.services}
                  qdrant={draft.qdrant}
                  errors={errors}
                  onChangeServices={(services) => setDraft({ ...draft, services })}
                  onChangeQdrant={(qdrant) => setDraft({ ...draft, qdrant })}
                />
              </SectionCard>
            ) : null}

            {section === "appearance" ? (
              <div className="space-y-4">
                <SectionCard
                  title="外观"
                  description="主题立即生效，并保存在当前浏览器。"
                >
                  <div
                    role="radiogroup"
                    aria-label="主题"
                    className="grid gap-2 sm:grid-cols-3"
                  >
                    {THEME_OPTIONS.map((option) => {
                      const Icon = option.icon;
                      const active = theme === option.id;
                      return (
                        <button
                          key={option.id}
                          type="button"
                          role="radio"
                          aria-checked={active}
                          onClick={() => onSetTheme(option.id)}
                          className={cn(
                            "flex items-center gap-2.5 rounded-xl border px-3 py-3 text-left transition-colors",
                            active
                              ? "border-primary/45 bg-accent/70"
                              : "border-border hover:bg-muted/60",
                          )}
                        >
                          <span
                            className={cn(
                              "flex h-8 w-8 items-center justify-center rounded-lg",
                              active
                                ? "bg-primary text-primary-foreground"
                                : "bg-muted text-muted-foreground",
                            )}
                          >
                            <Icon size={15} />
                          </span>
                          <span className="text-xs font-medium text-foreground">
                            {option.label}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </SectionCard>

                <SectionCard
                  title="本地数据"
                  description="前端把会话与配置保存在浏览器 localStorage 中。"
                >
                  <div className="space-y-3">
                    <ul className="space-y-1.5 rounded-xl border border-border bg-muted/30 p-3 font-mono text-[11px] text-muted-foreground">
                      <li>{STORAGE_KEYS.config} · Provider / 密钥 / Qdrant</li>
                      <li>{STORAGE_KEYS.sessions} · 会话本地缓存</li>
                      <li>{STORAGE_KEYS.theme} · 主题</li>
                    </ul>
                    <p className="text-[11px] leading-5 text-muted-foreground">
                      清除后，本地会话记录与全部密钥都会被删除，并恢复为默认配置。后端已保存的数据不受影响。
                    </p>
                    <Button
                      variant="destructive"
                      size="sm"
                      onClick={() => setConfirmClear(true)}
                    >
                      <TrashIcon size={13} />
                      清除本地数据
                    </Button>
                  </div>
                </SectionCard>
              </div>
            ) : null}

            {section === "about" ? (
              <SectionCard title="关于" description="前后端协作约定">
                <div className="space-y-4">
                  <div className="grid gap-2 sm:grid-cols-2">
                    <div className="rounded-xl border border-border bg-muted/30 p-3">
                      <p className="text-[10px] uppercase tracking-wider text-muted-foreground">
                        后端服务地址
                      </p>
                      <p className="mt-1 break-all font-mono text-xs text-foreground">
                        {backendConfigured ? apiBaseUrl : "未配置"}
                      </p>
                      <p className="mt-1 text-[10px] text-muted-foreground">
                        在 frontend/.env 中设置 VITE_API_BASE_URL
                      </p>
                    </div>
                    <div className="rounded-xl border border-border bg-muted/30 p-3">
                      <p className="text-[10px] uppercase tracking-wider text-muted-foreground">
                        数据来源
                      </p>
                      <p className="mt-1 text-xs text-foreground">
                        行程 / 预算 / 地图 / 知识库
                      </p>
                      <p className="mt-1 text-[10px] text-muted-foreground">
                        全部由后端返回，前端不内置示例数据
                      </p>
                    </div>
                  </div>

                  <div>
                    <p className="mb-2 text-[11px] font-medium text-foreground">
                      回调约定（src/types/index.ts → TravelAgentApi）
                    </p>
                    <ul className="divide-y divide-border/60 overflow-hidden rounded-xl border border-border">
                      {CALLBACK_CONTRACT.map(([name, description]) => (
                        <li key={name} className="px-3 py-2">
                          <p className="font-mono text-[11px] text-foreground">
                            {name}
                          </p>
                          <p className="text-[10px] text-muted-foreground">
                            {description}
                          </p>
                        </li>
                      ))}
                    </ul>
                  </div>

                  <p className="text-[11px] leading-5 text-muted-foreground">
                    完整协议（SSE 事件、请求体、接口路径）见 frontend/README.md。
                  </p>
                </div>
              </SectionCard>
            ) : null}

            {needsSaveBar ? (
              <div className="sticky bottom-3 z-10 flex items-center justify-between gap-3 rounded-2xl border border-border bg-card/95 px-4 py-3 shadow-lg backdrop-blur">
                <p className="min-w-0 flex-1 text-[11px] text-muted-foreground">
                  {dirty ? "有未保存的修改" : "无未保存修改"}
                  <span className="hidden sm:inline">
                    {" "}
                    · 仅做本地非空 / 格式校验，不发起连通性测试
                  </span>
                </p>
                <div className="flex shrink-0 items-center gap-2">
                  {dirty ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setDraft(config);
                        setShowErrors(false);
                      }}
                    >
                      还原
                    </Button>
                  ) : null}
                  <Button onClick={() => void handleSave()} disabled={saving}>
                    {saving ? <SpinnerIcon size={14} /> : <CheckIcon size={14} />}
                    {saving ? "正在保存…" : "保存配置"}
                  </Button>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </PageBody>

      <Dialog
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title="清除本地数据？"
        description="会话缓存与全部密钥都会被删除，并恢复为默认配置。"
        size="sm"
        footer={
          <>
            <Button variant="ghost" size="sm" onClick={() => setConfirmClear(false)}>
              取消
            </Button>
            <Button
              variant="destructive"
              size="sm"
              onClick={() => {
                onClearLocalData();
                setConfirmClear(false);
                setShowErrors(false);
              }}
            >
              <TrashIcon size={13} />
              清除
            </Button>
          </>
        }
      >
        <p className="text-xs leading-5 text-muted-foreground">
          后端已保存的会话与知识库数据不受影响。清除后需要重新填写 API Key。
        </p>
      </Dialog>
    </div>
  );
}
