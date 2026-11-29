.PHONY: install lint format typecheck test run validate replay sdk-test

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

run:
	uv run veto serve

validate:
	@echo "veto validate arrives with the policy engine"

replay:
	@echo "veto test arrives with trace replay"

sdk-test:
	@echo "the veto-guard SDK arrives later"
