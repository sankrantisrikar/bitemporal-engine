/** One record: its events in arrival order, what each does then and now, and corrections. */

import { type FormEvent, useEffect, useState } from "react";
import type { DatasetMeta, Fate, IngestResult, NewEvent, Trace, TraceEvent, Views } from "./api";
import { Empty } from "./chart";
import { differences } from "./compare";
import { longDate, money, seconds, whole } from "./format";

const FATES: Record<Fate, string> = {
  counts: "Counts",
  amended: "Counts, as amended",
  voided: "Retracted",
  later: "After the as-of day",
  waiting: "Waiting for its target",
  no_effect: "No effect",
  not_arrived: "Not arrived yet",
};
const LIVE = new Set<Fate>(["counts", "amended"]);

export type Draft = Omit<NewEvent, "entity_id" | "source_ref">;
export type Sent = {
  result: IngestResult;
  what: string;
  entity: string;
  day: number;
  asOf: number;
  before: Views; // every answer as it read just before this correction
};

export function TraceView({ trace, meta }: { trace: Trace; meta: DatasetMeta }) {
  const changed = differences(trace.before, trace.after);
  return (
    <>
      <div className="states">
        <State name="Then" tone="then" state={trace.before} meta={meta} />
        <State name="Now" tone="now" state={trace.after} meta={meta} />
      </div>
      <p className="caption">
        {changed.length === 0
          ? "Both answers agree about this record."
          : `Different: ${changed.map((c) => c[0].toLowerCase()).join(", ")}.`}
      </p>
      <div className="table-wide" tabIndex={0} role="region" aria-label="Event timeline">
        <table className="timeline">
          <thead>
            <tr>
              <th>Arrived</th>
              <th className="left">Event</th>
              <th>Happened</th>
              <th>Days late</th>
              <th className="left then">Then</th>
              <th className="left now">Now</th>
            </tr>
          </thead>
          <tbody>
            {trace.events.map((e) => (
              <tr key={e.seq} className={e.now === "voided" ? "voided" : undefined}>
                <td>
                  {longDate(e.system_time)}
                  <div className="quiet">entry {whole.format(e.seq)}</div>
                </td>
                <td className="left">
                  <strong>{e.kind}</strong>
                  <div className="quiet">{detail(e)}</div>
                </td>
                <td>{longDate(e.valid_date)}</td>
                <td>{e.lag_days}</td>
                <FateCell fate={e.then} />
                <FateCell fate={e.now} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function detail(e: TraceEvent): string {
  if (e.kind === "AMEND" || e.kind === "VOID") {
    const target = e.target_seq ? `entry ${whole.format(e.target_seq)}` : "an event that has not arrived";
    if (e.kind === "VOID") return `retracts ${target}`;
    const amount = e.amount_cents > 0 ? `, amount ${money(e.amount_cents)}` : "";
    return `corrects ${target} to ${longDate(e.amended_date ?? e.valid_date)}${amount}`;
  }
  return e.group ? `${e.group}, ${money(e.amount_cents)}` : "";
}

function FateCell({ fate }: { fate: Fate }) {
  return (
    <td className={`left fate ${LIVE.has(fate) ? "fate-live" : "fate-off"}`}>
      <span aria-hidden="true">{LIVE.has(fate) ? "●" : "○"}</span> {FATES[fate]}
    </td>
  );
}

function State({ name, tone, state, meta }: { name: string; tone: string; state: Trace["before"]; meta: DatasetMeta }) {
  return (
    <div className={`state ${tone}-edge`}>
      <h3 className={tone}>{name}</h3>
      <p className="state-status">{state.status}</p>
      <p className="quiet">
        {state.open_date
          ? `${state.group}, ${money(state.amount_cents)}. Opened ${longDate(state.open_date)}${
              state.settled_date ? `, settled ${longDate(state.settled_date)}` : ""
            }.`
          : `The system had not heard of this ${meta.entity_noun}.`}
      </p>
    </div>
  );
}

export function CorrectionForm({
  trace,
  meta,
  busy,
  locked,
  sent,
  onSend,
}: {
  trace: Trace;
  meta: DatasetMeta;
  busy: boolean;
  locked: boolean;
  sent: Sent | null;
  onSend: (draft: Draft, what: string) => void;
}) {
  const targets = trace.events.filter((e) => e.now !== "voided" && e.kind !== "AMEND" && e.kind !== "VOID");
  const [seq, setSeq] = useState(0);
  const [action, setAction] = useState<"void" | "amend">("void");
  const [day, setDay] = useState("");
  const [amount, setAmount] = useState("");
  const target = targets.find((e) => e.seq === seq) ?? targets.at(-1);
  // An amend replaces the target's values, so start from what counts now.
  const amend = trace.events.findLast((e) => e.kind === "AMEND" && e.target_seq === target?.seq);

  useEffect(() => {
    setDay(amend?.amended_date ?? target?.valid_date ?? "");
    setAmount((((amend ?? target)?.amount_cents ?? 0) / 100).toFixed(2));
  }, [target?.seq, amend?.seq]);

  if (!target) return <Empty>Every event of this record has been retracted, so there is nothing to correct.</Empty>;
  const hasAmount = target.group !== "";
  const lastDate = new Date(Date.parse(meta.epoch) + (meta.days - 1) * 86_400_000).toISOString().slice(0, 10);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!target) return;
    const base = { valid_date: "", target: target.event_id };
    if (action === "void") {
      onSend({ ...base, kind: "VOID" }, `the retraction of ${target.kind}`);
      return;
    }
    onSend(
      {
        ...base,
        kind: "AMEND",
        amended_date: day,
        group: amend?.group ?? target.group,
        amount_cents: hasAmount ? Math.round(Number(amount) * 100) : 0,
      },
      `the correction of ${target.kind}`,
    );
  }

  return (
    <>
      <form className="correction" onSubmit={submit}>
        <fieldset disabled={busy || locked}>
          <label>
            Event
            <select value={target.seq} onChange={(e) => setSeq(Number(e.target.value))}>
              {targets.map((e) => (
                <option key={e.seq} value={e.seq}>
                  {e.kind}, {longDate(e.valid_date)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Correction
            <select value={action} onChange={(e) => setAction(e.target.value as "void" | "amend")}>
              <option value="void">It never happened</option>
              <option value="amend">Its details were wrong</option>
            </select>
          </label>
          {action === "amend" ? (
            <label>
              Correct date
              <input type="date" required min={meta.epoch} max={lastDate} value={day} onChange={(e) => setDay(e.target.value)} />
            </label>
          ) : null}
          {action === "amend" && hasAmount ? (
            <label>
              Correct amount
              <input type="number" required min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} />
            </label>
          ) : null}
          <button type="submit" className="primary">
            {busy ? "Sending" : "Send correction"}
          </button>
        </fieldset>
      </form>
      <div aria-live="polite">
        {sent && sent.entity === trace.entity_id ? (
          <p className="status good">
            <span aria-hidden="true">✓</span>
            {`Stored ${sent.what} as entry ${whole.format(sent.result.head_seq)} and updated all three views in ${seconds(
              sent.result.elapsed_us / 1e6,
            )}.`}
          </p>
        ) : null}
      </div>
    </>
  );
}
