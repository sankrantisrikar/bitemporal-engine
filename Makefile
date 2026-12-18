PY := .venv/bin/python

.PHONY: install lint test test-thorough bench demo dashboard clean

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

dashboard:
	cd dashboard && npm ci && npm run build

demo: dashboard
	$(PY) -m timemachine_api.demo

clean:
	rm -rf data .pytest_cache .mypy_cache .ruff_cache .hypothesis dashboard/dist
