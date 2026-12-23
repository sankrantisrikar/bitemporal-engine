/** The guided demo: what each step says and what it does to the page. */

import type { ChangedRow, RejectionRow, Trace, TraceEvent, Views } from "./api";

export type Tab = "compare" | "trace" | "reports" | "engine";

export type DemoControls = {
  lastDay: number;
  reportDay: number; // the day the original report was read
  setClocks: (clocks: { asOf?: number; then?: number; now?: number }) => void;
  sweepNow: (from: number, to: number) => Promise<void>;
  openClaim: () => void;
  sendRetraction: () => Promise<void>;
  recompute: () => Promise<void>;
  showCorrected: () => void; // the demo's record, with its correction known
};

export type DemoWords = {
  entity: string;
  rate: string;
  group: string;
  month: string;
  reportDate: string;
  recorded: boolean; // true in the static replay, which must not claim to write anything
};

export type DemoStep = {
  tab: Tab;
  focus: string; // the id of the element to bring into view, or "top" for the top of the page
  title: string;
  text: string;
  seconds: number; // how long autoplay stays here
  run: (c: DemoControls) => Promise<void> | void;
};

export function buildDemo(w: DemoWords): DemoStep[] {
  return [
    {
      tab: "compare",
      focus: "top",
      title: "Start with a report someone already read",
      text: `On ${w.reportDate}, the ${w.rate} for ${w.group} in ${w.month} read like this. Both answers match, because nothing has arrived since.`,
      seconds: 9,
      run: (c) => c.setClocks({ asOf: c.reportDay, then: c.reportDay, now: c.reportDay }),
    },
    {
      tab: "compare",
      focus: "question",
      title: "Let the late events arrive",
      text: `The question stays fixed: the same month, as of the same day. Only what we know moves forward. The blue answer drifts away from the orange one.`,
      seconds: 10,
      run: (c) => c.sweepNow(c.reportDay, c.lastDay),
    },
    {
      tab: "compare",
      focus: "explain",
      title: "Account for every point of the difference",
      text: `Each event that moved the number is listed, and the contributions add up exactly. Below that is every ${w.entity} that now reads differently.`,
      seconds: 10,
      run: (c) => c.setClocks({ now: c.lastDay }),
    },
    {
      tab: "trace",
      focus: "trace",
      title: `Open one ${w.entity}`,
      text: `Two columns show what each event does to the answer then and now. An event that had not arrived could not count.`,
      seconds: 9,
      run: (c) => c.openClaim(),
    },
    {
      tab: "trace",
      focus: "correct",
      title: "Send a correction a day after the log ends",
      text: w.recorded
        ? `The source says the rejection never happened. This is a recording: the retraction was written to the log in the original run, and nothing is written now.`
        : `The source says the rejection never happened. This writes a real retraction to the log. Nothing is edited or deleted.`,
      seconds: 10,
      run: (c) => c.sendRetraction(),
    },
    {
      tab: "compare",
      focus: "question",
      title: "What we knew then did not change",
      text: `The orange answer is the same as before the correction. The blue one lost one rejection and one decision, and shows what it read before.`,
      seconds: 10,
      run: (c) => c.showCorrected(),
    },
    {
      tab: "engine",
      focus: "recompute",
      title: "Check it the slow way",
      text: `The correction changed only what it touched. Rebuilding every view from the whole log takes far longer and gives the same bytes.`,
      seconds: 9,
      run: (c) => c.recompute(),
    },
    {
      tab: "engine",
      focus: "refresh",
      title: "Know where this approach loses",
      text: `Refresh after every few events and incremental wins. Load a large batch first and a DuckDB recompute wins. Both were measured on the same work.`,
      seconds: 9,
      run: () => undefined,
    },
  ];
}

/** A rejection that counts now and can be retracted. */
export function retractable(trace: Trace, rejectKind: string): TraceEvent | undefined {
  return trace.events.find((e) => e.kind === rejectKind && (e.now === "counts" || e.now === "amended"));
}

/**
 * Records the demo could correct, best first. Each is rejected and not settled, so retracting
 * the rejection removes one decision. Groups where then, now and corrected all show different
 * rates come first, larger moves before smaller ones, so the effect can be seen on screen.
 */
export function demoSubjects(
  rows: ChangedRow[],
  rejectKind: string,
  month: string,
  then: Views,
  now: Views,
): ChangedRow[] {
  const cell = (v: Views, group: string): RejectionRow | undefined =>
    v.rejection.find((r) => r.group === group && r.month === month);
  const score = (row: ChangedRow): number => {
    const a = cell(then, row.after.group);
    const b = cell(now, row.after.group);
    if (a?.rate == null || b?.rate == null || b.decided < 2) return -1;
    const corrected = (b.rejected - 1) / (b.decided - 1);
    const shown = new Set([a.rate, b.rate, corrected].map((r) => (r * 100).toFixed(1)));
    return Math.abs(b.rate - corrected) + (shown.size === 3 ? 1 : 0);
  };
  return rows
    .filter(
      (r) =>
        r.after.first_decision === rejectKind && !r.after.settled_date && r.after.open_date?.startsWith(month),
    )
    .sort((a, b) => score(b) - score(a));
}
