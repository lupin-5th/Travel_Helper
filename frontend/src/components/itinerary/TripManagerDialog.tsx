import { useEffect, useMemo, useState } from "react";
import type { TripState, TripSummary } from "@/types";
import { cn, formatCurrency, formatRelativeTime } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/layout/primitives";
import {
  AlertCircleIcon,
  ChevronRightIcon,
  MapIcon,
  MapPinIcon,
  MessageSquareIcon,
  RefreshIcon,
  SpinnerIcon,
  TrashIcon,
  WalletIcon,
} from "@/components/ui/icons";

/** 没有 city 的行程归到这一组（不伪造城市名）。 */
const UNKNOWN_CITY = "未标注城市";

export interface TripManagerDialogProps {
  open: boolean;
  onClose: () => void;
  trips: TripState;
  /** 打开弹窗时拉取最新列表 */
  onRefresh: () => Promise<void>;
  /** 打开某个行程（成功后弹窗关闭） */
  onOpenTrip: (tripId: string) => Promise<void>;
  /** 删除某个行程（成功返回 true） */
  onDeleteTrip: (tripId: string) => Promise<boolean>;
  /** 空状态里的「去对话」入口 */
  onGoChat?: () => void;
}

interface CityGroup {
  city: string;
  items: TripSummary[];
}

function tripDateRange(trip: TripSummary): string {
  if (trip.startDate && trip.endDate) {
    return `${trip.startDate} → ${trip.endDate}`;
  }
  return trip.startDate ?? trip.endDate ?? "日期未设置";
}

function tripUpdatedLabel(updatedAt: string): string {
  const time = new Date(updatedAt).getTime();
  if (!Number.isFinite(time)) return "更新时间未知";
  return `更新于 ${formatRelativeTime(time)}`;
}

function hasBudget(trip: TripSummary): boolean {
  return typeof trip.budgetTotal === "number" && Number.isFinite(trip.budgetTotal);
}

/**
 * 按城市分组的行程管理弹窗：
 * - 列表来自后端 GET /api/trips，打开即刷新；
 * - loading / 真实错误 / 空状态都有对应展示，不内置任何示例行程；
 * - 支持「打开」（写入当前会话）与「删除」（二次确认）。
 */
