/**
 * Replay mode: the guided demo without a server.
 *
 * `npm run record` drives the live app through the demo and saves every API response. A build
 * made with VITE_REPLAY=1 serves those saved responses instead of calling the API. Nothing is
 * computed or invented here. A question that was not recorded is an error.
 */

export const REPLAY = import.meta.env.VITE_REPLAY === "1";

type Recording = {
  recorded_at: string;
  commit: string;
  // One map per phase. A phase ends when an event is ingested, because the same question can
  // have a new answer after that.
  phases: Record<string, unknown>[];
};

let recording: Promise<Recording> | null = null;
let phase = 0;

export function loadRecording(): Promise<Recording> {
  recording ??= fetch("./replay.json").then((r) => {
    if (!r.ok) throw new Error("The recording did not load. Reload the page to try again.");
    return r.json() as Promise<Recording>;
  });
  return recording;
}

export function rewind(): void {
  phase = 0;
}

export async function replayed<T>(method: string, url: string): Promise<T> {
  const { phases } = await loadRecording();
  const key = `${method} ${url}`;
  const isIngest = method === "POST" && url.endsWith("/events");
  const from = phase;
  if (isIngest) phase = Math.min(phase + 1, phases.length - 1);
  // An ingest is stored with the phase it opens. Answers that did not change are stored once.
  for (let i = isIngest ? phase : from; i >= 0; i--) {
    if (key in phases[i]) return phases[i][key] as T;
  }
  throw new Error("This question is not in the recording. Run the project locally to ask it.");
}
