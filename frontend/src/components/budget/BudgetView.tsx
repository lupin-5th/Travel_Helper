import { useMemo } from "react";
import type { BudgetBreakdown, ExportType, TripSession } from "@/types";
import { budgetCategoryLabel } from "@/lib/constants";
import { formatCurrency, formatDateTime } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { PageBody, PageHeader } from "@/components/layout/PageHeader";
import { EmptyState, SectionCard, StatTile } from "@/components/layout/primitives";
import { BudgetDonut } from "./BudgetDonut";
import type { DonutSegment } from "./BudgetDonut";
import {
  FileTextIcon,
  ImageIcon,
  MessageSquareIcon,
  WalletIcon,
} from "@/components/ui/icons";

const CATEGORY_COLORS: Record<string, string> = {
  tickets: "#3b82f6",
  hotel: "#8b5cf6",
  food: "#f59e0b",
  transport: "#10b981",
};

const FALLBACK_COLORS = ["#06b6d4", "#ec4899", "#84cc16", "#f97316", "#6366f1"];

function colorForCategory(category: string, index: number): string {
  return CATEGORY_COLORS[category] ?? FALLBACK_COLORS[index % FALLBACK_COLORS.length];
}

function percent(value: number, total: number): string {
  if (!Number.isFinite(value) || !Number.isFinite(total) || total <= 0) return "—";
  return `${((value / total) * 100).toFixed(1)}%`;
}

export interface BudgetViewProps {
  session: TripSession | null;
  onExport: (type: ExportType) => void;
  onGoChat: () => void;
}

/**
 * 预算页面：环形占比 + 分类明细 + 完整表格。
 * 所有数字来自后端结构化预算 JSON；后端未返回时展示空状态。
 */
