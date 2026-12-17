import type {
  BudgetCategory,
  KnowledgeDocKind,
  ProviderId,
  TravelConfig,
  ToolName,
} from "@/types";

/** localStorage key 统一管理 */
export const STORAGE_KEYS = {
  config: "travel-planner:config:v1",
  sessions: "travel-planner:sessions:v1",
  theme: "travel-planner:theme",
} as const;

/**
 * 默认配置。
 * 注意：这里的默认值只包含“初始设置”（如 Ollama 本地地址），
 * 不包含任何 API Key、行程、模型列表等业务数据。
 */
export const DEFAULT_CONFIG: TravelConfig = {
  providers: {
    active: "ollama",
    ollama: {
      baseUrl: "http://localhost:11434",
      model: "",
    },
    siliconflow: {
      apiKey: "",
      model: "",
    },
  },
  services: {
    amapKey: "",
    xinzhiKey: "",
    tavilyKey: "",
  },
  qdrant: {
    url: "",
    collection: "",
  },
};

export interface ProviderMeta {
  id: ProviderId;
  name: string;
  description: string;
  requiresApiKey: boolean;
}

/** 目前仅支持两类供应商，后续通过“新增供应商”扩展。 */
export const PROVIDERS: ProviderMeta[] = [
  {
    id: "ollama",
    name: "Ollama",
    description: "本地部署模型，无需 API Key",
    requiresApiKey: false,
  },
  {
    id: "siliconflow",
    name: "硅基流动 SiliconFlow",
    description: "云端 API，需要 API Key",
    requiresApiKey: true,
  },
];

export function getProviderMeta(id: ProviderId): ProviderMeta {
  return PROVIDERS.find((provider) => provider.id === id) ?? PROVIDERS[0];
}

/** Agent 工具名称 -> 中文状态文案 / 图标 key */
export interface ToolMeta {
  running: string;
  completed: string;
  failed: string;
  icon: "search" | "weather" | "database" | "route";
}

export const TOOL_META: Record<string, ToolMeta> = {
  tavily_search: {
    running: "正在调用 Tavily 搜索",
    completed: "Tavily 搜索完成",
    failed: "Tavily 搜索失败",
    icon: "search",
  },
  xinzhi_weather: {
    running: "正在查询心知天气",
    completed: "心知天气查询完成",
    failed: "心知天气查询失败",
    icon: "weather",
  },
  xinzhi_life_index: {
    running: "正在查询心知生活指数",
    completed: "心知生活指数查询完成",
    failed: "心知生活指数查询失败",
    icon: "weather",
  },
  qdrant_knowledge: {
    running: "正在检索本地旅游知识库",
    completed: "本地旅游知识库检索完成",
    failed: "本地旅游知识库检索失败",
    icon: "database",
  },
  amap_geocode: {
    running: "正在解析高德地图坐标",
    completed: "高德地图坐标解析完成",
    failed: "高德地图坐标解析失败",
    icon: "route",
  },
  amap_route: {
    running: "请求高德地图路线",
    completed: "高德地图路线获取完成",
    failed: "高德地图路线获取失败",
    icon: "route",
  },
};

export function getToolMeta(tool: ToolName): ToolMeta {
  return (
    TOOL_META[tool] ?? {
      running: `正在调用 ${tool}`,
      completed: `${tool} 调用完成`,
      failed: `${tool} 调用失败`,
      icon: "search",
    }
  );
}

/** 预算类别 -> 中文名（后端可传 label 覆盖） */
export const BUDGET_CATEGORY_LABELS: Record<string, string> = {
  tickets: "门票",
  hotel: "酒店",
  food: "餐饮",
  transport: "交通",
};

export function budgetCategoryLabel(category: BudgetCategory): string {
  return BUDGET_CATEGORY_LABELS[category] ?? category;
}

/**
 * 知识库资料类型元信息（guide=旅游攻略，insights=旅游心得）。
 * 知识库页面与设置侧栏共用，避免两处重复写中文名。
 */
export interface KnowledgeKindMeta {
  id: KnowledgeDocKind;
  /** 中文名称：列表类型徽标 / 上传选项标题 */
  label: string;
  /** 上传选项下方的一句话说明 */
  description: string;
}

export const KNOWLEDGE_KIND_META: Record<KnowledgeDocKind, KnowledgeKindMeta> = {
  guide: {
    id: "guide",
    label: "攻略",
    description: "行程 · 票价 · 美食等可执行信息",
  },
  insights: {
    id: "insights",
    label: "心得",
    description: "游记与体验",
  },
};

/** 上传表单中可选的资料类型（顺序固定：攻略在前、心得在后） */
export const KNOWLEDGE_KIND_OPTIONS: KnowledgeKindMeta[] = [
  KNOWLEDGE_KIND_META.guide,
  KNOWLEDGE_KIND_META.insights,
];

/**
 * 取资料类型元信息。
 * 老后端可能不返回 kind，此时按 "guide"（攻略）兜底，与后端解析逻辑保持一致。
 */
export function knowledgeKindMeta(kind?: KnowledgeDocKind): KnowledgeKindMeta {
  return KNOWLEDGE_KIND_META[kind ?? "guide"];
}

/**
 * 欢迎页的输入引导（只是用户 prompt 模板，不包含任何后端结果/示例行程数据）。
 */
export const STARTER_PROMPTS: string[] = [
  "帮我规划一次 3 天的城市漫步，喜欢人文和小众咖啡馆。",
  "带父母去海边度假，节奏慢一点，预算适中。",
  "第一次去成都，想吃当地美食并安排经典景点。",
];

/** 侧边栏 / 页面统一的品牌文案 */
export const APP_NAME = "行迹 AI";
export const APP_TAGLINE = "智能旅行规划助手";
