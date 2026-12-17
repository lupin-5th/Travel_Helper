export interface DonutSegment {
  key: string;
  label: string;
  value: number;
  color: string;
}

export interface BudgetDonutProps {
  segments: DonutSegment[];
  total: number;
  centerLabel: string;
  centerValue: string;
}

const SIZE = 168;
const CENTER = SIZE / 2;
const RADIUS = 64;
const STROKE = 16;

/** 纯 SVG 环形图：数据完全来自后端预算 JSON，不依赖图表库。 */
export function BudgetDonut({
  segments,
  total,
  centerLabel,
  centerValue,
}: BudgetDonutProps) {
  const circumference = 2 * Math.PI * RADIUS;
  let offset = 0;
  const safeTotal = total > 0 ? total : 0;

  return (
    <svg
      width={SIZE}
      height={SIZE}
      viewBox={`0 0 ${SIZE} ${SIZE}`}
      role="img"
      aria-label={`${centerLabel} ${centerValue}`}
      className="shrink-0"
    >
      <circle
        cx={CENTER}
        cy={CENTER}
        r={RADIUS}
        fill="none"
        stroke="var(--muted)"
        strokeWidth={STROKE}
      />
      {safeTotal > 0
        ? segments.map((segment) => {
            const length = (segment.value / safeTotal) * circumference;
            const element = (
              <circle
                key={segment.key}
                cx={CENTER}
                cy={CENTER}
                r={RADIUS}
                fill="none"
                stroke={segment.color}
                strokeWidth={STROKE}
                strokeDasharray={`${length} ${Math.max(
                  0,
                  circumference - length,
                )}`}
                strokeDashoffset={-offset}
                transform={`rotate(-90 ${CENTER} ${CENTER})`}
              />
            );
            offset += length;
            return element;
          })
        : null}
      <text
        x={CENTER}
        y={CENTER - 8}
        textAnchor="middle"
        className="fill-muted-foreground text-[10px]"
      >
        {centerLabel}
      </text>
      <text
        x={CENTER}
        y={CENTER + 12}
        textAnchor="middle"
        className="fill-foreground text-[15px] font-semibold"
      >
        {centerValue}
      </text>
    </svg>
  );
}
