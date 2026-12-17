import type {
  ConfigFieldErrors,
  ProviderId,
  SettingsTab,
  TravelConfig,
} from "@/types";
import { isHttpUrl } from "./utils";

/**
 * 表单校验策略：
 * - 仅做本地非空 / 长度 / 格式校验；
 * - 不做任何连通性测试（不伪造“测试成功”）；
 * - 保存配置时只要求「当前启用的供应商」配置完整；
 *   第三方服务密钥与 Qdrant 留空不拦保存，填写后才校验格式。
 */

const MIN_KEY_LENGTH = 8;

function validateSecret(
  value: string,
  label: string,
  errors: ConfigFieldErrors,
  field: string,
): void {
  const trimmed = value.trim();
  if (!trimmed) {
    errors[field] = `请输入${label}`;
    return;
  }
  if (trimmed.length < MIN_KEY_LENGTH) {
    errors[field] = `${label}至少需要 ${MIN_KEY_LENGTH} 个字符`;
  }
}

/** 可选密钥：留空通过，填写后仍要求基础长度。 */
function validateOptionalSecret(
  value: string,
  label: string,
  errors: ConfigFieldErrors,
  field: string,
): void {
  if (!value.trim()) return;
  validateSecret(value, label, errors, field);
}

function validateProvider(
  provider: ProviderId,
  config: TravelConfig,
  errors: ConfigFieldErrors,
): void {
  if (provider === "ollama") {
    const { baseUrl, model } = config.providers.ollama;
    if (!baseUrl.trim()) {
      errors["providers.ollama.baseUrl"] = "请输入 Ollama 本地地址";
    } else if (!isHttpUrl(baseUrl.trim())) {
      errors["providers.ollama.baseUrl"] = "请输入合法的 http(s) 地址";
    }
    if (!model.trim()) {
      errors["providers.ollama.model"] = "请选择或填写本地模型名称";
    }
    return;
  }

  const { apiKey, model } = config.providers.siliconflow;
  validateSecret(apiKey, "硅基流动 API Key", errors, "providers.siliconflow.apiKey");
  if (!model.trim()) {
    errors["providers.siliconflow.model"] = "请选择或填写模型名称";
  }
}

/** 保存配置时的校验：当前启用供应商必填；第三方服务与 Qdrant 留空即可，填写后校验格式。 */
export function validateConfig(config: TravelConfig): ConfigFieldErrors {
  const errors: ConfigFieldErrors = {};
  validateProvider(config.providers.active, config, errors);

  validateOptionalSecret(
    config.services.amapKey,
    "高德地图 API Key",
    errors,
    "services.amapKey",
  );
  validateOptionalSecret(
    config.services.xinzhiKey,
    "心知天气 API Key",
    errors,
    "services.xinzhiKey",
  );
  validateOptionalSecret(
    config.services.tavilyKey,
    "Tavily 搜索 API Key",
    errors,
    "services.tavilyKey",
  );

  const url = config.qdrant.url.trim();
  if (url && !isHttpUrl(url)) {
    errors["qdrant.url"] = "请输入合法的 http(s) 地址";
  }

  const collection = config.qdrant.collection.trim();
  if (collection && !/^[A-Za-z0-9_-]+$/.test(collection)) {
    errors["qdrant.collection"] = "集合名前缀仅支持字母、数字、下划线和短横线";
  }

  return errors;
}

/** 发送消息前只校验当前供应商配置（第三方 Key 缺失由后端决定是否降级）。 */
export function validateProviderForSend(config: TravelConfig): string | null {
  if (config.providers.active === "ollama") {
    if (!config.providers.ollama.baseUrl.trim()) {
      return "请先配置 Ollama 本地地址";
    }
    if (!isHttpUrl(config.providers.ollama.baseUrl.trim())) {
      return "Ollama 本地地址不是合法的 http(s) 地址";
    }
    if (!config.providers.ollama.model.trim()) {
      return "请先选择 Ollama 模型";
    }
    return null;
  }

  if (!config.providers.siliconflow.apiKey.trim()) {
    return "请先填写硅基流动 API Key";
  }
  if (config.providers.siliconflow.apiKey.trim().length < MIN_KEY_LENGTH) {
    return `硅基流动 API Key 至少需要 ${MIN_KEY_LENGTH} 个字符`;
  }
  if (!config.providers.siliconflow.model.trim()) {
    return "请先选择硅基流动模型";
  }
  return null;
}

const TAB_BY_PREFIX: Array<[string, SettingsTab]> = [
  ["providers.", "provider"],
  ["services.", "services"],
  ["qdrant.", "services"],
];

export function fieldTabForError(field: string): SettingsTab {
  const found = TAB_BY_PREFIX.find(([prefix]) => field.startsWith(prefix));
  return found ? found[1] : "provider";
}

export function firstErrorTab(errors: ConfigFieldErrors): SettingsTab {
  const first = Object.keys(errors)[0];
  return first ? fieldTabForError(first) : "provider";
}

export { MIN_KEY_LENGTH };
