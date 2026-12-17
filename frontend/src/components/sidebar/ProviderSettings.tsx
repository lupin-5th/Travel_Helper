import { useState } from "react";
import type {
  ConfigFieldErrors,
  ProviderId,
  ProviderSettings as ProviderSettingsValue,
} from "@/types";
import { cn, toErrorMessage } from "@/lib/utils";
import { PROVIDERS } from "@/lib/constants";
import { Button } from "@/components/ui/button";
import {
  FieldError,
  FieldHint,
  Input,
  Label,
  PasswordInput,
} from "@/components/ui/input";
import { Combobox } from "@/components/ui/combobox";
import {
  CheckIcon,
  CloudIcon,
  PlusIcon,
  RefreshIcon,
  ServerIcon,
} from "@/components/ui/icons";
import { AddProviderDialog } from "./AddProviderDialog";

export interface ProviderSettingsProps {
  value: ProviderSettingsValue;
  onChange: (value: ProviderSettingsValue) => void;
  errors: ConfigFieldErrors;
  modelOptions: Record<ProviderId, string[]>;
  onRefreshModels: (provider: ProviderId) => Promise<string[]>;
  /** 外层已提供标题卡片时隐藏内部标题（设置页使用） */
  hideHeader?: boolean;
}

const PROVIDER_ICONS: Record<ProviderId, typeof ServerIcon> = {
  ollama: ServerIcon,
  siliconflow: CloudIcon,
};

