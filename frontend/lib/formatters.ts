export function fmt(n: number | null | undefined): string {
  if (n == null) return "N/A";
  // From 999,950 on, thousands would round to "1000K".
  if (n >= 999_950) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1).replace(/\.0$/, "")}K`;
  return String(n);
}
