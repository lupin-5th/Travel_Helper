import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";
import type {
  AssistantPhase,
  BudgetBreakdown,
  ChatMessage,
  Itinerary,
  MapData,
  ToolCallEvent,
  TripSession,
} from "@/types";
import { uid } from "@/lib/utils";
import { loadSessionState, saveSessionState } from "@/lib/storage";

/**
 * 会话状态管理（本地缓存）。
 *
 * TODO(backend): 侧边栏历史会话最终应来自后端会话 API。
 * 当前实现把用户真实产生的会话缓存到 localStorage，字段结构与后端对齐，
 * 接入后端时只需把 loadSessionState / saveSessionState 替换为请求即可。
 */

interface SessionState {
  sessions: TripSession[];
  activeSessionId: string | null;
}

/** 从后端 Trip 导入本地会话时需要的元信息（不含消息）。 */
export interface ImportedSessionMeta {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
}

type SessionAction =
  | { type: "create"; session: TripSession; select: boolean }
  | { type: "import"; session: ImportedSessionMeta; select: boolean }
  | { type: "clear-artifacts"; sessionId: string }
  | { type: "select"; id: string }
  | { type: "delete"; id: string }
  | {
      type: "start-turn";
      sessionId: string;
      userMessage: ChatMessage;
      assistantMessage: ChatMessage;
      title?: string;
    }
  | { type: "chunk"; sessionId: string; messageId: string; chunk: string }
  | {
      type: "phase";
      sessionId: string;
      messageId: string;
      phase: AssistantPhase;
    }
  | {
      type: "tool";
      sessionId: string;
      messageId: string;
      event: ToolCallEvent;
    }
  | {
      type: "finish";
      sessionId: string;
      messageId: string;
      phase: "completed" | "error" | "cancelled";
      error?: string;
    }
  | { type: "budget"; sessionId: string; budget: BudgetBreakdown }
  | { type: "itinerary"; sessionId: string; itinerary: Itinerary | null }
  | { type: "map"; sessionId: string; mapData: MapData }
  | { type: "reset" };

function isTerminal(phase: AssistantPhase | undefined): boolean {
  return phase === "completed" || phase === "error" || phase === "cancelled";
}

function touchSession(session: TripSession, patch: Partial<TripSession>): TripSession {
  return { ...session, ...patch, updatedAt: Date.now() };
}

function updateSession(
  state: SessionState,
  sessionId: string,
  updater: (session: TripSession) => TripSession,
): SessionState {
  const index = state.sessions.findIndex((session) => session.id === sessionId);
  if (index === -1) return state;
  const current = state.sessions[index];
  const next = updater(current);
  if (next === current) return state;
  const sessions = [...state.sessions];
  sessions[index] = next;
  return { ...state, sessions };
}

function updateMessage(
  state: SessionState,
  sessionId: string,
  messageId: string,
  updater: (message: ChatMessage) => ChatMessage,
): SessionState {
  return updateSession(state, sessionId, (session) => {
    const index = session.messages.findIndex((message) => message.id === messageId);
    if (index === -1) return session;
    const current = session.messages[index];
    const next = updater(current);
    if (next === current) return session;
    const messages = [...session.messages];
    messages[index] = next;
    return touchSession(session, { messages });
  });
}

