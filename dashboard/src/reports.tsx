/** The three maintained views and the lateness histogram, as charts. */

import * as Plot from "@observablehq/plot";
import { useCallback, useMemo } from "react";
import type { DatasetMeta, Lateness, Views } from "./api";
import { axis, DataTable, Empty, Figure, Legend, type Theme } from "./chart";
import { compactMoney as money, whole } from "./format";

const DAY_MS = 86_400_000;
const BUCKETS = ["0-30", "31-60", "61-90", "90+"];

export function RejectionChart(props: {
  views: Views | null;
  meta: DatasetMeta;
  theme: Theme;
  group: string;
  month: string;
}) {
  const { views, meta, theme, group, month } = props;
  const rows = useMemo(
    () =>
      (views?.rejection ?? [])
        .filter((r) => r.rate !== null)
        .map((r) => ({ ...r, date: new Date(`${r.month}-01`), percent: (r.rate ?? 0) * 100 })),
    [views],
  );
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 44,
      marginBottom: 48,
      x: { type: "utc", label: "Month opened", ...axis() },
      y: { label: "Rate (%)", grid: true, nice: true, zero: true, ...axis() },
      color: { domain: meta.groups, range: theme.series },
      marks: [
        Plot.gridY({ stroke: theme.grid, strokeOpacity: 1 }),
        Plot.lineY(rows, { x: "date", y: "percent", stroke: "group", strokeWidth: 2 }),
        Plot.dot(
          rows.filter((r) => r.group === group && r.month === month),
          { x: "date", y: "percent", r: 6, stroke: theme.text, strokeWidth: 2, fill: theme.surface },
        ),
        Plot.dot(rows, {
          x: "date",
          y: "percent",
          fill: "group",
          r: 3,
          stroke: theme.surface,
          strokeWidth: 1,
          tip: true,
          title: (r) => `${r.group}, ${r.month}\n${r.percent.toFixed(1)}% (${r.rejected} of ${r.decided})`,
        }),
      ],
    }),
    [rows, meta.groups, theme, group, month],
  );
  if (rows.length === 0) return <Empty>Nothing was decided yet at this point. Move a clock forward.</Empty>;
  return (
    <>
      <Legend items={meta.groups.map((g, i) => ({ name: g, color: theme.series[i] }))} />
      <Figure options={options} height={280} label={`${meta.labels.rejection} by month, one line per ${meta.group_noun}`} />
      <DataTable
        columns={[meta.group_noun, "Month opened", "Rejected", "Decided", "Rate"]}
        rows={rows.map((r) => [r.group, r.month, r.rejected, r.decided, `${r.percent.toFixed(1)}%`])}
      />
    </>
  );
}

export function LatenessChart({ lateness, theme }: { lateness: Lateness | null; theme: Theme }) {
  const cells = useMemo(
    () =>
      (lateness?.cells ?? []).map((c) => ({
        ...c,
        x1: new Date(c.valid_week),
        x2: new Date(Date.parse(c.valid_week) + 7 * DAY_MS),
        y2: c.lag_days + 7,
      })),
    [lateness],
  );
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 48,
      marginBottom: 48,
      x: { type: "utc", label: "Week the event happened (valid time)", ...axis() },
      y: { label: "Days late on arrival", ...axis() },
      color: {
        type: "log",
        range: [theme.ramp[0], theme.ramp[theme.ramp.length - 1]],
        interpolate: "lab",
        legend: true,
        ticks: 4,
        tickFormat: "~s",
        label: "Events per cell (log scale)",
      },
      marks: [
        Plot.rect(cells, {
          x1: "x1",
          x2: "x2",
          y1: "lag_days",
          y2: "y2",
          fill: "count",
          tip: true,
          title: (c) =>
            `Week of ${c.valid_week}\n${c.lag_days} to ${c.lag_days + 6} days late\n${whole.format(c.count)} events`,
        }),
      ],
    }),
    [cells, theme],
  );
  if (cells.length === 0) return <Empty>No events had arrived yet at this point.</Empty>;
  const late = cells.filter((c) => c.lag_days >= 7).reduce((sum, c) => sum + c.count, 0);
  const total = cells.reduce((sum, c) => sum + c.count, 0);
  return (
    <>
      <Figure options={options} height={270} label="Heatmap of event lateness" />
      <p className="caption">
        {whole.format(late)} of {whole.format(total)} events ({((late / total) * 100).toFixed(1)}%) arrived a
        week or more after they happened.
      </p>
    </>
  );
}

