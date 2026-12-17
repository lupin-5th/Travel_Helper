import type {
  ConfigFieldErrors,
  QdrantSettings,
  ServiceKeys,
} from "@/types";
import type { ReactNode } from "react";
import {
  FieldError,
  FieldHint,
  Input,
  Label,
  PasswordInput,
} from "@/components/ui/input";
import {
  CloudSunIcon,
  DatabaseIcon,
  MapPinIcon,
  SearchIcon,
} from "@/components/ui/icons";

export interface ServiceSettingsProps {
  services: ServiceKeys;
  qdrant: QdrantSettings;
  errors: ConfigFieldErrors;
  onChangeServices: (value: ServiceKeys) => void;
  onChangeQdrant: (value: QdrantSettings) => void;
}

interface SecretFieldProps {
  id: string;
  label: string;
  hint: string;
  placeholder: string;
  value: string;
  error?: string;
  icon: ReactNode;
  onChange: (value: string) => void;
}

function SecretField({
  id,
  label,
  hint,
  placeholder,
  value,
  error,
  icon,
  onChange,
}: SecretFieldProps) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id} className="flex items-center gap-1.5">
        <span className="text-muted-foreground">{icon}</span>
        {label}
      </Label>
      <PasswordInput
        id={id}
        value={value}
        placeholder={placeholder}
        invalid={Boolean(error)}
        onChange={(event) => onChange(event.target.value)}
        aria-label={label}
      />
      {error ? <FieldError>{error}</FieldError> : <FieldHint>{hint}</FieldHint>}
    </div>
  );
}

/** 第三方服务密钥配置区（独立分组）。 */
export function ServiceSettingsSection({
  services,
  qdrant,
  errors,
  onChangeServices,
  onChangeQdrant,
}: ServiceSettingsProps) {
  return (
    <div className="space-y-4">
      <section className="space-y-3 rounded-xl border border-border bg-card p-3">
        <div>
          <h3 className="text-xs font-semibold text-foreground">第三方服务密钥</h3>
          <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
            Agent 工具调用凭证（后续功能接入时使用）。可留空；填写后仅做本地长度校验，不发起连通性测试。
          </p>
        </div>

        <SecretField
          id="amap-key"
          label="高德地图 API Key"
          placeholder="高德 Web 服务 / JS API Key"
          value={services.amapKey}
          error={errors["services.amapKey"]}
          hint="用于景点检索、路线规划、酒店查询"
          icon={<MapPinIcon size={12} />}
          onChange={(amapKey) => onChangeServices({ ...services, amapKey })}
        />

        <SecretField
          id="xinzhi-key"
          label="心知天气 API Key"
          placeholder="心知天气 API Key"
          value={services.xinzhiKey}
          error={errors["services.xinzhiKey"]}
          hint="获取目的地实时天气"
          icon={<CloudSunIcon size={12} />}
          onChange={(xinzhiKey) => onChangeServices({ ...services, xinzhiKey })}
        />

        <SecretField
          id="tavily-key"
          label="Tavily 搜索 API Key"
          placeholder="tvly-..."
          value={services.tavilyKey}
          error={errors["services.tavilyKey"]}
          hint="联网实时搜索景点票价、开放时间、攻略"
          icon={<SearchIcon size={12} />}
          onChange={(tavilyKey) => onChangeServices({ ...services, tavilyKey })}
        />
      </section>

      <section className="space-y-3 rounded-xl border border-border bg-card p-3">
        <div>
          <h3 className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
            <DatabaseIcon size={13} className="text-muted-foreground" />
            Qdrant 向量数据库
          </h3>
          <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
            用于城市旅游资料知识库（攻略 / 心得）检索，可留空。
          </p>
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="qdrant-url">地址</Label>
          <Input
            id="qdrant-url"
            value={qdrant.url}
            placeholder="http://localhost:6333"
            spellCheck={false}
            invalid={Boolean(errors["qdrant.url"])}
            onChange={(event) =>
              onChangeQdrant({ ...qdrant, url: event.target.value })
            }
            className="font-mono text-[12px]"
          />
          {errors["qdrant.url"] ? (
            <FieldError>{errors["qdrant.url"]}</FieldError>
          ) : (
            <FieldHint>Qdrant 服务的 HTTP 地址。</FieldHint>
          )}
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="qdrant-collection">集合名前缀</Label>
          <Input
            id="qdrant-collection"
            value={qdrant.collection}
            placeholder="例如 travel（留空用默认）"
            spellCheck={false}
            invalid={Boolean(errors["qdrant.collection"])}
            onChange={(event) =>
              onChangeQdrant({ ...qdrant, collection: event.target.value })
            }
            className="font-mono text-[12px]"
          />
          {errors["qdrant.collection"] ? (
            <FieldError>{errors["qdrant.collection"]}</FieldError>
          ) : (
            <FieldHint>
              留空使用默认集合 travel_guide / travel_insights；填写后实际集合为「前缀_guide」和「前缀_insights」
            </FieldHint>
          )}
        </div>
      </section>

      <p className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-[10px] leading-4 text-muted-foreground">
        安全提示：所有密钥仅保存在当前浏览器 localStorage。发送对话时，密钥会随请求传给
        VITE_API_BASE_URL 指向的自有后端，请勿配置不可信的服务地址。
      </p>
    </div>
  );
}