function reducer(state: SessionState, action: SessionAction): SessionState {
  switch (action.type) {
    case "create": {
      return {
        sessions: [action.session, ...state.sessions],
        activeSessionId: action.select ? action.session.id : state.activeSessionId,
      };
    }
    case "import": {
      const index = state.sessions.findIndex(
        (session) => session.id === action.session.id,
      );
      if (index === -1) {
        // 本地没有该会话缓存：用后端 Trip 的 id / 标题创建一条空会话（无假消息）
        const created: TripSession = {
          id: action.session.id,
          title: action.session.title || "未命名行程",
          createdAt: action.session.createdAt,
          updatedAt: action.session.updatedAt,
          messages: [],
          itinerary: null,
          budget: null,
          mapData: null,
        };
        return {
          sessions: [created, ...state.sessions],
          activeSessionId: action.select ? created.id : state.activeSessionId,
        };
      }
      // 已存在同 id：保留 messages，只同步标题 / 时间并选中
      const sessions = [...state.sessions];
      const current = sessions[index];
      sessions[index] = {
        ...current,
        title: action.session.title || current.title,
        createdAt: action.session.createdAt,
        updatedAt: action.session.updatedAt,
      };
      return {
        sessions,
        activeSessionId: action.select
          ? action.session.id
          : state.activeSessionId,
      };
    }
    case "clear-artifacts": {
      return updateSession(state, action.sessionId, (session) => {
        if (!session.itinerary && !session.budget && !session.mapData) {
          return session;
        }
        return touchSession(session, {
          itinerary: null,
          budget: null,
          mapData: null,
        });
      });
    }
    case "select": {
      if (!state.sessions.some((session) => session.id === action.id)) return state;
      if (state.activeSessionId === action.id) return state;
      return { ...state, activeSessionId: action.id };
    }
    case "delete": {
      const sessions = state.sessions.filter((session) => session.id !== action.id);
      if (sessions.length === state.sessions.length) return state;
      const activeSessionId =
        state.activeSessionId === action.id
          ? [...sessions].sort((a, b) => b.updatedAt - a.updatedAt)[0]?.id ?? null
          : state.activeSessionId;
      return { sessions, activeSessionId };
    }
    case "start-turn": {
      return updateSession(state, action.sessionId, (session) => {
        const shouldRename =
          action.title !== undefined && session.messages.length === 0;
        return touchSession(session, {
          messages: [
            ...session.messages,
            action.userMessage,
            action.assistantMessage,
          ],
          title: shouldRename ? action.title : session.title,
        });
      });
    }
    case "chunk": {
      return updateMessage(state, action.sessionId, action.messageId, (message) => {
        if (message.role !== "assistant") return message;
        if (isTerminal(message.phase)) return message;
        const nextPhase: AssistantPhase =
          message.phase === "thinking" || message.phase === "tool"
            ? "streaming"
            : (message.phase ?? "streaming");
        return {
          ...message,
          content: message.content + action.chunk,
          phase: nextPhase,
          error: null,
        };
      });
    }
    case "phase": {
      return updateMessage(state, action.sessionId, action.messageId, (message) => {
        if (message.role !== "assistant") return message;
        if (isTerminal(message.phase)) return message;
        if (isTerminal(action.phase)) return message;
        return { ...message, phase: action.phase };
      });
    }
    case "tool": {
      return updateMessage(state, action.sessionId, action.messageId, (message) => {
        if (message.role !== "assistant" || isTerminal(message.phase)) return message;
        const toolCalls = [...(message.toolCalls ?? [])];
        const id = action.event.id ?? `tool_${action.event.tool}`;
        const index = toolCalls.findIndex((tool) => tool.id === id);
        const nextTool = {
          id,
          tool: action.event.tool,
          status: action.event.status,
          label: action.event.label,
          detail: action.event.detail,
          updatedAt: Date.now(),
        };
        if (index === -1) {
          toolCalls.push(nextTool);
        } else {
          toolCalls[index] = { ...toolCalls[index], ...nextTool };
        }
        const hasRunningTool = toolCalls.some((tool) => tool.status === "running");
        const nextPhase: AssistantPhase = hasRunningTool
          ? "tool"
          : message.phase === "tool"
            ? "thinking"
            : (message.phase ?? "thinking");
        return { ...message, toolCalls, phase: nextPhase };
      });
    }
    case "finish": {
      return updateMessage(state, action.sessionId, action.messageId, (message) => {
        if (message.role !== "assistant") return message;
        const toolCalls =
          action.phase === "cancelled" || action.phase === "error"
            ? (message.toolCalls ?? []).map((tool) =>
                tool.status === "running"
                  ? { ...tool, status: "failed" as const, updatedAt: Date.now() }
                  : tool,
              )
            : message.toolCalls;
        return {
          ...message,
          phase: action.phase,
          error: action.error ?? message.error ?? null,
          toolCalls,
        };
      });
    }
    case "budget": {
      return updateSession(state, action.sessionId, (session) =>
        touchSession(session, { budget: action.budget }),
      );
    }
    case "itinerary": {
      return updateSession(state, action.sessionId, (session) =>
        touchSession(session, { itinerary: action.itinerary }),
      );
    }
    case "map": {
      return updateSession(state, action.sessionId, (session) =>
        touchSession(session, { mapData: action.mapData }),
      );
    }
    case "reset": {
      return { sessions: [], activeSessionId: null };
    }
    default:
      return state;
  }
}

