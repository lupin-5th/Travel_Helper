import type {
  AssistantPhase,
  ChatMessage,
  ThemeMode,
  ToolCallState,
  TravelConfig,
  TripSession,
} from "@/types";
import { DEFAULT_CONFIG, STORAGE_KEYS } from "./constants";

function readJson(key: string): unknown {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    return JSON.parse(raw) as unknown;
  } catch (error) {
    console.warn(`[travel-planner] 读取 localStorage 失败：${key}`, error);
    return null;
  }
}

function writeJson(key: string, value: unknown): void {
  window.localStorage.setItem(key, JSON.stringify(value));
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : null;
}

function stringOr(value: unknown, fallback: string): string {
  return typeof value === "string" ? value : fallback;
}

/* ------------------------------------------------------------------ */
/* 配置                                                                */
/* ------------------------------------------------------------------ */

/** 兼容旧版本 / 缺字段的 localStorage 数据。 */
export function normalizeConfig(raw: unknown): TravelConfig {
  const root = asRecord(raw);
  const providers = asRecord(root?.providers);
  const ollama = asRecord(providers?.ollama);
  const siliconflow = asRecord(providers?.siliconflow);
  const services = asRecord(root?.services);
  const qdrant = asRecord(root?.qdrant);
  const active = providers?.active;

  return {
    providers: {
      active: active === "siliconflow" ? "siliconflow" : "ollama",
      ollama: {
        baseUrl: stringOr(ollama?.baseUrl, DEFAULT_CONFIG.providers.ollama.baseUrl),
        model: stringOr(ollama?.model, ""),
      },
      siliconflow: {
        apiKey: stringOr(siliconflow?.apiKey, ""),
        model: stringOr(siliconflow?.model, ""),
      },
    },
    services: {
      amapKey: stringOr(services?.amapKey, ""),
      xinzhiKey: stringOr(services?.xinzhiKey, ""),
      tavilyKey: stringOr(services?.tavilyKey, ""),
    },
    qdrant: {
      url: stringOr(qdrant?.url, ""),
      collection: stringOr(qdrant?.collection, ""),
    },
  };
}

export function loadConfig(): TravelConfig {
  return normalizeConfig(readJson(STORAGE_KEYS.config));
}

export function saveConfigToStorage(config: TravelConfig): void {
  writeJson(STORAGE_KEYS.config, config);
}

/** 清除本地保存的配置（恢复为默认配置时使用）。 */
export function clearStoredConfig(): void {
  try {
    window.localStorage.removeItem(STORAGE_KEYS.config);
  } catch (error) {
    console.warn("[travel-planner] 清除配置失败", error);
  }
}

/* ------------------------------------------------------------------ */
/* 主题                                                                */
/* ------------------------------------------------------------------ */

