import * as Plot from "@observablehq/plot";
import { type ReactNode, useEffect, useRef, useState } from "react";

export type Theme = {
  dark: boolean;
  series: string[];
  ramp: string[];
  text: string;
  muted: string;
  grid: string;
  surface: string;
  then: string;
  now: string;
  systems: string[]; // never the then and now hues, which already mean something
};

const LIGHT: Theme = {
  dark: false,
  series: ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"],
  ramp: ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"],
  text: "#16202e",
  muted: "#5b6472",
  grid: "#e3e6ea",
  surface: "#ffffff",
  then: "#c9500f",
  now: "#1b64be",
  systems: ["#6a4ce2", "#00b894", "#f2a600"],
};

const DARK: Theme = {
  dark: true,
  series: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23"],
  ramp: ["#0e3d7e", "#1757ac", "#257de0", "#6aabf1", "#b6d5f8"],
  text: "#eceef1",
  muted: "#9aa2ae",
  grid: "#2c323b",
  surface: "#191d23",
  then: "#f0874b",
  now: "#6aabf1",
  systems: ["#9887ef", "#00a888", "#d28e05"],
};

export function useTheme(): Theme {
  const query = "(prefers-color-scheme: dark)";
  const [dark, setDark] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const onChange = () => setDark(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  return dark ? DARK : LIGHT;
}

/** Renders an Observable Plot figure at the width of its container. */
export function Figure({
  options,
  height,
  label,
}: {
  options: (width: number) => Plot.PlotOptions;
  height: number;
  label: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => {
      setWidth(Math.floor(entry.contentRect.width));
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const node = host.current;
    if (!node || width === 0) return;
    const figure = Plot.plot({
      ...options(width),
      width,
      height,
      style: { background: "transparent", fontFamily: "inherit", fontSize: "12px" },
    });
    // Plot labels its groups, which have no role that allows a label. The figure's own label
    // and the table view carry the meaning.
    for (const part of figure.querySelectorAll("g[aria-label]")) part.removeAttribute("aria-label");
    figure.setAttribute("role", "img");
    figure.setAttribute("aria-label", label);
    node.replaceChildren(figure);
    return () => figure.remove();
  }, [options, width, height, label]);

  return <div ref={host} className="figure" style={{ minHeight: height }} />;
}

export function Legend({ items }: { items: { name: string; color: string }[] }) {
  return (
    <ul className="legend">
      {items.map((item) => (
        <li key={item.name}>
          <span className="swatch" style={{ background: item.color }} />
          {item.name}
        </li>
      ))}
    </ul>
  );
}

export function DataTable({
  columns,
  rows,
}: {
  columns: string[];
  rows: (string | number)[][];
}) {
  return (
    <details className="table-view">
      <summary>Show as table</summary>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Chart data">
        <table>
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export function Empty({ children }: { children: string }) {
  return <p className="empty">{children}</p>;
}

export function axis() {
  return { tickSize: 0, labelArrow: "none" as const };
}

export function Panel({
  id,
  title,
  note,
  wide,
  children,
}: {
  id: string;
  title: string;
  note?: ReactNode;
  wide?: boolean;
  children: ReactNode;
}) {
  return (
    <section id={id} className={wide ? "panel wide" : "panel"} aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>{title}</h2>
      {note ? <p className="note">{note}</p> : null}
      {children}
    </section>
  );
}
