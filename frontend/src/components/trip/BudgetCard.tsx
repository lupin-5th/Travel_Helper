import type { BudgetBreakdown } from "@/types";
import { budgetCategoryLabel } from "@/lib/constants";
import { formatCurrency, formatDateTime } from "@/lib/utils";
import { WalletIcon } from "@/components/ui/icons";

const CATEGORY_DOT_CLASSES: Record<string, string> = {
  tickets: "bg-blue-500",
  hotel: "bg-violet-500",
  food: "bg-amber-500",
  transport: "bg-emerald-500",
};

/** 预算明细卡片：完全由后端结构化 JSON 驱动。 */
export function BudgetCard({ budget }: { budget: BudgetBreakdown | null }) {
  if (!budget || budget.items.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border bg-muted/25 px-4 py-7 text-center">
        <span className="flex h-9 w-9 items-center justify-center rounded-full bg-card text-muted-foreground shadow-sm">
          <WalletIcon size={16} />
        </span>
        <p className="text-[11px] font-medium text-foreground/80">暂无预算数据</p>
        <p className="max-w-[240px] text-[10px] leading-4 text-muted-foreground">
          等待后端返回结构化预算 JSON：门票、酒店、餐饮、交通。
        </p>
      </div>
    );
  }

  const currency = budget.currency || "CNY";
  const derivedTotal = budget.items.reduce((sum, item) => sum + item.amount, 0);
  const total = typeof budget.total === "number" ? budget.total : derivedTotal;

  return (
    <div className="overflow-hidden rounded-xl border border-border bg-card">
      <div className="flex items-baseline justify-between gap-2 border-b border-border/70 px-3 py-2.5">
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
          合计
        </span>
        <span className="text-base font-semibold tabular-nums text-foreground">
          {formatCurrency(total, currency)}
        </span>
      </div>

      <table className="w-full text-left text-[11px]">
        <tbody>
          {budget.items.map((item, index) => (
            <tr
              key={`${item.category}-${index}`}
              className="border-b border-border/50 last:border-b-0"
            >
              <td className="py-2 pl-3 pr-1">
                <span className="flex items-center gap-1.5">
                  <span
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                      CATEGORY_DOT_CLASSES[item.category] ?? "bg-muted-foreground"
                    }`}
                  />
                  <span className="font-medium text-foreground">
                    {item.label ?? budgetCategoryLabel(item.category)}
                  </span>
                </span>
                {item.note ? (
                  <p className="mt-0.5 pl-3 text-[10px] leading-4 text-muted-foreground">
                    {item.note}
                  </p>
                ) : null}
              </td>
              <td className="py-2 pr-3 text-right align-top tabular-nums text-foreground">
                {formatCurrency(item.amount, currency)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="flex items-center justify-between border-t border-border/70 bg-muted/30 px-3 py-1.5 text-[9px] text-muted-foreground">
        <span>{budget.items.length} 个预算项</span>
        <span>
          {budget.updatedAt ? `更新于 ${formatDateTime(budget.updatedAt)}` : currency}
        </span>
      </div>
    </div>
  );
}
