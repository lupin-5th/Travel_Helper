import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import type {
  Itinerary,
  ItineraryDay,
  ItinerarySpot,
  TripSession,
  TripState,
} from "@/types";
import { cn, formatCurrency, formatDateTime, uid } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { PageBody, PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, NoticeBar, StatTile } from "@/components/layout/primitives";
import {
  AlertCircleIcon,
  ArrowDownIcon,
  ArrowUpIcon,
  CalendarIcon,
  MapIcon,
  MapPinIcon,
  MessageSquareIcon,
  PencilIcon,
  PlusIcon,
  RefreshIcon,
  SpinnerIcon,
  TrashIcon,
  WalletIcon,
} from "@/components/ui/icons";
import { ItineraryEditDialog } from "./ItineraryEditDialog";
import { TripManagerDialog } from "./TripManagerDialog";

const SPOT_CATEGORY_META: Record<string, { label: string; className: string }> = {
  sight: {
    label: "景点",
    className: "bg-blue-500/10 text-blue-600 dark:text-blue-300",
  },
  food: {
    label: "餐饮",
    className: "bg-amber-500/10 text-amber-600 dark:text-amber-300",
  },
  transport: {
    label: "交通",
    className: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300",
  },
  hotel: {
    label: "住宿",
    className: "bg-violet-500/10 text-violet-600 dark:text-violet-300",
  },
  activity: {
    label: "体验",
    className: "bg-pink-500/10 text-pink-600 dark:text-pink-300",
  },
};

export interface ItineraryViewProps {
  session: TripSession | null;
  refreshing: boolean;
  onRefresh: () => void;
  /** 保存完整行程（PATCH /api/trips），成功返回 true */
  onSaveItinerary: (itinerary: Itinerary) => Promise<boolean>;
  savingItinerary: boolean;
  /** 后端行程列表（用于「行程管理」弹窗） */
  trips: TripState;
  onRefreshTrips: (city?: string) => Promise<void>;
  onOpenTrip: (tripId: string) => Promise<void>;
  onDeleteTrip: (tripId: string) => Promise<boolean>;
  backendConfigured: boolean;
  onGoChat: () => void;
}

/** 编辑器打开状态：带上要编辑的行程与定位信息。 */
interface EditorState {
  itinerary: Itinerary;
  initialDay?: number;
  initialSpotId?: string;
}

function spotCategoryMeta(category: string | undefined) {
  if (!category) return null;
  return (
    SPOT_CATEGORY_META[category] ?? {
      label: category,
      className: "bg-muted text-muted-foreground",
    }
  );
}

function spotTimeLabel(spot: ItinerarySpot): string | null {
  if (spot.startTime && spot.endTime) return `${spot.startTime} – ${spot.endTime}`;
  return spot.startTime ?? spot.endTime ?? null;
}

function daySubtitle(day: ItineraryDay): string {
  return (
    [day.date, day.summary, `${day.spots.length} 个地点`]
      .filter((part): part is string => Boolean(part))
      .join(" · ") || "—"
  );
}

/* ------------------------------------------------------------------ */
/* 本地行程变换：生成新对象后交给后端保存（前端不直接改 session）        */
/* ------------------------------------------------------------------ */

function withDaySpots(
  itinerary: Itinerary,
  dayNumber: number,
  updater: (spots: ItinerarySpot[]) => ItinerarySpot[],
): Itinerary {
  return {
    ...itinerary,
    days: itinerary.days.map((day) =>
      day.day === dayNumber ? { ...day, spots: updater(day.spots) } : day,
    ),
  };
}

function moveSpotInItinerary(
  itinerary: Itinerary,
  dayNumber: number,
  spotId: string,
  direction: "up" | "down",
): Itinerary {
  return withDaySpots(itinerary, dayNumber, (spots) => {
    const index = spots.findIndex((spot) => spot.id === spotId);
    if (index === -1) return spots;
    const target = direction === "up" ? index - 1 : index + 1;
    if (target < 0 || target >= spots.length) return spots;
    const next = [...spots];
    const [current] = next.splice(index, 1);
    next.splice(target, 0, current);
    return next;
  });
}

function removeSpotFromItinerary(
  itinerary: Itinerary,
  dayNumber: number,
  spotId: string,
): Itinerary {
  return withDaySpots(itinerary, dayNumber, (spots) =>
    spots.filter((spot) => spot.id !== spotId),
  );
}

/** 新增一个空景点并返回它的 id（用于编辑器定位）。 */
function appendSpotToItinerary(
  itinerary: Itinerary,
  dayNumber: number,
): { itinerary: Itinerary; spotId: string } {
  const spotId = uid("spot");
  // 名称为空，交给编辑器校验强制用户填写真实名称（不预填占位内容，避免误保存成假数据）
  const spot: ItinerarySpot = { id: spotId, name: "", day: dayNumber };
  return {
    itinerary: withDaySpots(itinerary, dayNumber, (spots) => [...spots, spot]),
    spotId,
  };
}

