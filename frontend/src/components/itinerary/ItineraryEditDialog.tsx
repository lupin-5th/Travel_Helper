import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { Itinerary, ItineraryDay, ItinerarySpot } from "@/types";
import { cn, uid } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input, Label } from "@/components/ui/input";
import {
  AlertCircleIcon,
  ArrowDownIcon,
  ArrowUpIcon,
  CheckIcon,
  PlusIcon,
  SpinnerIcon,
  TrashIcon,
} from "@/components/ui/icons";

/** 景点类别下拉选项（与行程页徽标文案保持一致）。 */
const SPOT_CATEGORY_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "sight", label: "景点" },
  { value: "food", label: "餐饮" },
  { value: "transport", label: "交通" },
  { value: "hotel", label: "住宿" },
  { value: "activity", label: "体验" },
];

const TIME_PATTERN = /^([01]\d|2[0-3]):[0-5]\d$/;

const SELECT_CLASS =
  "h-8 shrink-0 rounded-lg border border-border bg-background px-2 text-xs text-foreground transition-colors focus:border-primary/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-ring/35 disabled:cursor-not-allowed disabled:opacity-60";

/* ------------------------------------------------------------------ */
/* 草稿结构：所有可编辑字段先按字符串保存，保存时再转成后端结构          */
/* ------------------------------------------------------------------ */

interface DraftSpot {
  id: string;
  name: string;
  startTime: string;
  endTime: string;
  category: string;
  address: string;
  cost: string;
  notes: string;
  /** 后端可能给过坐标：原样保留，避免编辑后丢失 */
  lng?: number;
  lat?: number;
}

interface DraftDay {
  day: number;
  title: string;
  date: string;
  /** 摘要不在编辑器里修改，但保存时原样保留 */
  summary: string;
  spots: DraftSpot[];
}

interface DraftItinerary {
  destination: string;
  startDate: string;
  endDate: string;
  days: DraftDay[];
}

function createEmptySpot(): DraftSpot {
  // 名称为空，由 validateDraft 强制用户填写真实景点名（不预填占位内容，避免误保存成假数据）
  return {
    id: uid("spot"),
    name: "",
    startTime: "",
    endTime: "",
    category: "",
    address: "",
    cost: "",
    notes: "",
  };
}

function createEmptyDay(day: number): DraftDay {
  return { day, title: "", date: "", summary: "", spots: [] };
}

function spotToDraft(spot: ItinerarySpot): DraftSpot {
  return {
    id: spot.id || uid("spot"),
    name: spot.name,
    startTime: spot.startTime ?? "",
    endTime: spot.endTime ?? "",
    category: spot.category ?? "",
    address: spot.address ?? "",
    cost:
      typeof spot.cost === "number" && Number.isFinite(spot.cost)
        ? String(spot.cost)
        : "",
    notes: spot.notes ?? "",
    lng: spot.lng,
    lat: spot.lat,
  };
}

function createDraft(itinerary: Itinerary | null): DraftItinerary {
  if (!itinerary || itinerary.days.length === 0) {
    return {
      destination: itinerary?.destination ?? "",
      startDate: itinerary?.startDate ?? "",
      endDate: itinerary?.endDate ?? "",
      days: [createEmptyDay(1)],
    };
  }
  return {
    destination: itinerary.destination ?? "",
    startDate: itinerary.startDate ?? "",
    endDate: itinerary.endDate ?? "",
    days: itinerary.days.map((day, index) => ({
      day: Number.isFinite(day.day) ? day.day : index + 1,
      title: day.title ?? "",
      date: day.date ?? "",
      summary: day.summary ?? "",
      spots: day.spots.map(spotToDraft),
    })),
  };
}

