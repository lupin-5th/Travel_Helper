/**
 * 全局领域类型定义。
 *
 * 说明：
 * - 所有行程、预算、地图、知识库数据都由后端返回，前端不做任何假数据兜底。
 * - 空状态（null / []）表示“尚未收到后端数据”，UI 会渲染对应的等待提示。
 */

/* ------------------------------------------------------------------ */
/* 主题 / 基础                                                          */
/* ------------------------------------------------------------------ */

export type ThemeMode = "light" | "dark" | "system";

/* ------------------------------------------------------------------ */
/* 系统配置（localStorage 持久化）                                      */
/* ------------------------------------------------------------------ */

export type ProviderId = "ollama" | "siliconflow";

export interface OllamaSettings {
  /** 本地 Ollama 服务地址，默认 http://localhost:11434 */
  baseUrl: string;
  /** 从本地模型列表中选择，或手动填写模型名 */
  model: string;
}

export interface SiliconFlowSettings {
  /** 硅基流动 API Key（仅保存在浏览器本地） */
  apiKey: string;
  /** 模型 ID，例如由后端 /models 接口返回的列表 */
  model: string;
}

export interface ProviderSettings {
  /** 当前启用的供应商 */
  active: ProviderId;
  ollama: OllamaSettings;
  siliconflow: SiliconFlowSettings;
}

/** 第三方服务密钥（独立分组） */
export interface ServiceKeys {
  /** 高德地图 API Key：景点检索、路线规划、酒店查询 */
  amapKey: string;
  /** 心知天气 API Key：目的地实时天气 */
  xinzhiKey: string;
  /** Tavily 搜索 API Key：联网搜索票价 / 开放时间 / 攻略 */
  tavilyKey: string;
}

/** Qdrant 向量数据库配置：城市旅游资料知识库检索 */
export interface QdrantSettings {
  url: string;
  collection: string;
}

export interface TravelConfig {
  providers: ProviderSettings;
  services: ServiceKeys;
  qdrant: QdrantSettings;
}

/** 配置表单字段 key -> 错误信息 */
export type ConfigFieldErrors = Record<string, string>;

export type SettingsTab = "provider" | "services" | "knowledge";

/* ------------------------------------------------------------------ */
/* 会话 / 消息                                                          */
/* ------------------------------------------------------------------ */

export type MessageRole = "user" | "assistant";

/**
 * 助手消息状态：
 * - thinking   正在思考 / 生成请求已提交
 * - streaming  正在流式输出
 * - tool       Agent 正在调用工具
 * - completed  完成
 * - error      失败
 * - cancelled  用户主动停止
 */
export type AssistantPhase =
  | "thinking"
  | "streaming"
  | "tool"
  | "completed"
  | "error"
  | "cancelled";

export type ToolStatus = "running" | "completed" | "failed";

/** 已知工具名，同时允许后端扩展自定义工具名 */
export type ToolName =
  | "tavily_search"
  | "xinzhi_weather"
  | "qdrant_knowledge"
  | "amap_route"
  | (string & {});

export interface ToolCallEvent {
  /** 后端可选提供；缺省时前端按 tool + message 生成稳定的本地 id */
  id?: string;
  tool: ToolName;
  status: ToolStatus;
  /** 可选的自定义展示文案（否则使用内置映射） */
  label?: string;
  detail?: string;
}

export interface ToolCallState {
  id: string;
  tool: ToolName;
  status: ToolStatus;
  label?: string;
  detail?: string;
  updatedAt: number;
}

export interface ChatMessage {
  id: string;
  role: MessageRole;
  content: string;
  createdAt: number;
  /** assistant only */
  phase?: AssistantPhase;
  /** assistant only */
  toolCalls?: ToolCallState[];
  /** assistant only：后端返回的错误文案 */
  error?: string | null;
}

/** 后端发送给 LLM 的历史消息结构 */
export interface ConversationTurn {
  role: MessageRole;
  content: string;
}

/* ------------------------------------------------------------------ */
/* 行程（后端结构化数据）                                               */
/* ------------------------------------------------------------------ */

export type ItinerarySpotCategory =
  | "sight"
  | "food"
  | "transport"
  | "hotel"
  | "activity"
  | (string & {});

export interface ItinerarySpot {
  id: string;
  name: string;
  /** 所属第几天（后端若只给扁平 spots 列表，前端会按 day 自动分组） */
  day?: number;
  /** "09:30" */
  startTime?: string;
  /** "11:00" */
  endTime?: string;
  category?: ItinerarySpotCategory;
  address?: string;
  /** 预估花费，后端可选 */
  cost?: number;
  notes?: string;
  lng?: number;
  lat?: number;
}

export interface ItineraryDay {
  day: number;
  title?: string;
  /** "2026-12-20" */
  date?: string;
  summary?: string;
  spots: ItinerarySpot[];
}

