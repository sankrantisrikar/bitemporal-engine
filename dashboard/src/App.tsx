import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  type Bench,
  type Changes,
  type CrashReport,
  type DatasetMeta,
  type Explain,
  type Lateness,
  type Metrics,
  type Plane,
  type Recompute,
  type RefreshBench,
  type RestatementRow,
  type Trace,
  type Views,
  type Window,
} from "./api";
import { Empty, Panel, useTheme } from "./chart";
import { ChangedRows, ExplainView, RestatementChart } from "./compare";
import { buildDemo, type DemoControls, type DemoStep, demoSubjects, retractable, type Tab } from "./demo";
import { BenchChart, CrashView, Health, RefreshChart } from "./engine-panels";
import { dayOf, endOfDay, isoDay, longDate, monthName, pct, seconds, whole } from "./format";
import { TimePlane } from "./plane";
import { loadRecording, REPLAY, rewind } from "./replay";
import { AgingChart, LatenessChart, RejectionChart, SettleChart } from "./reports";
import { CorrectionForm, type Draft, type Sent, TraceView } from "./trace";

const START_DAY = 300;
const BUCKETS = ["0-30", "31-60", "61-90", "90+"];
const SWEEP_STOPS = 8;
const SWEEP_MS = 520;
const REPO = "https://github.com/sankrantisrikar/bitemporal-engine";
const TABS: { key: Tab; name: string }[] = [
  { key: "compare", name: "Compare" },
  { key: "trace", name: "Trace a record" },
  { key: "reports", name: "Reports" },
  { key: "engine", name: "Engine" },
];

const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));

function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** Load something whenever its inputs change. The last good value stays up while it loads. */
function useLoaded<T>(load: (() => Promise<T>) | null, fail: (e: unknown) => void) {
  const [value, setValue] = useState<T | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!load) return;
    let stale = false;
    setBusy(true);
    load()
      .then((v) => !stale && setValue(v))
      .catch((e) => !stale && fail(e))
      .finally(() => !stale && setBusy(false));
    return () => {
      stale = true;
    };
  }, [load, fail]);
  return { value, busy, clear: useCallback(() => setValue(null), []) };
}

