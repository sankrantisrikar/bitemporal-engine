PY := .venv/bin/python

.PHONY: install lint test test-thorough test-e2e mutation bench bench-refresh demo reset-demo replay record dashboard clean

install:
	python3 -m venv .venv
	$(PY) -m pip install -q -e ".[dev]"

lint:
	$(PY) -m ruff check .
	$(PY) -m ruff format --check .
	$(PY) -m mypy

test:
	$(PY) -m pytest

test-thorough:
	HYPOTHESIS_PROFILE=thorough $(PY) -m pytest

bench:
	$(PY) -m bench.run

# The same refresh job for the engine and for DuckDB, with peak memory.
bench-refresh:
	$(PY) -m bench.refresh

mutation:
	$(PY) tools/mutation_check.py

dashboard:
	cd dashboard && npm ci && npm run build

demo: dashboard
	$(PY) -m timemachine_api.demo

# Deletes the three demo logs, including any corrections you sent, and seeds them again.
reset-demo:
	rm -rf data/claims data/cards data/orders data/crashlab
	$(MAKE) demo

test-e2e: dashboard
	cd dashboard && npm run build:replay && npx playwright install chromium && npx playwright test

# Play the recorded demo with no engine running.
replay:
	cd dashboard && npm ci && npm run build:replay && npx vite preview --outDir dist-replay --port 8001

# Record the replay, the video and the screenshots again from the live app.
record:
	cd dashboard && npm ci && npx playwright install chromium && npm run record

clean:
	rm -rf data .pytest_cache .mypy_cache .ruff_cache .hypothesis dashboard/dist dashboard/dist-replay