/* ------------------------------------------------------------------ */
/* 展示小组件                                                          */
/* ------------------------------------------------------------------ */

function SpotActionButton({
  label,
  onClick,
  disabled,
  danger,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  danger?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className={cn(
        "flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-35",
        danger && "hover:bg-destructive/10 hover:text-destructive",
      )}
    >
      {children}
    </button>
  );
}

function SpotRow({
  spot,
  index,
  total,
  saving,
  onEdit,
  onMove,
  onRemove,
}: {
  spot: ItinerarySpot;
  index: number;
  total: number;
  saving: boolean;
  onEdit: () => void;
  onMove: (direction: "up" | "down") => void;
  onRemove: () => void;
}) {
  const time = spotTimeLabel(spot);
  const category = spotCategoryMeta(spot.category);
  const hasCost = typeof spot.cost === "number" && Number.isFinite(spot.cost);

  return (
    <li className="relative pl-7">
      {index < total - 1 ? (
        <span
          className="absolute bottom-[-18px] left-[5px] top-3 w-px bg-border"
          aria-hidden="true"
        />
      ) : null}
      <span
        className="absolute left-0 top-3 h-2.5 w-2.5 rounded-full border-2 border-primary bg-background"
        aria-hidden="true"
      />

      <div className="group relative rounded-xl border border-border bg-background/60 p-3 transition-colors hover:border-primary/30">
        <div className="flex flex-wrap items-center gap-1.5 sm:pr-28">
          {time ? (
            <span className="font-mono text-[11px] text-muted-foreground">{time}</span>
          ) : null}
          <h3 className="text-xs font-semibold text-foreground">{spot.name}</h3>
          {category ? (
            <Badge className={category.className}>{category.label}</Badge>
          ) : null}
          {hasCost ? (
            <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-foreground/80">
              {formatCurrency(spot.cost as number)}
            </span>
          ) : null}
        </div>

        {spot.address ? (
          <p className="mt-1 flex items-center gap-1 text-[11px] text-muted-foreground">
            <MapPinIcon size={11} className="shrink-0" />
            <span className="truncate">{spot.address}</span>
          </p>
        ) : null}
        {spot.notes ? (
          <p className="mt-1 text-[11px] leading-5 text-foreground/80">{spot.notes}</p>
        ) : null}

        <div className="mt-2 flex items-center gap-0.5 sm:absolute sm:right-2 sm:top-2 sm:mt-0 sm:opacity-0 sm:transition-opacity sm:focus-within:opacity-100 sm:group-hover:opacity-100">
          <SpotActionButton
            label="上移"
            onClick={() => onMove("up")}
            disabled={saving || index === 0}
          >
            <ArrowUpIcon size={13} />
          </SpotActionButton>
          <SpotActionButton
            label="下移"
            onClick={() => onMove("down")}
            disabled={saving || index === total - 1}
          >
            <ArrowDownIcon size={13} />
          </SpotActionButton>
          <SpotActionButton label="编辑景点" onClick={onEdit} disabled={saving}>
            <PencilIcon size={13} />
          </SpotActionButton>
          <SpotActionButton
            label="删除景点"
            onClick={onRemove}
            disabled={saving}
            danger
          >
            <TrashIcon size={13} />
          </SpotActionButton>
        </div>
      </div>
    </li>
  );
}

function DaySection({
  day,
  saving,
  onAddSpot,
  onEditSpot,
  onMoveSpot,
  onRemoveSpot,
}: {
  day: ItineraryDay;
  saving: boolean;
  onAddSpot: () => void;
  onEditSpot: (spotId: string) => void;
  onMoveSpot: (spotId: string, direction: "up" | "down") => void;
  onRemoveSpot: (spotId: string) => void;
}) {
  return (
    <section className="overflow-hidden rounded-2xl border border-border bg-card">
      <header className="flex items-center gap-3 border-b border-border/60 px-4 py-3">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-accent text-[11px] font-semibold text-accent-foreground">
          D{day.day}
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-xs font-semibold text-foreground">
            {day.title ?? `第 ${day.day} 天`}
          </h2>
          <p className="truncate text-[11px] text-muted-foreground">
            {daySubtitle(day)}
          </p>
        </div>
        <Button variant="ghost" size="sm" onClick={onAddSpot} disabled={saving}>
          <PlusIcon size={12} />
          添加景点
        </Button>
      </header>

      {day.spots.length === 0 ? (
        <p className="px-4 py-7 text-center text-[11px] text-muted-foreground">
          这一天还没有安排，点击右上角「添加景点」。
        </p>
      ) : (
        <ol className="space-y-4 p-4">
          {day.spots.map((spot, index) => (
            <SpotRow
              key={spot.id || `${day.day}-${index}`}
              spot={spot}
              index={index}
              total={day.spots.length}
              saving={saving}
              onEdit={() => onEditSpot(spot.id)}
              onMove={(direction) => onMoveSpot(spot.id, direction)}
              onRemove={() => onRemoveSpot(spot.id)}
            />
          ))}
        </ol>
      )}
    </section>
  );
}

