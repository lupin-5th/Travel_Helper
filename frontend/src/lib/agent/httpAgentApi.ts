import type {
  AssistantPhase,
  BudgetBreakdown,
  ChatStreamHandlers,
  Itinerary,
  ItineraryDay,
  ItinerarySpot,
  KnowledgeCollection,
  KnowledgeDocKind,
  MapData,
  RouteGeoJSON,
  ToolCallEvent,
  TravelAgentApi,
  TripDetail,
  TripSummary,
} from "@/types";
import { saveConfigToStorage } from "../storage";

export const API_BASE_URL = normalizeBaseUrl(
  import.meta.env.VITE_API_BASE_URL as string | undefined,
);

export const AMAP_SECURITY_CODE = (
  import.meta.env.VITE_AMAP_SECURITY_CODE as string | undefined
)?.trim();

export function normalizeBaseUrl(value: string | undefined): string {
  return (value ?? "").trim().replace(/\/+$/, "");
}

export function isBackendConfigured(): boolean {
  return API_BASE_URL.length > 0;
}

function assertBackend(): void {
  if (!API_BASE_URL) {
    throw new Error(
      "尚未配置后端服务地址（VITE_API_BASE_URL）。请复制 .env.example 为 .env，填写后端地址并重启开发服务器。",
    );
  }
}

