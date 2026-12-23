# ADR 6: Two times on one plane, and a replay made of recorded answers

## Context

The first dashboard had one "as known" slider. To compare two reports you moved it and
remembered the old number. The project also needed a demo that opens without a server.

## Decision

- **Three controls.** One as-of day, and two known days called then and now. Every panel
  compares the same question at both. Orange always means then. Blue always means now.
- **The plane is the control.** Events are drawn by the week they happened and the week they
  arrived. The as-of day is a vertical line and the known days are horizontal ones, so the
  data behind an answer is the rectangle below and to the left. The same three values are
  also plain sliders.
- **Corrections go to the real log.** The form posts to the same ingest endpoint as any other
  source, one day after the newest event. There is no sandbox copy and no undo, because the
  log is append-only. `make reset-demo` deletes the demo data and seeds it again.
- **The static demo replays recorded responses.** `npm run record` drives the live app and
  saves each API response. The replay build serves those and nothing else. It is labelled as
  a recording, its controls are locked, and a question that was not recorded is an error.

## Options rejected

| Option | Why not |
|---|---|
| Port the engine to TypeScript for a static demo | A second implementation of the rules to keep correct, and the demo would no longer show this engine. |
| Run the Python engine in the browser with Pyodide | It would be live, but a visitor waits for a Python runtime to download before seeing anything. Worth another look if the static demo needs free exploration. |
| Host the API | Needs a paid or sleeping server, and the correction form would let strangers write to it. |
| Answer unrecorded questions with the nearest recorded one | The page would show a number for a question nobody asked. |

## Consequences

- The replay shows one path through one dataset. Everything else needs a local run.
- A change to the API or the demo script means recording again. The replay tests fail if the
  recording no longer covers the demo.