/**
 * 行程页面：按天展示后端返回的结构化行程。
 * - 完整编辑在 ItineraryEditDialog 中完成，保存走 PATCH /api/trips；
 * - 上移 / 下移 / 删除在本地生成新行程后同样交给 onSaveItinerary，
 *   前端不直接改写 session 数据，以服务端返回结果为准。
 */
export function ItineraryView({
  session,
  refreshing,
  onRefresh,
  onSaveItinerary,
  savingItinerary,
  trips,
  onRefreshTrips,
  onOpenTrip,
  onDeleteTrip,
  backendConfigured,
  onGoChat,
}: ItineraryViewProps) {
  const itinerary: Itinerary | null = session?.itinerary ?? null;
  const days = useMemo(() => itinerary?.days ?? [], [itinerary]);

  const stats = useMemo(() => {
    const spots = days.flatMap((day) => day.spots);
    const priced = spots.filter(
      (spot) => typeof spot.cost === "number" && Number.isFinite(spot.cost),
    );
    const cost = priced.reduce((sum, spot) => sum + (spot.cost ?? 0), 0);
    return {
      dayCount: days.length,
      spotCount: spots.length,
      cost: priced.length > 0 ? cost : null,
      pricedCount: priced.length,
    };
  }, [days]);

  const [showAllDays, setShowAllDays] = useState(true);
  const [activeDay, setActiveDay] = useState<number | null>(null);
  const [tripManagerOpen, setTripManagerOpen] = useState(false);
  const [editorState, setEditorState] = useState<EditorState | null>(null);

  const sessionId = session?.id ?? null;
  const linkedTrip = useMemo(() => {
    if (!sessionId) return null;
    return trips.items.find((trip) => trip.sessionId === sessionId) ?? null;
  }, [sessionId, trips.items]);

  const visibleDays = useMemo(() => {
    if (showAllDays || activeDay === null) return days;
    return days.filter((day) => day.day === activeDay);
  }, [activeDay, days, showAllDays]);

  const dateRange = [itinerary?.startDate, itinerary?.endDate]
    .filter((value): value is string => Boolean(value))
    .join(" → ");

  const handleAddSpot = (dayNumber: number) => {
    if (!itinerary) return;
    // 先在本地草稿里插入一个空景点，再把定位信息交给编辑器
    const { itinerary: next, spotId } = appendSpotToItinerary(
      itinerary,
      dayNumber,
    );
    setEditorState({
      itinerary: next,
      initialDay: dayNumber,
      initialSpotId: spotId,
    });
  };

  const handleEditSpot = (dayNumber: number, spotId: string) => {
    if (!itinerary) return;
    setEditorState({ itinerary, initialDay: dayNumber, initialSpotId: spotId });
  };

  const handleMoveSpot = (
    dayNumber: number,
    spotId: string,
    direction: "up" | "down",
  ) => {
    if (!itinerary || savingItinerary) return;
    void onSaveItinerary(
      moveSpotInItinerary(itinerary, dayNumber, spotId, direction),
    );
  };

  const handleRemoveSpot = (dayNumber: number, spotId: string) => {
    if (!itinerary || savingItinerary) return;
    void onSaveItinerary(removeSpotFromItinerary(itinerary, dayNumber, spotId));
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        icon={<CalendarIcon size={16} />}
        title="行程"
        description={
          session
            ? `当前行程：${session.title}${
                linkedTrip ? " · 已收录到行程管理" : ""
              }`
            : "尚未选择行程，先在对话中描述你的旅行需求"
        }
        badge={
          itinerary?.destination ? (
            <Badge variant="primary">{itinerary.destination}</Badge>
          ) : null
        }
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={onRefresh}
              disabled={refreshing || !session}
            >
              {refreshing ? <SpinnerIcon size={13} /> : <RefreshIcon size={13} />}
              刷新
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setTripManagerOpen(true)}
              disabled={!backendConfigured}
              title={
                backendConfigured
                  ? "按城市管理已生成的行程"
                  : "需要先配置后端服务地址（VITE_API_BASE_URL）"
              }
            >
              <MapIcon size={13} />
              行程管理
              {trips.items.length > 0 ? (
                <span className="rounded-full bg-muted px-1.5 text-[10px] tabular-nums text-muted-foreground">
                  {trips.items.length}
                </span>
              ) : null}
            </Button>
            <Button
              size="sm"
              onClick={() => {
                if (!itinerary) return;
                setEditorState({ itinerary });
              }}
              disabled={!itinerary || savingItinerary}
              title={itinerary ? "编辑完整行程" : "还没有可编辑的行程"}
            >
              {savingItinerary ? (
                <SpinnerIcon size={13} />
              ) : (
                <PencilIcon size={13} />
              )}
              编辑行程
            </Button>
          </>
        }
      />

      <PageBody>
        <div className="space-y-5">
          {!backendConfigured ? (
            <NoticeBar icon={<AlertCircleIcon size={13} />}>
              后端未接入（VITE_API_BASE_URL）：行程管理与编辑保存依赖后端接口，本地仅展示已缓存的行程数据。
            </NoticeBar>
          ) : null}

          {!itinerary ? (
            <EmptyState
              icon={<CalendarIcon size={22} />}
              title="还没有行程数据"
              description="在对话中描述目的地、日期、偏好与预算，助手生成行程后会自动出现在这里。行程数据全部由后端返回。"
              action={
                <Button onClick={onGoChat}>
                  <MessageSquareIcon size={14} />
                  去对话生成行程
                </Button>
              }
            />
          ) : (
            <div className="space-y-5">
              <div className="grid gap-3 sm:grid-cols-3">
                <StatTile
                  icon={<CalendarIcon size={16} />}
                  label="行程天数"
                  value={`${stats.dayCount} 天`}
                  hint={dateRange || undefined}
                />
                <StatTile
                  icon={<MapPinIcon size={16} />}
                  label="景点 / 安排数"
                  value={`${stats.spotCount} 个`}
                  hint="含餐饮、交通、住宿等条目"
                />
                <StatTile
                  icon={<WalletIcon size={16} />}
                  label="景点预估花费"
                  value={
                    stats.cost === null ? "后端未提供" : formatCurrency(stats.cost)
                  }
                  hint={
                    stats.cost === null
                      ? "明细见预算页"
                      : `${stats.pricedCount} 个条目带价格`
                  }
                />
              </div>

              {days.length > 1 ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setShowAllDays(true);
                      setActiveDay(null);
                    }}
                    className={cn(
                      "rounded-full border px-3 py-1 text-[11px] font-medium transition-colors",
                      showAllDays
                        ? "border-primary/40 bg-accent text-accent-foreground"
                        : "border-border text-muted-foreground hover:bg-muted hover:text-foreground",
                    )}
                  >
                    全部
                  </button>
                  {days.map((day) => (
                    <button
                      key={day.day}
                      type="button"
                      onClick={() => {
                        setShowAllDays(false);
                        setActiveDay(day.day);
                      }}
                      className={cn(
                        "rounded-full border px-3 py-1 text-[11px] font-medium transition-colors",
                        !showAllDays && activeDay === day.day
                          ? "border-primary/40 bg-accent text-accent-foreground"
                          : "border-border text-muted-foreground hover:bg-muted hover:text-foreground",
                      )}
                    >
                      Day {day.day}
                    </button>
                  ))}
                </div>
              ) : null}

              {visibleDays.map((day) => (
                <DaySection
                  key={day.day}
                  day={day}
                  saving={savingItinerary}
                  onAddSpot={() => handleAddSpot(day.day)}
                  onEditSpot={(spotId) => handleEditSpot(day.day, spotId)}
                  onMoveSpot={(spotId, direction) =>
                    handleMoveSpot(day.day, spotId, direction)
                  }
                  onRemoveSpot={(spotId) => handleRemoveSpot(day.day, spotId)}
                />
              ))}

              <p className="px-1 text-[11px] leading-5 text-muted-foreground">
                行程由后端生成。「编辑行程」会提交完整行程（PATCH /api/trips），
                后端自动重算预算并重建地图；上移、下移、删除同样通过后端保存后刷新本页。
                {itinerary.updatedAt
                  ? ` 最近更新：${formatDateTime(itinerary.updatedAt)}。`
                  : null}
              </p>
            </div>
          )}
        </div>
      </PageBody>

      <TripManagerDialog
        open={tripManagerOpen}
        onClose={() => setTripManagerOpen(false)}
        trips={trips}
        onRefresh={onRefreshTrips}
        onOpenTrip={onOpenTrip}
        onDeleteTrip={onDeleteTrip}
        onGoChat={onGoChat}
      />

      <ItineraryEditDialog
        open={editorState !== null}
        itinerary={editorState?.itinerary ?? null}
        initialDay={editorState?.initialDay}
        initialSpotId={editorState?.initialSpotId}
        saving={savingItinerary}
        onClose={() => setEditorState(null)}
        onSave={onSaveItinerary}
      />
    </div>
  );
}
