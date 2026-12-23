/** The guided demo: what each step says and what it does to the page. */

import type { Trace, TraceEvent } from "./api";

export type Tab = "compare" | "trace" | "reports" | "engine";

export type DemoControls = {
  lastDay: number;
  reportDay: number; // the day the original report was read
  setClocks: (clocks: { asOf?: number; then?: number; now?: number }) => void;
  sweepNow: (from: number, to: number) => Promise<void>;
  openClaim: () => Promise<void>; // the newest changed entity with a rejection that counts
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
};

export type DemoStep = {
  tab: Tab;
  focus: string; // the id of the element to bring into view
  title: string;
  text: string;
  seconds: number; // how long autoplay stays here
  run: (c: DemoControls) => Promise<void> | void;
};

export function buildDemo(w: DemoWords): DemoStep[] {
  return [
    {
      tab: "compare",
      focus: "question",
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
      text: `The source says the rejection never happened. This writes a real retraction to the log. Nothing is edited or deleted.`,
      seconds: 10,
      run: (c) => c.sendRetraction(),
    },
    {
      tab: "compare",
      focus: "question",
      title: "What we knew then did not change",
      text: `The orange answer is the same as before the correction. The blue answer has one fewer rejection and one fewer decision.`,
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