/** 草稿 → 后端 Itinerary：保留 id / day，省略空字符串字段。 */
function toItinerary(draft: DraftItinerary): Itinerary {
  const days: ItineraryDay[] = draft.days.map((day) => {
    const spots: ItinerarySpot[] = day.spots.map((spot) => {
      const next: ItinerarySpot = {
        id: spot.id,
        name: spot.name.trim(),
        day: day.day,
      };
      const startTime = spot.startTime.trim();
      if (startTime) next.startTime = startTime;
      const endTime = spot.endTime.trim();
      if (endTime) next.endTime = endTime;
      const category = spot.category.trim();
      if (category) next.category = category;
      const address = spot.address.trim();
      if (address) next.address = address;
      const costText = spot.cost.trim();
      if (costText) {
        const cost = Number(costText);
        if (Number.isFinite(cost)) next.cost = cost;
      }
      const notes = spot.notes.trim();
      if (notes) next.notes = notes;
      if (typeof spot.lng === "number" && Number.isFinite(spot.lng)) {
        next.lng = spot.lng;
      }
      if (typeof spot.lat === "number" && Number.isFinite(spot.lat)) {
        next.lat = spot.lat;
      }
      return next;
    });

    const nextDay: ItineraryDay = { day: day.day, spots };
    const title = day.title.trim();
    if (title) nextDay.title = title;
    const date = day.date.trim();
    if (date) nextDay.date = date;
    const summary = day.summary.trim();
    if (summary) nextDay.summary = summary;
    return nextDay;
  });

  const itinerary: Itinerary = { days };
  const destination = draft.destination.trim();
  if (destination) itinerary.destination = destination;
  const startDate = draft.startDate.trim();
  if (startDate) itinerary.startDate = startDate;
  const endDate = draft.endDate.trim();
  if (endDate) itinerary.endDate = endDate;
  return itinerary;
}

interface DraftValidation {
  fields: Record<string, string>;
  form: string | null;
}

/** 本地校验：至少一天、至少一个景点名称非空、时间格式 HH:MM。 */
function validateDraft(draft: DraftItinerary): DraftValidation {
  const fields: Record<string, string> = {};
  let form: string | null = null;
  if (draft.days.length === 0) form = "至少需要一天行程";

  const totalSpots = draft.days.reduce((sum, day) => sum + day.spots.length, 0);
  if (totalSpots === 0) form = "请至少添加一个景点";

  for (const [dayIndex, day] of draft.days.entries()) {
    for (const [spotIndex, spot] of day.spots.entries()) {
      const prefix = `${dayIndex}.${spotIndex}`;
      if (!spot.name.trim()) {
        fields[`${prefix}.name`] = "请填写景点名称";
      }
      const startTime = spot.startTime.trim();
      if (startTime && !TIME_PATTERN.test(startTime)) {
        fields[`${prefix}.startTime`] = "时间格式需为 HH:MM";
      }
      const endTime = spot.endTime.trim();
      if (endTime && !TIME_PATTERN.test(endTime)) {
        fields[`${prefix}.endTime`] = "时间格式需为 HH:MM";
      }
      const costText = spot.cost.trim();
      if (costText && (!Number.isFinite(Number(costText)) || Number(costText) < 0)) {
        fields[`${prefix}.cost`] = "请输入 ≥ 0 的数字";
      }
    }
  }

  const hasNamedSpot = draft.days.some((day) =>
    day.spots.some((spot) => spot.name.trim().length > 0),
  );
  if (!form && !hasNamedSpot) form = "至少填写一个景点名称";

  return { fields, form };
}

/* ------------------------------------------------------------------ */
/* 小组件                                                              */
/* ------------------------------------------------------------------ */

function FieldMessage({ error }: { error?: string }) {
  if (!error) return null;
  return <p className="mt-1 text-[11px] leading-4 text-destructive">{error}</p>;
}

function SmallIconButton({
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
        "flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-35",
        danger && "hover:bg-destructive/10 hover:text-destructive",
      )}
    >
      {children}
    </button>
  );
}

/* ------------------------------------------------------------------ */
/* 编辑器                                                              */
/* ------------------------------------------------------------------ */

export interface ItineraryEditDialogProps {
  open: boolean;
  /** 打开时用于初始化草稿的行程；null 表示新建空白草稿 */
  itinerary: Itinerary | null;
  /** 打开后定位到第几天 */
  initialDay?: number;
  /** 打开后定位并高亮某个景点 */
  initialSpotId?: string;
  saving: boolean;
  onClose: () => void;
  /** 保存完整行程；成功返回 true 才会关闭弹窗 */
  onSave: (itinerary: Itinerary) => Promise<boolean>;
}

