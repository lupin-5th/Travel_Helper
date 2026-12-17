import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  AssistantPhase,
  ChatMessage,
  ChatStreamHandlers,
  ExportType,
  Itinerary,
  ItineraryAction,
  KnowledgeCollection,
  KnowledgeDocKind,
  KnowledgeState,
  ProviderId,
  TravelAgentApi,
  TravelConfig,
  TripState,
  TripSummary,
} from "@/types";
import { useToast } from "@/components/ui/toast";
import { useSessions } from "@/hooks/useSessions";
import { clearStoredConfig, loadConfig } from "@/lib/storage";
import { isBackendConfigured } from "@/lib/agent";
import { DEFAULT_CONFIG, KNOWLEDGE_KIND_META } from "@/lib/constants";
import { validateProviderForSend } from "@/lib/config-validation";
import {
  deriveSessionTitle,
  toErrorMessage,
  truncateText,
  uid,
} from "@/lib/utils";

interface StreamingState {
  sessionId: string;
  messageId: string;
}

interface UseTravelWorkspaceOptions {
  api: TravelAgentApi;
}

export interface UseTravelWorkspaceReturn {
  config: TravelConfig;
  saveConfig: (config: TravelConfig) => Promise<void>;
  providerIssue: string | null;
  backendConfigured: boolean;

  sessions: ReturnType<typeof useSessions>["sessions"];
  activeSessionId: string | null;
  activeSession: ReturnType<typeof useSessions>["activeSession"];
  selectSession: (id: string) => void;
  createSession: () => string;
  deleteSession: (id: string) => void;

  streaming: StreamingState | null;
  sendMessage: (prompt: string) => Promise<void>;
  stopStreaming: () => void;

  knowledge: KnowledgeState;
  refreshKnowledge: () => Promise<void>;
  uploadKnowledge: (
    file: File,
    cityName: string,
    kind: KnowledgeDocKind,
  ) => Promise<boolean>;
  deleteKnowledge: (collectionId: string) => Promise<boolean>;

  modelOptions: Record<ProviderId, string[]>;
  modelsLoading: ProviderId | null;
  refreshModels: (
    provider: ProviderId,
    configOverride?: TravelConfig,
  ) => Promise<string[]>;

  editItinerary: (
    action: ItineraryAction,
    spotId?: string,
    extra?: { day?: number; direction?: "up" | "down" },
  ) => Promise<void>;
  exportTrip: (type: ExportType) => Promise<void>;

  /** 行程页“刷新”：向后端重新读取当前会话的结构化行程 */
  refreshItinerary: () => Promise<void>;
  itineraryLoading: boolean;

  /** 按城市管理的行程列表（后端 GET /api/trips） */
  trips: TripState;
  /** 拉取行程列表；失败时错误写入 trips.error */
  refreshTrips: (city?: string) => Promise<void>;
  /** 打开后端行程：同步本地会话并写入行程 / 预算 / 地图 */
  openTrip: (tripId: string) => Promise<void>;
  /** 删除后端行程；成功返回 true */
  deleteTrip: (tripId: string) => Promise<boolean>;
  /** 保存完整行程（PATCH /api/trips），成功返回 true */
  saveItinerary: (itinerary: Itinerary) => Promise<boolean>;
  /** 当前会话对应的后端 Trip（没有则为 null） */
  activeTrip: TripSummary | null;
  /** 行程保存中 */
  savingItinerary: boolean;

  /** 清除本地会话缓存与全部密钥（恢复默认配置） */
  clearLocalData: () => void;
}

function buildHistory(messages: ChatMessage[]) {
  return messages
    .filter((message) => message.content.trim().length > 0)
    .map((message) => ({ role: message.role, content: message.content }));
}

function createUserMessage(content: string): ChatMessage {
  return {
    id: uid("msg"),
    role: "user",
    content,
    createdAt: Date.now(),
  };
}

function createAssistantMessage(): ChatMessage {
  return {
    id: uid("msg"),
    role: "assistant",
    content: "",
    createdAt: Date.now(),
    phase: "thinking",
    toolCalls: [],
    error: null,
  };
}