export default function App() {
  const theme = useTheme();
  const query = useMemo(() => new URLSearchParams(window.location.search), []);
  const [metas, setMetas] = useState<DatasetMeta[]>([]);
  const [key, setKey] = useState(() => query.get("dataset") ?? "claims");
  const [tab, setTab] = useState<Tab>(() => TABS.find((t) => t.key === query.get("tab"))?.key ?? "compare");
  const [clocks, setClocks] = useState<{ asOf: number; then: number; now: number } | null>(null);
  const [group, setGroup] = useState("");
  const [month, setMonth] = useState("");
  const [metric, setMetric] = useState("rejection");
  const [bucket, setBucket] = useState(3);
  const [reportSide, setReportSide] = useState<"then" | "now">("now");
  const [claim, setClaim] = useState("");
  const [lookup, setLookup] = useState("");
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState<Sent | null>(null);
  const [recomputed, setRecomputed] = useState<Recompute | null>(null);
  const [recomputing, setRecomputing] = useState(false);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [crash, setCrash] = useState<CrashReport | null>(null);
  const [crashing, setCrashing] = useState(false);
  const [sweeping, setSweeping] = useState(false);
  const [error, setError] = useState("");
  const [recordedAt, setRecordedAt] = useState("");

  const meta = metas.find((m) => m.key === key);
  const firstDay = meta?.first_system_time ? dayOf(meta.epoch, meta.first_system_time) : 0;
  const lastDay = meta?.last_system_time ? dayOf(meta.epoch, meta.last_system_time) : 0;
  const fail = useCallback((e: unknown) => setError(e instanceof Error ? e.message : String(e)), []);

  const loadMetas = useCallback(() => api.datasets().then(setMetas), []);
  useEffect(() => {
    loadMetas().catch(fail);
    if (REPLAY) loadRecording().then((r) => setRecordedAt(r.recorded_at)).catch(fail);
  }, [loadMetas, fail]);

  // A new dataset resets the clocks and picks a number that is still being restated: a month
  // that closed about six weeks before the starting day. A link can pin the clocks with
  // ?as_of=<day>&as_known=<day>.
  useEffect(() => {
    if (!meta) return;
    const start = Math.min(lastDay, START_DAY);
    const pinned = (name: string, low: number) => {
      const raw = query.get(name);
      const value = raw === null ? NaN : Number(raw);
      return Number.isFinite(value) ? Math.max(low, Math.min(lastDay, Math.round(value))) : start;
    };
    const then = pinned("as_known", firstDay);
    setClocks({ asOf: pinned("as_of", 0), then, now: lastDay });
    const recent = isoDay(meta.epoch, Math.max(0, then - 75)).slice(0, 7);
    setMonth(meta.months.includes(recent) ? recent : (meta.months[0] ?? ""));
    setGroup(meta.groups[0] ?? "");
    setClaim("");
    setSent(null);
    setCrash(null);
    setRecomputed(null);
    // Only when the dataset itself changes.
  }, [meta?.key]);

  /** Move a clock. "Then" can never be after "now". */
  const move = useCallback(
    (line: "asOf" | "then" | "now", day: number) =>
      setClocks((c) => {
        if (!c) return c;
        if (line === "asOf") return { ...c, asOf: Math.max(0, Math.min(lastDay, day)) };
        if (line === "then") return { ...c, then: Math.max(firstDay, Math.min(c.now, day)) };
        return { ...c, now: Math.max(c.then, Math.min(lastDay, day)) };
      }),
    [firstDay, lastDay],
  );

  const settled = useDebounced(clocks, 90);
  const window_ = useMemo<Window | null>(
    () =>
      meta && settled
        ? {
            as_of: isoDay(meta.epoch, settled.asOf),
            from_known: endOfDay(meta.epoch, settled.then),
            to_known: endOfDay(meta.epoch, settled.now),
          }
        : null,
    [meta, settled],
  );
  const ready = meta && window_ && group && month && meta.groups.includes(group) ? { meta, window: window_ } : null;

  // `meta` is a new object after an ingest, so everything below asks again.
  const then = useLoaded<Views>(
    useMemo(
      () => (ready ? () => api.views(ready.meta.key, ready.window.as_of, ready.window.from_known) : null),
      [ready?.meta, ready?.window.as_of, ready?.window.from_known],
    ),
    fail,
  );
  const now = useLoaded<Views>(
    useMemo(
      () => (ready ? () => api.views(ready.meta.key, ready.window.as_of, ready.window.to_known) : null),
      [ready?.meta, ready?.window.as_of, ready?.window.to_known],
    ),
    fail,
  );
  const plane = useLoaded<Plane>(
    useMemo(() => (meta ? () => api.plane(meta.key) : null), [meta]),
    fail,
  );
  const comparing = ready && tab === "compare" && !sweeping ? ready : null;
  const restatement = useLoaded<RestatementRow[]>(
    useMemo(
      () => (comparing ? () => api.restatement(comparing.meta.key, group, month, comparing.window.as_of) : null),
      [comparing?.meta, comparing?.window.as_of, group, month],
    ),
    fail,
  );
  const explain = useLoaded<Explain>(
    useMemo(
      () =>
        comparing ? () => api.explain(comparing.meta.key, { metric, group, month, bucket, ...comparing.window }) : null,
      [comparing?.meta, comparing?.window, metric, group, month, bucket],
    ),
    fail,
  );
  const changes = useLoaded<Changes>(
    useMemo(
      () => (comparing ? () => api.changes(comparing.meta.key, group, month, comparing.window) : null),
      [comparing?.meta, comparing?.window, group, month],
    ),
    fail,
  );
  const tracing = ready && tab === "trace" && claim ? ready : null;
  const trace = useLoaded<Trace>(
    useMemo(
      () => (tracing ? () => api.entity(tracing.meta.key, claim, tracing.window) : null),
      [tracing?.meta, tracing?.window, claim],
    ),
    useCallback(
      (e: unknown) => {
        setClaim("");
        fail(e);
      },
      [fail],
    ),
  );
  const reportKnown = ready ? (reportSide === "then" ? ready.window.from_known : ready.window.to_known) : "";
  const reporting = ready && tab === "reports" ? ready.meta : null;
  const lateness = useLoaded<Lateness>(
    useMemo(
      () => (reporting ? () => api.lateness(reporting.key, reportKnown) : null),
      [reporting, reportKnown],
    ),
    fail,
  );
  const bench = useLoaded<Bench>(useMemo(() => (tab === "engine" ? api.bench : null), [tab]), fail);
  const refresh = useLoaded<RefreshBench>(useMemo(() => (tab === "engine" ? api.refreshBench : null), [tab]), fail);

  useEffect(() => {
    if (!meta || tab !== "engine") return;
    const load = () => api.metrics(meta.key).then(setMetrics).catch(fail);
    load();
    if (REPLAY) return;
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [meta, tab, fail]);

  const runCrash = useCallback(() => {
    if (!meta) return;
    setCrashing(true);
    setCrash(null);
    api
      .crash(meta.key)
      .then(setCrash)
      .catch(fail)
      .finally(() => setCrashing(false));
  }, [meta, fail]);

  const runRecompute = useCallback(async () => {
    if (!meta) return;
    setRecomputing(true);
    try {
      setRecomputed(await api.recompute(meta.key));
    } catch (e) {
      fail(e);
    } finally {
      setRecomputing(false);
    }
  }, [meta, fail]);

  // Handlers that run across several renders read the newest values here.
  const live = useRef<{
    meta?: DatasetMeta;
    send?: (entity: string, draft: Draft, what: string) => Promise<number | null>;
    runRecompute?: () => Promise<void>;
    asOf: number;
  }>({ asOf: 0 });

  /** Write one correction to the log, dated the day after the newest arrival. */
  const send = useCallback(
    async (entity: string, draft: Draft, what: string): Promise<number | null> => {
      if (!meta) return null;
      const day = lastDay + 1;
      setSending(true);
      try {
        const event = {
          ...draft,
          entity_id: entity,
          valid_date: isoDay(meta.epoch, day),
          source_ref: `dashboard-${meta.head_seq + 1}`,
        };
        const noon = new Date(Date.parse(isoDay(meta.epoch, day)) + 43_200_000).toISOString();
        const asOf = live.current.asOf;
        const before = await api.views(meta.key, isoDay(meta.epoch, asOf), endOfDay(meta.epoch, lastDay));
        const result = await api.ingest(meta.key, [event], noon);
        setSent({ result, what, entity, day, asOf, before });
        setRecomputed(null);
        await loadMetas();
        setClocks((c) => c && { ...c, now: day });
        return day;
      } catch (e) {
        fail(e);
        return null;
      } finally {
        setSending(false);
      }
    },
    [meta, lastDay, loadMetas, fail],
  );

  // ---- the guided demo

  const [step, setStep] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [working, setWorking] = useState(false);
  // What one run of the demo has done so far, so that going back does not send twice.
  const run = useRef({ id: 0, lastDay: 0, claim: "", correctedDay: 0 });
  const locked = REPLAY || step !== null;

  const steps = useMemo<DemoStep[]>(() => {
    if (!meta || !month) return [];
    return buildDemo({
      entity: meta.entity_noun,
      rate: meta.labels.rejection.toLowerCase(),
      group,
      month: monthName(month),
      reportDate: longDate(isoDay(meta.epoch, Math.min(START_DAY, run.current.lastDay || lastDay))),
      recorded: REPLAY,
    });
  }, [meta, month, group, lastDay]);

  live.current = { meta, send, runRecompute, asOf: clocks?.asOf ?? 0 };

  const goTo = useCallback(
    async (index: number) => {
      const target = steps[index];
      const current = live.current.meta;
      if (!target || !current) return;
      const id = ++run.current.id;
      const state = run.current;
      const active = () => run.current.id === id;
      const reportDay = Math.min(START_DAY, state.lastDay);
      const demoWindow = {
        as_of: isoDay(current.epoch, reportDay),
        from_known: endOfDay(current.epoch, reportDay),
        to_known: endOfDay(current.epoch, state.lastDay),
      };
      const showCorrected = () => {
        if (state.claim) setClaim(state.claim);
        setClocks({ asOf: reportDay, then: reportDay, now: state.correctedDay || state.lastDay });
      };
      const controls: DemoControls = {
        lastDay: state.lastDay,
        reportDay,
        setClocks: (c) => setClocks((old) => old && { ...old, asOf: reportDay, then: reportDay, ...c }),
        sweepNow: async (from, to) => {
          setSweeping(true);
          try {
            for (let i = 0; i <= SWEEP_STOPS && active(); i++) {
              const day = Math.round(from + ((to - from) * i) / SWEEP_STOPS);
              setClocks({ asOf: reportDay, then: reportDay, now: day });
              await wait(SWEEP_MS);
            }
          } finally {
            setSweeping(false);
          }
        },
        openClaim: () => {
          setClocks({ asOf: reportDay, then: reportDay, now: state.lastDay });
          setClaim(state.claim);
        },
        sendRetraction: async () => {
          if (!state.correctedDay && state.claim) {
            const found = await api.entity(current.key, state.claim, demoWindow);
            const target = retractable(found, current.kinds[1]);
            if (target && active()) {
              const draft = { kind: "VOID", valid_date: "", target: target.event_id };
              const day = await live.current.send?.(state.claim, draft, `the retraction of ${target.kind}`);
              if (day) state.correctedDay = day;
            }
          }
          if (active()) showCorrected();
        },
        recompute: async () => live.current.runRecompute?.(),
        showCorrected,
      };
      setError("");
      setStep(index);
      setTab(target.tab);
      setWorking(true);
      try {
        await target.run(controls);
      } catch (e) {
        fail(e);
        setPlaying(false);
      } finally {
        if (active()) setWorking(false);
      }
    },
    [steps, fail],
  );

  const startDemo = useCallback(
    async (play: boolean) => {
      if (!meta) return;
      rewind();
      try {
        await loadMetas();
      } catch (e) {
        fail(e);
        return;
      }
      const newest = REPLAY ? run.current.lastDay || lastDay : lastDay;
      const reportDay = Math.min(START_DAY, newest);
      const reject = meta.kinds[1];
      let subject = null;
      try {
        const demoWindow = {
          as_of: isoDay(meta.epoch, reportDay),
          from_known: endOfDay(meta.epoch, reportDay),
          to_known: endOfDay(meta.epoch, newest),
        };
        const [all, before, after] = await Promise.all([
          api.changes(meta.key, "", month, demoWindow),
          api.views(meta.key, demoWindow.as_of, demoWindow.from_known),
          api.views(meta.key, demoWindow.as_of, demoWindow.to_known),
        ]);
        for (const row of demoSubjects(all.rows, reject, month, before, after)) {
          const found = await api.entity(meta.key, row.entity_id, demoWindow);
          if (found.events.filter((e) => e.kind === reject).length === 1 && retractable(found, reject)) {
            subject = row;
            break;
          }
        }
      } catch (e) {
        fail(e);
        return;
      }
      if (!subject) {
        setError(
          `No ${meta.entity_noun} opened in ${monthName(month)} is left for the demo to correct. Choose another month, or run make reset-demo.`,
        );
        return;
      }
      run.current = { id: run.current.id + 1, lastDay: newest, claim: subject.entity_id, correctedDay: 0 };
      setGroup(subject.after.group);
      setMetric("rejection");
      setSent(null);
      setRecomputed(null);
      setClaim("");
      setPlaying(play);
      void goTo(0);
    },
    [meta, month, lastDay, loadMetas, goTo, fail],
  );

  const stopDemo = useCallback(() => {
    run.current.id++;
    setStep(null);
    setPlaying(false);
    setWorking(false);
  }, []);

  useEffect(() => {
    if (step === null || !playing || working) return;
    if (step >= steps.length - 1) {
      const timer = setTimeout(() => setPlaying(false), steps[step].seconds * 1000);
      return () => clearTimeout(timer);
    }
    const timer = setTimeout(() => void goTo(step + 1), steps[step].seconds * 1000);
    return () => clearTimeout(timer);
  }, [step, playing, working, steps, goTo]);

  // Bring the step's subject into view once its tab has rendered.
  const focus = step === null ? "" : steps[step]?.focus;
  useEffect(() => {
    if (!focus) return;
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const timer = setTimeout(() => {
      if (focus === "top") {
        window.scrollTo({ top: 0, behavior: calm ? "auto" : "smooth" });
        return;
      }
      const node = document.getElementById(focus);
      node?.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: focus === "question" ? "end" : "start" });
    }, 350);
    return () => clearTimeout(timer);
  }, [focus, step, trace.value?.entity_id]);

  useEffect(() => {
    if (step === null) return;
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && stopDemo();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [step, stopDemo]);

  // A link with ?demo=1 opens the demo, and the replay build always does.
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current || steps.length === 0 || !clocks) return;
    if (REPLAY || query.get("demo") === "1" || query.get("story") === "1") {
      opened.current = true;
      void startDemo(!REPLAY && query.get("play") !== "0");
    }
  }, [steps, clocks, query, startDemo]);

  if (!meta || !clocks) {
    return (
      <main className="page">
        <h1>Bitemporal Engine</h1>
        {error ? (
          <p className="error" role="alert">
            {error}. Start the engine with make demo, then reload.
          </p>
        ) : (
          <p className="lede" aria-live="polite">
            Loading the datasets.
          </p>
        )}
      </main>
    );
  }

  const cellOf = (v: Views | null) => v?.rejection.find((r) => r.group === group && r.month === month) ?? null;
  const a = cellOf(then.value);
  const b = cellOf(now.value);
  const points = a?.rate != null && b?.rate != null ? (b.rate - a.rate) * 100 : null;
  const same = a && b ? a.rejected === b.rejected && a.decided === b.decided : !a && !b;
  // What "now" read before the last correction, if that correction changed this very answer.
  const earlier = sent && clocks.now >= sent.day && clocks.asOf === sent.asOf ? cellOf(sent.before) : null;
  const was = earlier && b && (earlier.rejected !== b.rejected || earlier.decided !== b.decided) ? earlier : null;
  const reportViews = reportSide === "then" ? then.value : now.value;
  const openTrace = trace.value?.entity_id === claim ? trace.value : null;

  function open(id: string) {
    setClaim(id);
    setSent(null);
    setError("");
    setTab("trace");
  }

  return (
    <main className={step === null ? "page" : "page demo-on"}>
      <header className="masthead">
        <div>
          <h1>Bitemporal Engine</h1>
          <p className="lede">See what a number was, what it is now, and which late events changed it.</p>
        </div>
        <div className="masthead-actions">
          <label className="dataset">
            Dataset
            <select
              value={key}
              disabled={locked}
              onChange={(e) => {
                setKey(e.target.value);
                setError("");
              }}
            >
              {metas.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.title}
                </option>
              ))}
            </select>
          </label>
          {step === null ? (
            <button type="button" className="primary" onClick={() => void startDemo(!REPLAY)}>
              Start the guided demo
            </button>
          ) : null}
        </div>
      </header>

      <p className="notice">
        {REPLAY ? (
          <>
            <strong>Recorded replay.</strong> These are saved responses from a real run on{" "}
            {recordedAt ? longDate(recordedAt) : "the recording day"}, so only the guided demo works here.{" "}
            <a href={REPO}>Run it locally</a> to ask your own questions.{" "}
          </>
        ) : null}
        All data is synthetic, generated from a seed. No real {meta.entity_noun}s, companies or people.
      </p>

      <nav className="tabs" aria-label="Views">
        {TABS.map((t) => (
          <button key={t.key} type="button" aria-current={tab === t.key ? "page" : undefined} onClick={() => setTab(t.key)}>
            {t.name}
          </button>
        ))}
      </nav>

      {error ? (
        <div className="error" role="alert">
          <p>{error}</p>
          <button type="button" onClick={() => setError("")}>
            Dismiss
          </button>
        </div>
      ) : null}

      {tab !== "engine" ? (
        <section id="question" className="question" aria-label="The question and its two answers">
          <TimePlane
            plane={plane.value}
            epoch={meta.epoch}
            firstDay={firstDay}
            lastDay={lastDay}
            asOf={clocks.asOf}
            then={clocks.then}
            now={clocks.now}
            claim={tab === "trace" ? (openTrace?.events ?? []) : []}
            theme={theme}
            locked={locked}
            onMove={move}
          />
          <div className="ask">
            <h2>
              {meta.labels.rejection} for{" "}
              <select value={group} disabled={locked} onChange={(e) => setGroup(e.target.value)} aria-label={meta.group_noun}>
                {meta.groups.map((g) => (
                  <option key={g}>{g}</option>
                ))}
              </select>
              , {meta.entity_noun}s opened in{" "}
              <select value={month} disabled={locked} onChange={(e) => setMonth(e.target.value)} aria-label="Month opened">
                {meta.months.map((m) => (
                  <option key={m} value={m}>
                    {monthName(m)}
                  </option>
                ))}
              </select>
            </h2>
            <div className="answers" aria-busy={then.busy || now.busy}>
              <Answer tone="then" name="Known then" cell={a} was={null} />
              <Answer tone="now" name="Known now" cell={b} was={was} />
            </div>
            <p className="verdict" aria-live="polite">
              {same
                ? "Both answers are the same."
                : points === null
                  ? "Only one of the two has an answer."
                  : Math.abs(points) < 0.005
                    ? "The rate is the same, but the counts behind it changed."
                    : `Restated by ${points > 0 ? "+" : ""}${points.toFixed(2)} points without changing the question.`}
            </p>
            <Clock
              id="as-of"
              label="As of"
              hint="the day in the world you ask about"
              tone="as-of"
              min={0}
              max={lastDay}
              value={clocks.asOf}
              text={longDate(isoDay(meta.epoch, clocks.asOf))}
              disabled={locked}
              onChange={(d) => move("asOf", d)}
            />
            <Clock
              id="known-then"
              label="Known then"
              hint={`${whole.format(then.value?.as_known_seq ?? 0)} events had arrived`}
              tone="then"
              min={firstDay}
              max={lastDay}
              value={clocks.then}
              text={longDate(isoDay(meta.epoch, clocks.then))}
              disabled={locked}
              onChange={(d) => move("then", d)}
            />
            <Clock
              id="known-now"
              label="Known now"
              hint={`${whole.format(now.value?.as_known_seq ?? 0)} of ${whole.format(meta.head_seq)} events`}
              tone="now"
              min={firstDay}
              max={lastDay}
              value={clocks.now}
              text={longDate(isoDay(meta.epoch, clocks.now))}
              disabled={locked}
              onChange={(d) => move("now", d)}
            />
          </div>
        </section>
      ) : null}

      {tab === "compare" ? (
        <div className="grid">
          <Panel
            id="restatement"
            title="How this number read over time"
            note={`Each point answers the same question, as of ${longDate(isoDay(meta.epoch, clocks.asOf))}, with only the events known on that day.`}
          >
            <RestatementChart
              rows={restatement.value}
              then={endOfDay(meta.epoch, clocks.then)}
              now={endOfDay(meta.epoch, clocks.now)}
              meta={meta}
              theme={theme}
            />
          </Panel>
          <Panel
            id="explain"
            title="Why it changed"
            note={
              <>
                Every event that moved{" "}
                <select value={metric} disabled={locked} onChange={(e) => setMetric(e.target.value)} aria-label="Measure">
                  <option value="rejection">{meta.labels.rejection.toLowerCase()}</option>
                  <option value="settle">{meta.labels.settle.toLowerCase()}</option>
                  <option value="aging">{meta.labels.aging.toLowerCase()}</option>
                </select>
                {metric === "aging" ? (
                  <>
                    {" "}
                    in the{" "}
                    <select value={bucket} disabled={locked} onChange={(e) => setBucket(Number(e.target.value))} aria-label="Age">
                      {BUCKETS.map((name, i) => (
                        <option key={name} value={i}>
                          {name} days
                        </option>
                      ))}
                    </select>{" "}
                    group, for all {meta.group_noun === "category" ? "categories" : `${meta.group_noun}s`}.
                  </>
                ) : metric === "settle" ? (
                  <> for {group}, all months.</>
                ) : (
                  <>
                    {" "}
                    for {group}, {monthName(month)}.
                  </>
                )}
              </>
            }
          >
            <ExplainView explain={explain.value} />
          </Panel>
          <Panel
            id="changes"
            wide
            title={`${changes.value ? whole.format(changes.value.total) : ""} ${meta.entity_noun}s read differently now`.trim()}
            note={`Every ${meta.entity_noun} in ${group}, ${monthName(month)}, whose state on ${longDate(
              isoDay(meta.epoch, clocks.asOf),
            )} differs between the two known days. Open one to see its events.`}
          >
            <ChangedRows changes={changes.value} meta={meta} selected={claim} onOpen={open} />
          </Panel>
        </div>
      ) : null}

      {tab === "trace" ? (
        <div className="grid">
          <Panel
            id="trace"
            wide
            title={claim ? `${meta.entity_noun} ${claim}`.replace(/^./, (c) => c.toUpperCase()) : `Find a ${meta.entity_noun}`}
            note={
              claim
                ? `Its events in the order they arrived, and what each does to the answer as of ${longDate(isoDay(meta.epoch, clocks.asOf))}.`
                : `Enter an id, or open a ${meta.entity_noun} from the changed rows on the Compare tab.`
            }
          >
            <form
              className="lookup"
              onSubmit={(e) => {
                e.preventDefault();
                if (lookup.trim()) open(lookup.trim());
              }}
            >
              <label htmlFor="lookup">{`${meta.entity_noun} id`.replace(/^./, (c) => c.toUpperCase())}</label>
              <input
                id="lookup"
                value={lookup}
                placeholder="E0000001"
                disabled={locked}
                onChange={(e) => setLookup(e.target.value)}
              />
              <button type="submit" disabled={locked}>
                Open
              </button>
            </form>
            {openTrace ? <TraceView trace={openTrace} meta={meta} /> : claim ? <Empty>Reading its events from the log.</Empty> : null}
          </Panel>
          {openTrace ? (
            <Panel
              id="correct"
              wide
              title="Send a late correction"
              note={`${REPLAY ? "Recorded: added one event to the log of the original run" : "Adds one event to this machine's log"}, arriving on ${longDate(
                isoDay(meta.epoch, lastDay + 1),
              )}, the day after the newest event. The log is append-only, so "known then" cannot change.`}
            >
              <CorrectionForm
                key={openTrace.entity_id}
                trace={openTrace}
                meta={meta}
                busy={sending}
                locked={locked}
                sent={sent}
                onSend={(draft, what) => void send(openTrace.entity_id, draft, what)}
              />
            </Panel>
          ) : null}
        </div>
      ) : null}

      {tab === "reports" ? (
        <>
          <fieldset className="sides">
            <legend>Show the reports as</legend>
            {(["then", "now"] as const).map((side) => (
              <label key={side}>
                <input type="radio" name="side" checked={reportSide === side} onChange={() => setReportSide(side)} />
                known {side}, {longDate(isoDay(meta.epoch, clocks[side]))}
              </label>
            ))}
          </fieldset>
          <div className="grid">
            <Panel
              id="rejection"
              title={`${meta.labels.rejection} by ${meta.group_noun} and month`}
              note={`Share of decided ${meta.entity_noun}s whose first decision was a rejection, by the month opened.`}
            >
              <RejectionChart views={reportViews} meta={meta} theme={theme} group={group} month={month} />
            </Panel>
            <Panel
              id="lateness"
              title="How late events arrive"
              note="Events by the week they happened and how many days later the system heard. Anything above the bottom row was a week or more late."
            >
              <LatenessChart lateness={lateness.value} theme={theme} />
            </Panel>
            <Panel
              id="settle"
              title={`${meta.labels.settle} by ${meta.group_noun}`}
              note={`From open to settled, for ${meta.entity_noun}s settled as of the chosen day. Exact, including after reversals.`}
            >
              <SettleChart views={reportViews} theme={theme} />
            </Panel>
            <Panel
              id="aging"
              title={meta.labels.aging}
              note={`Open ${meta.entity_noun}s by age on ${longDate(isoDay(meta.epoch, clocks.asOf))}, labelled with their total ${meta.labels.amount.toLowerCase()}.`}
            >
              <AgingChart views={reportViews} meta={meta} theme={theme} />
            </Panel>
          </div>
        </>
      ) : null}

      {tab === "engine" ? (
        <div className="grid">
          <Panel
            id="recompute"
            title="Check against a full recompute"
            note="Rebuilds all three views from the whole log in Python and compares them, byte for byte, with the maintained ones."
          >
            <button type="button" className="primary" disabled={recomputing || locked} onClick={() => void runRecompute()}>
              {recomputing ? "Recomputing" : "Recompute everything"}
            </button>
            <RecomputeView result={recomputed} sent={sent} running={recomputing} />
          </Panel>
          <Panel
            id="crash"
            title="Crash test"
            note={`Kills a separate process with SIGKILL while it ingests synthetic ${meta.entity_noun}s, then recovers and checks the result.`}
          >
            <button type="button" className="danger" onClick={runCrash} disabled={crashing || locked}>
              {crashing ? "Killing and recovering" : "Kill the engine mid-stream"}
            </button>
            <CrashView report={crash} running={crashing} />
          </Panel>
          <Panel
            id="refresh"
            wide
            title="Which is faster depends on how often you refresh"
            note="The same job for both: store a batch of new events on disk, then answer all three views. Both axes are logarithmic."
          >
            <RefreshChart bench={refresh.value} theme={theme} />
          </Panel>
          <Panel
            id="bench"
            wide
            title="One update stays flat as the log grows"
            note="One event stored and applied, against rebuilding every view from every event. The DuckDB time here is the query alone, with its data already in memory."
          >
            <BenchChart bench={bench.value} theme={theme} />
          </Panel>
          <Panel id="health" wide title="Engine health">
            <Health metrics={metrics} />
          </Panel>
        </div>
      ) : null}

      {step !== null && steps[step] ? (
        <aside className="demo" aria-label="Guided demo">
          <div aria-live="polite">
            <h2>{steps[step].title}</h2>
            <p>{steps[step].text}</p>
          </div>
          <div className="demo-controls">
            <span>
              {REPLAY ? "Recorded replay. " : ""}Step {step + 1} of {steps.length}
            </span>
            <button type="button" disabled={step === 0} onClick={() => { setPlaying(false); void goTo(step - 1); }}>
              Back
            </button>
            {step < steps.length - 1 ? (
              <>
                <button type="button" className="primary" disabled={working} onClick={() => { setPlaying(false); void goTo(step + 1); }}>
                  Next
                </button>
                <button type="button" onClick={() => setPlaying(!playing)}>
                  {playing ? "Pause" : "Play"}
                </button>
              </>
            ) : (
              <button type="button" className="primary" onClick={() => void startDemo(false)}>
                Start again
              </button>
            )}
            <button type="button" onClick={stopDemo}>
              Close
            </button>
          </div>
        </aside>
      ) : null}
    </main>
  );
}