export interface Itinerary {
  destination?: string;
  startDate?: string;
  endDate?: string;
  days: ItineraryDay[];
  updatedAt?: string;
}

/* ------------------------------------------------------------------ */
/* 地图（高德 JS API）                                                  */
/* ------------------------------------------------------------------ */

export type LngLat = [number, number];

export interface GeoPoint {
  id: string;
  name: string;
  /** 经度 */
  lng: number;
  /** 纬度 */
  lat: number;
  description?: string;
  /** 第几天，可选 */
  day?: number;
}

export interface LineStringGeometry {
  type: "LineString";
  coordinates: LngLat[];
}

export interface MultiLineStringGeometry {
  type: "MultiLineString";
  coordinates: LngLat[][];
}

export type RouteGeometry = LineStringGeometry | MultiLineStringGeometry;

export interface RouteFeature {
  type: "Feature";
  geometry: RouteGeometry;
  properties?: Record<string, unknown>;
}

export interface RouteFeatureCollection {
  type: "FeatureCollection";
  features: RouteFeature[];
}

/** 后端返回的标准 GeoJSON 路线 */
export type RouteGeoJSON = RouteGeometry | RouteFeature | RouteFeatureCollection;

export interface MapData {
  points: GeoPoint[];
  route: RouteGeoJSON | null;
}


/* ------------------------------------------------------------------ */
/* 行程管理（Trip）                                                    */
/* 后端 GET /api/trips 等接口的返回结构；全部字段由后端真实返回。        */
/* ------------------------------------------------------------------ */

/** 行程列表项：一个会话对应一个 Trip（行程 / 预算 / 地图的管理索引）。 */
export interface TripSummary {
  id: string;
  /** 关联的本地会话 id（后端按 sessionId 关联 artifacts） */
  sessionId: string;
  /** 归一化后的城市名（用于按城市分组；后端可能去掉「市」后缀） */
  city: string;
  title: string;
  /** 行程目的地原文（可能与 city 一致） */
  destination?: string;
  startDate?: string;
  endDate?: string;
  dayCount: number;
  spotCount: number;
  /** 预算合计，后端可能为 null 或省略 */
  budgetTotal?: number | null;
  /** 是否有地图数据 */
  hasMap: boolean;
  /** 地图点位数量 */
  pointCount: number;
  createdAt: string;
  updatedAt: string;
}

/** 行程详情：GET /api/trips/{id} 与 PATCH /api/trips/{id} 的返回结构。 */
export interface TripDetail {
  trip: TripSummary;
  itinerary: Itinerary | null;
  budget: BudgetBreakdown | null;
  mapData: MapData | null;
  /** 后端提示（例如「未配置高德 Key，地图已清空」） */
  warnings: string[];
}

/** 行程列表状态：空数组 / 真实错误，不做假数据兜底。 */
export interface TripState {
  items: TripSummary[];
  loading: boolean;
  error: string | null;
}

/* ------------------------------------------------------------------ */
/* 预算                                                                */
/* ------------------------------------------------------------------ */

export type BudgetCategory =
  | "tickets"
  | "hotel"
  | "food"
  | "transport"
  | (string & {});

export interface BudgetItem {
  category: BudgetCategory;
  /** 展示名称覆盖（缺省时映射为中文类别名） */
  label?: string;
  amount: number;
  note?: string;
}

export interface BudgetBreakdown {
  /** ISO 4217，如 CNY；缺省按 CNY 展示 */
  currency?: string;
  items: BudgetItem[];
  /** 后端可直接给总计；缺省时前端按明细汇总（仅用于展示） */
  total?: number;
  updatedAt?: string;
}

/* ------------------------------------------------------------------ */
/* 知识库                                                              */
/* ------------------------------------------------------------------ */

/**
 * 知识库资料类型（对应后端 Qdrant 的两个集合）：
 * - guide    旅游攻略：行程 / 票价 / 美食等可执行信息
 * - insights 旅游心得：游记与体验
 */
export type KnowledgeDocKind = "guide" | "insights";

export interface KnowledgeCollection {
  id: string;
  /** 城市名称 */
  city: string;
  /**
   * 资料类型：guide=攻略集合，insights=心得集合。
   * 老后端可能不返回该字段，解析时缺省按 "guide" 处理（见 httpAgentApi.normalizeCollection）。
   */
  kind?: KnowledgeDocKind;
  /** 文档数量 */
  documentCount: number;
  /** ISO 时间字符串 */
  updatedAt: string;
}

export interface KnowledgeState {
  items: KnowledgeCollection[];
  loading: boolean;
  error: string | null;
}

/* ------------------------------------------------------------------ */
/* 会话实体                                                            */
/* ------------------------------------------------------------------ */

export interface TripSession {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  messages: ChatMessage[];
  /** 最近一次后端返回的结构化行程 */
  itinerary: Itinerary | null;
  /** 最近一次后端返回的预算结构 */
  budget: BudgetBreakdown | null;
  /** 最近一次后端返回的点位 + 路线 */
  mapData: MapData | null;
}

