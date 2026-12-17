import type { AMapNamespace } from "@/types/amap";

/**
 * 高德 JS API 2.0 动态加载器。
 * - Key 来自用户在「系统配置 → 第三方服务」中填写的高德 Key；
 * - 仅在地图数据真正返回后才加载脚本，不预加载、不伪造点位；
 * - 同一 Key 复用同一个 Promise，避免重复插入 script。
 */

const SCRIPT_ID = "amap-jsapi-script";
const loaderCache = new Map<string, Promise<AMapNamespace>>();

function getSecurityCode(): string | undefined {
  const value = import.meta.env.VITE_AMAP_SECURITY_CODE as string | undefined;
  const trimmed = value?.trim();
  return trimmed ? trimmed : undefined;
}

function injectScript(key: string): Promise<AMapNamespace> {
  return new Promise<AMapNamespace>((resolve, reject) => {
    const securityCode = getSecurityCode();
    if (securityCode) {
      window._AMapSecurityConfig = { securityJsCode: securityCode };
    }

    const existing = document.getElementById(SCRIPT_ID) as HTMLScriptElement | null;
    if (existing) {
      existing.remove();
    }

    const script = document.createElement("script");
    script.id = SCRIPT_ID;
    script.async = true;
    script.src = `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(key)}`;
    script.dataset.amapKey = key;

    const timeout = window.setTimeout(() => {
      cleanup();
      reject(new Error("高德地图脚本加载超时，请检查网络或 Key 配置"));
    }, 15_000);

    const cleanup = () => {
      window.clearTimeout(timeout);
      script.onload = null;
      script.onerror = null;
    };

    script.onload = () => {
      cleanup();
      if (window.AMap) {
        resolve(window.AMap);
      } else {
        reject(new Error("高德地图脚本已加载，但 AMap 全局对象不存在"));
      }
    };
    script.onerror = () => {
      cleanup();
      script.remove();
      reject(new Error("高德地图脚本加载失败，请检查 API Key 是否有效"));
    };

    document.head.appendChild(script);
  });
}

export function loadAmap(apiKey: string): Promise<AMapNamespace> {
  const key = apiKey.trim();
  if (!key) {
    return Promise.reject(new Error("未配置高德地图 API Key"));
  }
  if (window.AMap) {
    return Promise.resolve(window.AMap);
  }

  const cached = loaderCache.get(key);
  if (cached) return cached;

  const promise = injectScript(key).catch((error: unknown) => {
    loaderCache.delete(key);
    throw error;
  });
  loaderCache.set(key, promise);
  return promise;
}