/** 后端 ISO 时间字符串 → 毫秒时间戳（本地缓存排序用；无法解析时用当前时间兜底）。 */
function toTimestamp(value: string | undefined): number {
  if (!value) return Date.now();
  const time = new Date(value).getTime();
  return Number.isFinite(time) ? time : Date.now();
}

/**
 * 页面业务状态编排：
 * - 会话状态（useSessions）
 * - 配置保存
 * - 流式消息接收（把后端 SSE 通过 handlers 写入消息）
 * - 知识库 / 模型列表 / 行程编辑 / 导出回调
 *
 * 前端不做任何内容伪造：没有后端返回时，助手的 content 保持为空并展示错误状态。
 */
export function useTravelWorkspace({
  api,
}: UseTravelWorkspaceOptions): UseTravelWorkspaceReturn {
  const { toast } = useToast();
  const [config, setConfig] = useState<TravelConfig>(() => loadConfig());
  const [knowledge, setKnowledge] = useState<KnowledgeState>({
    items: [],
    loading: false,
    error: null,
  });
  const [modelOptions, setModelOptions] = useState<Record<ProviderId, string[]>>({
    ollama: [],
    siliconflow: [],
  });
  const [modelsLoading, setModelsLoading] = useState<ProviderId | null>(null);
  const [streaming, setStreaming] = useState<StreamingState | null>(null);
  const [itineraryLoading, setItineraryLoading] = useState(false);
  const [trips, setTrips] = useState<TripState>({
    items: [],
    loading: false,
    error: null,
  });
  const [savingItinerary, setSavingItinerary] = useState(false);
  /** 防止保存按钮并发触发多次 PATCH */
  const savingItineraryRef = useRef(false);
  const tripsRef = useRef<TripState>(trips);
  tripsRef.current = trips;

  const abortRef = useRef<AbortController | null>(null);
  const inFlightRef = useRef(false);
  const streamingRef = useRef<StreamingState | null>(null);
  streamingRef.current = streaming;

  const sessions = useSessions();
  const {
    activeSession,
    activeSessionId,
    appendChunk,
    appendTurn,
    createSession,
    deleteSession: deleteSessionFromStore,
    finishMessage,
    importSession,
    clearSessionArtifacts,
    selectSession,
    setMessagePhase,
    setSessionBudget,
    setSessionItinerary,
    setSessionMap,
    sessions: sessionList,
    upsertToolCall,
    resetSessions,
  } = sessions;

  const backendConfigured = isBackendConfigured();
  const providerIssue = useMemo(() => validateProviderForSend(config), [config]);

  /* ------------------------------ 配置 ------------------------------ */

  const saveConfig = useCallback(
    async (next: TravelConfig) => {
      await api.onSaveConfig(next);
      setConfig(next);
    },
    [api],
  );

  /* ------------------------------ 知识库 ---------------------------- */

  const refreshKnowledge = useCallback(async () => {
    if (!isBackendConfigured()) {
      setKnowledge({ items: [], loading: false, error: null });
      return;
    }
    setKnowledge((previous) => ({ ...previous, loading: true, error: null }));
    try {
      const items: KnowledgeCollection[] = await api.onListKnowledgeCollections();
      setKnowledge({ items, loading: false, error: null });
    } catch (error) {
      setKnowledge((previous) => ({
        ...previous,
        loading: false,
        error: toErrorMessage(error, "读取知识库失败"),
      }));
    }
  }, [api]);

  useEffect(() => {
    if (isBackendConfigured()) {
      void refreshKnowledge();
    }
  }, [refreshKnowledge]);

  const uploadKnowledge = useCallback(
    async (
      file: File,
      cityName: string,
      kind: KnowledgeDocKind,
    ): Promise<boolean> => {
      try {
        await api.onKnowledgeUpload(file, cityName, kind);
        toast({
          variant: "success",
          title: "资料已提交上传",
          description: `城市：${cityName} · 类型：${KNOWLEDGE_KIND_META[kind].label} · 文件：${file.name}`,
        });
        await refreshKnowledge();
        return true;
      } catch (error) {
        toast({
          variant: "error",
          title: "上传失败",
          description: toErrorMessage(error, "知识库上传接口未就绪"),
        });
        return false;
      }
    },
    [api, refreshKnowledge, toast],
  );

  const deleteKnowledge = useCallback(
    async (collectionId: string): Promise<boolean> => {
      try {
        await api.onDeleteCollection(collectionId);
        toast({ variant: "success", title: "知识库条目已删除" });
        await refreshKnowledge();
        return true;
      } catch (error) {
        toast({
          variant: "error",
          title: "删除失败",
          description: toErrorMessage(error, "知识库删除接口未就绪"),
        });
        return false;
      }
    },
    [api, refreshKnowledge, toast],
  );

  /* ------------------------------ 模型列表 -------------------------- */

  const refreshModels = useCallback(
    async (
      provider: ProviderId,
      configOverride?: TravelConfig,
    ): Promise<string[]> => {
      setModelsLoading(provider);
      try {
        const list = await api.onListModels(provider, configOverride ?? config);
        const unique = Array.from(new Set(list.filter(Boolean)));
        setModelOptions((previous) => ({ ...previous, [provider]: unique }));
        return unique;
      } finally {
        setModelsLoading(null);
      }
    },
    [api, config],
  );

  /* ------------------------------ 行程管理 -------------------------- */

  /**
   * 拉取行程列表并写入状态。
   * 失败时把真实错误写进 trips.error 并继续抛出，由调用方决定是否提示。
   */
  const fetchTrips = useCallback(
    async (city?: string): Promise<TripSummary[]> => {
      if (!isBackendConfigured()) {
        setTrips({ items: [], loading: false, error: null });
        return [];
      }
      setTrips((previous) => ({ ...previous, loading: true, error: null }));
      try {
        const items = await api.onListTrips(city);
        setTrips({ items, loading: false, error: null });
        return items;
      } catch (error) {
        const message = toErrorMessage(error, "读取行程列表失败");
        setTrips((previous) => ({
          ...previous,
          loading: false,
          error: message,
        }));
        throw error;
      }
    },
    [api],
  );

  const refreshTrips = useCallback(
    async (city?: string) => {
      try {
        await fetchTrips(city);
      } catch {
        // 错误已写入 trips.error，由行程管理弹窗展示真实错误并提供重试
      }
    },
    [fetchTrips],
  );

  /** 当前会话对应的后端 Trip（列表刷新后自动更新）。 */
  const activeTrip = useMemo<TripSummary | null>(() => {
    if (!activeSessionId) return null;
    return (
      trips.items.find((trip) => trip.sessionId === activeSessionId) ?? null
    );
  }, [activeSessionId, trips.items]);

  // 异步回调里读取最新值，避免闭包拿到过期的 trips / activeSessionId
  const activeTripRef = useRef<TripSummary | null>(activeTrip);
  activeTripRef.current = activeTrip;
  const activeSessionIdRef = useRef<string | null>(activeSessionId);
  activeSessionIdRef.current = activeSessionId;

  // 后端已配置时挂载即拉取行程列表
  useEffect(() => {
    if (isBackendConfigured()) {
      void refreshTrips();
    }
  }, [refreshTrips]);

  /** 把后端 warnings 逐条提示（失败类用 error，其余用 info）。 */
  const notifyWarnings = useCallback(
    (warnings: string[], title: string) => {
      for (const warning of warnings) {
        const isError = /失败|错误|异常|无法/.test(warning);
        toast({
          variant: isError ? "error" : "info",
          title,
          description: warning,
        });
      }
    },
    [toast],
  );

  /* ------------------------------ 发送消息 -------------------------- */

  const sendMessage = useCallback(
    async (prompt: string) => {
      const trimmed = prompt.trim();
      if (!trimmed || inFlightRef.current) return;

      // 1. 确定会话：没有活跃会话时创建；首条消息自动生成标题
      let sessionId = activeSessionId;
      let history = activeSession ? buildHistory(activeSession.messages) : [];
      let sessionMessages = activeSession?.messages.length ?? 0;

      if (!sessionId || !activeSession) {
        const created = createSession();
        sessionId = created.id;
        history = [];
        sessionMessages = 0;
      }

      const userMessage = createUserMessage(trimmed);
      const assistantMessage = createAssistantMessage();
      const title =
        sessionMessages === 0 ? deriveSessionTitle(trimmed) : undefined;

      appendTurn(sessionId, userMessage, assistantMessage, { title });

      // 2. 创建中止控制器，并把控制权交给后端适配器
      const controller = new AbortController();
      abortRef.current = controller;
      inFlightRef.current = true;
      setStreaming({ sessionId, messageId: assistantMessage.id });

      let finished = false;

      const finalize = (
        phase: "completed" | "error" | "cancelled",
        errorMessage?: string,
      ) => {
        if (finished) return;
        finished = true;
        finishMessage(sessionId, assistantMessage.id, phase, errorMessage);
        inFlightRef.current = false;
        abortRef.current = null;
        setStreaming((current) =>
          current?.messageId === assistantMessage.id ? null : current,
        );
        if (phase === "error" && errorMessage) {
          toast({
            variant: "error",
            title: "生成失败",
            description: truncateText(errorMessage, 160),
          });
        }
        // 对话正常完成：后端可能刚生成了新行程，刷新列表让 Trip 出现在行程管理里
        if (phase === "completed") {
          void refreshTrips();
        }
      };

      const handlers: ChatStreamHandlers = {
        signal: controller.signal,
        onStreamChunk: (chunk) => {
          if (finished || !chunk) return;
          appendChunk(sessionId, assistantMessage.id, chunk);
        },
        onStatusChange: (phase: AssistantPhase) => {
          if (finished) return;
          setMessagePhase(sessionId, assistantMessage.id, phase);
        },
        onToolCall: (event) => {
          if (finished) return;
          upsertToolCall(sessionId, assistantMessage.id, event);
        },
        onBudget: (budget) => {
          if (finished) return;
          setSessionBudget(sessionId, budget);
        },
        onItinerary: (itinerary: Itinerary) => {
          if (finished) return;
          setSessionItinerary(sessionId, itinerary);
        },
        onMapRender: (geoPoints, routeData) => {
          if (finished) return;
          setSessionMap(sessionId, { points: geoPoints, route: routeData });
        },
        onDone: () => finalize("completed"),
        onError: (message) => finalize("error", message),
      };

      try {
        await api.onSendMessage(trimmed, config, {
          sessionId,
          history,
          handlers,
        });
        // 适配器正常返回但没有显式 done：视为完成（内容为空则依然显示已完成）
        if (!finished) finalize("completed");
      } catch (error) {
        if (controller.signal.aborted) {
          finalize("cancelled");
        } else {
          finalize("error", toErrorMessage(error, "发送消息失败"));
        }
      }
    },
    [
      activeSession,
      activeSessionId,
      api,
      appendChunk,
      appendTurn,
      config,
      createSession,
      finishMessage,
      refreshTrips,
      setMessagePhase,
      setSessionBudget,
      setSessionItinerary,
      setSessionMap,
      toast,
      upsertToolCall,
    ],
  );

  const stopStreaming = useCallback(() => {
    const current = streamingRef.current;
    abortRef.current?.abort();
    if (current) {
      finishMessage(current.sessionId, current.messageId, "cancelled");
      toast({ variant: "info", title: "已停止生成" });
    }
    inFlightRef.current = false;
    abortRef.current = null;
    setStreaming(null);
  }, [finishMessage, toast]);

  /** 新建行程：如果当前就是空白会话则复用，避免产生多条“新行程”。 */
  const createNewSession = useCallback((): string => {
    if (activeSession && activeSession.messages.length === 0) {
      return activeSession.id;
    }
    return createSession().id;
  }, [activeSession, createSession]);

  const deleteSession = useCallback(
    (id: string) => {
      if (streamingRef.current?.sessionId === id) {
        abortRef.current?.abort();
        abortRef.current = null;
        inFlightRef.current = false;
        setStreaming(null);
      }
      deleteSessionFromStore(id);
    },
    [deleteSessionFromStore],
  );

  /* ------------------------------ 编辑 / 导出 ----------------------- */

  const refreshItinerary = useCallback(async () => {
    if (!activeSessionId) {
      toast({ variant: "info", title: "请先开始一个行程" });
      return;
    }
    if (!isBackendConfigured()) {
      toast({
        variant: "error",
        title: "后端未接入",
        description: "请先配置 VITE_API_BASE_URL 后再刷新行程。",
      });
      return;
    }
    setItineraryLoading(true);
    try {
      const itinerary = await api.onGetItinerary(activeSessionId);
      if (itinerary) {
        setSessionItinerary(activeSessionId, itinerary);
      } else {
        toast({
          variant: "info",
          title: "后端暂无行程数据",
          description: "生成行程后再刷新即可看到。",
        });
      }
    } catch (error) {
      toast({
        variant: "error",
        title: "读取行程失败",
        description: toErrorMessage(error, "行程接口未就绪"),
      });
    } finally {
      setItineraryLoading(false);
    }
  }, [activeSessionId, api, setSessionItinerary, toast]);

  const clearLocalData = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    inFlightRef.current = false;
    setStreaming(null);
    resetSessions();
    clearStoredConfig();
    setConfig(DEFAULT_CONFIG);
    setModelOptions({ ollama: [], siliconflow: [] });
    toast({ variant: "success", title: "本地数据已清除" });
  }, [resetSessions, toast]);

  const editItinerary = useCallback(
    async (
      action: ItineraryAction,
      spotId?: string,
      extra?: { day?: number; direction?: "up" | "down" },
    ) => {
      if (!activeSessionId) {
        toast({ variant: "info", title: "请先开始一个行程" });
        return;
      }
      try {
        await api.onEditItinerary(action, spotId, {
          sessionId: activeSessionId,
          day: extra?.day,
          direction: extra?.direction,
        });
        toast({
          variant: "success",
          title: "编辑请求已提交",
          description: "正在刷新最新行程",
        });
        // 后端已保存最新行程；重新读取一次，让页面立即可见（前端不做本地改写）
        await refreshItinerary();
      } catch (error) {
        toast({
          variant: "error",
          title: "行程编辑失败",
          description: toErrorMessage(error, "请稍后重试"),
        });
      }
    },
    [activeSessionId, api, refreshItinerary, toast],
  );

  /* ------------------------------ Trip 管理 ------------------------- */

  /** 打开后端行程：保证本地有对应会话，并把行程 / 预算 / 地图写入会话缓存。 */
  const openTrip = useCallback(
    async (tripId: string): Promise<void> => {
      if (!isBackendConfigured()) {
        toast({
          variant: "error",
          title: "后端未接入",
          description: "请先配置 VITE_API_BASE_URL 后再打开行程。",
        });
        return;
      }
      try {
        const detail = await api.onGetTrip(tripId);
        const sessionId = detail.trip.sessionId;
        // 本地可能没有该会话（例如清过缓存）：用后端 Trip 信息补建并选中
        importSession({
          id: sessionId,
          title: detail.trip.title || "未命名行程",
          createdAt: toTimestamp(detail.trip.createdAt),
          updatedAt: toTimestamp(detail.trip.updatedAt),
        });
        selectSession(sessionId);
        // 先清掉旧缓存，避免后端返回 null（预算 / 地图为空）时残留过期数据
        clearSessionArtifacts(sessionId);
        setSessionItinerary(sessionId, detail.itinerary);
        if (detail.budget) {
          setSessionBudget(sessionId, detail.budget);
        }
        setSessionMap(sessionId, detail.mapData ?? { points: [], route: null });
        notifyWarnings(detail.warnings, "打开行程提示");
      } catch (error) {
        toast({
          variant: "error",
          title: "打开行程失败",
          description: toErrorMessage(error, "行程不存在或后端接口未就绪"),
        });
      }
    },
    [
      api,
      clearSessionArtifacts,
      importSession,
      notifyWarnings,
      selectSession,
      setSessionBudget,
      setSessionItinerary,
      setSessionMap,
      toast,
    ],
  );

  /** 删除后端行程（只删行程 / 预算 / 地图，对话消息保留）。 */
  const deleteTrip = useCallback(
    async (tripId: string): Promise<boolean> => {
      if (!isBackendConfigured()) {
        toast({
          variant: "error",
          title: "后端未接入",
          description: "请先配置 VITE_API_BASE_URL 后再删除行程。",
        });
        return false;
      }
      const summary =
        tripsRef.current.items.find((trip) => trip.id === tripId) ?? null;
      try {
        await api.onDeleteTrip(tripId);
        if (summary && summary.sessionId === activeSessionIdRef.current) {
          // 删除后清空当前会话的行程 / 预算 / 地图缓存（消息不受影响）
          clearSessionArtifacts(summary.sessionId);
        }
        await refreshTrips();
        toast({
          variant: "success",
          title: "行程已删除",
          description: "对话记录仍保留在左侧会话列表中。",
        });
        return true;
      } catch (error) {
        toast({
          variant: "error",
          title: "删除行程失败",
          description: toErrorMessage(error, "请稍后重试"),
        });
        return false;
      }
    },
    [api, clearSessionArtifacts, refreshTrips, toast],
  );

  /** 保存完整行程：PATCH /api/trips，后端自动重算预算并重建地图。 */
  const saveItinerary = useCallback(
    async (itinerary: Itinerary): Promise<boolean> => {
      const sessionId = activeSessionIdRef.current;
      if (!sessionId) {
        toast({ variant: "info", title: "请先开始一个行程" });
        return false;
      }
      if (!isBackendConfigured()) {
        toast({
          variant: "error",
          title: "后端未接入",
          description: "请先配置 VITE_API_BASE_URL 后再保存行程。",
        });
        return false;
      }
      if (savingItineraryRef.current) return false;
      savingItineraryRef.current = true;
      setSavingItinerary(true);
      try {
        let trip = activeTripRef.current;
        if (!trip) {
          // 刚生成的行程可能还没同步到列表：先刷新一次，再按当前会话查找
          const items = await fetchTrips();
          trip = items.find((item) => item.sessionId === sessionId) ?? null;
        }
        if (!trip) {
          toast({
            variant: "error",
            title: "后端还没有该行程记录",
            description: "请先在对话中生成行程，生成后再保存编辑。",
          });
          return false;
        }

        const detail = await api.onUpdateTrip(trip.id, itinerary, config);
        if (detail.trip.sessionId === sessionId) {
          // 用后端返回的最新数据刷新本地会话（预算 / 地图以服务端重算结果为准）
          setSessionItinerary(sessionId, detail.itinerary ?? itinerary);
          if (detail.budget) {
            setSessionBudget(sessionId, detail.budget);
          } else {
            toast({
              variant: "info",
              title: "预算暂无数据",
              description: "后端没有返回预算，预算页保持空状态。",
            });
          }
          setSessionMap(sessionId, detail.mapData ?? { points: [], route: null });
        }
        await refreshTrips();
        notifyWarnings(detail.warnings, "保存行程提示");
        toast({
          variant: "success",
          title: "行程已保存",
          description: "已同步最新行程到后端。",
        });
        return true;
      } catch (error) {
        toast({
          variant: "error",
          title: "保存行程失败",
          description: toErrorMessage(error, "请稍后重试"),
        });
        return false;
      } finally {
        savingItineraryRef.current = false;
        setSavingItinerary(false);
      }
    },
    [
      api,
      config,
      fetchTrips,
      notifyWarnings,
      refreshTrips,
      setSessionBudget,
      setSessionItinerary,
      setSessionMap,
      toast,
    ],
  );

  const exportTrip = useCallback(
    async (type: ExportType) => {
      if (!activeSessionId) {
        toast({ variant: "info", title: "请先开始一个行程" });
        return;
      }
      try {
        await api.onExport(type, { sessionId: activeSessionId });
      } catch (error) {        toast({
          variant: "error",
          title: type === "pdf" ? "导出 PDF 失败" : "导出图片失败",
          description: toErrorMessage(error, "导出接口未就绪"),
        });
      }
    },
    [activeSessionId, api, toast],
  );

  // 组件卸载时中止进行中的请求，避免内存泄漏。
  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  return {
    config,
    saveConfig,
    providerIssue,
    backendConfigured,
    sessions: sessionList,
    activeSessionId,
    activeSession,
    selectSession,
    createSession: createNewSession,
    deleteSession,
    streaming,
    sendMessage,
    stopStreaming,
    knowledge,
    refreshKnowledge,
    uploadKnowledge,
    deleteKnowledge,
    modelOptions,
    modelsLoading,
    refreshModels,
    editItinerary,
    exportTrip,
    refreshItinerary,
    itineraryLoading,
    trips,
    refreshTrips,
    openTrip,
    deleteTrip,
    saveItinerary,
    activeTrip,
    savingItinerary,
    clearLocalData,
  };
}
