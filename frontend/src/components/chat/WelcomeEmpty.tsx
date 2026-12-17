import type { TravelConfig } from "@/types";
import { STARTER_PROMPTS } from "@/lib/constants";
import { MIN_KEY_LENGTH } from "@/lib/config-validation";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  AlertCircleIcon,
  CalendarIcon,
  CheckIcon,
  CloudSunIcon,
  CompassIcon,
  DatabaseIcon,
  MapPinIcon,
  SearchIcon,
  SparklesIcon,
  WalletIcon,
} from "@/components/ui/icons";

const CAPABILITIES: Array<{
  icon: React.ReactNode;
  title: string;
  description: string;
  provider: string;
  iconClassName: string;
}> = [
  {
    icon: <SearchIcon size={15} />,
    title: "联网搜索",
    description: "景点票价、开放时间、攻略",
    provider: "Tavily",
    iconClassName: "bg-blue-500/10 text-blue-600 dark:text-blue-300",
  },
  {
    icon: <CloudSunIcon size={15} />,
    title: "实时天气",
    description: "目的地天气与出行建议",
    provider: "心知天气",
    iconClassName: "bg-amber-500/10 text-amber-600 dark:text-amber-300",
  },
  {
    icon: <DatabaseIcon size={15} />,
    title: "旅游资料知识库",
    description: "攻略与游记向量检索",
    provider: "Qdrant",
    iconClassName: "bg-violet-500/10 text-violet-600 dark:text-violet-300",
  },
  {
    icon: <MapPinIcon size={15} />,
    title: "地图路线",
    description: "景点、酒店与路线规划",
    provider: "高德地图",
    iconClassName: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300",
  },
];

const QUICK_FACTS: Array<{ icon: React.ReactNode; label: string }> = [
  { icon: <CalendarIcon size={13} />, label: "按天行程" },
  { icon: <WalletIcon size={13} />, label: "预算明细" },
  { icon: <MapPinIcon size={13} />, label: "地图路线" },
];

export interface WelcomeEmptyProps {
  onPickPrompt: (prompt: string) => void;
  providerIssue: string | null;
  providerLabel: string | null;
  config: TravelConfig;
  onOpenSettings: () => void;
  backendConfigured: boolean;
}

interface StatusItem {
  key: string;
  label: string;
  ok: boolean;
  detail: string;
}

function buildStatus(config: TravelConfig, providerLabel: string | null): StatusItem[] {
  const { services, qdrant, providers } = config;
  const keyOk = (value: string) => value.trim().length >= MIN_KEY_LENGTH;
  const providerOk =
    providers.active === "ollama"
      ? providers.ollama.baseUrl.trim().length > 0 &&
        providers.ollama.model.trim().length > 0
      : keyOk(providers.siliconflow.apiKey) &&
        providers.siliconflow.model.trim().length > 0;

  return [
    {
      key: "provider",
      label: "模型",
      ok: providerOk,
      detail: providerLabel ?? "未选择模型",
    },
    {
      key: "amap",
      label: "高德地图",
      ok: keyOk(services.amapKey),
      detail: keyOk(services.amapKey) ? "已配置" : "未配置",
    },
    {
      key: "weather",
      label: "心知天气",
      ok: keyOk(services.xinzhiKey),
      detail: keyOk(services.xinzhiKey) ? "已配置" : "未配置",
    },
    {
      key: "tavily",
      label: "Tavily 搜索",
      ok: keyOk(services.tavilyKey),
      detail: keyOk(services.tavilyKey) ? "已配置" : "未配置",
    },
    {
      key: "qdrant",
      label: "Qdrant",
      ok: qdrant.url.trim().length > 0 && qdrant.collection.trim().length > 0,
      detail:
        qdrant.url.trim().length > 0 && qdrant.collection.trim().length > 0
          ? qdrant.collection.trim()
          : "未配置",
    },
  ];
}

/**
 * 空会话欢迎页：
 * - 只有功能说明、真实配置状态与可点击的 prompt 模板；
 * - 点击 prompt 只填入输入框，不会自动发送；
 * - 不展示任何示例行程、预算或地图点位。
 */