/* ------------------------------------------------------------------ */
/* 回调 / 导出                                                         */
/* ------------------------------------------------------------------ */

export type ExportType = "pdf" | "image";

/** 行程编辑动作：为后续拖动/增删编辑器预留 */
export type ItineraryAction = "add" | "remove" | "move" | "modify";

export interface EditItineraryContext {
  sessionId: string;
  /** 所属第几天（新增景点时提供） */
  day?: number;
  /** 调整顺序的方向（move 时提供） */
  direction?: "up" | "down";
}

export interface ExportContext {
  sessionId: string;
}

/* ------------------------------------------------------------------ */
/* 流式回调（后端 integration 调用）                                    */
/* ------------------------------------------------------------------ */

/**
 * 后端 transport 在流式过程中调用的处理器集合。
 * 前端页面只通过这些回调接收数据，不自行伪造 LLM 内容。
 */
export interface ChatStreamHandlers {
  /** [核心] 接收流式 Markdown 片段 */
  onStreamChunk: (chunk: string) => void;
  /** 助手状态变化：thinking / streaming / tool */
  onStatusChange: (phase: AssistantPhase) => void;
  /** Agent 工具调用状态（Tavily / 心知天气 / Qdrant / 高德） */
  onToolCall: (event: ToolCallEvent) => void;
  /** 结构化行程（按天 + 景点） */
  onItinerary: (itinerary: Itinerary) => void;
  /** 结构化预算 JSON */
  onBudget: (budget: BudgetBreakdown) => void;
  /** [onMapRender] 后端返回经纬度点位与路线 GeoJSON 后触发地图渲染 */
  onMapRender: (geoPoints: GeoPoint[], routeData: RouteGeoJSON | null) => void;
  /** 流结束 */
  onDone: () => void;
  /** 流错误（后端返回的 message） */
  onError: (message: string) => void;
  /** 用于中止请求 */
  signal: AbortSignal;
}

export interface SendMessageContext {
  sessionId: string;
  /** 当前会话此前的历史（不含本轮 user prompt） */
  history: ConversationTurn[];
  handlers: ChatStreamHandlers;
}

/**
 * 前端与后端之间的完整回调约定。
 * 默认实现见 src/lib/agent/httpAgentApi.ts（真实 fetch + SSE，无 mock）。
 */
export interface TravelAgentApi {
  /** 发送消息并开启流式回复；通过 context.handlers 推送内容 */
  onSendMessage(
    userPrompt: string,
    config: TravelConfig,
    context: SendMessageContext,
  ): Promise<void>;

  /** 保存全部密钥 / provider / Qdrant 配置；默认写入 localStorage */
  onSaveConfig(config: TravelConfig): Promise<void>;

  /** 拉取供应商可用模型列表（由后端代理 Ollama / SiliconFlow） */
  onListModels(provider: ProviderId, config: TravelConfig): Promise<string[]>;

  /** 上传资料文档到 Qdrant 知识库（kind：guide 攻略 / insights 心得，缺省按 guide） */
  onKnowledgeUpload(
    file: File,
    cityName: string,
    kind?: KnowledgeDocKind,
  ): Promise<void>;

  /** 删除知识库集合 */
  onDeleteCollection(collectionId: string): Promise<void>;

  /** 读取知识库集合列表 */
  onListKnowledgeCollections(): Promise<KnowledgeCollection[]>;

  /** 读取某个会话已生成的结构化行程（用于行程页刷新） */
  onGetItinerary(sessionId: string): Promise<Itinerary | null>;

  /**
   * 行程编辑入口：onEditItinerary(action, spotId)。
   * 第三个参数是前端补充的会话上下文，便于后端定位行程。
   */
  onEditItinerary(
    action: ItineraryAction,
    spotId?: string,
    context?: EditItineraryContext,
  ): Promise<void>;

  /** 导出 PDF / 图片（文件由后端生成，前端不造假） */
  onExport(type: ExportType, context?: ExportContext): Promise<void>;

  /** 读取行程列表（city 可选，按城市过滤） */
  onListTrips(city?: string): Promise<TripSummary[]>;

  /** 读取单个行程详情（行程 / 预算 / 地图 / warnings） */
  onGetTrip(tripId: string): Promise<TripDetail>;

  /**
   * 保存完整行程（PATCH /api/trips/{tripId}）。
   * 后端会校验并自动重算预算、重建地图；config 目前只需要高德 Key。
   */
  onUpdateTrip(
    tripId: string,
    itinerary: Itinerary,
    config: TravelConfig,
  ): Promise<TripDetail>;

  /** 删除行程（仅行程 / 预算 / 地图，对话记录保留） */
  onDeleteTrip(tripId: string): Promise<void>;
}
