import type { ExportType, TripSession } from "@/types";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import {
  ChevronRightIcon,
  DownloadIcon,
  MapIcon,
  PencilIcon,
  WalletIcon,
} from "@/components/ui/icons";
import { MapPreview } from "./MapPreview";
import { BudgetCard } from "./BudgetCard";
import { ExportBar } from "./ExportBar";

export interface TripPanelProps {
  activeSession: TripSession | null;
  amapKey: string;
  resolvedTheme: "light" | "dark";
  /** 跳转到行程页（完整编辑在行程页的编辑器中完成） */
  onOpenItinerary: () => void;
  onExport: (type: ExportType) => Promise<void>;
  onClose: () => void;
}

function SectionHeader({
  icon,
  title,
  description,
}: {
  icon: ReactNode;
  title: string;
  description: string;
}) {
  return (
    <div className="mb-2 flex items-start gap-2">
      <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
        {icon}
      </span>
      <div className="min-w-0">
        <p className="text-[11px] font-semibold text-foreground">{title}</p>
        <p className="text-[10px] leading-4 text-muted-foreground">{description}</p>
      </div>
    </div>
  );
}

/**
 * 右侧行程辅助面板（可收起）：
 * - 地图预览（高德 JS API，由后端点位 / GeoJSON 驱动）
 * - 预算明细（后端结构化 JSON）
 * - 导出（后端生成）
 * - 编辑行程入口：跳转到行程页，在完整编辑器里修改
 */
export function TripPanel({
  activeSession,
  amapKey,
  resolvedTheme,
  onOpenItinerary,
  onExport,
  onClose,
}: TripPanelProps) {
  return (
    <aside className="flex h-full w-full flex-col border-l border-border bg-sidebar">
      <header className="flex h-14 shrink-0 items-center gap-1 border-b border-border/70 px-3">
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-foreground">行程辅助</p>
          <p className="truncate text-[10px] text-muted-foreground">
            {activeSession ? activeSession.title : "尚未选择行程"}
          </p>
        </div>
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onOpenItinerary}
          aria-label="打开行程页"
          title="打开行程页编辑行程"
        >
          <PencilIcon size={15} />
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={onClose}
          aria-label="收起行程辅助面板"
          title="收起面板"
        >
          <ChevronRightIcon size={16} />
        </Button>
      </header>

      <div className="scrollbar-thin min-h-0 flex-1 space-y-5 overflow-y-auto p-3">
        <section>
          <SectionHeader
            icon={<MapIcon size={13} />}
            title="地图预览"
            description="高德 JS API · 后端返回点位与路线"
          />
          <MapPreview
            mapData={activeSession?.mapData ?? null}
            amapKey={amapKey}
            resolvedTheme={resolvedTheme}
          />
        </section>

        <section>
          <SectionHeader
            icon={<WalletIcon size={13} />}
            title="预算明细"
            description="门票 / 酒店 / 餐饮 / 交通"
          />
          <BudgetCard budget={activeSession?.budget ?? null} />
        </section>

        <section>
          <SectionHeader
            icon={<DownloadIcon size={13} />}
            title="导出行程"
            description="PDF / 图片由后端生成"
          />
          <ExportBar onExport={onExport} disabled={!activeSession} />
        </section>

        <section className="rounded-xl border border-dashed border-border p-3">
          <div className="flex items-start gap-2">
            <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
              <PencilIcon size={12} />
            </span>
            <div className="min-w-0">
              <p className="text-[11px] font-semibold text-foreground">编辑行程</p>
              <p className="mt-0.5 text-[10px] leading-4 text-muted-foreground">
                在行程页打开完整编辑器，可增删景点、调整顺序、修改时间与花费；保存后由后端重算预算并重建地图。
              </p>
            </div>
          </div>
          <Button
            variant="outline"
            size="sm"
            className="mt-2.5 w-full"
            onClick={onOpenItinerary}
          >
            <PencilIcon size={13} />
            打开行程页
          </Button>
        </section>
      </div>

      <div className="shrink-0 border-t border-border/70 px-3 py-2 text-[9px] leading-4 text-muted-foreground/70">
        地图、预算与路线均来自后端返回，等待数据后自动展示。
      </div>
    </aside>
  );
}
