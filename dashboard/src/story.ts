/** The 90 second scripted tour. Times are seconds from the start. */

export type StoryContext = {
  lastDay: number;
  cohortEndDay: number; // the last day of the month the story follows
  monthLabel: string;
  groupName: string;
  entityNoun: string;
  rateLabel: string;
};

export type Sweep = {
  clock: "asOf" | "asKnown";
  from: number;
  to: number;
  seconds: number;
};

export type Step = {
  at: number;
  panel: string;
  caption: string;
  set?: { asOf?: number; asKnown?: number };
  sweep?: Sweep;
  action?: "crash";
};

export const STORY_SECONDS = 90;

export function buildStory(c: StoryContext): Step[] {
  const firstReport = Math.min(c.lastDay, c.cohortEndDay + 5);
  const later = Math.min(c.lastDay, c.cohortEndDay + 150);
  const rate = c.rateLabel.toLowerCase();
  return [
    {
      at: 0,
      panel: "clocks",
      caption:
        `Every number here has two clocks. "As of" is the day in the world you are asking about. ` +
        `"As known" is how much of the data had arrived when you asked.`,
      set: { asOf: c.lastDay, asKnown: c.lastDay },
    },
    {
      at: 10,
      panel: "restatement",
      caption:
        `Wind "as known" back to five days after ${c.monthLabel} closed. ` +
        `This is the ${rate} for ${c.groupName} that would have been reported that day.`,
      set: { asKnown: firstReport },
    },
    {
      at: 22,
      panel: "restatement",
      caption:
        `Now let time pass. Late events keep arriving for ${c.monthLabel}, ` +
        `and the same month's number is restated again and again.`,
      sweep: { clock: "asKnown", from: firstReport, to: later, seconds: 11 },
    },
    {
      at: 35,
      panel: "explain",
      caption:
        `Which events moved it? This list is exact. Each row is one event and its contribution, ` +
        `and the contributions sum to the difference.`,
    },
    {
      at: 47,
      panel: "lateness",
      caption:
        `Why numbers move: most events arrive within a week of happening, ` +
        `but a tail arrives one to three months late.`,
      set: { asKnown: c.lastDay },
    },
    {
      at: 57,
      panel: "aging",
      caption:
        `The other clock. Sweep "as of" and every open ${c.entityNoun} ages across the buckets. ` +
        `No new event arrives. The views answer any day directly.`,
      sweep: {
        clock: "asOf",
        from: Math.max(0, c.cohortEndDay - 20),
        to: Math.min(c.lastDay, c.cohortEndDay + 160),
        seconds: 9,
      },
    },
    {
      at: 68,
      panel: "crash",
      caption:
        `Kill it. A real process ingesting events gets SIGKILL partway. The engine reloads a ` +
        `checkpoint, replays the log, and is compared with a full recompute.`,
      action: "crash",
    },
    {
      at: 80,
      panel: "bench",
      caption:
        `The cost. One incremental update stays flat as data grows. A full recompute grows with it. ` +
        `Batch enough updates between reads and recompute wins. Both are measured.`,
      set: { asOf: c.lastDay },
    },
  ];
}