export function WelcomeEmpty({
  onPickPrompt,
  providerIssue,
  providerLabel,
  config,
  onOpenSettings,
  backendConfigured,
}: WelcomeEmptyProps) {
  const status = buildStatus(config, providerLabel);
  const pendingCount = status.filter((item) => !item.ok).length;

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col items-center px-2 py-6 text-center sm:py-8">
      <div className="brand-gradient flex h-14 w-14 items-center justify-center rounded-2xl text-white shadow-lg shadow-blue-500/20">
        <CompassIcon size={28} />
      </div>

      <h1 className="mt-4 text-balance text-2xl font-semibold tracking-tight text-foreground sm:text-[28px] sm:leading-9">
        把想去的地方，变成一段
        <span className="brand-gradient-text"> 可执行的旅程</span>
      </h1>
      <p className="mt-3 max-w-lg text-balance text-[13px] leading-6 text-muted-foreground sm:text-sm">
        告诉我目的地、出行日期、旅行偏好和预算。我会结合联网搜索、实时天气、旅游资料知识库与高德地图路线，
        为你生成可编辑的行程、预算与地图。
      </p>

      <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
        {QUICK_FACTS.map((fact) => (
          <span
            key={fact.label}
            className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-2.5 py-1 text-[11px] text-muted-foreground"
          >
            {fact.icon}
            {fact.label}
          </span>
        ))}
      </div>

      <div className="mt-6 w-full text-left">
        <p className="mb-2 px-1 text-[11px] font-medium uppercase tracking-[0.14em] text-muted-foreground/75">
          助手会用到的工具
        </p>
        <div className="grid gap-2 sm:grid-cols-2">
          {CAPABILITIES.map((item) => (
            <div
              key={item.title}
              className="flex items-start gap-2.5 rounded-xl border border-border bg-card px-3 py-2.5"
            >
              <span
                className={cn(
                  "mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg",
                  item.iconClassName,
                )}
              >
                {item.icon}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs font-medium text-foreground">
                    {item.title}
                  </span>
                  <span className="rounded bg-muted px-1 py-0.5 text-[9px] text-muted-foreground">
                    {item.provider}
                  </span>
                </div>
                <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
                  {item.description}
                </p>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="mt-5 w-full text-left">
        <div className="mb-2 flex items-center justify-between px-1">
          <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-muted-foreground/75">
            配置状态
          </p>
          <button
            type="button"
            onClick={onOpenSettings}
            className="text-[11px] text-primary transition-opacity hover:opacity-80"
          >
            {pendingCount > 0 ? `还有 ${pendingCount} 项待配置 →` : "管理配置"}
          </button>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {status.map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={onOpenSettings}
              title={item.detail}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] transition-colors",
                item.ok
                  ? "border-border bg-card text-muted-foreground hover:bg-muted"
                  : "border-amber-500/30 bg-amber-500/[0.07] text-amber-700 hover:bg-amber-500/10 dark:text-amber-300",
              )}
            >
              {item.ok ? (
                <CheckIcon size={11} className="text-emerald-500" />
              ) : (
                <AlertCircleIcon size={11} />
              )}
              <span className="font-medium">{item.label}</span>
              <span className="max-w-[140px] truncate opacity-75">{item.detail}</span>
            </button>
          ))}
        </div>
      </div>

      {providerIssue ? (
        <div className="mt-5 flex w-full items-start gap-2 rounded-xl border border-amber-500/25 bg-amber-500/[0.07] px-3.5 py-2.5 text-left">
          <AlertCircleIcon
            size={14}
            className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-300"
          />
          <div className="min-w-0 flex-1">
            <p className="text-[11px] font-medium text-amber-700 dark:text-amber-300">
              模型供应商尚未完成配置
            </p>
            <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
              {providerIssue}
            </p>
          </div>
          <Button
            size="sm"
            variant="outline"
            onClick={onOpenSettings}
            className="h-7 px-2 text-[11px]"
          >
            前往配置
          </Button>
        </div>
      ) : null}

      {!backendConfigured ? (
        <p className="mt-4 w-full rounded-lg border border-border bg-muted/40 px-3 py-2 text-left text-[11px] leading-5 text-muted-foreground">
          前端界面已就绪，后端服务地址尚未配置（VITE_API_BASE_URL）。
          接入后端后，对话、地图、预算与知识库数据均由后端实时返回。
        </p>
      ) : null}

      <div className="mt-6 w-full text-left">
        <p className="mb-2 px-1 text-[11px] font-medium uppercase tracking-[0.14em] text-muted-foreground/75">
          试试这样问
        </p>
        <div className="grid gap-2 sm:grid-cols-3">
          {STARTER_PROMPTS.map((prompt) => (
            <button
              key={prompt}
              type="button"
              onClick={() => onPickPrompt(prompt)}
              className="group flex flex-col items-start gap-2 rounded-xl border border-border bg-card px-3.5 py-3 text-left text-[12px] leading-5 text-muted-foreground transition-all hover:-translate-y-px hover:border-primary/35 hover:text-foreground hover:shadow-sm"
            >
              <SparklesIcon
                size={14}
                className="text-primary/70 transition-colors group-hover:text-primary"
              />
              <span>{prompt}</span>
            </button>
          ))}
        </div>
        <p className="mt-2 px-1 text-[10px] text-muted-foreground/60">
          点击只会填入输入框，不会自动发送。
        </p>
      </div>
    </div>
  );
}
