import json
import re
from typing import Any

import httpx
import pytest

LOOKUP = {"run_id": "run_1", "tool": "lookup_order", "args": {"order_id": "A-1001"}}
REFUND = {
    "run_id": "run_1",
    "agent_id": "support-bot",
    "tool": "issue_refund",
    "args": {"order_id": "A-1001", "amount": 42.5},
}


async def test_check_allows_lookup(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", json=LOOKUP)
    assert resp.status_code == 200
    body = resp.json()
    assert body["decision"] == "allow"
    assert body["violations"] == []
    assert body["run_id"] == "run_1"


async def test_refund_without_lookup_is_block_with_violation_body(
    client: httpx.AsyncClient,
) -> None:
    resp = await client.post("/v1/check", json=REFUND)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {
        "call_id",
        "run_id",
        "seq",
        "decision",
        "violations",
        "policy_version",
        "latency_us",
        "observed",
    }
    assert body["decision"] == "block"
    assert body["observed"] is None
    assert body["violations"] == [
        {
            "policy_id": "refund-requires-order-lookup",
            "effect": "block",
            "message": (
                "issue_refund called without a successful lookup_order for the same "
                "order_id in this run."
            ),
            "error": False,
            "fix": {
                "tool": "lookup_order",
                "hint": "Look up this order first, then try the refund again.",
            },
        }
    ]


async def test_check_response_has_call_id_seq_policy_version_latency(
    client: httpx.AsyncClient, engine: Any
) -> None:
    first = (await client.post("/v1/check", json=LOOKUP)).json()
    second = (await client.post("/v1/check", json=REFUND)).json()
    assert re.fullmatch(r"call_[0-9A-HJKMNP-TV-Z]{26}", first["call_id"])
    assert first["call_id"] != second["call_id"]
    assert (first["seq"], second["seq"]) == (1, 2)
    assert first["policy_version"] == engine.policy_version
    assert isinstance(first["latency_us"], int)
    assert first["latency_us"] >= 0


async def test_idempotent_replay_returns_same_call_id(client: httpx.AsyncClient) -> None:
    req = {**LOOKUP, "idempotency_key": "k1"}
    first = await client.post("/v1/check", json=req)
    again = await client.post("/v1/check", json=req)
    assert again.status_code == 200
    assert again.json() == first.json()
    nxt = (await client.post("/v1/check", json={**LOOKUP, "args": {"order_id": "B"}})).json()
    assert nxt["seq"] == 2


async def test_idempotency_conflict_is_409(client: httpx.AsyncClient) -> None:
    await client.post("/v1/check", json={**LOOKUP, "idempotency_key": "k1"})
    resp = await client.post(
        "/v1/check", json={**LOOKUP, "args": {"order_id": "other"}, "idempotency_key": "k1"}
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"


async def test_optional_fields_default(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", json={"run_id": "r", "tool": "anything"})
    assert resp.status_code == 200


# Every failure mode below must be a 400 in the error format, never a 422 or 500.
_NESTED = b'{"run_id": "r", "tool": "t", "args": ' + b"[" * 10_000 + b"]" * 10_000 + b"}"


def _with(**extra: str) -> bytes:
    return json.dumps({"run_id": "r", "tool": "t", **extra}).encode()


BAD_BODIES: list[tuple[str, bytes, str]] = [
    ("unknown_field", b'{"run_id": "r", "tool": "t", "extra": 1}', "extra"),
    ("int_run_id", b'{"run_id": 123, "tool": "t"}', "run_id"),
    ("bad_tool_pattern", b'{"run_id": "r", "tool": "has space"}', "tool"),
    ("empty_tool", b'{"run_id": "r", "tool": ""}', "tool"),
    ("long_run_id", json.dumps({"run_id": "r" * 129, "tool": "t"}).encode(), "run_id"),
    ("missing_run_id", b'{"tool": "t"}', "run_id"),
    ("args_list", b'{"run_id": "r", "tool": "t", "args": [1]}', "args"),
    ("args_null", b'{"run_id": "r", "tool": "t", "args": null}', "args"),
    (
        "agent_id_too_long",
        json.dumps({"run_id": "r", "tool": "t", "agent_id": "a" * 129}).encode(),
        "agent_id",
    ),
    (
        "idem_key_too_long",
        json.dumps({"run_id": "r", "tool": "t", "idempotency_key": "k" * 129}).encode(),
        "idempotency_key",
    ),
    ("trailing_newline_tool", b'{"run_id": "r", "tool": "t\\n"}', "tool"),
    ("idem_key_int", b'{"run_id": "r", "tool": "t", "idempotency_key": 5}', "idempotency_key"),
    ("malformed", b"{nope", "malformed"),
    ("not_object", b"[1, 2]", "object"),
    ("empty_body", b"", "malformed"),
    ("deep_nesting", _NESTED, "nested too deeply"),
    ("nan", b'{"run_id": "r", "tool": "t", "args": {"x": NaN}}', "NaN"),
    ("infinity", b'{"run_id": "r", "tool": "t", "args": {"x": Infinity}}', "Infinity"),
    ("neg_infinity", b'{"run_id": "r", "tool": "t", "args": {"x": -Infinity}}', "-Infinity"),
    ("huge_int", b'{"run_id": "r", "tool": "t", "args": {"x": 18446744073709551616}}', "args.x"),
]


@pytest.mark.parametrize(("name", "body", "needle"), BAD_BODIES, ids=[b[0] for b in BAD_BODIES])
async def test_never_returns_422(
    client: httpx.AsyncClient, name: str, body: bytes, needle: str
) -> None:
    resp = await client.post(
        "/v1/check", content=body, headers={"content-type": "application/json"}
    )
    assert resp.status_code == 400, resp.text
    err = resp.json()["error"]
    assert err["code"] == "invalid_request"
    assert needle in err["message"]


async def test_unknown_field_is_400(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", json={**LOOKUP, "nope": 1})
    assert resp.status_code == 400


async def test_strict_types_reject_int_run_id(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", json={**LOOKUP, "run_id": 123})
    assert resp.status_code == 400
    assert resp.json()["error"]["message"].startswith("run_id: ")


async def test_bad_tool_pattern_is_400(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", json={**LOOKUP, "tool": "bad tool!"})
    assert resp.status_code == 400
    assert "tool: " in resp.json()["error"]["message"]
    assert "pattern" in resp.json()["error"]["message"]


async def test_args_must_be_object(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", json={**LOOKUP, "args": "x"})
    assert resp.status_code == 400


async def test_agent_id_too_long_is_400(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", json={**LOOKUP, "agent_id": "a" * 129})
    assert resp.status_code == 400


async def test_malformed_json_is_400(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", content=b"{")
    assert resp.status_code == 400


async def test_deeply_nested_body_is_400(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/check", content=_NESTED)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"
    assert (await client.get("/healthz")).status_code == 200


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "18446744073709551616"])
async def test_non_finite_and_huge_numbers_are_400(client: httpx.AsyncClient, literal: str) -> None:
    body = f'{{"run_id": "r", "tool": "t", "args": {{"x": {literal}}}}}'.encode()
    resp = await client.post("/v1/check", content=body)
    assert resp.status_code == 400
    message = resp.json()["error"]["message"]
    assert literal in message or "integer out of range at args.x" in message


async def test_body_over_1mib_is_413(client: httpx.AsyncClient) -> None:
    body = json.dumps({"run_id": "r", "tool": "t", "args": {"blob": "x" * 1_048_576}}).encode()
    resp = await client.post("/v1/check", content=body)
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"


async def test_ints_at_uint64_edge_are_accepted(client: httpx.AsyncClient) -> None:
    body = b'{"run_id": "r", "tool": "t", "args": {"x": 18446744073709551615}}'
    resp = await client.post("/v1/check", content=body)
    assert resp.status_code == 200
