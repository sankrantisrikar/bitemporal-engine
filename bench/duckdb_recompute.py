"""Full recompute of the three views in DuckDB SQL. The benchmark's batch baseline.

This is a third statement of the rules, next to the engine and the Python oracle. Its
answers are compared with theirs before any timing is reported.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from pathlib import Path

import duckdb

from timemachine.events import Domain, Event
from timemachine.snapshot import Snapshot

_COLUMNS = (
    "event_id",
    "entity_id",
    "kind",
    "valid_day",
    "grp",
    "amount",
    "amended_day",
    "target",
)

_PREPARE = """
CREATE OR REPLACE TEMP TABLE facts AS
WITH voided AS (SELECT DISTINCT entity_id, target FROM ev WHERE kind = 'VOID'),
amend AS (
  SELECT entity_id, target, amended_day, grp, amount,
         row_number() OVER (
           PARTITION BY entity_id, target ORDER BY valid_day DESC, event_id DESC
         ) AS rn
  FROM ev WHERE kind = 'AMEND'
),
corrected AS (
  SELECT e.entity_id, e.event_id, e.kind,
         CASE e.kind WHEN 'OPEN' THEN 0 WHEN 'REJECT' THEN 1 WHEN 'CONTEST' THEN 2
                     WHEN 'SETTLE' THEN 3 ELSE 4 END AS rnk,
         CASE WHEN a.target IS NULL THEN e.valid_day ELSE a.amended_day END AS day,
         CASE WHEN a.target IS NULL THEN e.grp ELSE a.grp END AS grp,
         CASE WHEN a.target IS NULL THEN e.amount ELSE a.amount END AS amount
  FROM ev e
  LEFT JOIN amend a ON a.entity_id = e.entity_id AND a.target = e.event_id AND a.rn = 1
  WHERE e.kind IN ('OPEN', 'REJECT', 'CONTEST', 'SETTLE', 'REVERSE')
    AND NOT EXISTS (
      SELECT 1 FROM voided v WHERE v.entity_id = e.entity_id AND v.target = e.event_id
    )
)
SELECT *, row_number() OVER (PARTITION BY entity_id ORDER BY day, rnk, event_id) AS pos
FROM corrected WHERE day <= $as_of;

CREATE OR REPLACE TEMP TABLE opened AS
SELECT entity_id, arg_min(pos, pos) AS open_pos, arg_min(day, pos) AS open_day,
       arg_min(grp, pos) AS grp, arg_min(amount, pos) AS amount
FROM facts WHERE kind = 'OPEN' GROUP BY entity_id;

CREATE OR REPLACE TEMP TABLE later AS
SELECT f.entity_id, f.kind, f.day, f.pos
FROM facts f JOIN opened o USING (entity_id) WHERE f.pos > o.open_pos;

-- Settled now means: a SETTLE exists after the last REVERSE. The settle day is the first
-- such SETTLE, because a SETTLE on a settled entity is ignored.
CREATE OR REPLACE TEMP TABLE settled AS
WITH last_reverse AS (
  SELECT entity_id, max(pos) AS pos FROM later WHERE kind = 'REVERSE' GROUP BY entity_id
)
SELECT l.entity_id, arg_min(l.day, l.pos) AS settle_day
FROM later l LEFT JOIN last_reverse r USING (entity_id)
WHERE l.kind = 'SETTLE' AND l.pos > coalesce(r.pos, 0)
GROUP BY l.entity_id;
"""

_REJECTION = """
WITH first_decision AS (
  SELECT entity_id, arg_min(kind, pos) AS kind
  FROM later WHERE kind IN ('REJECT', 'SETTLE') GROUP BY entity_id
)
SELECT o.grp,
       year($epoch::DATE + o.open_day::INTEGER) * 12
         + month($epoch::DATE + o.open_day::INTEGER) - 1 AS month,
       count(*) FILTER (WHERE d.kind = 'REJECT') AS rejected,
       count(*) AS decided
