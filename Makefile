.PHONY: install lint format typecheck test bench run walkthrough validate replay sdk-test sdk-build db-up db-down test-pg sim demo-agent mcp-test mcp-agent loadtest docker-build docker-run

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
	uv run pytest sdk/python/tests -q -p no:asyncio

sdk-build:
	uv build sdk/python --out-dir dist/sdk

DATABASE_URL ?= postgresql://veto:veto@127.0.0.1:5432/veto
TEST_DATABASE_URL ?= postgresql://veto:veto@127.0.0.1:5432/veto_test

db-up:
	docker compose up -d --wait postgres

db-down:
	docker compose down

test-pg:
	VETO_TEST_DATABASE_URL=$(TEST_DATABASE_URL) uv run pytest -q

sim:
	uv run python sim/generate.py --seed 7 --runs 200 --fault-rate 0.3 --out testdata/traces/generated/seed7.jsonl

chat:
	uv run python sim/chat.py

demo-agent:
	uv run python sim/demo_agent.py --replay sim/cassettes/demo.jsonl

RATE ?= 100
DURATION ?= 60s
LABEL ?=

loadtest:
	RATE=$(RATE) DURATION=$(DURATION) LABEL=$(LABEL) loadtest/run.sh

docker-build:
	docker build -t veto:dev .

# The container binds 0.0.0.0; publish it on host loopback only.
docker-run:
	docker run --rm -p 127.0.0.1:8080:8080 veto:dev

mcp-test:
	uv run pytest mcp_demo tests/test_mcp_isolation.py -q

mcp-agent:
	uv run python -m mcp_demo.agent --replay mcp_demo/cassettes/agent.jsonl

ui-data:
	uv run python ui/scripts/build_data.py

ui-dev:
	cd ui && npm install && npm run dev

ui-build:
	cd ui && npm ci && npm run build
