"""The product page may only claim what the engine and the committed results say."""

import asyncio
import importlib.util
import json
import random
from pathlib import Path
from types import ModuleType

REPO = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "ui_build_data", REPO / "ui" / "scripts" / "build_data.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ui = _load()


def test_committed_data_is_current() -> None:
    assert ui.OUT.read_text(encoding="utf-8") == ui.build(), "run `make ui-data` and commit"


def test_demo_table_matches_the_engine_for_any_order_of_clicks() -> None:
    data = json.loads(ui.OUT.read_text(encoding="utf-8"))
    answers, states = data["demo"]["answers"], data["demo"]["states"]
    engine = ui.load_engine()
    rng = random.Random(9)
    for _ in range(300):
        clicks = [rng.randrange(len(ui.CALLS)) for _ in range(rng.randint(1, 14))]
        counts = [0] * len(ui.CALLS)
        shown = []
        for c in clicks:  # what the page does
            answer = answers[states["".join(map(str, counts))][c]]
            shown.append((answer["decision"], tuple(answer["policies"])))
            counts[c] = min(counts[c] + 1, 2)
        assert shown == asyncio.run(ui.play(engine, clicks)), clicks


def test_demo_shows_all_three_answers_and_that_history_matters() -> None:
    data = json.loads(ui.OUT.read_text(encoding="utf-8"))
    assert {a["decision"] for a in data["demo"]["answers"]} == {
        "allow",
        "block",
        "require_approval",
    }
    ids = [c["id"] for c in data["calls"]]

    def decision(state: str, call: str) -> str:
        table = data["demo"]
        return str(table["answers"][table["states"][state][ids.index(call)]]["decision"])

    assert decision("000000", "refund-40") == "block"
    assert decision("100000", "refund-40") == "allow"
    assert decision("100000", "refund-250") == "require_approval"