export function ProviderSettingsSection({
  value,
  onChange,
  errors,
  modelOptions,
  onRefreshModels,
  hideHeader = false,
}: ProviderSettingsProps) {
  const [addProviderOpen, setAddProviderOpen] = useState(false);
  const [refreshing, setRefreshing] = useState<ProviderId | null>(null);
  const [modelErrors, setModelErrors] = useState<
    Partial<Record<ProviderId, string>>
  >({});

  const updateOllama = (patch: Partial<ProviderSettingsValue["ollama"]>) => {
    onChange({ ...value, ollama: { ...value.ollama, ...patch } });
  };
  const updateSiliconFlow = (patch: Partial<ProviderSettingsValue["siliconflow"]>) => {
    onChange({ ...value, siliconflow: { ...value.siliconflow, ...patch } });
  };

  const handleRefresh = async (provider: ProviderId) => {
    setRefreshing(provider);
    setModelErrors((previous) => ({ ...previous, [provider]: undefined }));
    try {
      const list = await onRefreshModels(provider);
      if (list.length === 0) {
        setModelErrors((previous) => ({
          ...previous,
          [provider]: "后端返回了空模型列表，请确认服务已启动。",
        }));
      }
    } catch (error) {
      setModelErrors((previous) => ({
        ...previous,
        [provider]: toErrorMessage(error, "获取模型列表失败"),
      }));
    } finally {
      setRefreshing(null);
    }
  };

  return (
    <div className="space-y-4">
      <section className="space-y-2">
        {hideHeader ? null : (
          <div>
            <h3 className="text-xs font-semibold text-foreground">模型供应商</h3>
            <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
              当前对话使用的 LLM Provider，切换后保留双方已填写配置。
            </p>
          </div>
        )}

        <div role="radiogroup" aria-label="模型供应商" className="grid gap-2">
          {PROVIDERS.map((provider) => {
            const active = value.active === provider.id;
            const Icon = PROVIDER_ICONS[provider.id];
            return (
              <button
                key={provider.id}
                type="button"
                role="radio"
                aria-checked={active}
                onClick={() => onChange({ ...value, active: provider.id })}
                className={cn(
                  "flex items-start gap-2.5 rounded-xl border px-3 py-2.5 text-left transition-colors",
                  active
                    ? "border-primary/45 bg-accent/70"
                    : "border-border bg-card hover:bg-muted/60",
                )}
              >
                <span
                  className={cn(
                    "mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg",
                    active
                      ? "bg-primary text-primary-foreground"
                      : "bg-muted text-muted-foreground",
                  )}
                >
                  <Icon size={14} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="truncate text-xs font-medium text-foreground">
                      {provider.name}
                    </span>
                    {active ? (
                      <span className="inline-flex items-center gap-0.5 rounded-full bg-primary/10 px-1.5 text-[9px] font-medium text-primary">
                        <CheckIcon size={9} />
                        启用中
                      </span>
                    ) : null}
                  </span>
                  <span className="mt-0.5 block text-[10px] leading-4 text-muted-foreground">
                    {provider.description}
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      </section>

      <section className="space-y-3 rounded-xl border border-border bg-card p-3">
        {value.active === "ollama" ? (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="ollama-base-url">本地地址</Label>
              <Input
                id="ollama-base-url"
                value={value.ollama.baseUrl}
                placeholder="http://localhost:11434"
                spellCheck={false}
                invalid={Boolean(errors["providers.ollama.baseUrl"])}
                onChange={(event) => updateOllama({ baseUrl: event.target.value })}
                className="font-mono text-[12px]"
              />
              {errors["providers.ollama.baseUrl"] ? (
                <FieldError>{errors["providers.ollama.baseUrl"]}</FieldError>
              ) : (
                <FieldHint>默认 http://localhost:11434，无需 API Key。</FieldHint>
              )}
            </div>

            <ModelField
              id="ollama-model"
              label="本地模型名称"
              placeholder="选择或输入本地模型，如 qwen2.5:7b"
              value={value.ollama.model}
              options={modelOptions.ollama}
              error={errors["providers.ollama.model"]}
              hint="模型列表由后端读取 Ollama /api/tags；也可以手动输入模型名。"
              refreshError={modelErrors.ollama}
              refreshing={refreshing === "ollama"}
              onRefresh={() => void handleRefresh("ollama")}
              onChange={(model) => updateOllama({ model })}
            />
          </>
        ) : (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="siliconflow-api-key">API Key</Label>
              <PasswordInput
                id="siliconflow-api-key"
                value={value.siliconflow.apiKey}
                placeholder="sk-..."
                invalid={Boolean(errors["providers.siliconflow.apiKey"])}
                onChange={(event) =>
                  updateSiliconFlow({ apiKey: event.target.value })
                }
                aria-label="硅基流动 API Key"
              />
              {errors["providers.siliconflow.apiKey"] ? (
                <FieldError>{errors["providers.siliconflow.apiKey"]}</FieldError>
              ) : (
                <FieldHint>仅保存在本地浏览器，不会发起连通性测试。</FieldHint>
              )}
            </div>

            <ModelField
              id="siliconflow-model"
              label="模型名称"
              placeholder="选择或输入 SiliconFlow 模型 ID"
              value={value.siliconflow.model}
              options={modelOptions.siliconflow}
              error={errors["providers.siliconflow.model"]}
              hint="模型列表由后端读取 SiliconFlow /models 接口；也可以手动输入模型 ID。"
              refreshError={modelErrors.siliconflow}
              refreshing={refreshing === "siliconflow"}
              onRefresh={() => void handleRefresh("siliconflow")}
              onChange={(model) => updateSiliconFlow({ model })}
            />
          </>
        )}
      </section>

      <section className="rounded-xl border border-dashed border-border p-3">
        <p className="text-xs font-medium text-foreground">扩展更多供应商</p>
        <p className="mt-1 text-[11px] leading-4 text-muted-foreground">
          已预留多 Provider 配置结构，后续可接入 OpenAI 兼容 / 自定义模型服务。
        </p>
        <Button
          variant="outline"
          size="sm"
          className="mt-2.5 w-full"
          onClick={() => setAddProviderOpen(true)}
        >
          <PlusIcon size={13} />
          新增供应商
        </Button>
      </section>

      <AddProviderDialog open={addProviderOpen} onOpenChange={setAddProviderOpen} />
    </div>
  );
}

interface ModelFieldProps {
  id: string;
  label: string;
  placeholder: string;
  value: string;
  options: string[];
  error?: string;
  hint: string;
  refreshError?: string;
  refreshing: boolean;
  onRefresh: () => void;
  onChange: (value: string) => void;
}

function ModelField({
  id,
  label,
  placeholder,
  value,
  options,
  error,
  hint,
  refreshError,
  refreshing,
  onRefresh,
  onChange,
}: ModelFieldProps) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <Label htmlFor={id}>{label}</Label>
        <button
          type="button"
          onClick={onRefresh}
          disabled={refreshing}
          className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-60"
        >
          <RefreshIcon size={11} className={refreshing ? "animate-spin" : undefined} />
          {refreshing ? "读取中…" : "刷新模型"}
        </button>
      </div>
      <Combobox
        id={id}
        value={value}
        onChange={onChange}
        options={options}
        placeholder={placeholder}
        invalid={Boolean(error)}
        aria-label={label}
        emptyText="暂无可用模型，请先刷新模型列表"
      />
      {error ? <FieldError>{error}</FieldError> : <FieldHint>{hint}</FieldHint>}
      {refreshError ? (
        <p className="text-[10px] leading-4 text-amber-600 dark:text-amber-300">
          {refreshError}
        </p>
      ) : null}
    </div>
  );
}