export function TripManagerDialog({
  open,
  onClose,
  trips,
  onRefresh,
  onOpenTrip,
  onDeleteTrip,
  onGoChat,
}: TripManagerDialogProps) {
  const [openingId, setOpeningId] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<TripSummary | null>(null);
  const [deleting, setDeleting] = useState(false);

  // 每次打开都向后端拉取最新列表（真实网络请求）
  useEffect(() => {
    if (!open) return;
    void onRefresh();
  }, [open, onRefresh]);

  // 关闭时清理临时状态，避免下次打开残留「待删除」弹窗
  useEffect(() => {
    if (open) return;
    setOpeningId(null);
    setPendingDelete(null);
    setDeleting(false);
  }, [open]);

  const groups = useMemo<CityGroup[]>(() => {
    const grouped = new Map<string, TripSummary[]>();
    for (const trip of trips.items) {
      const city = trip.city?.trim() || UNKNOWN_CITY;
      const list = grouped.get(city);
      if (list) list.push(trip);
      else grouped.set(city, [trip]);
    }
    return [...grouped.entries()].map(([city, items]) => ({ city, items }));
  }, [trips.items]);

  const handleOpen = async (tripId: string) => {
    setOpeningId(tripId);
    try {
      await onOpenTrip(tripId);
      onClose();
    } finally {
      setOpeningId(null);
    }
  };

  const handleConfirmDelete = async () => {
    if (!pendingDelete) return;
    const target = pendingDelete;
    setDeleting(true);
    try {
      // 成功后列表刷新由 useTravelWorkspace.deleteTrip 负责
      await onDeleteTrip(target.id);
    } finally {
      setDeleting(false);
      setPendingDelete(null);
    }
  };

  const goChat = () => {
    onClose();
    onGoChat?.();
  };

  // 只有「确认成功且为空」才展示空状态；读取失败时只展示真实错误（避免误报「还没有行程」）
  const showEmpty = !trips.loading && !trips.error && trips.items.length === 0;

  return (
    <>
      <Dialog
        open={open}
        onOpenChange={(nextOpen) => {
          // 待删除确认弹窗打开时，Esc / 遮罩只关闭确认弹窗
          if (!nextOpen && pendingDelete === null && !deleting) onClose();
        }}
        title="行程管理"
        description="按城市查看后端已生成的行程（行程 / 预算 / 地图）"
        size="xl"
        footer={
          <>
            <Button variant="ghost" size="sm" onClick={onClose}>
              关闭
            </Button>
            {onGoChat ? (
              <Button variant="outline" size="sm" onClick={goChat}>
                <MessageSquareIcon size={13} />
                去对话生成行程
              </Button>
            ) : null}
          </>
        }
      >
        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-2">
            <p className="min-w-0 flex-1 truncate text-[11px] text-muted-foreground">
              {trips.items.length > 0
                ? `${trips.items.length} 个行程 · ${groups.length} 个城市`
                : "行程由对话生成后自动收录在这里"}
            </p>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void onRefresh()}
              disabled={trips.loading}
            >
              {trips.loading ? (
                <SpinnerIcon size={12} />
              ) : (
                <RefreshIcon size={12} />
              )}
              刷新
            </Button>
          </div>

          {/* 注意：滚动容器自己带 max-height（父容器 max-h + flex-1 在不确定高度下不滚动）。 */}
          <div className="scrollbar-thin max-h-[calc(100dvh-15rem)] space-y-3 overflow-y-auto overscroll-contain pr-0.5">
          {trips.error ? (
            <div className="rounded-xl border border-destructive/25 bg-destructive/5 px-3 py-2.5">
              <p className="flex items-start gap-1.5 text-[11px] leading-5 text-destructive">
                <AlertCircleIcon size={13} className="mt-0.5 shrink-0" />
                <span className="min-w-0 flex-1 break-words">{trips.error}</span>
              </p>
              <Button
                variant="outline"
                size="sm"
                className="mt-2"
                onClick={() => void onRefresh()}
                disabled={trips.loading}
              >
                {trips.loading ? <SpinnerIcon size={12} /> : <RefreshIcon size={12} />}
                重试
              </Button>
            </div>
          ) : null}

          <div>
            {trips.loading && trips.items.length === 0 ? (
              <p className="flex items-center justify-center gap-2 py-12 text-xs text-muted-foreground">
                <SpinnerIcon size={14} />
                正在读取行程列表…
              </p>
            ) : trips.items.length === 0 && trips.error ? null : showEmpty ? (
              <EmptyState
                icon={<MapIcon size={22} />}
                title="还没有已生成的行程"
                description="在对话中描述旅行需求，助手生成行程后会自动出现在这里，并按城市分组。"
                action={
                  onGoChat ? (
                    <Button size="sm" onClick={goChat}>
                      <MessageSquareIcon size={13} />
                      去对话生成行程
                    </Button>
                  ) : undefined
                }
                className="border-none bg-transparent py-10"
              />
            ) : (
              <div className="space-y-4">
                {groups.map((group) => (
                  <section key={group.city}>
                    <header className="mb-2 flex items-center gap-2">
                      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
                        <MapPinIcon size={13} />
                      </span>
                      <h3 className="truncate text-xs font-semibold text-foreground">
                        {group.city}
                      </h3>
                      <Badge variant="outline">{group.items.length} 个</Badge>
                    </header>
                    <ul className="grid gap-2.5 md:grid-cols-2">
                      {group.items.map((trip) => {
                        const opening = openingId === trip.id;
                        return (
                          <li
                            key={trip.id}
                            className={cn(
                              "rounded-xl border border-border bg-background/60 p-3 transition-colors hover:border-primary/30",
                              opening && "border-primary/40",
                            )}
                          >
                            <p className="truncate text-xs font-semibold text-foreground">
                              {trip.title || trip.destination || "未命名行程"}
                            </p>
                            <p className="mt-1 truncate text-[11px] text-muted-foreground">
                              {tripDateRange(trip)} · {trip.dayCount} 天 ·{" "}
                              {trip.spotCount} 个地点
                            </p>

                            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                              {hasBudget(trip) ? (
                                <Badge variant="primary">
                                  <WalletIcon size={10} />
                                  {formatCurrency(trip.budgetTotal as number)}
                                </Badge>
                              ) : (
                                <Badge variant="outline">
                                  <WalletIcon size={10} />
                                  预算未生成
                                </Badge>
                              )}
                              {trip.hasMap || trip.pointCount > 0 ? (
                                <Badge variant="success">
                                  <MapPinIcon size={10} />
                                  地图 {trip.pointCount} 个点位
                                </Badge>
                              ) : (
                                <Badge variant="outline">
                                  <MapPinIcon size={10} />
                                  无地图
                                </Badge>
                              )}
                            </div>
                            <p className="mt-1.5 text-[10px] text-muted-foreground/80">
                              {tripUpdatedLabel(trip.updatedAt)}
                            </p>

                            <div className="mt-2 flex items-center justify-end gap-1.5">
                              <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => setPendingDelete(trip)}
                                disabled={deleting || openingId !== null}
                                title="删除该行程（对话记录保留）"
                              >
                                <TrashIcon size={12} />
                                删除
                              </Button>
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void handleOpen(trip.id)}
                                disabled={openingId !== null}
                              >
                                {opening ? (
                                  <SpinnerIcon size={12} />
                                ) : (
                                  <ChevronRightIcon size={12} />
                                )}
                                打开
                              </Button>
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                ))}
              </div>
            )}
          </div>
          </div>
        </div>
      </Dialog>

      <Dialog
        open={pendingDelete !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen && !deleting) setPendingDelete(null);
        }}
        title="删除行程？"
        description={
          pendingDelete
            ? `将删除「${pendingDelete.title || "未命名行程"}」的行程、预算与地图数据。`
            : undefined
        }
        size="sm"
        footer={
          <>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setPendingDelete(null)}
              disabled={deleting}
            >
              取消
            </Button>
            <Button
              variant="destructive"
              size="sm"
              onClick={() => void handleConfirmDelete()}
              disabled={deleting}
            >
              {deleting ? <SpinnerIcon size={13} /> : <TrashIcon size={13} />}
              删除
            </Button>
          </>
        }
      >
        <p className="text-xs leading-5 text-muted-foreground">
          删除后不可恢复。只删除行程 / 预算 / 地图，对话消息仍保留在左侧会话列表中。
        </p>
      </Dialog>
    </>
  );
}
