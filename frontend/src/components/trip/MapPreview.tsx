import { useEffect, useRef, useState } from "react";
import type { GeoPoint, LngLat, MapData, RouteGeoJSON } from "@/types";
import type { AMapInfoWindowInstance, AMapMapInstance } from "@/types/amap";
import { loadAmap } from "@/lib/amap";
import { toErrorMessage } from "@/lib/utils";
import {
  AlertCircleIcon,
  MapPinIcon,
  RouteIcon,
  SpinnerIcon,
} from "@/components/ui/icons";

type MapStatus = "idle" | "loading" | "ready" | "error";

function sanitizeLine(coordinates: unknown): LngLat[] {
  if (!Array.isArray(coordinates)) return [];
  return coordinates
    .map((point) => {
      if (!Array.isArray(point) || point.length < 2) return null;
      const lng = Number(point[0]);
      const lat = Number(point[1]);
      return Number.isFinite(lng) && Number.isFinite(lat) ? ([lng, lat] as LngLat) : null;
    })
    .filter((point): point is LngLat => point !== null);
}

/** 把后端返回的 GeoJSON（LineString / MultiLineString / Feature / FeatureCollection）拆成折线数组。 */
export function extractPolylines(route: RouteGeoJSON | null): LngLat[][] {
  if (!route) return [];
  if (route.type === "LineString") {
    const line = sanitizeLine(route.coordinates);
    return line.length >= 2 ? [line] : [];
  }
  if (route.type === "MultiLineString") {
    return route.coordinates.map(sanitizeLine).filter((line) => line.length >= 2);
  }
  if (route.type === "Feature") {
    return extractPolylines(route.geometry);
  }
  if (route.type === "FeatureCollection") {
    return route.features.flatMap((feature) => extractPolylines(feature.geometry));
  }
  return [];
}

export interface MapPreviewProps {
  mapData: MapData | null;
  amapKey: string;
  resolvedTheme: "light" | "dark";
  /** 地图高度类名，侧边栏面板与地图页共用 */
  heightClassName?: string;
  /** 外部选中的点位 id（用于地图页列表联动） */
  selectedPointId?: string | null;
  onPointClick?: (point: GeoPoint) => void;
}

/**
 * 高德地图预览：
 * 只有后端通过 onMapRender(geoPoints, routeData) 返回数据后才加载地图脚本。
 * 未返回数据 / 未配置 Key / 加载失败时展示真实状态提示，绝不伪造点位。
 */