FROM first_decision d JOIN opened o USING (entity_id)
GROUP BY 1, 2
"""

_SETTLE = """
WITH vals AS (
  SELECT o.grp, least(s.settle_day - o.open_day, $cap - 1) AS days
  FROM settled s JOIN opened o USING (entity_id)
),
ranked AS (
  SELECT grp, days,
         row_number() OVER (PARTITION BY grp ORDER BY days) AS rn,
         count(*) OVER (PARTITION BY grp) AS n
  FROM vals
)
SELECT grp, any_value(n),
       max(days) FILTER (WHERE rn = greatest(1, (50 * n + 99) // 100)),
       max(days) FILTER (WHERE rn = greatest(1, (90 * n + 99) // 100))
FROM ranked GROUP BY grp
"""

_AGING = """
SELECT CASE WHEN $as_of - o.open_day <= 30 THEN 0 WHEN $as_of - o.open_day <= 60 THEN 1
            WHEN $as_of - o.open_day <= 90 THEN 2 ELSE 3 END AS bucket,
       count(*), sum(o.amount)::BIGINT
FROM opened o WHERE NOT EXISTS (SELECT 1 FROM settled s WHERE s.entity_id = o.entity_id)
GROUP BY 1
"""


def write_csv(path: Path, bodies: Iterable[bytes]) -> int:
    """Write canonical event bodies as CSV rows. Returns the row count."""
    count = 0
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(_COLUMNS)
        for body in bodies:
            raw = json.loads(body)
            event = Event.from_body(body)
            out.writerow(
                [
                    event.event_id,
                    raw["entity_id"],
                    raw["kind"],
                    raw["valid_day"],
                    raw["group"],
                    raw["amount_cents"],
                    raw["amended_day"],
                    raw["target"],
                ]
            )
            count += 1
    return count


def load(conn: duckdb.DuckDBPyConnection, csv_path: Path) -> None:
    conn.execute(
        "CREATE OR REPLACE TABLE ev AS SELECT * FROM read_csv(?, header = true, columns = {"
        "'event_id': 'VARCHAR', 'entity_id': 'VARCHAR', 'kind': 'VARCHAR', "
        "'valid_day': 'INTEGER', 'grp': 'VARCHAR', 'amount': 'BIGINT', "
        "'amended_day': 'INTEGER', 'target': 'VARCHAR'})",
        [str(csv_path)],
    )


def load_events(conn: duckdb.DuckDBPyConnection, events: Iterable[Event]) -> None:
    """Load a small list of events directly. Used by tests."""
    conn.execute(
        "CREATE OR REPLACE TABLE ev (event_id VARCHAR, entity_id VARCHAR, kind VARCHAR, "
        "valid_day INTEGER, grp VARCHAR, amount BIGINT, amended_day INTEGER, target VARCHAR)"
    )
    rows = [
        (e.event_id, e.entity_id, e.kind.value, e.valid_day, e.group, e.amount_cents,
         e.amended_day, e.target)
        for e in events
    ]  # fmt: skip
    if rows:
        conn.executemany("INSERT INTO ev VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)


def append(conn: duckdb.DuckDBPyConnection, events: list[Event], csv_path: Path) -> None:
    """Add new events to ev in one durable commit, by the faster route for the batch size.

    One prepared INSERT is quickest for a few rows. Past that, a bulk load from CSV is.
    """
    if len(events) < 20:
        conn.execute("BEGIN")
        conn.executemany(
            "INSERT INTO ev VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (e.event_id, e.entity_id, e.kind.value, e.valid_day, e.group, e.amount_cents,
                 e.amended_day, e.target)
                for e in events
            ],
        )  # fmt: skip
        conn.execute("COMMIT")
        return
    write_csv(csv_path, (e.body for e in events))
    conn.execute("INSERT INTO ev SELECT * FROM read_csv(?, header = true, all_varchar = true)",
                 [str(csv_path)])  # fmt: skip
    csv_path.unlink()


def snapshot(conn: duckdb.DuckDBPyConnection, domain: Domain, as_of: int) -> Snapshot:
    """Recompute all three views from the ev table. This is what the benchmark times."""
    for statement in _PREPARE.split(";\n\n"):
        params = {"as_of": as_of} if "$as_of" in statement else {}
        conn.execute(statement, params)
    epoch = domain.epoch.isoformat()
    rejection = {
        (grp, int(month)): (int(rejected), int(decided))
        for grp, month, rejected, decided in conn.execute(_REJECTION, {"epoch": epoch}).fetchall()
    }
    settle = {
        grp: (int(n), int(p50), int(p90))
        for grp, n, p50, p90 in conn.execute(_SETTLE, {"cap": domain.dts_cap}).fetchall()
    }
    aging = [(0, 0)] * 4
    for bucket, count, cents in conn.execute(_AGING, {"as_of": as_of}).fetchall():
        aging[int(bucket)] = (int(count), int(cents))
    return Snapshot(rejection, settle, tuple(aging))
