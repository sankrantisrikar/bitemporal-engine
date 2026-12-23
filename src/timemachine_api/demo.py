"""Seed the three synthetic datasets if they are empty, then serve the API and dashboard.

Run with: python -m timemachine_api.demo
"""

from __future__ import annotations

import os
from itertools import groupby
from pathlib import Path

import uvicorn

from timemachine.datasets import DATASETS
from timemachine.engine import Engine
from timemachine.generator import DAY_US, GenConfig, generate
from timemachine_api.app import DOMAIN, create_app

ENTITIES = 12_000


def seed(data_dir: Path, entities: int = ENTITIES) -> None:
    """Ingest each dataset's stream in arrival order. Does nothing for a non-empty log."""
    for n, (key, dataset) in enumerate(DATASETS.items()):
        engine = Engine(data_dir / key, DOMAIN, checkpoint_every=1000, retain=None)
        if engine.log.head_seq == 0:
            cfg = GenConfig(domain=DOMAIN, dataset=dataset, seed=7 + n, entities=entities)
            arrived = generate(cfg)
            # One batch per arrival day. A batch has one system time, so batching across
            # days would stamp events days later than they arrived.
            for _, day in groupby(arrived, key=lambda a: a.system_time // DAY_US):
                batch = list(day)
                engine.ingest([a.event for a in batch], batch[-1].system_time)
            print(f"seeded {key}: {engine.log.head_seq} events")
        engine.close()


def main() -> None:
    data_dir = Path(os.environ.get("TM_DATA", "data"))
    static_dir = Path(os.environ.get("TM_STATIC", "dashboard/dist"))
    bench_dir = Path(os.environ.get("TM_BENCH", "bench/results"))
    seed(data_dir)
    app = create_app(data_dir, static_dir, bench_dir)
    host = os.environ.get("TM_HOST", "127.0.0.1")
    uvicorn.run(app, host=host, port=int(os.environ.get("TM_PORT", "8000")))


if __name__ == "__main__":
    main()
