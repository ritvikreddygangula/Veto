import json
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict
from starlette.requests import Request

from veto.api.body import parse_body, read_json_object
from veto.api.errors import ApiError


def _request(*chunks: bytes) -> Request:
    parts = list(chunks)

    async def receive() -> dict[str, Any]:
        if parts:
            return {"type": "http.request", "body": parts.pop(0), "more_body": bool(parts)}
        return {"type": "http.disconnect"}

    scope = {"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""}
    return Request(scope, receive)


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tool: str


async def test_reads_object() -> None:
    assert await read_json_object(_request(b'{"a": 1}')) == {"a": 1}


async def test_reads_chunked_body() -> None:
    assert await read_json_object(_request(b'{"a"', b": 1}")) == {"a": 1}


async def test_malformed_json_is_400() -> None:
    with pytest.raises(ApiError) as exc:
        await read_json_object(_request(b"{nope"))
    assert (exc.value.status, exc.value.code) == (400, "invalid_request")


@pytest.mark.parametrize("body", [b"[1]", b'"x"', b"1", b"null"])
async def test_non_object_is_400(body: bytes) -> None:
    with pytest.raises(ApiError) as exc:
        await read_json_object(_request(body))
    assert exc.value.status == 400
    assert "object" in exc.value.message


async def test_deeply_nested_body_raises_400() -> None:
    body = b"[" * 10_000 + b"]" * 10_000
    with pytest.raises(ApiError) as exc:
        await read_json_object(_request(body))
    assert exc.value.status == 400
    assert "nested too deeply" in exc.value.message


@pytest.mark.parametrize("const", ["NaN", "Infinity", "-Infinity"])
async def test_non_finite_numbers_are_400(const: str) -> None:
    with pytest.raises(ApiError) as exc:
        await read_json_object(_request(f'{{"args": {{"x": {const}}}}}'.encode()))
    assert exc.value.status == 400
    assert const in exc.value.message


@pytest.mark.parametrize("n", [2**64, -(2**63) - 1])
async def test_huge_ints_are_400_with_path(n: int) -> None:
    body = json.dumps({"args": {"items": [{"n": n}]}}).encode()
    with pytest.raises(ApiError) as exc:
        await read_json_object(_request(body))
    assert exc.value.status == 400
    assert "integer out of range at args.items[0].n" in exc.value.message


@pytest.mark.parametrize("n", [2**64 - 1, -(2**63)])
async def test_ints_at_the_edges_are_accepted(n: int) -> None:
    assert await read_json_object(_request(json.dumps({"n": n}).encode())) == {"n": n}


async def test_absurdly_long_int_literal_is_400() -> None:
    with pytest.raises(ApiError) as exc:
        await read_json_object(_request(b'{"n": ' + b"9" * 5000 + b"}"))
    assert exc.value.status == 400


async def test_oversized_body_is_413() -> None:
    with pytest.raises(ApiError) as exc:
        await read_json_object(_request(b'{"a": "' + b"x" * 100 + b'"}'), limit=50)
    assert (exc.value.status, exc.value.code) == (413, "payload_too_large")


async def test_parse_body_validates_model() -> None:
    assert (await parse_body(_request(b'{"tool": "t"}'), _M)).tool == "t"


async def test_parse_body_reports_first_validation_error_with_field() -> None:
    with pytest.raises(ApiError) as exc:
        await parse_body(_request(b'{"tool": 5}'), _M)
    assert exc.value.status == 400
    assert exc.value.message.startswith("tool: ")


async def test_parse_body_rejects_unknown_field() -> None:
    with pytest.raises(ApiError) as exc:
        await parse_body(_request(b'{"tool": "t", "zzz": 1}'), _M)
    assert exc.value.status == 400
    assert "zzz" in exc.value.message