export function BudgetView({ session, onExport, onGoChat }: BudgetViewProps) {
  const budget: BudgetBreakdown | null = session?.budget ?? null;
  const currency = budget?.currency || "CNY";

  const { segments, total, itemCount } = useMemo(() => {
    const items = budget?.items ?? [];
    const grouped = new Map<string, { label: string; amount: number }>();
    for (const item of items) {
      const label = item.label ?? budgetCategoryLabel(item.category);
      const existing = grouped.get(item.category);
      if (existing) {
        existing.amount += item.amount;
      } else {
        grouped.set(item.category, { label, amount: item.amount });
      }
    }

    const list = [...grouped.entries()]
      .map(([category, value], index) => ({
        key: category,
        label: value.label,
        value: value.amount,
        color: colorForCategory(category, index),
      }))
      .sort((a, b) => b.value - a.value);

    const sum = items.reduce((accumulator, item) => accumulator + item.amount, 0);
    return {
      segments: list as DonutSegment[],
      total: typeof budget?.total === "number" ? budget.total : sum,
      itemCount: items.length,
    };
  }, [budget]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        icon={<WalletIcon size={16} />}
        title="预算"
        description={
          session ? `当前行程：${session.title}` : "尚未选择行程"
        }
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => onExport("pdf")}
              disabled={!budget}
              title={budget ? "由后端生成 PDF" : "暂无预算数据可导出"}
            >
              <FileTextIcon size={13} />
              导出 PDF
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => onExport("image")}
              disabled={!budget}
              title={budget ? "由后端生成图片" : "暂无预算数据可导出"}
            >
              <ImageIcon size={13} />
              导出图片
            </Button>
          </>
        }
      />

      <PageBody>
        {!budget || budget.items.length === 0 ? (
          <EmptyState
            icon={<WalletIcon size={22} />}
            title="还没有预算数据"
            description="助手生成预算后，这里会展示门票、酒店、餐饮、交通的分类占比与明细。预算数字全部由后端返回。"
            action={
              <Button onClick={onGoChat}>
                <MessageSquareIcon size={14} />
                去对话生成预算
              </Button>
            }
          />
        ) : (
          <div className="space-y-5">
            <div className="grid gap-3 sm:grid-cols-3">
              <StatTile
                icon={<WalletIcon size={16} />}
                label="预算合计"
                value={formatCurrency(total, currency)}
                hint={budget.updatedAt ? `更新于 ${formatDateTime(budget.updatedAt)}` : currency}
              />
              <StatTile
                label="预算项"
                value={`${itemCount} 项`}
                hint={`${segments.length} 个分类`}
              />
              <StatTile
                label="最大支出分类"
                value={segments[0]?.label ?? "—"}
                hint={
                  segments[0]
                    ? `${formatCurrency(segments[0].value, currency)} · ${percent(
                        segments[0].value,
                        total,
                      )}`
                    : undefined
                }
              />
            </div>

            <div className="grid gap-4 lg:grid-cols-[minmax(0,340px)_minmax(0,1fr)]">
              <SectionCard
                title="分类占比"
                description="按后端返回的类别汇总"
                bodyClassName="flex flex-col items-center gap-4"
              >
                <BudgetDonut
                  segments={segments}
                  total={total}
                  centerLabel="合计"
                  centerValue={formatCurrency(total, currency)}
                />
                <ul className="w-full space-y-1.5">
                  {segments.map((segment) => (
                    <li
                      key={segment.key}
                      className="flex items-center gap-2 text-[11px]"
                    >
                      <span
                        className="h-2 w-2 shrink-0 rounded-full"
                        style={{ backgroundColor: segment.color }}
                      />
                      <span className="min-w-0 flex-1 truncate text-foreground/85">
                        {segment.label}
                      </span>
                      <span className="shrink-0 tabular-nums text-muted-foreground">
                        {percent(segment.value, total)}
                      </span>
                    </li>
                  ))}
                </ul>
              </SectionCard>

              <SectionCard title="分类明细" description="金额与占比">
                <ul className="space-y-3">
                  {segments.map((segment) => {
                    const ratio = total > 0 ? (segment.value / total) * 100 : 0;
                    return (
                      <li key={segment.key} className="space-y-1.5">
                        <div className="flex items-baseline justify-between gap-2 text-[11px]">
                          <span className="font-medium text-foreground">
                            {segment.label}
                          </span>
                          <span className="tabular-nums text-muted-foreground">
                            {formatCurrency(segment.value, currency)} ·{" "}
                            {percent(segment.value, total)}
                          </span>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                          <div
                            className="h-full rounded-full transition-[width] duration-500"
                            style={{
                              width: `${Math.max(0, Math.min(100, ratio))}%`,
                              backgroundColor: segment.color,
                            }}
                          />
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </SectionCard>
            </div>

            <SectionCard title="全部预算项" description="后端返回的原始明细">
              <div className="overflow-x-auto">
                <table className="w-full min-w-[520px] text-left text-[11px]">
                  <thead>
                    <tr className="border-b border-border text-[10px] uppercase tracking-wider text-muted-foreground">
                      <th className="py-2 pr-3 font-medium">类别</th>
                      <th className="px-3 py-2 font-medium">备注</th>
                      <th className="px-3 py-2 text-right font-medium">金额</th>
                      <th className="py-2 pl-3 text-right font-medium">占比</th>
                    </tr>
                  </thead>
                  <tbody>
                    {budget.items.map((item, index) => (
                      <tr
                        key={`${item.category}-${index}`}
                        className="border-b border-border/50 last:border-b-0"
                      >
                        <td className="py-2 pr-3 font-medium text-foreground">
                          <span className="flex items-center gap-1.5">
                            <span
                              className="h-1.5 w-1.5 shrink-0 rounded-full"
                              style={{
                                backgroundColor: colorForCategory(item.category, index),
                              }}
                            />
                            {item.label ?? budgetCategoryLabel(item.category)}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-muted-foreground">
                          {item.note ?? "—"}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums text-foreground">
                          {formatCurrency(item.amount, currency)}
                        </td>
                        <td className="py-2 pl-3 text-right tabular-nums text-muted-foreground">
                          {percent(item.amount, total)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr className="border-t border-border">
                      <td className="pt-2.5 pr-3 text-[11px] font-semibold text-foreground">
                        合计
                      </td>
                      <td className="px-3 pt-2.5" />
                      <td className="px-3 pt-2.5 text-right text-xs font-semibold tabular-nums text-foreground">
                        {formatCurrency(total, currency)}
                      </td>
                      <td className="pt-2.5 pl-3 text-right tabular-nums text-muted-foreground">
                        100%
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>
            </SectionCard>

            <p className="px-1 text-[11px] leading-5 text-muted-foreground">
              预算数字由后端计算并返回，前端不做任何估算或补全。导出文件同样由后端生成。
            </p>
          </div>
        )}
      </PageBody>
    </div>
  );
}