function backendUrl(path: string): string {
  return `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;
}

async function readResponseError(response: Response): Promise<string> {
  try {
    const text = await response.text();
    if (!text) return `HTTP ${response.status}`;
    try {
      const payload = JSON.parse(text) as Record<string, unknown>;
      const detail =
        typeof payload.detail === "string"
          ? payload.detail
          : typeof payload.message === "string"
            ? payload.message
            : typeof payload.error === "string"
              ? payload.error
              : null;
      if (detail) return detail;
    } catch {
      /* 非 JSON 错误体，直接截断文本 */
    }
    return `HTTP ${response.status}：${text.slice(0, 180)}`;
  } catch {
    return `HTTP ${response.status}`;
  }
}

async function requestJson<T>(
  path: string,
  init: RequestInit,
  signal?: AbortSignal,
): Promise<T> {
  assertBackend();
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (!(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(backendUrl(path), {
    ...init,
    headers,
    signal,
  });
  if (!response.ok) {
    throw new Error(await readResponseError(response));
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/* ------------------------------------------------------------------ */
/* SSE 解析（后端流式协议见 README）                                    */
/* ------------------------------------------------------------------ */

interface SseBoundary {
  index: number;
  length: number;
}

function findSseBoundary(buffer: string): SseBoundary | null {
  const lf = buffer.indexOf("\n\n");
  const crlf = buffer.indexOf("\r\n\r\n");
  if (lf === -1 && crlf === -1) return null;
  if (crlf !== -1 && (lf === -1 || crlf < lf)) {
    return { index: crlf, length: 4 };
  }
  return { index: lf, length: 2 };
}

function parseSseBlock(raw: string): {
  event: string;
  data: string;
} | null {
  const lines = raw.split(/\r?\n/);
  let event = "";
  const dataLines: string[] = [];
  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value.trim();
    if (field === "data") dataLines.push(value);
  }
  if (dataLines.length === 0) return null;
  const data = dataLines.join("\n");
  if (!data.trim()) return null;
  return { event, data };
}

const VALID_PHASES: AssistantPhase[] = [
  "thinking",
  "streaming",
  "tool",
  "completed",
  "error",
  "cancelled",
];

function isAssistantPhase(value: unknown): value is AssistantPhase {
  return typeof value === "string" && VALID_PHASES.includes(value as AssistantPhase);
}

function asString(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

function parseToolStatus(value: unknown): "running" | "completed" | "failed" {
  return value === "completed" || value === "failed" ? value : "running";
}

function parseBudget(payload: Record<string, unknown>): BudgetBreakdown | null {
  const itemsRaw = Array.isArray(payload.items)
    ? payload.items
    : Array.isArray(payload.breakdown)
      ? payload.breakdown
      : [];
  const items = itemsRaw
    .map((item) => {
      if (!item || typeof item !== "object") return null;
      const record = item as Record<string, unknown>;
      const category = asString(record.category) ?? asString(record.type);
      const amount = Number(record.amount ?? record.value ?? record.cost);
      if (!category || !Number.isFinite(amount)) return null;
      return {
        category,
        label: asString(record.label) ?? asString(record.name),
        amount,
        note: asString(record.note) ?? asString(record.description),
      };
    })
    .filter((item): item is NonNullable<typeof item> => item !== null);

  if (items.length === 0) return null;

  const totalValue = Number(payload.total);
  const updatedAt =
    asString(payload.updatedAt) ?? asString(payload.updated_at) ?? undefined;
  return {
    currency: asString(payload.currency),
    items,
    total: Number.isFinite(totalValue) ? totalValue : undefined,
    updatedAt,
  };
}

function isLngLat(value: unknown): value is [number, number] {
  return (
    Array.isArray(value) &&
    value.length >= 2 &&
    Number.isFinite(Number(value[0])) &&
    Number.isFinite(Number(value[1]))
  );
}

function normalizeLngLat(value: unknown): [number, number] | null {
  if (!isLngLat(value)) return null;
  return [Number(value[0]), Number(value[1])];
}

function asNumber(value: unknown): number | undefined {
  const num = Number(value);
  return Number.isFinite(num) ? num : undefined;
}

function parseSpot(
  raw: unknown,
  index: number,
  fallbackDay?: number,
): ItinerarySpot | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const name = asString(record.name) ?? asString(record.title);
  if (!name) return null;
  return {
    id: asString(record.id) ?? `spot_${fallbackDay ?? 0}_${index}`,
    name,
    day: asNumber(record.day) ?? fallbackDay,
    startTime:
      asString(record.startTime) ??
      asString(record.start_time) ??
      asString(record.time),
    endTime: asString(record.endTime) ?? asString(record.end_time),
    category: asString(record.category) ?? asString(record.type),
    address: asString(record.address) ?? asString(record.location),
    cost: asNumber(record.cost ?? record.price),
    notes:
      asString(record.notes) ??
      asString(record.note) ??
      asString(record.description),
    lng: asNumber(record.lng ?? record.longitude),
    lat: asNumber(record.lat ?? record.latitude),
  };
}

/**
 * 解析后端返回的结构化行程。
 * 兼容两种形态：
 *   1. { days: [{ day, title, date, spots: [...] }] }
 *   2. { spots: [{ day, name, ... }] }（扁平列表，按 day 自动分组）
 */
export function parseItinerary(payload: unknown): Itinerary | null {
  if (!payload || typeof payload !== "object") return null;
  const root = payload as Record<string, unknown>;
  const source =
    root.itinerary && typeof root.itinerary === "object"
      ? (root.itinerary as Record<string, unknown>)
      : root;

  const days: ItineraryDay[] = [];

  if (Array.isArray(source.days)) {
    source.days.forEach((rawDay, dayIndex) => {
      if (!rawDay || typeof rawDay !== "object") return;
      const record = rawDay as Record<string, unknown>;
      const dayNumber = asNumber(record.day) ?? dayIndex + 1;
      const spotsRaw = Array.isArray(record.spots)
        ? record.spots
        : Array.isArray(record.items)
          ? record.items
          : [];
      days.push({
        day: dayNumber,
        title: asString(record.title) ?? asString(record.theme),
        date: asString(record.date),
        summary: asString(record.summary) ?? asString(record.description),
        spots: spotsRaw
          .map((spot, index) => parseSpot(spot, index, dayNumber))
          .filter((spot): spot is ItinerarySpot => spot !== null),
      });
    });
  } else if (Array.isArray(source.spots)) {
    const parsed = source.spots
      .map((spot, index) => parseSpot(spot, index))
      .filter((spot): spot is ItinerarySpot => spot !== null);
    const grouped = new Map<number, ItinerarySpot[]>();
    for (const spot of parsed) {
      const key = spot.day ?? 1;
      const list = grouped.get(key);
      if (list) list.push(spot);
      else grouped.set(key, [spot]);
    }
    [...grouped.entries()]
      .sort((a, b) => a[0] - b[0])
      .forEach(([day, spots]) => days.push({ day, spots }));
  }

  if (days.length === 0) return null;

  return {
    destination: asString(source.destination) ?? asString(source.city),
    startDate: asString(source.startDate) ?? asString(source.start_date),
    endDate: asString(source.endDate) ?? asString(source.end_date),
    days,
    updatedAt: asString(source.updatedAt) ?? asString(source.updated_at),
  };
}

/* ------------------------------------------------------------------ */
/* 行程管理（Trip）解析                                                 */
/* 契约见后端 GET /api/trips、GET /api/trips/{id}；字段 camelCase，       */
/* 解析器兼容 snake_case、数字/字符串混用，缺省字段给安全默认值。        */
/* ------------------------------------------------------------------ */

/** 安全数字：无法解析时返回 undefined（不是 0，避免把「未知」伪装成 0）。 */
function numberOrUndefined(value: unknown): number | undefined {
  if (value === null || value === undefined || value === "") return undefined;
  const num = Number(value);
  return Number.isFinite(num) ? num : undefined;
}

/**
 * 解析单个 TripSummary。
 * 缺少 id / sessionId 时返回 null（无法定位的行程不进入列表，不伪造 id）。
 */
export function parseTripSummary(payload: unknown): TripSummary | null {
  if (!payload || typeof payload !== "object") return null;
  const record = payload as Record<string, unknown>;
  const id = asString(record.id) ?? asString(record.tripId) ?? asString(record.trip_id);
  const sessionId =
    asString(record.sessionId) ?? asString(record.session_id) ?? asString(record.sessionID);
  if (!id || !sessionId) return null;

  const pointCount =
    numberOrUndefined(record.pointCount ?? record.point_count) ?? 0;
  const hasMapRaw = record.hasMap ?? record.has_map;
  const hasMap =
    hasMapRaw === true || hasMapRaw === "true"
      ? true
      : hasMapRaw === false || hasMapRaw === "false"
        ? false
        : pointCount > 0;
  const createdAt =
    asString(record.createdAt) ?? asString(record.created_at) ?? "";
  const updatedAt =
    asString(record.updatedAt) ?? asString(record.updated_at) ?? createdAt;

  return {
    id,
    sessionId,
    city:
      asString(record.city) ??
      asString(record.destination) ??
      "",
    title: asString(record.title) ?? asString(record.name) ?? "",
    destination: asString(record.destination) ?? asString(record.city),
    startDate: asString(record.startDate) ?? asString(record.start_date),
    endDate: asString(record.endDate) ?? asString(record.end_date),
    dayCount: numberOrUndefined(record.dayCount ?? record.day_count) ?? 0,
    spotCount: numberOrUndefined(record.spotCount ?? record.spot_count) ?? 0,
    budgetTotal:
      numberOrUndefined(record.budgetTotal ?? record.budget_total) ?? null,
    hasMap,
    pointCount,
    createdAt,
    updatedAt,
  };
}

/**
 * 解析行程列表：兼容 { trips: [] } / { items: [] } / 数组。
 * 结构完全不对时抛出可读错误，避免把「读取失败」展示成「还没有行程」。
 */
function parseTripListPayload(payload: unknown): TripSummary[] {
  const raw = Array.isArray(payload)
    ? payload
    : payload && typeof payload === "object"
      ? ((payload as Record<string, unknown>).trips ??
        (payload as Record<string, unknown>).items ??
        (payload as Record<string, unknown>).data)
      : null;
  if (!Array.isArray(raw)) {
    throw new Error("读取行程列表失败：后端返回格式不正确（缺少 trips 数组）");
  }
  return raw
    .map(parseTripSummary)
    .filter((trip): trip is TripSummary => trip !== null);
}

/**
 * 解析行程详情：GET /api/trips/{id} 与 PATCH /api/trips/{id} 的响应。
 * 后端字段叫 map，前端领域类型叫 mapData；itinerary / budget 复用现有解析器。
 * 缺少可识别的 trip 时返回 null，由调用方抛出可读错误。
 */
export function parseTripDetail(payload: unknown): TripDetail | null {
  if (!payload || typeof payload !== "object") return null;
  const root = payload as Record<string, unknown>;
  const trip = parseTripSummary(root.trip ?? root.summary);
  if (!trip) return null;

  const budgetRaw = root.budget;
  const budget =
    budgetRaw && typeof budgetRaw === "object"
      ? parseBudget(budgetRaw as Record<string, unknown>)
      : null;

  const mapRaw = root.map ?? root.mapData ?? root.map_data;
  let mapData: MapData | null = null;
  if (mapRaw && typeof mapRaw === "object") {
    const mapRecord = mapRaw as Record<string, unknown>;
    mapData = {
      points: parsePoints(mapRecord),
      route: parseRoute(mapRecord),
    };
  }

  const warningsRaw = Array.isArray(root.warnings) ? root.warnings : [];
  const warnings = warningsRaw
    .map((warning) => (typeof warning === "string" ? warning.trim() : ""))
    .filter((warning) => warning.length > 0);

  return {
    trip,
    itinerary: parseItinerary(root.itinerary),
    budget,
    mapData,
    warnings,
  };
}

/** 详情解析失败时抛出可读错误（不静默返回空数据）。 */
function requireTripDetail(payload: unknown, context: string): TripDetail {
  const detail = parseTripDetail(payload);
  if (!detail) {
    throw new Error(
      `${context}：后端返回的行程详情格式不正确（缺少 trip.id / trip.sessionId）`,
    );
  }
  return detail;
}

function parsePoints(payload: Record<string, unknown>): GeoPointLike[] {
  const raw = Array.isArray(payload.points)
    ? payload.points
    : Array.isArray(payload.geoPoints)
      ? payload.geoPoints
      : [];
  const points: GeoPointLike[] = [];
  raw.forEach((item, index) => {
    if (!item || typeof item !== "object") return;
    const record = item as Record<string, unknown>;
    const position = Array.isArray(record.position)
      ? record.position
      : [record.lng ?? record.longitude, record.lat ?? record.latitude];
    const lngLat = normalizeLngLat(position);
    if (!lngLat) return;
    const name = asString(record.name) ?? asString(record.title) ?? `点位 ${index + 1}`;
    points.push({
      id: asString(record.id) ?? `point_${index}`,
      name,
      lng: lngLat[0],
      lat: lngLat[1],
      description: asString(record.description),
      day: Number.isFinite(Number(record.day)) ? Number(record.day) : undefined,
    });
  });
  return points;
}

type GeoPointLike = {
  id: string;
  name: string;
  lng: number;
  lat: number;
  description?: string;
  day?: number;
};

function parseRoute(payload: Record<string, unknown>): RouteGeoJSON | null {
  const route = payload.route ?? payload.routeData ?? payload.geojson;
  if (!route || typeof route !== "object") return null;
  const record = route as Record<string, unknown>;
  if (record.type === "LineString" || record.type === "MultiLineString") {
    return route as RouteGeoJSON;
  }
  if (record.type === "Feature" || record.type === "FeatureCollection") {
    return route as RouteGeoJSON;
  }
  // 兼容后端直接返回 polyline: [[lng,lat], ...]
  if (Array.isArray(record.polyline)) {
    const coordinates = record.polyline
      .map(normalizeLngLat)
      .filter((item): item is [number, number] => item !== null);
    if (coordinates.length >= 2) {
      return { type: "LineString", coordinates };
    }
  }
  return null;
}

/**
 * 把后端 SSE 事件分发给前端 handlers。
 * 事件协议：
 *   event: chunk   data: {"content":"..."}
 *   event: status  data: {"phase":"thinking"|"streaming"|"tool"}
 *   event: tool    data: {"id":"...","tool":"tavily_search","status":"running","label":"..."}
 *   event: budget  data: {"currency":"CNY","items":[...]}
 *   event: map     data: {"points":[...],"route":{...GeoJSON}}
 *   event: done    data: {}
 *   event: error   data: {"message":"..."}
 */
function dispatchSseEvent(
  eventName: string,
  data: string,
  handlers: ChatStreamHandlers,
): boolean {
  if (data.trim() === "[DONE]") {
    handlers.onDone();
    return true;
  }

  let payload: Record<string, unknown>;
  try {
    const parsed = JSON.parse(data) as unknown;
    if (!parsed || typeof parsed !== "object") return false;
    payload = parsed as Record<string, unknown>;
  } catch {
    throw new Error("无法解析后端流式事件（不是合法 JSON）");
  }

  const type = eventName || asString(payload.type) || "";

  switch (type) {
    case "chunk": {
      const content =
        asString(payload.content) ??
        asString(payload.delta) ??
        asString(payload.text);
      if (content) handlers.onStreamChunk(content);
      return false;
    }
    case "status": {
      if (isAssistantPhase(payload.phase)) {
        handlers.onStatusChange(payload.phase);
      }
      return false;
    }
    case "tool": {
      const event: ToolCallEvent = {
        id: asString(payload.id),
        tool: asString(payload.tool) ?? asString(payload.name) ?? "tool",
        status: parseToolStatus(payload.status),
        label: asString(payload.label),
        detail: asString(payload.detail) ?? asString(payload.message),
      };
      handlers.onToolCall(event);
      return false;
    }
    case "budget": {
      const budget = parseBudget(payload);
      if (budget) handlers.onBudget(budget);
      return false;
    }
    case "itinerary": {
      const itinerary = parseItinerary(payload);
      if (itinerary) handlers.onItinerary(itinerary);
      return false;
    }
    case "map": {
      handlers.onMapRender(parsePoints(payload), parseRoute(payload));
      return false;
    }
    case "done": {
      handlers.onDone();
      return true;
    }
    case "error": {
      handlers.onError(
        asString(payload.message) ?? asString(payload.detail) ?? "生成失败，请稍后重试",
      );
      return true;
    }
    default:
      console.warn("[travel-agent] 收到未识别的 SSE 事件：", type);
      return false;
  }
}

async function consumeSseStream(
  body: ReadableStream<Uint8Array>,
  handlers: ChatStreamHandlers,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let terminal = false;

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (value) buffer += decoder.decode(value, { stream: true });
      let boundary = findSseBoundary(buffer);
      while (boundary) {
        const rawBlock = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary.length);
        const block = parseSseBlock(rawBlock);
        if (block) terminal = dispatchSseEvent(block.event, block.data, handlers);
        boundary = findSseBoundary(buffer);
      }
      if (done) break;
    }
    buffer += decoder.decode();
    const tail = parseSseBlock(buffer);
    if (tail) terminal = dispatchSseEvent(tail.event, tail.data, handlers);
    // 后端流正常结束但没有显式发送 done 时，也要结束前端状态。
    if (!terminal) handlers.onDone();
  } finally {
    reader.releaseLock();
  }
}

function pickModels(payload: unknown): string[] {
  const raw = Array.isArray(payload)
    ? payload
    : payload && typeof payload === "object"
      ? ((payload as Record<string, unknown>).models ??
        (payload as Record<string, unknown>).data)
      : null;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") {
        const record = item as Record<string, unknown>;
        return asString(record.id) ?? asString(record.name) ?? null;
      }
      return null;
    })
    .filter((item): item is string => Boolean(item));
}

/**
 * 解析后端返回的资料类型。
 * 只接受契约中的 "guide" / "insights"；老后端不返回 kind 或返回其它值时，
 * 统一按 "guide"（攻略）处理，保证列表始终有可展示的类型。
 */
function normalizeDocKind(value: unknown): KnowledgeDocKind {
  return value === "guide" || value === "insights" ? value : "guide";
}

function normalizeCollection(raw: unknown): KnowledgeCollection | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const id = asString(record.id) ?? asString(record.collectionId);
  const city = asString(record.city) ?? asString(record.name);
  if (!id || !city) return null;
  const count = Number(record.documentCount ?? record.document_count ?? 0);
  const updatedAt =
    asString(record.updatedAt) ?? asString(record.updated_at) ?? new Date().toISOString();
  return {
    id,
    city,
    kind: normalizeDocKind(record.kind),
    documentCount: Number.isFinite(count) ? count : 0,
    updatedAt,
  };
}

function pickCollections(payload: unknown): KnowledgeCollection[] {
  const raw = Array.isArray(payload)
    ? payload
    : payload && typeof payload === "object"
      ? ((payload as Record<string, unknown>).collections ??
        (payload as Record<string, unknown>).items)
      : null;
  if (!Array.isArray(raw)) return [];
  return raw
    .map(normalizeCollection)
    .filter((item): item is KnowledgeCollection => item !== null);
}

/* ------------------------------------------------------------------ */
/* 默认后端适配器（真实网络请求，没有 mock）                            */
/* ------------------------------------------------------------------ */

export const httpTravelAgentApi: TravelAgentApi = {
  /**
   * 发送消息：POST /api/chat/stream，使用 SSE 接收流式输出。
   * 请求体会携带当前全部配置（provider、api keys、qdrant）。
   * 安全提示：API Key 只会发送到你自己的后端服务，请勿将 VITE_API_BASE_URL
   * 指向不可信第三方地址。
   */
  async onSendMessage(userPrompt, config, context) {
    assertBackend();

    const response = await fetch(backendUrl("/api/chat/stream"), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({
        message: userPrompt,
        config,
        sessionId: context.sessionId,
        history: context.history,
      }),
      signal: context.handlers.signal,
    });

    if (!response.ok) {
      throw new Error(await readResponseError(response));
    }
    if (!response.body) {
      throw new Error("后端没有返回流式响应体（text/event-stream）");
    }
    await consumeSseStream(response.body, context.handlers);
  },

  /** 保存配置到浏览器 localStorage。 */
  async onSaveConfig(config) {
    saveConfigToStorage(config);
  },

  /** 由后端代理请求 Ollama / SiliconFlow 的模型列表。 */
  async onListModels(provider, config) {
    const payload = await requestJson<unknown>("/api/providers/models", {
      method: "POST",
      body: JSON.stringify({ provider, config }),
    });
    return pickModels(payload);
  },

  /** 上传资料文件到 Qdrant（multipart/form-data，kind 缺省按 guide 攻略处理）。 */
  async onKnowledgeUpload(file, cityName, kind = "guide") {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("city", cityName);
    formData.append("kind", kind);
    await requestJson<unknown>("/api/knowledge/documents", {
      method: "POST",
      body: formData,
    });
  },

  /** 删除知识库集合。 */
  async onDeleteCollection(collectionId) {
    await requestJson<unknown>(
      `/api/knowledge/collections/${encodeURIComponent(collectionId)}`,
      { method: "DELETE" },
    );
  },

  /** 读取知识库集合列表。 */
  async onListKnowledgeCollections() {
    const payload = await requestJson<unknown>("/api/knowledge/collections", {
      method: "GET",
    });
    return pickCollections(payload);
  },

  /** 读取某个会话已生成的结构化行程（行程页“刷新”使用）。 */
  async onGetItinerary(sessionId) {
    const payload = await requestJson<unknown>(
      `/api/itinerary?sessionId=${encodeURIComponent(sessionId)}`,
      { method: "GET" },
    );
    return parseItinerary(payload);
  },

  /** 读取行程列表（可按城市过滤）。 */
  async onListTrips(city) {
    const keyword = city?.trim();
    const path = keyword
      ? `/api/trips?city=${encodeURIComponent(keyword)}`
      : "/api/trips";
    const payload = await requestJson<unknown>(path, { method: "GET" });
    return parseTripListPayload(payload);
  },

  /** 读取单个行程详情（行程 / 预算 / 地图 / warnings）。 */
  async onGetTrip(tripId) {
    const payload = await requestJson<unknown>(
      `/api/trips/${encodeURIComponent(tripId)}`,
      { method: "GET" },
    );
    return requireTripDetail(payload, "读取行程失败");
  },

  /** 保存完整行程：后端校验 + 自动重算预算 + 重建地图。 */
  async onUpdateTrip(tripId, itinerary, config) {
    const payload = await requestJson<unknown>(
      `/api/trips/${encodeURIComponent(tripId)}`,
      {
        method: "PATCH",
        body: JSON.stringify({
          itinerary,
          config: { services: { amapKey: config.services.amapKey } },
        }),
      },
    );
    return requireTripDetail(payload, "保存行程失败");
  },

  /** 删除行程（仅行程 / 预算 / 地图；后端保留对话记录）。 */
  async onDeleteTrip(tripId) {
    // 后端可能返回 204，requestJson 已把 204 视为成功（返回 undefined）。
    await requestJson<unknown>(`/api/trips/${encodeURIComponent(tripId)}`, {
      method: "DELETE",
    });
  },

  /** 行程编辑入口（旧接口保留；完整编辑已改为 onUpdateTrip）。 */
  async onEditItinerary(action, spotId, context) {
    assertBackend();
    await requestJson<unknown>("/api/itinerary/edit", {
      method: "POST",
      body: JSON.stringify({
        action,
        sessionId: context?.sessionId ?? null,
        spotId: spotId ?? null,
        day: context?.day ?? null,
        direction: context?.direction ?? null,
      }),
    });
  },

  /** 导出 PDF / 图片：文件由后端生成后下载，前端不伪造文件。 */
  async onExport(type, context) {
    assertBackend();
    const response = await fetch(backendUrl("/api/export"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type, sessionId: context?.sessionId ?? null }),
    });
    if (!response.ok) {
      throw new Error(await readResponseError(response));
    }
    const blob = await response.blob();
    if (blob.size === 0) {
      throw new Error("后端返回的导出文件为空");
    }
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = type === "pdf" ? "travel-itinerary.pdf" : "travel-itinerary.png";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  },
};

/** 供 App 注入自定义 transport（测试 / 替换后端实现） */
export function createTravelAgentApi(): TravelAgentApi {
  return httpTravelAgentApi;
}

