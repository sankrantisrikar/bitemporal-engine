/** Benchmarks, the crash test and engine health. */

import * as Plot from "@observablehq/plot";
import { useCallback, useMemo } from "react";
import type { Bench, CrashReport, Metrics, RefreshBench } from "./api";
import { axis, Empty, Figure, Legend, type Theme } from "./chart";
import { megabytes, seconds, whole } from "./format";

const SYSTEMS = ["Incremental engine", "DuckDB full recompute"];

/** The matched benchmark: one small chart per log size, because the crossover moves with it. */
export function RefreshChart({ bench, theme }: { bench: RefreshBench | null; theme: Theme }) {
  if (!bench) return <Empty>Loading the benchmark results.</Empty>;
  if (!bench.available) {
    return <Empty>This benchmark has not been run yet. Run "make bench-refresh" to measure this machine.</Empty>;
  }
  return (
    <>
      <Legend items={SYSTEMS.map((name, i) => ({ name, color: theme.systems[i] }))} />
      <div className="multiples">
        {bench.sizes.map((size) => (
          <RefreshSize key={size.events} size={size} theme={theme} />
        ))}
      </div>
      <div className="table-wide" tabIndex={0} role="region" aria-label="Refresh benchmark results">
        <table>
          <thead>
            <tr>
              <th>Events in the log</th>
              <th>New events per refresh</th>
              <th>Engine, median</th>
              <th>DuckDB, median</th>
              <th>Faster</th>
              <th>Engine peak memory</th>
              <th>DuckDB peak memory</th>
            </tr>
          </thead>
          <tbody>
            {bench.sizes.flatMap((s) =>
              s.cases.map((c) => (
                <tr key={`${s.events}-${c.batch}`}>
                  <td>{whole.format(s.events)}</td>
                  <td>{whole.format(c.batch)}</td>
                  <td>{seconds(c.engine.refresh_s.median)}</td>
                  <td>{seconds(c.duckdb.refresh_s.median)}</td>
                  <td>
                    {c.duckdb_over_engine >= 1
                      ? `engine, ${c.duckdb_over_engine.toFixed(1)}×`
                      : `DuckDB, ${(1 / c.duckdb_over_engine).toFixed(1)}×`}
                  </td>
                  <td>{c.engine.peak_rss_mb.toFixed(0)} MB</td>
                  <td>{c.duckdb.peak_rss_mb.toFixed(0)} MB</td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      </div>
      <p className="caption">
        Measured {bench.run_at.slice(0, 10)} on {bench.hardware.cpu}, {bench.hardware.cores} cores,{" "}
        {bench.hardware.memory_gb} GB. Both stores are on disk. Bars on the chart span the fastest and slowest
        refresh.
      </p>
    </>
  );
}

function RefreshSize({
  size,
  theme,
}: {
  size: Extract<RefreshBench, { available: true }>["sizes"][number];
  theme: Theme;
}) {
  const rows = useMemo(
    () =>
      size.cases.flatMap((c) => [
        { name: SYSTEMS[0], batch: c.batch, ...c.engine.refresh_s },
        { name: SYSTEMS[1], batch: c.batch, ...c.duckdb.refresh_s },
      ]),
    [size],
  );
  const options = useCallback(
    (): Plot.PlotOptions => ({
      marginLeft: 52,
      marginBottom: 40,
      x: { type: "log", label: "New events per refresh", ticks: [1, 100, 10_000], tickFormat: "~s", ...axis() },
      y: {
        type: "log",
        label: "Refresh time",
        grid: true,
        domain: [0.0001, 20],
        ticks: [0.0001, 0.001, 0.01, 0.1, 1, 10],
        tickFormat: (s: number) => (s < 0.001 ? `${s * 1e6} µs` : s < 1 ? `${s * 1e3} ms` : `${s} s`),
        ...axis(),
      },
      color: { domain: SYSTEMS, range: theme.systems.slice(0, 2) },
      marks: [
        Plot.gridY({ stroke: theme.grid, strokeOpacity: 1 }),
        Plot.ruleX(rows, { x: "batch", y1: "min", y2: "max", stroke: "name", strokeWidth: 2, strokeOpacity: 0.5 }),
        Plot.lineY(rows, { x: "batch", y: "median", stroke: "name", strokeWidth: 2 }),
        Plot.dot(rows, {
          x: "batch",
          y: "median",
          fill: "name",
          r: 4,
          stroke: theme.surface,
          strokeWidth: 2,
          tip: true,
          title: (r) =>
            `${r.name}\n${whole.format(r.batch)} new events\nmedian ${seconds(r.median)}\n${seconds(r.min)} to ${seconds(r.max)}`,
        }),
      ],
    }),
    [rows, theme],
  );
  return (
    <figure>
      <figcaption>{whole.format(size.events)} events in the log</figcaption>
      <Figure options={options} height={230} label={`Refresh time by batch size with ${whole.format(size.events)} events`} />
    </figure>
  );
}

const BENCH_NAMES = ["One incremental update", "Full recompute in DuckDB", "Full recompute in Python"];

export function BenchChart({ bench, theme }: { bench: Bench | null; theme: Theme }) {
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
      x: { type: "log", label: "Events in the log", ticks: [1e4, 1e5, 1e6, 1e7], tickFormat: "~s", ...axis() },
      y: { type: "log", label: "Seconds", grid: true, tickFormat: "~g", ...axis() },
      color: { domain: names, range: theme.systems },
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
      <Legend items={names.map((name, i) => ({ name, color: theme.systems[i] }))} />
      <Figure options={options} height={270} label="Time per incremental update against full recompute" />
      <p className="caption">
        Measured {bench.run_at.slice(0, 10)} on {bench.hardware.cpu}, {bench.hardware.cores} cores,{" "}
        {bench.hardware.memory_gb} GB. One update is cheaper than one recompute, but refreshing once per
        batch changes that: see the break-even column.
      </p>
      <div className="table-wide" tabIndex={0} role="region" aria-label="Update and recompute times">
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

export function CrashView({ report, running }: { report: CrashReport | null; running: boolean }) {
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

export function Health({ metrics }: { metrics: Metrics | null }) {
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
          <dd className="hint">{t.hint}</dd>
        </div>
      ))}
    </dl>
  );
}
