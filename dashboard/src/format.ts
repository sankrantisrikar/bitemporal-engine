const DAY_MS = 86_400_000;

export const whole = new Intl.NumberFormat("en-US");
export const pct = (rate: number | null | undefined) =>
  rate === null || rate === undefined ? "none yet" : `${(rate * 100).toFixed(1)}%`;
export const signed = (n: number) => (n > 0 ? `+${whole.format(n)}` : whole.format(n));
export const megabytes = (bytes: number) => `${(bytes / 1_048_576).toFixed(1)} MB`;
export const plural = (n: number, noun: string) => `${whole.format(n)} ${noun}${n === 1 ? "" : "s"}`;

export const compactMoney = (cents: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(cents / 100);
export const money = (cents: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(cents / 100);

export function seconds(value: number): string {
  if (value < 0.001) return `${(value * 1e6).toFixed(0)} µs`;
  if (value < 1) return `${(value * 1e3).toFixed(1)} ms`;
  return `${value.toFixed(1)} s`;
}

export function isoDay(epoch: string, day: number): string {
  return new Date(Date.parse(epoch) + day * DAY_MS).toISOString().slice(0, 10);
}
export function endOfDay(epoch: string, day: number): string {
  return new Date(Date.parse(epoch) + (day + 1) * DAY_MS - 1).toISOString();
}
export function dayOf(epoch: string, when: string): number {
  return Math.floor((Date.parse(when) - Date.parse(epoch)) / DAY_MS);
}

const date = (options: Intl.DateTimeFormatOptions) => (iso: string) =>
  new Date(iso).toLocaleDateString("en-US", { timeZone: "UTC", ...options });
export const longDate = date({ year: "numeric", month: "short", day: "numeric" });
export const monthName = (month: string) =>
  date({ year: "numeric", month: "long" })(`${month}-01T00:00:00Z`);
