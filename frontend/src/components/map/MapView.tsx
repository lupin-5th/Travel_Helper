import { useMemo, useState } from "react";
import type { GeoPoint, TripSession } from "@/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { PageBody, PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, NoticeBar, SectionCard } from "@/components/layout/primitives";
import { MapPreview, extractPolylines } from "@/components/trip/MapPreview";
import {
  AlertCircleIcon,
  MapIcon,
  MapPinIcon,
  MessageSquareIcon,
  RouteIcon,
} from "@/components/ui/icons";

export interface MapViewProps {
  session: TripSession | null;
  amapKey: string;
  resolvedTheme: "light" | "dark";
  onOpenSettings: () => void;
  onGoChat: () => void;
}

function groupByDay(points: GeoPoint[]): Array<{ day: number | null; points: GeoPoint[] }> {
  const map = new Map<number | null, GeoPoint[]>();
  for (const point of points) {
    const key = typeof point.day === "number" ? point.day : null;
    const list = map.get(key);
    if (list) list.push(point);
    else map.set(key, [point]);
  }
  return [...map.entries()]
    .map(([day, list]) => ({ day, points: list }))
    .sort((a, b) => (a.day ?? 999) - (b.day ?? 999));
}

/**
 * 地图页面：高德 JS API 大图 + 点位列表。
 * 点位、路线均由后端 onMapRender 返回，前端不构造任何假坐标。
 */
export function MapView({
  session,
  amapKey,
  resolvedTheme,
  onOpenSettings,
  onGoChat,
}: MapViewProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const mapData = session?.mapData ?? null;
  const points = useMemo(() => mapData?.points ?? [], [mapData]);
  const routeLines = useMemo(() => extractPolylines(mapData?.route ?? null), [mapData]);
  const groups = useMemo(() => groupByDay(points), [points]);
  const hasData = points.length > 0 || routeLines.length > 0;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        icon={<MapIcon size={16} />}
        title="地图"
        description={
          session ? `当前行程：${session.title}` : "尚未选择行程"
        }
      />

      <PageBody>
        {!hasData ? (
          <EmptyState
            icon={<MapIcon size={22} />}
            title="还没有地图数据"
            description="助手返回景点经纬度与路线 GeoJSON 后，这里会用高德 JS API 渲染点位与路线。地图数据全部来自后端。"
            action={
              <Button onClick={onGoChat}>
                <MessageSquareIcon size={14} />
                去对话生成路线
              </Button>
            }
          />
        ) : (
          <div className="space-y-4">
            {!amapKey.trim() ? (
              <NoticeBar
                icon={<AlertCircleIcon size={13} />}
                action={
                  <Button size="sm" variant="outline" onClick={onOpenSettings}>
                    去配置
                  </Button>
                }
              >
                未配置高德地图 API Key，地图无法渲染。点位与路线数据已收到，配置 Key 后即可显示。
              </NoticeBar>
            ) : null}

            <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
              <SectionCard
                title="路线预览"
                description="高德 JS API · 点击点位查看详情"
                bodyClassName="p-3"
              >
                <MapPreview
                  mapData={mapData}
                  amapKey={amapKey}
                  resolvedTheme={resolvedTheme}
                  heightClassName="h-[380px] sm:h-[520px]"
                  selectedPointId={selectedId}
                  onPointClick={(point) => setSelectedId(point.id)}
                />
              </SectionCard>

              <SectionCard
                title="点位列表"
                description={`${points.length} 个点位 · ${routeLines.length} 条路线`}
                bodyClassName="p-2"
              >
                {points.length === 0 ? (
                  <p className="px-2 py-6 text-center text-[11px] text-muted-foreground">
                    后端仅返回了路线，暂无点位信息。
                  </p>
                ) : (
                  <div className="scrollbar-thin max-h-[520px] space-y-3 overflow-y-auto px-1 py-1">
                    {groups.map((group) => (
                      <div key={group.day ?? "ungrouped"} className="space-y-1">
                        <p className="px-2 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                          {group.day === null ? "未分组" : `Day ${group.day}`}
                        </p>
                        <ul className="space-y-1">
                          {group.points.map((point) => (
                            <li key={point.id}>
                              <button
                                type="button"
                                onClick={() =>
                                  setSelectedId((current) =>
                                    current === point.id ? null : point.id,
                                  )
                                }
                                className={cn(
                                  "flex w-full items-start gap-2 rounded-lg px-2 py-2 text-left transition-colors",
                                  selectedId === point.id
                                    ? "bg-accent text-accent-foreground"
                                    : "hover:bg-muted",
                                )}
                              >
                                <MapPinIcon
                                  size={13}
                                  className={cn(
                                    "mt-0.5 shrink-0",
                                    selectedId === point.id
                                      ? "text-primary"
                                      : "text-muted-foreground",
                                  )}
                                />
                                <span className="min-w-0 flex-1">
                                  <span className="block truncate text-xs font-medium">
                                    {point.name}
                                  </span>
                                  {point.description ? (
                                    <span className="mt-0.5 block truncate text-[10px] text-muted-foreground">
                                      {point.description}
                                    </span>
                                  ) : null}
                                  <span className="mt-0.5 block font-mono text-[10px] text-muted-foreground/80">
                                    {point.lng.toFixed(4)}, {point.lat.toFixed(4)}
                                  </span>
                                </span>
                              </button>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ))}
                  </div>
                )}
              </SectionCard>
            </div>

            <p className="flex items-center gap-1.5 px-1 text-[11px] leading-5 text-muted-foreground">
              <RouteIcon size={12} />
              路线以 GeoJSON 形式由后端返回；前端仅负责渲染，不生成任何坐标或路径。
            </p>
          </div>
        )}
      </PageBody>
    </div>
  );
}