type Cell = Views["rejection"][number] | null;

function Answer({ tone, name, cell, was }: { tone: string; name: string; cell: Cell; was: Cell }) {
  return (
    <div className={`answer ${tone}-edge`} data-testid={`answer-${tone}`}>
      <h3 className={tone}>{name}</h3>
      <p className="answer-value">{pct(cell?.rate)}</p>
      <p className="quiet">
        {cell ? `${whole.format(cell.rejected)} rejected of ${whole.format(cell.decided)} decided` : "no decision known"}
      </p>
      {was ? (
        <p className="was-line">
          Before the correction: {pct(was.rate)}, {whole.format(was.rejected)} of {whole.format(was.decided)}
        </p>
      ) : null}
    </div>
  );
}

function RecomputeView({ result, sent, running }: { result: Recompute | null; sent: Sent | null; running: boolean }) {
  if (running) return <Empty>Reading every event in the log.</Empty>;
  if (!result) return <Empty>Not run since the last change.</Empty>;
  const full = result.elapsed_us;
  return (
    <>
      <dl className="pair">
        {sent ? (
          <div>
            <dt>The last correction, stored and applied</dt>
            <dd>{seconds(sent.result.elapsed_us / 1e6)}</dd>
          </div>
        ) : null}
        <div>
          <dt>Full recompute of {whole.format(result.events)} events</dt>
          <dd>{seconds(full / 1e6)}</dd>
        </div>
      </dl>
      <p className={result.matches_live_views ? "status good" : "status critical"}>
        <span aria-hidden="true">{result.matches_live_views ? "✓" : "✕"}</span>
        {result.matches_live_views
          ? "The maintained views and the recomputed ones are identical."
          : "The maintained views differ from the recompute. This is a bug."}
      </p>
      <p className="caption">
        {REPLAY ? "Timed once each when this was recorded, not in your browser." : "Timed just now on this machine, once each."} The recompute is the engine's own rules in Python. DuckDB is much
        faster at this, as the benchmark below shows.
      </p>
    </>
  );
}

function Clock(props: {
  id: string;
  label: string;
  hint: string;
  tone: string;
  min: number;
  max: number;
  value: number;
  text: string;
  disabled: boolean;
  onChange: (day: number) => void;
}) {
  return (
    <div className={`clock ${props.tone}`}>
      <label htmlFor={props.id}>
        <span className="clock-name">{props.label}</span>
        <span className="clock-hint">{props.hint}</span>
      </label>
      <input
        id={props.id}
        type="range"
        min={props.min}
        max={props.max}
        value={props.value}
        disabled={props.disabled}
        aria-valuetext={props.text}
        onChange={(e) => props.onChange(Number(e.target.value))}
      />
      <output htmlFor={props.id}>{props.text}</output>
    </div>
  );
}