export function SettleChart({ views, theme }: { views: Views | null; theme: Theme }) {
  const rows = views?.settle ?? [];
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 130,
      marginBottom: 40,
      x: { label: "Days", grid: true, nice: true, zero: true, ...axis() },
      y: { label: null, ...axis() },
      marks: [
        Plot.gridX({ stroke: theme.grid, strokeOpacity: 1 }),
        Plot.link(rows, { x1: "p50", x2: "p90", y1: "group", y2: "group", stroke: theme.muted, strokeWidth: 2 }),
        Plot.dot(rows, {
          x: "p50",
          y: "group",
          r: 5,
          fill: theme.systems[0],
          stroke: theme.surface,
          strokeWidth: 2,
          tip: true,
          title: (r) => `${r.group}\nMedian ${r.p50} days\n${whole.format(r.n)} settled`,
        }),
        Plot.dot(rows, {
          x: "p90",
          y: "group",
          r: 5,
          fill: theme.systems[1],
          stroke: theme.surface,
          strokeWidth: 2,
          tip: true,
          title: (r) => `${r.group}\n90th percentile ${r.p90} days\n${whole.format(r.n)} settled`,
        }),
      ],
    }),
    [rows, theme],
  );
  if (rows.length === 0) return <Empty>Nothing was settled yet at this point.</Empty>;
  return (
    <>
      <Legend
        items={[
          { name: "Median", color: theme.systems[0] },
          { name: "90th percentile", color: theme.systems[1] },
        ]}
      />
      <Figure options={options} height={60 + rows.length * 34} label="Median and 90th percentile days to settle" />
      <DataTable
        columns={["Group", "Settled", "Median days", "90th percentile days"]}
        rows={rows.map((r) => [r.group, r.n, r.p50, r.p90])}
      />
    </>
  );
}

export function AgingChart({ views, meta, theme }: { views: Views | null; meta: DatasetMeta; theme: Theme }) {
  const rows = views?.aging ?? [];
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 56,
      marginTop: 24,
      marginBottom: 40,
      x: { label: "Age in days", domain: BUCKETS, padding: 0.35, ...axis() },
      y: { label: `Open ${meta.entity_noun}s`, grid: true, nice: true, ...axis() },
      marks: [
        Plot.gridY({ stroke: theme.grid, strokeOpacity: 1 }),
        Plot.barY(rows, {
          x: "bucket",
          y: "count",
          fill: theme.series[0],
          rx1: 4,
          tip: true,
          title: (r) => `${r.bucket} days\n${whole.format(r.count)} open\n${money(r.cents)}`,
        }),
        Plot.text(rows, {
          x: "bucket",
          y: "count",
          text: (r) => money(r.cents),
          dy: -9,
          fill: theme.text,
        }),
        Plot.ruleY([0], { stroke: theme.muted }),
      ],
    }),
    [rows, meta.entity_noun, theme],
  );
  if (rows.every((r) => r.count === 0)) return <Empty>Nothing was open yet at this point.</Empty>;
  return (
    <>
      <Figure options={options} height={260} label={meta.labels.aging} />
      <DataTable
        columns={["Age in days", `Open ${meta.entity_noun}s`, meta.labels.amount]}
        rows={rows.map((r) => [r.bucket, r.count, money(r.cents)])}
      />
    </>
  );
}