export function createEmptySession(): TripSession {
  const now = Date.now();
  return {
    id: uid("session"),
    title: "新行程",
    createdAt: now,
    updatedAt: now,
    messages: [],
    itinerary: null,
    budget: null,
    mapData: null,
  };
}

export function useSessions() {
  const [state, dispatch] = useReducer(reducer, undefined, loadSessionState);
  const stateRef = useRef(state);
  stateRef.current = state;

  // 防抖写入 localStorage，避免流式 token 高频写盘。
  useEffect(() => {
    const timer = window.setTimeout(() => {
      saveSessionState(stateRef.current);
    }, 400);
    return () => window.clearTimeout(timer);
  }, [state]);

  const sortedSessions = useMemo(
    () => [...state.sessions].sort((a, b) => b.updatedAt - a.updatedAt),
    [state.sessions],
  );

  const activeSession =
    state.sessions.find((session) => session.id === state.activeSessionId) ?? null;

  const createSession = useCallback((): TripSession => {
    const session = createEmptySession();
    dispatch({ type: "create", session, select: true });
    return session;
  }, []);

  const selectSession = useCallback((id: string) => {
    dispatch({ type: "select", id });
  }, []);

  /** 导入一个后端 Trip 对应的本地会话：不存在则创建，存在则保留消息并选中。 */
  const importSession = useCallback((session: ImportedSessionMeta) => {
    dispatch({ type: "import", session, select: true });
  }, []);

  /** 清空某会话的行程 / 预算 / 地图（删除 Trip 后调用，对话消息保留）。 */
  const clearSessionArtifacts = useCallback((sessionId: string) => {
    dispatch({ type: "clear-artifacts", sessionId });
  }, []);

  const deleteSession = useCallback((id: string) => {
    dispatch({ type: "delete", id });
  }, []);

  const appendTurn = useCallback(
    (
      sessionId: string,
      userMessage: ChatMessage,
      assistantMessage: ChatMessage,
      options?: { title?: string },
    ) => {
      dispatch({
        type: "start-turn",
        sessionId,
        userMessage,
        assistantMessage,
        title: options?.title,
      });
    },
    [],
  );

  const appendChunk = useCallback(
    (sessionId: string, messageId: string, chunk: string) => {
      dispatch({ type: "chunk", sessionId, messageId, chunk });
    },
    [],
  );

  const setMessagePhase = useCallback(
    (sessionId: string, messageId: string, phase: AssistantPhase) => {
      dispatch({ type: "phase", sessionId, messageId, phase });
    },
    [],
  );

  const upsertToolCall = useCallback(
    (sessionId: string, messageId: string, event: ToolCallEvent) => {
      dispatch({ type: "tool", sessionId, messageId, event });
    },
    [],
  );

  const finishMessage = useCallback(
    (
      sessionId: string,
      messageId: string,
      phase: "completed" | "error" | "cancelled",
      error?: string,
    ) => {
      dispatch({ type: "finish", sessionId, messageId, phase, error });
    },
    [],
  );

  const setSessionBudget = useCallback(
    (sessionId: string, budget: BudgetBreakdown) => {
      dispatch({ type: "budget", sessionId, budget });
    },
    [],
  );

  const setSessionMap = useCallback((sessionId: string, mapData: MapData) => {
    dispatch({ type: "map", sessionId, mapData });
  }, []);

  const setSessionItinerary = useCallback(
    (sessionId: string, itinerary: Itinerary | null) => {
      dispatch({ type: "itinerary", sessionId, itinerary });
    },
    [],
  );

  const resetSessions = useCallback(() => {
    dispatch({ type: "reset" });
  }, []);

  return {
    sessions: sortedSessions,
    activeSessionId: state.activeSessionId,
    activeSession,
    createSession,
    selectSession,
    importSession,
    clearSessionArtifacts,
    deleteSession,
    appendTurn,
    appendChunk,
    setMessagePhase,
    upsertToolCall,
    finishMessage,
    setSessionBudget,
    setSessionMap,
    setSessionItinerary,
    resetSessions,
  };
}

export type UseSessionsReturn = ReturnType<typeof useSessions>;
