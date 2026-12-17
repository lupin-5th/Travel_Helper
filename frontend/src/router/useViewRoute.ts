import { useCallback, useEffect, useState } from "react";

/**
 * 轻量哈希路由（零依赖）。
 * - 路由与页面一一对应：#/chat | #/itinerary | #/budget | #/map | #/knowledge | #/settings
 * - 支持直接输入 URL、刷新、前进/后退，无需额外路由库。
 * TODO(backend): 若后续需要按会话 / 行程 ID 分享链接，可在此扩展 #/itinerary?session=xxx 解析。
 */
export type ViewId =
  | "chat"
  | "itinerary"
  | "budget"
  | "map"
  | "knowledge"
  | "settings";

export const VIEW_IDS: ViewId[] = [
  "chat",
  "itinerary",
  "budget",
  "map",
  "knowledge",
  "settings",
];

export const DEFAULT_VIEW: ViewId = "chat";

function parseHash(hash: string): ViewId {
  const cleaned = hash.replace(/^#\/?/, "").split(/[?#]/)[0]?.trim().toLowerCase();
  return (VIEW_IDS as string[]).includes(cleaned ?? "")
    ? (cleaned as ViewId)
    : DEFAULT_VIEW;
}

export function useViewRoute(): {
  view: ViewId;
  navigate: (view: ViewId) => void;
} {
  const [view, setView] = useState<ViewId>(() => parseHash(window.location.hash));

  useEffect(() => {
    const handleHashChange = () => setView(parseHash(window.location.hash));
    window.addEventListener("hashchange", handleHashChange);
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, []);

  const navigate = useCallback((next: ViewId) => {
    const target = `#/${next}`;
    if (window.location.hash === target) {
      setView(next);
      return;
    }
    window.location.hash = target;
    setView(next);
  }, []);

  return { view, navigate };
}
