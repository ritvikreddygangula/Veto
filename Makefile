.PHONY: install lint format typecheck test bench run walkthrough validate replay sdk-test

install:
	uv sync

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy

test:
	uv run pytest -q

bench:
	uv run pytest tests/bench --benchmark-only --benchmark-enable

run:
	uv run veto serve

walkthrough:
	scripts/walkthrough.sh

validate:
	uv run veto validate --policies ./policies

replay:
	uv run veto test --policies ./policies --traces ./testdata/traces

sdk-test:
	@echo "the veto-guard SDK arrives later"