export function loadTheme(): ThemeMode {
  try {
    const value = window.localStorage.getItem(STORAGE_KEYS.theme);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

export function saveTheme(theme: ThemeMode): void {
  try {
    if (theme === "system") {
      window.localStorage.removeItem(STORAGE_KEYS.theme);
    } else {
      window.localStorage.setItem(STORAGE_KEYS.theme, theme);
    }
  } catch (error) {
    console.warn("[travel-planner] 保存主题失败", error);
  }
}

/* ------------------------------------------------------------------ */
/* 会话本地缓存                                                         */
/* 说明：后端会话接口就绪后，把 loadSessionState / saveSessionState    */
/* 替换为 API 请求即可；当前本地缓存只保存用户真实产生的数据。          */
/* ------------------------------------------------------------------ */

export interface PersistedSessionState {
  sessions: TripSession[];
  activeSessionId: string | null;
}

const PHASES: AssistantPhase[] = [
  "thinking",
  "streaming",
  "tool",
  "completed",
  "error",
  "cancelled",
];

function normalizeTool(raw: unknown): ToolCallState | null {
  const record = asRecord(raw);
  if (!record) return null;
  const id = stringOr(record.id, "");
  const tool = stringOr(record.tool, "");
  if (!id || !tool) return null;
  const status =
    record.status === "completed" || record.status === "failed"
      ? record.status
      : "running";
  return {
    id,
    tool,
    status,
    label: typeof record.label === "string" ? record.label : undefined,
    detail: typeof record.detail === "string" ? record.detail : undefined,
    updatedAt: typeof record.updatedAt === "number" ? record.updatedAt : Date.now(),
  };
}

function normalizeMessage(raw: unknown): ChatMessage | null {
  const record = asRecord(raw);
  if (!record) return null;
  const role = record.role;
  if (role !== "user" && role !== "assistant") return null;
  const content = typeof record.content === "string" ? record.content : "";
  const id = stringOr(record.id, "");
  if (!id) return null;

  const phase =
    typeof record.phase === "string" && PHASES.includes(record.phase as AssistantPhase)
      ? (record.phase as AssistantPhase)
      : undefined;
  const toolCalls = Array.isArray(record.toolCalls)
    ? record.toolCalls
        .map(normalizeTool)
        .filter((tool): tool is ToolCallState => tool !== null)
    : [];

  return {
    id,
    role,
    content,
    createdAt: typeof record.createdAt === "number" ? record.createdAt : Date.now(),
    phase,
    toolCalls: toolCalls.length > 0 ? toolCalls : undefined,
    error: typeof record.error === "string" ? record.error : null,
  };
}

function normalizeBudget(raw: unknown): TripSession["budget"] {
  const record = asRecord(raw);
  if (!record || !Array.isArray(record.items) || record.items.length === 0) {
    return null;
  }
  return raw as TripSession["budget"];
}

function normalizeMapData(raw: unknown): TripSession["mapData"] {
  const record = asRecord(raw);
  if (!record) return null;
  const points = Array.isArray(record.points) ? record.points : [];
  const hasRoute = record.route !== null && record.route !== undefined;
  if (points.length === 0 && !hasRoute) return null;
  return raw as TripSession["mapData"];
}

function normalizeItinerary(raw: unknown): TripSession["itinerary"] {
  const record = asRecord(raw);
  if (!record || !Array.isArray(record.days) || record.days.length === 0) {
    return null;
  }
  return raw as TripSession["itinerary"];
}

function normalizeSession(raw: unknown): TripSession | null {
  const record = asRecord(raw);
  if (!record) return null;
  const id = stringOr(record.id, "");
  if (!id) return null;
  const messages = Array.isArray(record.messages)
    ? record.messages
        .map(normalizeMessage)
        .filter((message): message is ChatMessage => message !== null)
    : [];
  const now = Date.now();
  return {
    id,
    title: stringOr(record.title, "新行程"),
    createdAt: typeof record.createdAt === "number" ? record.createdAt : now,
    updatedAt: typeof record.updatedAt === "number" ? record.updatedAt : now,
    messages,
    budget: normalizeBudget(record.budget),
    mapData: normalizeMapData(record.mapData),
    itinerary: normalizeItinerary(record.itinerary),
  };
}

/**
 * 读取本地会话缓存。
 * 流式中刷新页面会留下“生成中”状态，这里统一转成“已停止”，避免永远转圈。
 */
export function loadSessionState(): PersistedSessionState {
  const raw = asRecord(readJson(STORAGE_KEYS.sessions));
  if (!raw) return { sessions: [], activeSessionId: null };

  const sessions = Array.isArray(raw.sessions)
    ? raw.sessions
        .map(normalizeSession)
        .filter((session): session is TripSession => session !== null)
        .map((session) => ({
          ...session,
          messages: session.messages.map((message) => {
            if (message.role !== "assistant") return message;
            if (
              message.phase !== "thinking" &&
              message.phase !== "streaming" &&
              message.phase !== "tool"
            ) {
              return message;
            }
            return {
              ...message,
              phase: "cancelled" as const,
              toolCalls: (message.toolCalls ?? []).map((tool) =>
                tool.status === "running"
                  ? { ...tool, status: "failed" as const }
                  : tool,
              ),
            };
          }),
        }))
    : [];

  const activeSessionId =
    typeof raw.activeSessionId === "string" &&
    sessions.some((session) => session.id === raw.activeSessionId)
      ? raw.activeSessionId
      : null;

  return { sessions, activeSessionId };
}

export function saveSessionState(state: PersistedSessionState): void {
  try {
    writeJson(STORAGE_KEYS.sessions, state);
  } catch (error) {
    // 会话历史缓存失败不影响主流程（例如隐私模式下 localStorage 受限）。
    console.warn("[travel-planner] 保存会话缓存失败", error);
  }
}
