/** Then against now: the restatement curve, the exact explanation and the changed records. */

import * as Plot from "@observablehq/plot";
import { useCallback, useMemo, useState } from "react";
import type { ChangedRow, Changes, DatasetMeta, EntityState, Explain, RestatementRow } from "./api";
import { axis, DataTable, Empty, Figure, type Theme } from "./chart";
import { compactMoney, longDate, money, plural, signed, whole } from "./format";

const LABEL_ORDER = ["late arrival", "correction", "retraction", "reversal", "on time"];
const PAGE = 8;

export function RestatementChart(props: {
  rows: RestatementRow[] | null;
  then: string;
  now: string;
  meta: DatasetMeta;
  theme: Theme;
}) {
  const { rows, then, now, meta, theme } = props;
  const points = useMemo(
    () =>
      (rows ?? [])
        .filter((r) => r.rate !== null)
        .map((r) => ({ ...r, date: new Date(r.system_time), percent: (r.rate ?? 0) * 100 })),
    [rows],
  );
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 44,
      marginBottom: 48,
      marginTop: 28,
      x: { type: "utc", label: "Known on (transaction time)", ...axis() },
      y: { label: null, tickFormat: (v: number) => `${v}%`, grid: true, nice: true, zero: true, ...axis() },
      marks: [
        Plot.gridY({ stroke: theme.grid, strokeOpacity: 1 }),
        Plot.lineY(points, { x: "date", y: "percent", stroke: theme.muted, strokeWidth: 2, curve: "step-after" }),
        Plot.ruleX([new Date(then)], { stroke: theme.then, strokeWidth: 2 }),
        Plot.ruleX([new Date(now)], { stroke: theme.now, strokeWidth: 2 }),
        Plot.text(then === now ? [] : [{ at: new Date(then), text: "then" }], {
          x: "at", text: "text", frameAnchor: "top", dy: -16, fill: theme.then, fontWeight: 600,
        }),
        Plot.text([{ at: new Date(now), text: then === now ? "then and now" : "now" }], {
          x: "at", text: "text", frameAnchor: "top", dy: -16, fill: theme.now, fontWeight: 600,
        }),
        Plot.ruleX(points, Plot.pointerX({ x: "date", stroke: theme.muted, strokeDasharray: "2,3" })),
        Plot.tip(
          points,
          Plot.pointerX({
            x: "date",
            y: "percent",
            title: (r) => `Known on ${longDate(r.system_time)}\n${r.percent.toFixed(1)}% (${r.rejected} of ${r.decided})`,
          }),
        ),
      ],
    }),
    [points, then, now, theme],
  );
  if (!rows) return <Empty>Replaying the log to see how this number read over time.</Empty>;
  if (points.length === 0) return <Empty>No decision in this month had happened by the as-of day. Move it later.</Empty>;
  return (
    <>
      <Figure options={options} height={270} label={`${meta.labels.rejection} as it read on each day`} />
      <DataTable
        columns={["Known on", "Rejected", "Decided", "Rate"]}
        rows={points.map((r) => [longDate(r.system_time), r.rejected, r.decided, `${r.percent.toFixed(1)}%`])}
      />
    </>
  );
}

