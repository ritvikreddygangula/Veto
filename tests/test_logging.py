import datetime as dt
import json
import logging
import sys

from veto.logging import JsonFormatter


def _record(**extra: object) -> logging.LogRecord:
    rec = logging.LogRecord("veto.test", logging.INFO, __file__, 1, "hello %s", ("world",), None)
    for key, value in extra.items():
        setattr(rec, key, value)
    return rec


def test_json_formatter_fields() -> None:
    line = JsonFormatter().format(_record(run_id="r1"))
    data = json.loads(line)
    assert data["level"] == "INFO"
    assert data["logger"] == "veto.test"
    assert data["msg"] == "hello world"
    assert data["run_id"] == "r1"
    assert dt.datetime.fromisoformat(data["ts"]).tzinfo is not None


def test_json_formatter_handles_unserializable_extra() -> None:
    line = JsonFormatter().format(_record(tags={"a"}, when=dt.datetime(2026, 1, 1)))
    data = json.loads(line)
    assert data["tags"] == "{'a'}"
    assert data["when"] == "2026-01-01 00:00:00"


def test_json_formatter_includes_exception() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        rec = logging.LogRecord(
            "veto.test", logging.ERROR, __file__, 1, "failed", None, sys.exc_info()
        )
    data = json.loads(JsonFormatter().format(rec))
    assert "ValueError: boom" in data["exc"]


def test_json_formatter_drops_uvicorn_color_message() -> None:
    data = json.loads(JsonFormatter().format(_record(color_message="\x1b[1mhi\x1b[0m")))
    assert "color_message" not in data


def test_json_formatter_survives_tuple_keys_cycles_and_nan() -> None:
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    for value in ({("a", "b"): 1}, cyclic, float("nan")):
        line = JsonFormatter().format(_record(payload=value))
        data = json.loads(line)  # must still be one valid JSON object
        assert data["msg"] == "hello world"
        assert isinstance(data["payload"], str)
        assert "NaN" not in line