export function MapPreview({
  mapData,
  amapKey,
  resolvedTheme,
  heightClassName = "h-[230px]",
  selectedPointId = null,
  onPointClick,
}: MapPreviewProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<AMapMapInstance | null>(null);
  const entriesRef = useRef<
    Map<string, { infoWindow: AMapInfoWindowInstance; position: [number, number] }>
  >(new Map());
  const selectedRef = useRef<string | null>(selectedPointId);
  const onPointClickRef = useRef(onPointClick);
  onPointClickRef.current = onPointClick;
  const [status, setStatus] = useState<MapStatus>("idle");
  const [errorMessage, setErrorMessage] = useState("");

  const points = mapData?.points ?? [];
  const routeLines = extractPolylines(mapData?.route ?? null);
  const hasData = points.length > 0 || routeLines.length > 0;

  useEffect(() => {
    const currentPoints = mapData?.points ?? [];
    const currentLines = extractPolylines(mapData?.route ?? null);
    const currentHasData = currentPoints.length > 0 || currentLines.length > 0;
    const container = containerRef.current;

    mapRef.current?.destroy();
    mapRef.current = null;
    entriesRef.current.clear();

    if (!currentHasData) {
      setStatus("idle");
      setErrorMessage("");
      return;
    }
    if (!amapKey.trim()) {
      setStatus("error");
      setErrorMessage("未配置高德地图 API Key，请先在系统配置中填写。");
      return;
    }
    if (!container) return;

    let cancelled = false;
    setStatus("loading");
    setErrorMessage("");

    loadAmap(amapKey)
      .then((AMap) => {
        if (cancelled || !container) return;

        const firstPoint = currentPoints[0];
        const firstLinePoint = currentLines[0]?.[0];
        const center: [number, number] = firstPoint
          ? [firstPoint.lng, firstPoint.lat]
          : firstLinePoint
            ? [firstLinePoint[0], firstLinePoint[1]]
            : [104.1954, 35.8617];

        const map = new AMap.Map(container, {
          zoom: 12,
          center,
          viewMode: "2D",
          resizeEnable: true,
          mapStyle:
            resolvedTheme === "dark"
              ? "amap://styles/dark"
              : "amap://styles/normal",
        });
        mapRef.current = map;

        const overlays: unknown[] = [];

        currentPoints.forEach((point) => {
          const marker = new AMap.Marker({
            position: [point.lng, point.lat],
            title: point.name,
            anchor: "bottom-center",
            zIndex: 130,
          });

          const content = document.createElement("div");
          content.className = "amap-info-content";
          const title = document.createElement("div");
          title.style.fontWeight = "600";
          title.textContent = point.name;
          content.appendChild(title);
          if (point.description) {
            const description = document.createElement("div");
            description.style.marginTop = "2px";
            description.style.color = "#52525b";
            description.textContent = point.description;
            content.appendChild(description);
          }

          const infoWindow = new AMap.InfoWindow({ content });
          entriesRef.current.set(point.id, {
            infoWindow,
            position: [point.lng, point.lat],
          });
          marker.on("click", () => {
            onPointClickRef.current?.(point);
            if (mapRef.current) infoWindow.open(map, [point.lng, point.lat]);
          });
          overlays.push(marker);
        });

        currentLines.forEach((line) => {
          overlays.push(
            new AMap.Polyline({
              path: line,
              strokeColor: "#2563eb",
              strokeWeight: 5,
              strokeOpacity: 0.82,
              lineJoin: "round",
              lineCap: "round",
              zIndex: 120,
            }),
          );
        });

        if (overlays.length > 0) {
          map.add(overlays);
          map.setFitView(overlays, false, [36, 36, 36, 36]);
        } else {
          map.setZoomAndCenter(12, center);
        }

        const selectedId = selectedRef.current;
        if (selectedId) {
          const entry = entriesRef.current.get(selectedId);
          entry?.infoWindow.open(map, entry.position);
        }
        setStatus("ready");
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setStatus("error");
        setErrorMessage(toErrorMessage(error, "高德地图加载失败"));
      });

    return () => {
      cancelled = true;
      mapRef.current?.destroy();
      mapRef.current = null;
      entriesRef.current.clear();
    };
  }, [amapKey, mapData, resolvedTheme]);

  // 外部选中点位时联动打开信息窗体
  useEffect(() => {
    selectedRef.current = selectedPointId;
    const map = mapRef.current;
    if (!map || status !== "ready") return;
    entriesRef.current.forEach((entry, id) => {
      if (id === selectedPointId) {
        entry.infoWindow.open(map, entry.position);
      } else {
        entry.infoWindow.close();
      }
    });
  }, [selectedPointId, status]);

  if (!hasData) {
    return (
      <div className="map-placeholder-grid flex h-[190px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border bg-muted/25 px-4 text-center">
        <span className="flex h-9 w-9 items-center justify-center rounded-full bg-card text-muted-foreground shadow-sm">
          <MapPinIcon size={17} />
        </span>
        <p className="text-[11px] font-medium text-foreground/80">暂无地图数据</p>
        <p className="max-w-[240px] text-[10px] leading-4 text-muted-foreground">
          后端返回经纬度点位与路线后，将自动使用高德 JS API 渲染。
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-1.5">
      <div className="relative overflow-hidden rounded-xl">
        <div ref={containerRef} className={`amap-shell w-full ${heightClassName}`} />

        {status === "loading" ? (
          <div className="absolute inset-0 flex items-center justify-center gap-2 rounded-xl bg-card/80 text-[11px] text-muted-foreground backdrop-blur-sm">
            <SpinnerIcon size={14} />
            正在加载高德地图…
          </div>
        ) : null}

        {status === "error" ? (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1.5 rounded-xl border border-amber-500/25 bg-card/90 px-5 text-center backdrop-blur-sm">
            <AlertCircleIcon size={16} className="text-amber-500" />
            <p className="text-[11px] font-medium text-foreground">地图暂时无法渲染</p>
            <p className="max-w-[240px] text-[10px] leading-4 text-muted-foreground">
              {errorMessage}
            </p>
          </div>
        ) : null}
      </div>

      <div className="flex items-center justify-between px-0.5 text-[10px] text-muted-foreground">
        <span className="flex items-center gap-1">
          <MapPinIcon size={10} />
          {points.length} 个点位
        </span>
        <span className="flex items-center gap-1">
          <RouteIcon size={10} />
          {routeLines.length > 0 ? `${routeLines.length} 条路线` : "暂无路线"}
        </span>
      </div>
    </div>
  );
}
