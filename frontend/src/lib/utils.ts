/** 拼接 className，过滤空值。 */
export function cn(...classes: Array<string | false | null | undefined>): string {
  return classes.filter(Boolean).join(" ");
}

/** 生成稳定唯一 id（优先使用 crypto.randomUUID）。 */
export function uid(prefix = "id"): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return `${prefix}_${crypto.randomUUID()}`;
  }
  return `${prefix}_${Date.now().toString(36)}_${Math.random()
    .toString(36)
    .slice(2, 10)}`;
}

/** 从用户输入生成会话标题：取首行，最多 20 个字符。 */
export function deriveSessionTitle(text: string): string {
  const firstLine =
    text
      .trim()
      .split(/\r?\n/)
      .find((line) => line.trim().length > 0)
      ?.trim()
      .replace(/\s+/g, " ") ?? "";
  if (!firstLine) return "新行程";
  return firstLine.length > 20 ? `${firstLine.slice(0, 20)}…` : firstLine;
}

/** 格式化相对时间：刚刚 / N 分钟前 / N 小时前 / 昨天 / N 天前 / 日期。 */
export function formatRelativeTime(timestamp: number, now = Date.now()): string {
  const diff = Math.max(0, now - timestamp);
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;

  if (diff < minute) return "刚刚";
  if (diff < hour) return `${Math.floor(diff / minute)} 分钟前`;
  if (diff < day) return `${Math.floor(diff / hour)} 小时前`;
  if (diff < 2 * day) return "昨天";
  if (diff < 7 * day) return `${Math.floor(diff / day)} 天前`;

  const date = new Date(timestamp);
  const sameYear = date.getFullYear() === new Date(now).getFullYear();
  return sameYear
    ? `${date.getMonth() + 1} 月 ${date.getDate()} 日`
    : `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
}

/** 格式化具体时间：2026/12/08 14:25。 */
export function formatDateTime(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const date = typeof value === "number" ? new Date(value) : new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(
    date.getDate(),
  )} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** 金额格式化：后端 currency 缺省 CNY。 */
export function formatCurrency(amount: number, currency = "CNY"): string {
  if (!Number.isFinite(amount)) return "—";
  try {
    return new Intl.NumberFormat("zh-CN", {
      style: "currency",
      currency: currency || "CNY",
      maximumFractionDigits: 2,
    }).format(amount);
  } catch {
    return `¥${amount.toLocaleString("zh-CN")}`;
  }
}

/** 是否是合法的 http(s) URL。 */
export function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:";
  } catch {
    return false;
  }
}

/** 把未知异常转成可展示的中文消息。 */
export function toErrorMessage(error: unknown, fallback = "请求失败，请稍后重试"): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === "string" && error.trim()) return error;
  return fallback;
}

/** 限制文本长度，用于日志 / 错误摘要。 */
export function truncateText(text: string, maxLength = 200): string {
  if (text.length <= maxLength) return text;
  return `${text.slice(0, maxLength)}…`;
}

/** 会话工具：按 updatedAt 倒序。 */
export function sortSessions<T extends { updatedAt: number }>(sessions: T[]): T[] {
  return [...sessions].sort((a, b) => b.updatedAt - a.updatedAt);
}