/**
 * 完整行程编辑器：
 * - 行程级：目的地 / 起止日期；
 * - 每天：标题 / 日期 + 景点列表（名称 / 时间 / 类别 / 地址 / 花费 / 备注）；
 * - 景点支持上移 / 下移 / 删除，每天可「添加景点」，可「添加一天」；
 * - 保存前本地校验，保存中禁用按钮，失败保留弹窗并展示错误。
 */
export function ItineraryEditDialog({
  open,
  itinerary,
  initialDay,
  initialSpotId,
  saving,
  onClose,
  onSave,
}: ItineraryEditDialogProps) {
  const [draft, setDraft] = useState<DraftItinerary>(() =>
    createDraft(itinerary),
  );
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [highlightSpotId, setHighlightSpotId] = useState<string | null>(
    initialSpotId ?? null,
  );
  const bodyRef = useRef<HTMLFieldSetElement>(null);

  // 打开时从 props 初始化草稿（不直接修改 props 对象）
  useEffect(() => {
    if (!open) return;
    setDraft(createDraft(itinerary));
    setErrors({});
    setFormError(null);
    setHighlightSpotId(initialSpotId ?? null);
  }, [open, itinerary, initialSpotId]);

  // 打开后定位到目标景点（编辑）或目标天（新增）
  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => {
      const container = bodyRef.current;
      if (!container) return;
      if (highlightSpotId) {
        const target = container.querySelector<HTMLElement>(
          `[data-spot-id="${highlightSpotId}"]`,
        );
        target?.scrollIntoView({ block: "center", behavior: "smooth" });
        return;
      }
      if (initialDay !== undefined) {
        const target = container.querySelector<HTMLElement>(
          `[data-day="${initialDay}"]`,
        );
        target?.scrollIntoView({ block: "start", behavior: "smooth" });
      }
    }, 120);
    return () => window.clearTimeout(timer);
  }, [open, highlightSpotId, initialDay]);

  const totalSpots = useMemo(
    () => draft.days.reduce((sum, day) => sum + day.spots.length, 0),
    [draft.days],
  );

  const clearFieldError = (key: string) => {
    setErrors((previous) => {
      if (!(key in previous)) return previous;
      const next = { ...previous };
      delete next[key];
      return next;
    });
  };

  const updateSpot = (
    dayIndex: number,
    spotIndex: number,
    patch: Partial<DraftSpot>,
  ) => {
    setDraft((previous) => ({
      ...previous,
      days: previous.days.map((day, index) => {
        if (index !== dayIndex) return day;
        return {
          ...day,
          spots: day.spots.map((spot, spotIdx) =>
            spotIdx === spotIndex ? { ...spot, ...patch } : spot,
          ),
        };
      }),
    }));
  };

  const updateDay = (
    dayIndex: number,
    patch: Partial<Pick<DraftDay, "title" | "date">>,
  ) => {
    setDraft((previous) => ({
      ...previous,
      days: previous.days.map((day, index) =>
        index === dayIndex ? { ...day, ...patch } : day,
      ),
    }));
  };

  const addSpot = (dayIndex: number) => {
    const spot = createEmptySpot();
    setHighlightSpotId(spot.id);
    setDraft((previous) => ({
      ...previous,
      days: previous.days.map((day, index) =>
        index === dayIndex
          ? { ...day, spots: [...day.spots, spot] }
          : day,
      ),
    }));
  };

  const removeSpot = (dayIndex: number, spotIndex: number) => {
    setDraft((previous) => ({
      ...previous,
      days: previous.days.map((day, index) =>
        index === dayIndex
          ? { ...day, spots: day.spots.filter((_, idx) => idx !== spotIndex) }
          : day,
      ),
    }));
  };

  const moveSpot = (
    dayIndex: number,
    spotIndex: number,
    direction: "up" | "down",
  ) => {
    setDraft((previous) => ({
      ...previous,
      days: previous.days.map((day, index) => {
        if (index !== dayIndex) return day;
        const target = direction === "up" ? spotIndex - 1 : spotIndex + 1;
        if (target < 0 || target >= day.spots.length) return day;
        const spots = [...day.spots];
        const [current] = spots.splice(spotIndex, 1);
        spots.splice(target, 0, current);
        return { ...day, spots };
      }),
    }));
  };

  const addDay = () => {
    setDraft((previous) => ({
      ...previous,
      days: [...previous.days, createEmptyDay(previous.days.length + 1)],
    }));
  };

  const removeDay = (dayIndex: number) => {
    setDraft((previous) => {
      if (previous.days.length <= 1) return previous;
      return {
        ...previous,
        days: previous.days
          .filter((_, index) => index !== dayIndex)
          .map((day, index) => ({ ...day, day: index + 1 })),
      };
    });
    setErrors({});
    setFormError(null);
  };

  const handleSave = async () => {
    if (saving) return;
    const result = validateDraft(draft);
    setErrors(result.fields);
    const fieldCount = Object.keys(result.fields).length;
    if (result.form || fieldCount > 0) {
      setFormError(
        result.form ?? `有 ${fieldCount} 个字段需要修正后再保存`,
      );
      return;
    }
    setFormError(null);
    try {
      const ok = await onSave(toItinerary(draft));
      if (ok) {
        onClose();
      } else {
        setFormError("保存失败，请查看页面顶部提示后重试。");
      }
    } catch (error) {
      setFormError(
        error instanceof Error && error.message
          ? error.message
          : "保存失败，请稍后重试",
      );
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !saving) onClose();
      }}
      title="编辑行程"
      description="保存后由后端校验并自动重算预算、重建地图"
      size="2xl"
      closeOnBackdrop={!saving}
      footer={
        <>
          <Button variant="ghost" size="sm" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button size="sm" onClick={() => void handleSave()} disabled={saving}>
            {saving ? <SpinnerIcon size={13} /> : <CheckIcon size={13} />}
            {saving ? "保存中…" : "保存"}
          </Button>
        </>
      }
    >
      {/* 注意：滚动容器自己带 max-height。不要用「父容器 max-h + 子项 flex-1」——
          父容器高度不确定时 flex 子项不会收缩，滚轮/滚动条都会失效（本次 bug 的根因）。 */}
      <fieldset
        ref={bodyRef}
        disabled={saving}
        className="scrollbar-thin max-h-[calc(100dvh-12rem)] space-y-3 overflow-y-auto overscroll-contain border-0 p-0 pr-0.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-[11px] text-muted-foreground">
            共 {draft.days.length} 天 · {totalSpots} 个安排
          </p>
          <div className="flex items-center gap-1.5">
            <Button
              variant="ghost"
              size="sm"
              onClick={onClose}
              disabled={saving}
            >
              取消
            </Button>
            <Button size="sm" onClick={() => void handleSave()} disabled={saving}>
              {saving ? <SpinnerIcon size={12} /> : <CheckIcon size={12} />}
              {saving ? "保存中…" : "保存"}
            </Button>
          </div>
        </div>

        <section className="rounded-xl border border-border bg-card p-3">
            <h3 className="text-xs font-semibold text-foreground">行程信息</h3>
            <div className="mt-2 grid gap-2.5 sm:grid-cols-3">
              <div className="space-y-1.5">
                <Label htmlFor="itinerary-edit-destination">目的地（城市）</Label>
                <Input
                  id="itinerary-edit-destination"
                  value={draft.destination}
                  placeholder="例如：杭州"
                  onChange={(event) => {
                    const destination = event.target.value;
                    setDraft((previous) => ({ ...previous, destination }));
                  }}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="itinerary-edit-start">开始日期</Label>
                <Input
                  id="itinerary-edit-start"
                  value={draft.startDate}
                  placeholder="YYYY-MM-DD"
                  spellCheck={false}
                  className="font-mono text-[12px]"
                  onChange={(event) => {
                    const startDate = event.target.value;
                    setDraft((previous) => ({ ...previous, startDate }));
                  }}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="itinerary-edit-end">结束日期</Label>
                <Input
                  id="itinerary-edit-end"
                  value={draft.endDate}
                  placeholder="YYYY-MM-DD"
                  spellCheck={false}
                  className="font-mono text-[12px]"
                  onChange={(event) => {
                    const endDate = event.target.value;
                    setDraft((previous) => ({ ...previous, endDate }));
                  }}
                />
              </div>
            </div>
          </section>

          {draft.days.map((day, dayIndex) => (
            <section
              key={`day-${dayIndex}`}
              data-day={day.day}
              className="rounded-xl border border-border bg-card"
            >
              <header className="flex flex-wrap items-center gap-2 border-b border-border/60 px-3 py-2">
                <span className="flex h-6 min-w-6 items-center justify-center rounded-md bg-accent px-1.5 text-[10px] font-semibold text-accent-foreground">
                  D{day.day}
                </span>
                <Input
                  value={day.title}
                  placeholder="当天主题（可选）"
                  aria-label={`第 ${day.day} 天主题`}
                  className="h-8 min-w-0 flex-1 text-xs sm:max-w-[240px]"
                  onChange={(event) => updateDay(dayIndex, { title: event.target.value })}
                />
                <Input
                  value={day.date}
                  placeholder="YYYY-MM-DD"
                  aria-label={`第 ${day.day} 天日期`}
                  spellCheck={false}
                  className="h-8 w-[132px] font-mono text-xs"
                  onChange={(event) => updateDay(dayIndex, { date: event.target.value })}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  className="ml-auto"
                  onClick={() => removeDay(dayIndex)}
                  disabled={draft.days.length <= 1}
                  title={
                    draft.days.length <= 1
                      ? "至少需要保留一天"
                      : "删除这一天及其全部景点"
                  }
                >
                  <TrashIcon size={12} />
                  删除当天
                </Button>
              </header>

              <div className="space-y-2.5 p-3">
                {day.spots.length === 0 ? (
                  <p className="rounded-lg border border-dashed border-border px-3 py-4 text-center text-[11px] text-muted-foreground">
                    这一天还没有安排，点击下方「添加景点」。
                  </p>
                ) : null}

                {day.spots.map((spot, spotIndex) => {
                  const nameKey = `${dayIndex}.${spotIndex}.name`;
                  const startKey = `${dayIndex}.${spotIndex}.startTime`;
                  const endKey = `${dayIndex}.${spotIndex}.endTime`;
                  const costKey = `${dayIndex}.${spotIndex}.cost`;
                  const highlighted = spot.id === highlightSpotId;
                  const knownCategory = SPOT_CATEGORY_OPTIONS.some(
                    (item) => item.value === spot.category,
                  );
                  const nameId = `spot-${spot.id}-name`;
                  const startId = `spot-${spot.id}-start`;
                  const endId = `spot-${spot.id}-end`;
                  const costId = `spot-${spot.id}-cost`;
                  const addressId = `spot-${spot.id}-address`;
                  const notesId = `spot-${spot.id}-notes`;

                  return (
                    <div
                      key={spot.id}
                      data-spot-id={spot.id}
                      className={cn(
                        "rounded-lg border bg-background/60 p-2.5 transition-colors",
                        highlighted
                          ? "border-primary/50 ring-2 ring-primary/15"
                          : "border-border",
                      )}
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] tabular-nums text-muted-foreground">
                          {spotIndex + 1}
                        </span>
                        <Input
                          id={nameId}
                          value={spot.name}
                          placeholder="景点 / 餐饮 / 交通名称（必填）"
                          invalid={Boolean(errors[nameKey])}
                          aria-label={`第 ${day.day} 天第 ${spotIndex + 1} 个安排名称`}
                          className="h-8 min-w-[140px] flex-1 text-xs"
                          onChange={(event) => {
                            updateSpot(dayIndex, spotIndex, {
                              name: event.target.value,
                            });
                            clearFieldError(nameKey);
                          }}
                        />
                        <select
                          value={spot.category}
                          aria-label="类别"
                          className={SELECT_CLASS}
                          onChange={(event) =>
                            updateSpot(dayIndex, spotIndex, {
                              category: event.target.value,
                            })
                          }
                        >
                          <option value="">未设置类别</option>
                          {SPOT_CATEGORY_OPTIONS.map((item) => (
                            <option key={item.value} value={item.value}>
                              {item.label}
                            </option>
                          ))}
                          {!knownCategory && spot.category ? (
                            <option value={spot.category}>{spot.category}</option>
                          ) : null}
                        </select>
                        <div className="flex items-center gap-0.5">
                          <SmallIconButton
                            label="上移"
                            disabled={spotIndex === 0}
                            onClick={() => moveSpot(dayIndex, spotIndex, "up")}
                          >
                            <ArrowUpIcon size={13} />
                          </SmallIconButton>
                          <SmallIconButton
                            label="下移"
                            disabled={spotIndex === day.spots.length - 1}
                            onClick={() => moveSpot(dayIndex, spotIndex, "down")}
                          >
                            <ArrowDownIcon size={13} />
                          </SmallIconButton>
                          <SmallIconButton
                            label="删除景点"
                            danger
                            onClick={() => removeSpot(dayIndex, spotIndex)}
                          >
                            <TrashIcon size={13} />
                          </SmallIconButton>
                        </div>
                      </div>
                      <FieldMessage error={errors[nameKey]} />

                      <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
                        <div className="space-y-1">
                          <Label htmlFor={startId}>开始时间</Label>
                          <Input
                            id={startId}
                            value={spot.startTime}
                            placeholder="HH:MM"
                            spellCheck={false}
                            invalid={Boolean(errors[startKey])}
                            className="h-8 font-mono text-xs"
                            onChange={(event) => {
                              updateSpot(dayIndex, spotIndex, {
                                startTime: event.target.value,
                              });
                              clearFieldError(startKey);
                            }}
                          />
                          <FieldMessage error={errors[startKey]} />
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor={endId}>结束时间</Label>
                          <Input
                            id={endId}
                            value={spot.endTime}
                            placeholder="HH:MM"
                            spellCheck={false}
                            invalid={Boolean(errors[endKey])}
                            className="h-8 font-mono text-xs"
                            onChange={(event) => {
                              updateSpot(dayIndex, spotIndex, {
                                endTime: event.target.value,
                              });
                              clearFieldError(endKey);
                            }}
                          />
                          <FieldMessage error={errors[endKey]} />
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor={costId}>花费（元）</Label>
                          <Input
                            id={costId}
                            type="number"
                            min={0}
                            step={1}
                            value={spot.cost}
                            placeholder="0"
                            invalid={Boolean(errors[costKey])}
                            className="h-8 text-xs tabular-nums"
                            onChange={(event) => {
                              updateSpot(dayIndex, spotIndex, {
                                cost: event.target.value,
                              });
                              clearFieldError(costKey);
                            }}
                          />
                          <FieldMessage error={errors[costKey]} />
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor={addressId}>地址</Label>
                          <Input
                            id={addressId}
                            value={spot.address}
                            placeholder="可选"
                            className="h-8 text-xs"
                            onChange={(event) =>
                              updateSpot(dayIndex, spotIndex, {
                                address: event.target.value,
                              })
                            }
                          />
                        </div>
                      </div>

                      <div className="mt-2 space-y-1">
                        <Label htmlFor={notesId}>备注</Label>
                        <Input
                          id={notesId}
                          value={spot.notes}
                          placeholder="可选：开放时间 / 预约 / 注意事项"
                          className="h-8 text-xs"
                          onChange={(event) =>
                            updateSpot(dayIndex, spotIndex, {
                              notes: event.target.value,
                            })
                          }
                        />
                      </div>
                    </div>
                  );
                })}

                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => addSpot(dayIndex)}
                  disabled={saving}
                >
                  <PlusIcon size={12} />
                  添加景点
                </Button>
              </div>
            </section>
          ))}

          <Button
            variant="outline"
            size="sm"
            onClick={addDay}
            disabled={saving}
          >
            <PlusIcon size={12} />
            添加一天
          </Button>
        {formError ? (
          <p className="flex items-start gap-1.5 rounded-lg border border-destructive/25 bg-destructive/5 px-3 py-2 text-[11px] leading-5 text-destructive">
            <AlertCircleIcon size={13} className="mt-0.5 shrink-0" />
            <span className="min-w-0 flex-1 break-words">{formError}</span>
          </p>
        ) : null}
      </fieldset>
    </Dialog>
  );
}
