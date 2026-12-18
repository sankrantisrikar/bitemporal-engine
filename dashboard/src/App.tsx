import * as Plot from "@observablehq/plot";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  type Bench,
  type CrashReport,
  type DatasetMeta,
  type Explain,
  type Lateness,
  type Metrics,
  type RestatementRow,
  type Views,
} from "./api";
import { DataTable, Figure, Legend, Panel, type Theme, useTheme } from "./chart";
import { buildStory, STORY_SECONDS, type Step } from "./story";

const DAY_MS = 86_400_000;
const BUCKETS = ["0-30", "31-60", "61-90", "90+"];
const DEFAULT_DAY = 300;
const LABEL_ORDER = ["late arrival", "correction", "retraction", "reversal", "on time"];

const pct = (rate: number | null) => (rate === null ? "none yet" : `${(rate * 100).toFixed(1)}%`);
const whole = new Intl.NumberFormat("en-US");
const money = (cents: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(cents / 100);
const signed = (n: number) => (n > 0 ? `+${whole.format(n)}` : whole.format(n));
const megabytes = (bytes: number) => `${(bytes / 1_048_576).toFixed(1)} MB`;

function isoDay(epoch: string, day: number): string {
  return new Date(Date.parse(epoch) + day * DAY_MS).toISOString().slice(0, 10);
}
function endOfDay(epoch: string, day: number): string {
  return new Date(Date.parse(epoch) + (day + 1) * DAY_MS - 1).toISOString();
}
function dayOf(epoch: string, when: string): number {
  return Math.floor((Date.parse(when) - Date.parse(epoch)) / DAY_MS);
}
function longDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

function seconds(value: number): string {
  if (value < 0.001) return `${(value * 1e6).toFixed(0)} µs`;
  if (value < 1) return `${(value * 1e3).toFixed(1)} ms`;
  return `${value.toFixed(1)} s`;
}

export default function App() {
  const theme = useTheme();
  const [metas, setMetas] = useState<DatasetMeta[]>([]);
  const [key, setKey] = useState(
    () => new URLSearchParams(window.location.search).get("dataset") ?? "claims",
  );
  const [asOfDay, setAsOfDay] = useState<number | null>(null);
  const [asKnownDay, setAsKnownDay] = useState<number | null>(null);
  const [group, setGroup] = useState("");
  const [month, setMonth] = useState("");
  const [metric, setMetric] = useState("rejection");
  const [bucket, setBucket] = useState(3);
  const [windowDays, setWindowDays] = useState(30);
  const [views, setViews] = useState<Views | null>(null);
  const [restatement, setRestatement] = useState<RestatementRow[]>([]);
  const [explain, setExplain] = useState<Explain | null>(null);
  const [lateness, setLateness] = useState<Lateness | null>(null);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [bench, setBench] = useState<Bench | null>(null);
  const [crash, setCrash] = useState<CrashReport | null>(null);
  const [crashing, setCrashing] = useState(false);
  const [error, setError] = useState("");
  const [storyAt, setStoryAt] = useState<number | null>(null);
  const [activePanel, setActivePanel] = useState("");
  const [caption, setCaption] = useState("");

  const meta = metas.find((m) => m.key === key);
  const firstDay = meta?.first_system_time ? dayOf(meta.epoch, meta.first_system_time) : 0;
  const lastDay = meta?.last_system_time ? dayOf(meta.epoch, meta.last_system_time) : 0;

  const fail = useCallback((e: unknown) => setError(e instanceof Error ? e.message : String(e)), []);

  useEffect(() => {
    api.datasets().then(setMetas).catch(fail);
    api.bench().then(setBench).catch(fail);
  }, [fail]);

  // A new dataset resets both clocks to "now" and picks a cell to follow.
  useEffect(() => {
    if (!meta) return;
    // Open partway through the stream, where numbers are still moving. A link can pin
    // both clocks with ?as_of=<day>&as_known=<day>.
    const query = new URLSearchParams(window.location.search);
    const start = Math.min(lastDay, DEFAULT_DAY);
    const pinned = (name: string) => {
      const value = Number(query.get(name) ?? NaN);
      return Number.isFinite(value) ? Math.max(0, Math.min(lastDay, value)) : start;
    };
    setAsOfDay(pinned("as_of"));
    setAsKnownDay(Math.max(firstDay, pinned("as_known")));
    setGroup(meta.groups[0] ?? "");
    // Follow a month that closed about six weeks before the "as known" day, so its
    // number is still being restated.
    const recent = isoDay(meta.epoch, Math.max(0, pinned("as_known") - 75)).slice(0, 7);
    setMonth(meta.months.includes(recent) ? recent : (meta.months[0] ?? ""));
    setCrash(null);
    setExplain(null);
    // Only when the dataset itself changes.
  }, [meta?.key]);

  const asOf = useDebounced(asOfDay, 90);
  const asKnown = useDebounced(asKnownDay, 90);

  useEffect(() => {
    if (!meta || asOf === null || asKnown === null) return;
    let stale = false;
    api
      .views(meta.key, isoDay(meta.epoch, asOf), endOfDay(meta.epoch, asKnown))
      .then((v) => !stale && setViews(v))
      .catch(fail);
    return () => {
      stale = true;
    };
  }, [meta, asOf, asKnown, fail]);

  useEffect(() => {
    if (!meta || asKnown === null) return;
    let stale = false;
    api
      .lateness(meta.key, endOfDay(meta.epoch, asKnown))
      .then((v) => !stale && setLateness(v))
      .catch(fail);
    return () => {
      stale = true;
    };
  }, [meta, asKnown, fail]);

  useEffect(() => {
    if (!meta || !group || !month) return;
    let stale = false;
    api
      .restatement(meta.key, group, month)
      .then((v) => !stale && setRestatement(v))
      .catch(fail);
    return () => {
      stale = true;
    };
  }, [meta, group, month, fail]);

  useEffect(() => {
    if (!meta || asOf === null || asKnown === null || !group || !month) return;
    let stale = false;
    const params: Record<string, string | number> = {
      metric,
      group,
      month,
      bucket,
      as_of: isoDay(meta.epoch, asOf),
      from_known: endOfDay(meta.epoch, Math.max(firstDay - 1, asKnown - windowDays)),
      to_known: endOfDay(meta.epoch, asKnown),
    };
    api
      .explain(meta.key, params)
      .then((v) => !stale && setExplain(v))
      .catch(fail);
    return () => {
      stale = true;
    };
  }, [meta, asOf, asKnown, group, month, metric, bucket, windowDays, firstDay, fail]);

  useEffect(() => {
    if (!meta) return;
    const load = () => api.metrics(meta.key).then(setMetrics).catch(fail);
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [meta, fail]);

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

  // ---- the scripted story

  const story = useMemo<Step[]>(() => {
    if (!meta || !month) return [];
    const [y, m] = month.split("-").map(Number);
    const cohortEnd = Date.UTC(y, m, 0); // day 0 of the next month is this month's last day
    return buildStory({
      lastDay,
      cohortEndDay: Math.floor((cohortEnd - Date.parse(meta.epoch)) / DAY_MS),
      monthLabel: new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString("en-US", {
        month: "long",
        year: "numeric",
        timeZone: "UTC",
      }),
      groupName: group,
      entityNoun: meta.entity_noun,
      rateLabel: meta.labels.rejection,
    });
  }, [meta, month, group, lastDay]);

  const storyStart = useRef(0);
  const storyStep = useRef(-1);

  const stopStory = useCallback(() => {
    setStoryAt(null);
    setActivePanel("");
    setCaption("");
  }, []);

  const startStory = useCallback(() => {
    storyStart.current = performance.now();
    storyStep.current = -1;
    setMetric("rejection");
    setWindowDays(90);
    setStoryAt(0);
  }, []);

  useEffect(() => {
    if (storyAt === null) return;
    const timer = setInterval(() => {
      const elapsed = (performance.now() - storyStart.current) / 1000;
      if (elapsed >= STORY_SECONDS) {
        stopStory();
        return;
      }
      setStoryAt(elapsed);
      const index = story.findLastIndex((s) => s.at <= elapsed);
      const step = story[index];
      if (!step) return;
      if (index !== storyStep.current) {
        storyStep.current = index;
        setActivePanel(step.panel);
        setCaption(step.caption);
        if (step.set?.asOf !== undefined) setAsOfDay(step.set.asOf);
        if (step.set?.asKnown !== undefined) setAsKnownDay(step.set.asKnown);
        if (step.action === "crash") runCrash();
        document.getElementById(step.panel)?.scrollIntoView({ behavior: "smooth", block: "center" });
      }
      if (step.sweep) {
        const t = Math.min(1, (elapsed - step.at) / step.sweep.seconds);
        const value = Math.round(step.sweep.from + (step.sweep.to - step.sweep.from) * t);
        (step.sweep.clock === "asOf" ? setAsOfDay : setAsKnownDay)(value);
      }
    }, 200);
    return () => clearInterval(timer);
    // The ticker owns its own clock. It restarts only when a story starts or stops.
  }, [storyAt === null, story, runCrash, stopStory]);

  // A link with ?story=1 starts the story once the first numbers are on screen.
  const autoplayed = useRef(false);
  useEffect(() => {
    const wanted = new URLSearchParams(window.location.search).get("story") === "1";
    if (wanted && !autoplayed.current && views && story.length > 0) {
      autoplayed.current = true;
      startStory();
    }
  }, [views, story, startStory]);

  if (!meta || asOfDay === null || asKnownDay === null) {
    return (
      <main className="page">
        <h1>Time machine</h1>
        <p className="lede">{error || "Loading the datasets."}</p>
      </main>
    );
  }

  const asKnownIso = endOfDay(meta.epoch, asKnownDay);
  const cell = views?.rejection.find((r) => r.group === group && r.month === month);

  return (
    <main className="page">
      <header className="masthead">
        <div>
          <h1>Time machine</h1>
          <p className="lede">
            What was true on a day, and what we knew about it at the time. Reported numbers get
            restated as late events arrive. This engine answers both questions exactly.
          </p>
          <p className="synthetic">All data on this page is synthetic.</p>
        </div>
        <div className="masthead-actions">
          <div className="switcher" role="group" aria-label="Dataset">
            {metas.map((m) => (
              <button
                key={m.key}
                type="button"
                aria-pressed={m.key === key}
                onClick={() => {
                  stopStory();
                  setKey(m.key);
                }}
              >
                {m.title}
              </button>
            ))}
          </div>
          {storyAt === null ? (
            <button type="button" className="primary" onClick={startStory}>
              Play the 90 second story
            </button>
          ) : (
            <button type="button" className="primary" onClick={stopStory}>
              Stop the story
            </button>
          )}
        </div>
      </header>

      {error ? (
        <p className="error" role="alert">
          The API did not answer: {error}. Check that the engine is running, then reload.
        </p>
      ) : null}

      <section id="clocks" className={activePanel === "clocks" ? "clocks panel-active" : "clocks"}>
        <Clock
          id="as-of"
          label="As of"
          hint={`the day in the world you are asking about`}
          min={0}
          max={lastDay}
          value={asOfDay}
          text={longDate(isoDay(meta.epoch, asOfDay))}
          onChange={setAsOfDay}
        />
        <Clock
          id="as-known"
          label="As known"
          hint={`only events that had arrived by the end of this day`}
          min={firstDay}
          max={lastDay}
          value={asKnownDay}
          text={`${longDate(isoDay(meta.epoch, asKnownDay))}, ${whole.format(
            views?.as_known_seq ?? 0,
          )} of ${whole.format(meta.head_seq)} events`}
          onChange={setAsKnownDay}
        />
      </section>

      <div className="grid">
        <Panel
          id="rejection"
          title={`${meta.labels.rejection} by ${meta.group_noun} and month`}
          note={`Share of decided ${meta.entity_noun}s whose first decision was a rejection, by the month the ${meta.entity_noun} was opened.`}
          active={activePanel === "rejection"}
        >
          <RejectionChart views={views} meta={meta} theme={theme} group={group} month={month} />
        </Panel>

        <Panel
          id="restatement"
          title={`How one number was restated`}
          note={
            <>
              {meta.labels.rejection} for{" "}
              <select value={group} onChange={(e) => setGroup(e.target.value)} aria-label={meta.group_noun}>
                {meta.groups.map((g) => (
                  <option key={g}>{g}</option>
                ))}
              </select>{" "}
              in{" "}
              <select value={month} onChange={(e) => setMonth(e.target.value)} aria-label="Month opened">
                {meta.months.map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </select>
              , as it read on each day. As known {longDate(asKnownIso)} it reads{" "}
              <strong>{cell ? `${pct(cell.rate)} (${cell.rejected} of ${cell.decided})` : "none yet"}</strong>.
            </>
          }
          active={activePanel === "restatement"}
        >
          <RestatementChart rows={restatement} asKnown={asKnownIso} meta={meta} theme={theme} />
        </Panel>

        <Panel
          id="explain"
          title="Explain the change"
          note={
            <>
              The exact events that moved{" "}
              <select value={metric} onChange={(e) => setMetric(e.target.value)} aria-label="Metric">
                <option value="rejection">{meta.labels.rejection.toLowerCase()}</option>
                <option value="settle">{meta.labels.settle.toLowerCase()}</option>
                <option value="aging">{meta.labels.aging.toLowerCase()}</option>
              </select>
              {metric === "aging" ? (
                <>
                  {" "}
                  bucket{" "}
                  <select value={bucket} onChange={(e) => setBucket(Number(e.target.value))} aria-label="Bucket">
                    {BUCKETS.map((b, i) => (
                      <option key={b} value={i}>
                        {b} days
                      </option>
                    ))}
                  </select>
                </>
              ) : (
                <> for {group}</>
              )}
              {metric === "rejection" ? <>, {month}</> : null} in the{" "}
              <select
                value={windowDays}
                onChange={(e) => setWindowDays(Number(e.target.value))}
                aria-label="Window"
              >
                <option value={7}>7 days</option>
                <option value={30}>30 days</option>
                <option value={90}>90 days</option>
              </select>{" "}
              before {longDate(asKnownIso)}.
            </>
          }
          active={activePanel === "explain"}
        >
          <ExplainView explain={explain} />
        </Panel>

        <Panel
          id="lateness"
          title="How late events arrive"
          note="Each cell counts events by the week they happened and by how many days later the system heard of them. Everything above the bottom row arrived a week or more late."
          active={activePanel === "lateness"}
        >
          <LatenessChart lateness={lateness} theme={theme} />
        </Panel>

        <Panel
          id="settle"
          title={`${meta.labels.settle} by ${meta.group_noun}`}
          note={`Median and 90th percentile, in days from open to settle, for ${meta.entity_noun}s settled as of the chosen day. Exact, including after reversals.`}
          active={activePanel === "settle"}
        >
          <SettleChart views={views} theme={theme} />
        </Panel>

        <Panel
          id="aging"
          title={meta.labels.aging}
          note={`Open ${meta.entity_noun}s by age on ${longDate(isoDay(meta.epoch, asOfDay))}, with their total ${meta.labels.amount.toLowerCase()}.`}
          active={activePanel === "aging"}
        >
          <AgingChart views={views} meta={meta} theme={theme} />
        </Panel>

        <Panel
          id="bench"
          title="One incremental update against a full recompute"
          note="Measured on this project's benchmark run. Both axes are logarithmic."
          active={activePanel === "bench"}
        >
          <BenchChart bench={bench} theme={theme} />
        </Panel>

        <Panel
          id="crash"
          title="Crash test"
          note={`Starts a separate process that ingests synthetic ${meta.entity_noun}s, kills it with SIGKILL partway, then recovers and checks the result against a full recompute.`}
          active={activePanel === "crash"}
        >
          <button type="button" className="danger" onClick={runCrash} disabled={crashing}>
            {crashing ? "Killing and recovering" : "Kill the engine mid-stream"}
          </button>
          <CrashView report={crash} running={crashing} />
        </Panel>

        <Panel id="health" title="Engine health" active={activePanel === "health"}>
          <Health metrics={metrics} />
        </Panel>
      </div>

      {storyAt !== null ? (
        <aside className="story" aria-live="polite">
          <div className="story-bar" style={{ width: `${(storyAt / STORY_SECONDS) * 100}%` }} />
          <p>{caption}</p>
          <span className="story-clock">
            {Math.floor(storyAt)} of {STORY_SECONDS} seconds
          </span>
        </aside>
      ) : null}
    </main>
  );
}

function Clock(props: {
  id: string;
  label: string;
  hint: string;
  min: number;
  max: number;
  value: number;
  text: string;
  onChange: (day: number) => void;
}) {
  return (
    <div className="clock">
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
        onChange={(e) => props.onChange(Number(e.target.value))}
      />
      <output htmlFor={props.id}>{props.text}</output>
    </div>
  );
}

function Empty({ children }: { children: string }) {
  return <p className="empty">{children}</p>;
}

function axis(theme: Theme) {
  void theme;
  return { tickSize: 0, labelArrow: "none" as const };
}

function RejectionChart(props: {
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
      x: { type: "utc", label: "Month opened", ...axis(theme) },
      y: { label: "Rate (%)", grid: true, nice: true, zero: true, ...axis(theme) },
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

function RestatementChart(props: {
  rows: RestatementRow[];
  asKnown: string;
  meta: DatasetMeta;
  theme: Theme;
}) {
  const { rows, asKnown, meta, theme } = props;
  const points = useMemo(
    () =>
      rows
        .filter((r) => r.rate !== null)
        .map((r) => ({ ...r, date: new Date(r.system_time), percent: (r.rate ?? 0) * 100 })),
    [rows],
  );
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 44,
      marginBottom: 48,
      x: { type: "utc", label: "As known on (system time)", ...axis(theme) },
      y: { label: `${meta.labels.rejection} (%)`, grid: true, nice: true, zero: true, ...axis(theme) },
      marks: [
        Plot.gridY({ stroke: theme.grid, strokeOpacity: 1 }),
        Plot.ruleX([new Date(asKnown)], { stroke: theme.text, strokeDasharray: "3,3" }),
        Plot.lineY(points, {
          x: "date",
          y: "percent",
          stroke: theme.series[0],
          strokeWidth: 2,
          curve: "step-after",
        }),
        Plot.dot(points, {
          x: "date",
          y: "percent",
          r: 2.5,
          fill: theme.series[0],
          tip: true,
          title: (r) =>
            `As known ${r.date.toISOString().slice(0, 10)}\n${r.percent.toFixed(1)}% (${r.rejected} of ${r.decided})`,
        }),
      ],
    }),
    [points, asKnown, meta.labels.rejection, theme],
  );
  if (points.length === 0) return <Empty>No decisions were known for this month yet.</Empty>;
  return (
    <>
      <Figure options={options} height={250} label="Restatement history of the selected number" />
      <p className="caption">The dashed line is the current "as known" day.</p>
      <DataTable
        columns={["As known", "Rejected", "Decided", "Rate"]}
        rows={points.map((r) => [
          r.date.toISOString().slice(0, 10),
          r.rejected,
          r.decided,
          `${r.percent.toFixed(1)}%`,
        ])}
      />
    </>
  );
}

function ExplainView({ explain }: { explain: Explain | null }) {
  if (!explain) return <Empty>Working out which events moved the number.</Empty>;
  const names = Object.keys(explain.sum_of_contributions);
  const byLabel = new Map<string, number>();
  for (const event of explain.events) {
    byLabel.set(event.label, (byLabel.get(event.label) ?? 0) + 1);
  }
  const shown = explain.events.slice(-12).reverse();
  return (
    <div className="explain">
      <table className="ledger">
        <thead>
          <tr>
            <th />
            <th>Before</th>
            <th>Events in between</th>
            <th>After</th>
          </tr>
        </thead>
        <tbody>
          {names.map((name) => (
            <tr key={name}>
              <th>{name}</th>
              <td>{name === "cents" ? money(explain.before[name]) : whole.format(explain.before[name])}</td>
              <td>
                {name === "cents"
                  ? `${explain.sum_of_contributions[name] >= 0 ? "+" : "-"}${money(
                      Math.abs(explain.sum_of_contributions[name]),
                    )}`
                  : signed(explain.sum_of_contributions[name])}
              </td>
              <td>{name === "cents" ? money(explain.after[name]) : whole.format(explain.after[name])}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {explain.percentiles ? (
        <p className="caption">
          Median moved from {explain.percentiles.before["50"] ?? "none"} to{" "}
          {explain.percentiles.after["50"] ?? "none"} days. 90th percentile moved from{" "}
          {explain.percentiles.before["90"] ?? "none"} to {explain.percentiles.after["90"] ?? "none"} days.
          A percentile is not a sum, so the list shows which values were added and removed.
        </p>
      ) : null}
      <p className={explain.sums_match ? "status good" : "status critical"}>
        <span aria-hidden="true">{explain.sums_match ? "✓" : "✕"}</span>
        {explain.sums_match
          ? `Before plus the ${whole.format(explain.events.length)} contributions equals after, exactly. ${whole.format(
              explain.entries_scanned,
            )} log entries were checked.`
          : "The contributions do not add up. This is a bug."}
      </p>
      {explain.events.length === 0 ? (
        <Empty>No event in this window touched the number. Widen the window or move "as known".</Empty>
      ) : (
        <>
          <p className="tally">
            {LABEL_ORDER.filter((l) => byLabel.has(l)).map((l) => (
              <span key={l}>
                <strong>{whole.format(byLabel.get(l) ?? 0)}</strong> {l}
              </span>
            ))}
          </p>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Arrived</th>
                  <th>Event</th>
                  <th>Happened</th>
                  <th>Days late</th>
                  <th>Why it counts</th>
                  {names.map((n) => (
                    <th key={n}>{n}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shown.map((e) => (
                  <tr key={e.seq}>
                    <td>{e.system_time.slice(0, 10)}</td>
                    <td>
                      {e.kind} <span className="quiet">{e.entity_id}</span>
                    </td>
                    <td>{e.valid_date}</td>
                    <td>{e.lag_days}</td>
                    <td>{e.label}</td>
                    {names.map((n) => (
                      <td key={n}>
                        {e.values && n === "settled"
                          ? e.values.map((v) => `${signed(v.change)} at ${v.days} d`).join(", ")
                          : signed(e.contributions[n] ?? 0)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {explain.events.length > shown.length ? (
            <p className="caption">
              Showing the latest {shown.length} of {whole.format(explain.events.length)} events.
            </p>
          ) : null}
        </>
      )}
    </div>
  );
}

function LatenessChart({ lateness, theme }: { lateness: Lateness | null; theme: Theme }) {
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
      x: { type: "utc", label: "Week the event happened (valid time)", ...axis(theme) },
      y: { label: "Days late on arrival", ...axis(theme) },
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

function SettleChart({ views, theme }: { views: Views | null; theme: Theme }) {
  const rows = views?.settle ?? [];
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 130,
      marginBottom: 40,
      x: { label: "Days", grid: true, nice: true, zero: true, ...axis(theme) },
      y: { label: null, ...axis(theme) },
      marks: [
        Plot.gridX({ stroke: theme.grid, strokeOpacity: 1 }),
        Plot.link(rows, { x1: "p50", x2: "p90", y1: "group", y2: "group", stroke: theme.muted, strokeWidth: 2 }),
        Plot.dot(rows, {
          x: "p50",
          y: "group",
          r: 5,
          fill: theme.series[0],
          stroke: theme.surface,
          strokeWidth: 2,
          tip: true,
          title: (r) => `${r.group}\nMedian ${r.p50} days\n${whole.format(r.n)} settled`,
        }),
        Plot.dot(rows, {
          x: "p90",
          y: "group",
          r: 5,
          fill: theme.series[1],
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
          { name: "Median", color: theme.series[0] },
          { name: "90th percentile", color: theme.series[1] },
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

function AgingChart({ views, meta, theme }: { views: Views | null; meta: DatasetMeta; theme: Theme }) {
  const rows = views?.aging ?? [];
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 56,
      marginTop: 24,
      marginBottom: 40,
      x: { label: "Age in days", domain: BUCKETS, padding: 0.35, ...axis(theme) },
      y: { label: `Open ${meta.entity_noun}s`, grid: true, nice: true, ...axis(theme) },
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

const BENCH_NAMES = ["One incremental update", "Full recompute in DuckDB", "Full recompute in Python"];

function BenchChart({ bench, theme }: { bench: Bench | null; theme: Theme }) {
  const names = BENCH_NAMES;
  const rows = useMemo(() => {
    if (!bench || !bench.available) return [];
    return bench.sizes.flatMap((s) => [
      { name: names[0], events: s.events, seconds: s.incremental_end_to_end.mean_us / 1e6 },
      { name: names[1], events: s.events, seconds: s.recompute_duckdb_s },
      { name: names[2], events: s.events, seconds: s.recompute_python_s },
    ]);
  }, [bench]);
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 56,
      marginBottom: 40,
      x: { type: "log", label: "Events in the log", tickFormat: "~s", ...axis(theme) },
      y: { type: "log", label: "Seconds", grid: true, tickFormat: "~g", ...axis(theme) },
      color: { domain: names, range: theme.series.slice(0, 3) },
      marks: [
        Plot.gridY({ stroke: theme.grid, strokeOpacity: 1 }),
        Plot.lineY(rows, { x: "events", y: "seconds", stroke: "name", strokeWidth: 2 }),
        Plot.dot(rows, {
          x: "events",
          y: "seconds",
          fill: "name",
          r: 4,
          stroke: theme.surface,
          strokeWidth: 2,
          tip: true,
          title: (r) => `${r.name}\n${whole.format(r.events)} events\n${seconds(r.seconds)}`,
        }),
      ],
    }),
    [rows, theme],
  );
  if (!bench) return <Empty>Loading the benchmark results.</Empty>;
  if (!bench.available) {
    return <Empty>No benchmark has been run yet. Run "make bench" to measure this machine.</Empty>;
  }
  return (
    <>
      <Legend items={names.map((name, i) => ({ name, color: theme.series[i] }))} />
      <Figure options={options} height={270} label="Time per incremental update against full recompute" />
      <p className="caption">
        Measured {bench.run_at.slice(0, 10)} on {bench.hardware.cpu}, {bench.hardware.cores} cores,{" "}
        {bench.hardware.memory_gb} GB. One update is cheaper than one recompute, but refreshing once per
        batch changes that: see the break-even column.
      </p>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Events</th>
              <th>One update</th>
              <th>DuckDB recompute</th>
              <th>Python recompute</th>
              <th>Break-even batch</th>
            </tr>
          </thead>
          <tbody>
            {bench.sizes.map((s) => (
              <tr key={s.events}>
                <td>{whole.format(s.events)}</td>
                <td>{seconds(s.incremental_end_to_end.mean_us / 1e6)}</td>
                <td>{seconds(s.recompute_duckdb_s)}</td>
                <td>{seconds(s.recompute_python_s)}</td>
                <td>{whole.format(Math.round(s.breakeven_batch_vs_duckdb))} updates</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function CrashView({ report, running }: { report: CrashReport | null; running: boolean }) {
  if (running) {
    return <Empty>A child process is ingesting events. It will be killed without warning.</Empty>;
  }
  if (!report) {
    return <Empty>Nothing has been killed yet. The test takes a few seconds and leaves this data untouched.</Empty>;
  }
  const ok = report.views_match_oracle && report.log_chain_verified;
  return (
    <div className="crash">
      <ol>
        <li>
          {report.killed_mid_stream
            ? `Killed with SIGKILL after ${report.kill_after_seconds.toFixed(2)} seconds of ingesting.`
            : "The process finished before the kill landed. Run it again for a mid-stream kill."}
        </li>
        <li>{whole.format(report.events_durable)} events were in the log when it died.</li>
        <li>
          Recovery loaded the checkpoint at event {whole.format(report.checkpoint_seq)} and replayed{" "}
          {whole.format(report.events_replayed)} events in {report.recovery_ms.toFixed(0)} ms.
        </li>
        <li>
          The log's hash chain {report.log_chain_verified ? "verified end to end" : "did not verify"}.
        </li>
        <li>
          A full recompute of the surviving log took {report.oracle_ms.toFixed(0)} ms and was compared on{" "}
          {report.days_compared.length} "as of" days.
        </li>
      </ol>
      <p className={ok ? "status good" : "status critical"}>
        <span aria-hidden="true">{ok ? "✓" : "✕"}</span>
        {ok
          ? "The recovered views equal the full recompute on every day compared."
          : `The recovered views differ from the recompute on ${report.mismatches.length} days.`}
      </p>
    </div>
  );
}

function Health({ metrics }: { metrics: Metrics | null }) {
  if (!metrics) return <Empty>Asking the engine how it is doing.</Empty>;
  const tiles = [
    {
      name: "Events applied per second",
      value: metrics.events_per_second ? whole.format(Math.round(metrics.events_per_second)) : "none yet",
      hint: "mean since this process started",
    },
    {
      name: "Events since last checkpoint",
      value: whole.format(metrics.checkpoint_age_events),
      hint: `${whole.format(metrics.checkpoints)} checkpoints kept`,
    },
    {
      name: "View state size",
      value: megabytes(metrics.state_bytes),
      hint: "fixed by the calendar, not by the event count",
    },
    {
      name: "Log size",
      value: megabytes(metrics.log_bytes),
      hint: `${whole.format(metrics.head_seq)} events`,
    },
    {
      name: "Last recovery",
      value: seconds(metrics.recovery_seconds),
      hint: `at startup, from the checkpoint at event ${whole.format(metrics.recovered_from_seq)}`,
    },
  ];
  return (
    <dl className="tiles">
      {tiles.map((t) => (
        <div key={t.name}>
          <dt>{t.name}</dt>
          <dd>{t.value}</dd>
          <p>{t.hint}</p>
        </div>
      ))}
    </dl>
  );
}
