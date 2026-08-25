/** 格式化大数字（1.2K / 1.34M），App 与欢迎页共用 */
export function formatNum(n: number, digits = 1): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(digits)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(digits)}K`;
  return String(n);
}
