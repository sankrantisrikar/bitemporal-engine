/**
 * The plane of both times. Every event sits at the week it happened (across) and the week it
 * arrived (up). An event that arrives at once is on the diagonal. Late ones are above it.
 *
 * The as-of day is a vertical line. The two "known" days are horizontal lines. An answer uses
 * only what is left of the vertical line and below its horizontal line, so the shaded
 * rectangles are literally the data behind each answer.
 */

import { type KeyboardEvent, type PointerEvent, useMemo, useRef, useState } from "react";
import type { Plane, TraceEvent } from "./api";
import type { Theme } from "./chart";
import { isoDay, longDate, whole } from "./format";

const W = 560;
const H = 440;
const M = { left: 56, right: 14, top: 34, bottom: 44 };

type Line = "asOf" | "then" | "now";

export function TimePlane({
  plane,
  epoch,
  firstDay,
  lastDay,
  asOf,
  then,
  now,
  claim,
  theme,
  locked,
  onMove,
}: {
  plane: Plane | null;
  epoch: string;
  firstDay: number;
  lastDay: number;
  asOf: number;
  then: number;
  now: number;
  claim: TraceEvent[];
  theme: Theme;
  locked: boolean;
  onMove: (line: Line, day: number) => void;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const [dragging, setDragging] = useState<Line | null>(null);
  const span = lastDay + 7;
  const x = (day: number) => M.left + (day / span) * (W - M.left - M.right);
  const y = (day: number) => H - M.bottom - (day / span) * (H - M.top - M.bottom);

  const cells = useMemo(() => {
    const all = plane?.cells ?? [];
    const top = Math.log(Math.max(2, ...all.map((c) => c.count)));
    return all.map((c) => ({
      ...c,
      step: Math.min(theme.ramp.length - 1, Math.floor((Math.log(c.count) / top) * theme.ramp.length)),
    }));
  }, [plane, theme]);

  const months = useMemo(() => {
    const out: { day: number; label: string }[] = [];
    const start = new Date(epoch);
    for (let i = 0; ; i += 3) {
      const at = Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + i, 1);
      const day = Math.round((at - start.getTime()) / 86_400_000);
      if (day > lastDay) return out;
      out.push({
        day,
        label: new Date(at).toLocaleDateString("en-US", { month: "short", year: "2-digit", timeZone: "UTC" }),
      });
    }
  }, [epoch, lastDay]);

  function dayAt(event: PointerEvent, line: Line): number {
    const box = (svg.current as SVGSVGElement).getBoundingClientRect();
    const px = ((event.clientX - box.left) / box.width) * W;
    const py = ((event.clientY - box.top) / box.height) * H;
    const share =
      line === "asOf"
        ? (px - M.left) / (W - M.left - M.right)
        : (H - M.bottom - py) / (H - M.top - M.bottom);
    return Math.round(share * span);
  }

  function handle(line: Line, value: number, name: string, color: string) {
    const vertical = line === "asOf";
    const at = vertical ? x(value + 1) : y(value + 1);
    const ends = vertical
      ? { x1: at, x2: at, y1: M.top, y2: H - M.bottom }
      : { x1: M.left, x2: W - M.right, y1: at, y2: at };
    const grip = vertical ? { cx: at, cy: H - M.bottom } : { cx: M.left, cy: at };
    const keys: Record<string, number> = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -30, PageUp: 30 };
    return (
      <g
        key={line}
        role="slider"
        tabIndex={locked ? -1 : 0}
        aria-label={name}
        aria-disabled={locked}
        aria-orientation={vertical ? "horizontal" : "vertical"}
        aria-valuemin={vertical ? 0 : firstDay}
        aria-valuemax={lastDay}
        aria-valuenow={value}
        aria-valuetext={longDate(isoDay(epoch, value))}
        className={`handle ${vertical ? "handle-x" : "handle-y"}${dragging === line ? " dragging" : ""}`}
        onPointerDown={(e) => {
          if (locked) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          setDragging(line);
        }}
        onPointerMove={(e) => {
          if (dragging === line) onMove(line, dayAt(e, line));
        }}
        onPointerUp={() => setDragging(null)}
        onPointerCancel={() => setDragging(null)}
        onKeyDown={(e: KeyboardEvent) => {
          if (locked || !(e.key in keys)) return;
          e.preventDefault();
          onMove(line, value + keys[e.key]);
        }}
      >
        <line {...ends} stroke="transparent" strokeWidth={18} />
        <line {...ends} stroke={color} strokeWidth={2} />
        <circle {...grip} r={7} fill={color} stroke={theme.surface} strokeWidth={2} />
      </g>
    );
  }

  const size = ((W - M.left - M.right) / span) * 7;
  const tall = ((H - M.top - M.bottom) / span) * 7;
  const right = x(asOf + 1);
  const floor = H - M.bottom;
  const knownTop = y(now + 1);
  const thenTop = y(then + 1);

  return (
    <figure className="plane">
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} role="group" aria-label="Events by when they happened and when they arrived">
        {months.map((m) => (
          <g key={m.day} className="tick">
            <line x1={x(m.day)} x2={x(m.day)} y1={M.top} y2={floor} stroke={theme.grid} />
            <line x1={M.left} x2={W - M.right} y1={y(m.day)} y2={y(m.day)} stroke={theme.grid} />
            <text x={x(m.day)} y={floor + 20} textAnchor={m.day === 0 ? "start" : "middle"}>
              {m.label}
            </text>
            <text x={M.left - 12} y={y(m.day) + 4} textAnchor="end">
              {m.label}
            </text>
          </g>
        ))}
        {cells.map((c) => {
          const used = c.valid_day <= asOf && c.arrival_day <= now;
          return (
            <rect
              key={`${c.valid_day}-${c.arrival_day}`}
              x={x(c.valid_day)}
              y={y(c.arrival_day + 7)}
              width={Math.max(1, size - 1)}
              height={Math.max(1, tall - 1)}
              fill={used ? theme.ramp[c.step] : theme.grid}
              fillOpacity={claim.length > 0 ? 0.4 : 1}
            >
              <title>
                {`Happened in the week of ${longDate(isoDay(epoch, c.valid_day))}\nArrived in the week of ${longDate(
                  isoDay(epoch, c.arrival_day),
                )}\n${whole.format(c.count)} events`}
              </title>
            </rect>
          );
        })}
        <rect className="region" x={M.left} y={knownTop} width={right - M.left} height={floor - knownTop} fill={theme.now} fillOpacity={0.07} />
        <rect className="region" x={M.left} y={thenTop} width={right - M.left} height={floor - thenTop} fill={theme.then} fillOpacity={0.12} />
        {claim.map((e) => {
          const happened = Math.floor((Date.parse(e.valid_date) - Date.parse(epoch)) / 86_400_000);
          const arrived = (Date.parse(e.system_time) - Date.parse(epoch)) / 86_400_000;
          return (
            <circle
              key={e.seq}
              cx={x(happened + 0.5)}
              cy={y(arrived)}
              r={5.5}
              fill={e.now === "voided" ? theme.surface : theme.text}
              stroke={e.now === "voided" ? theme.text : theme.surface}
              strokeWidth={2}
            >
              <title>{`${e.kind}\nHappened ${longDate(e.valid_date)}\nArrived ${longDate(e.system_time)}`}</title>
            </circle>
          );
        })}
        {handle("asOf", asOf, "As of", theme.text)}
        {handle("now", now, "Known now", theme.now)}
        {handle("then", then, "Known then", theme.then)}
        <text className="axis-name" x={W - M.right} y={H - 6} textAnchor="end">
          When it happened (valid time)
        </text>
        <text className="axis-name" x={0} y={14}>
          When it arrived (transaction time)
        </text>
      </svg>
      <figcaption>
        {claim.length > 0
          ? "Circles are the events of the open record. A hollow circle was retracted."
          : "Each square is a week of events. A stronger blue means more. Squares above the diagonal arrived late. Grey ones are not used by the current answer."}
      </figcaption>
    </figure>
  );
}