export function ExplainView({ explain }: { explain: Explain | null }) {
  const [all, setAll] = useState(false);
  if (!explain) return <Empty>Working out which events moved the number.</Empty>;
  const names = Object.keys(explain.sum_of_contributions);
  const show = (name: string, value: number) => (name === "cents" ? compactMoney(value) : whole.format(value));
  const byLabel = new Map<string, number>();
  for (const event of explain.events) byLabel.set(event.label, (byLabel.get(event.label) ?? 0) + 1);
  const newest = [...explain.events].reverse();
  const shown = all ? newest : newest.slice(0, PAGE);
  return (
    <>
      <table className="ledger">
        <thead>
          <tr>
            <th>
              <span className="visually-hidden">Measure</span>
            </th>
            <th className="then">Then</th>
            <th>Events in between</th>
            <th className="now">Now</th>
          </tr>
        </thead>
        <tbody>
          {names.map((name) => (
            <tr key={name}>
              <th scope="row">{name}</th>
              <td>{show(name, explain.before[name])}</td>
              <td>
                {explain.sum_of_contributions[name] > 0 ? "+" : ""}
                {show(name, explain.sum_of_contributions[name])}
              </td>
              <td>{show(name, explain.after[name])}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {explain.percentiles ? (
        <p className="caption">
          The median went from {explain.percentiles.before["50"] ?? "none"} to {explain.percentiles.after["50"] ?? "none"}{" "}
          days, and the 90th percentile from {explain.percentiles.before["90"] ?? "none"} to{" "}
          {explain.percentiles.after["90"] ?? "none"} days. A percentile is not a sum, so the list shows which values
          were added and removed.
        </p>
      ) : null}
      <p className={explain.sums_match ? "status good" : "status critical"}>
        <span aria-hidden="true">{explain.sums_match ? "✓" : "✕"}</span>
        {explain.sums_match
          ? `Then plus ${plural(explain.events.length, "contribution")} equals now, exactly. ${whole.format(
              explain.entries_scanned,
            )} log ${explain.entries_scanned === 1 ? "entry" : "entries"} checked.`
          : "The contributions do not add up. This is a bug."}
      </p>
      {explain.events.length === 0 ? (
        <Empty>Nothing that arrived between then and now touched this number. Move the two known days apart.</Empty>
      ) : (
        <>
          <p className="tally">
            {LABEL_ORDER.filter((l) => byLabel.has(l)).map((l) => (
              <span key={l}>
                <strong>{whole.format(byLabel.get(l) ?? 0)}</strong> {l}
              </span>
            ))}
          </p>
          <div className={all ? "table-scroll" : "table-wide"} tabIndex={0} role="region" aria-label="Events that moved the number">
            <table className="tight">
              <thead>
                <tr>
                  <th>Arrived</th>
                  <th className="left">Event</th>
                  <th>Happened</th>
                  <th className="left">Type</th>
                  {names.map((n) => (
                    <th key={n}>{n}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shown.map((e) => (
                  <tr key={e.seq}>
                    <td>{longDate(e.system_time)}</td>
                    <td className="left">
                      {e.kind} <span className="quiet">{e.entity_id}</span>
                    </td>
                    <td>{longDate(e.valid_date)}</td>
                    <td className="left">{e.label === "late arrival" ? `${e.lag_days} days late` : e.label}</td>
                    {names.map((n) => (
                      <td key={n}>
                        {e.values && n === "settled"
                          ? e.values.map((v) => `${signed(v.change)} at ${v.days} d`).join(", ")
                          : n === "cents"
                            ? compactMoney(e.contributions[n] ?? 0)
                            : signed(e.contributions[n] ?? 0)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {newest.length > PAGE ? (
            <button type="button" className="more" onClick={() => setAll(!all)}>
              {all ? `Show the newest ${PAGE}` : `Show all ${whole.format(newest.length)} events`}
            </button>
          ) : null}
        </>
      )}
    </>
  );
}

/** The fields of a record that read differently, as "then" and "now" text. */
export function differences(before: EntityState, after: EntityState) {
  const day = (iso: string | null) => (iso ? longDate(iso) : "none");
  const fields: [string, string, string][] = [
    ["Status", before.status, after.status],
    ["First decision", before.first_decision ?? "none", after.first_decision ?? "none"],
    ["Opened", day(before.open_date), day(after.open_date)],
    ["Settled", day(before.settled_date), day(after.settled_date)],
    ["Group", before.group || "none", after.group || "none"],
    ["Amount", money(before.amount_cents), money(after.amount_cents)],
  ];
  const changed = fields.filter(([, a, b]) => a !== b);
  // A record nobody had heard of yet has no other fields to compare.
  return before.open_date === null ? changed.slice(0, 1) : changed;
}

export function ChangedRows({
  changes,
  meta,
  selected,
  onOpen,
}: {
  changes: Changes | null;
  meta: DatasetMeta;
  selected: string;
  onOpen: (id: string) => void;
}) {
  const [all, setAll] = useState(false);
  if (!changes) return <Empty>Comparing every record that had an event in between.</Empty>;
  if (changes.total === 0) {
    return <Empty>{`No ${meta.entity_noun} reads differently. Move the two known days apart to see changes.`}</Empty>;
  }
  const shown = all ? changes.rows : changes.rows.slice(0, PAGE);
  return (
    <>
      <p className="tally">
        {changes.moves.slice(0, 6).map((m) => (
          <span key={`${m.before}-${m.after}`}>
            <strong>{whole.format(m.count)}</strong>{" "}
            {m.before === m.after ? `still ${m.after}, details changed` : `${m.before} to ${m.after}`}
          </span>
        ))}
      </p>
      <div className={all ? "table-scroll" : "table-wide"} tabIndex={0} role="region" aria-label="Changed records">
        <table className="diff">
          <thead>
            <tr>
              <th className="noun">{meta.entity_noun}</th>
              <th className="left">Field</th>
              <th className="left then">Then</th>
              <th className="left now">Now</th>
              <th className="left">What arrived in between</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => (
              <DiffRow key={row.entity_id} row={row} selected={row.entity_id === selected} onOpen={onOpen} />
            ))}
          </tbody>
        </table>
      </div>
      {changes.rows.length > PAGE ? (
        <button type="button" className="more" onClick={() => setAll(!all)}>
          {all ? `Show the newest ${PAGE}` : `Show ${changes.total > changes.rows.length ? "the newest" : "all"} ${whole.format(changes.rows.length)} rows`}
        </button>
      ) : null}
    </>
  );
}

function DiffRow({ row, selected, onOpen }: { row: ChangedRow; selected: boolean; onOpen: (id: string) => void }) {
  const fields = differences(row.before, row.after);
  return (
    <tr className={selected ? "selected" : undefined}>
      <td>
        <button type="button" className="link" onClick={() => onOpen(row.entity_id)}>
          {row.entity_id}
        </button>
      </td>
      {[0, 1, 2].map((column) => (
        <td key={column} className={["left quiet", "left was", "left is"][column]}>
          {fields.map((f) => (
            <div key={f[0]}>{f[column]}</div>
          ))}
        </td>
      ))}
      <td className="left quiet">
        {row.arrived.map((e) => (
          <div key={e.seq}>
            {e.kind}, {e.label === "on time" ? "on time" : e.label}
            {e.label === "late arrival" ? ` by ${e.lag_days} days` : ""}
          </div>
        ))}
      </td>
    </tr>
  );
}
