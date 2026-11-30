"""The HTTP client: Veto, Run and Decision."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal, Self, overload

import httpx

from veto_guard._json import check_result, normalize_args
from veto_guard.errors import VetoRequestError, VetoUnavailable
from veto_guard.guard import make_guard

if TYPE_CHECKING:
    from veto_guard.guard import GuardDecorator

FailMode = Literal["closed", "open"]
DECISIONS = frozenset({"allow", "block", "require_approval"})
# Only errors raised before the request left this process are retried. Anything later
# (a read timeout, a dropped connection) may have reached the server.
RETRYABLE = (httpx.ConnectError, httpx.ConnectTimeout)
BACKOFF = (0.05, 0.1)


@dataclass(frozen=True)
class Violation:
    policy_id: str
    effect: str
    message: str
    error: bool


@dataclass(frozen=True)
class Decision:
    call_id: str
    run_id: str
    seq: int
    decision: str
    violations: list[Violation]
    policy_version: str
    latency_us: int

    @property
    def allowed(self) -> bool:
        return self.decision == "allow"


class Veto:
    """A connection to one Veto server. Thread-safe like the httpx.Client it wraps."""

    def __init__(
        self,
        base_url: str,
        *,
        agent_id: str = "",
        timeout: float = 0.5,
        fail_mode: FailMode = "closed",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if fail_mode not in ("closed", "open"):
            raise ValueError(f"fail_mode must be 'closed' or 'open', got {fail_mode!r}")
        self.agent_id = agent_id
        self.fail_mode: FailMode = fail_mode
        self._sleep: Callable[[float], None] = time.sleep
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    def start_run(self) -> Run:
        """Start a new run with a fresh id."""
        return Run(self, uuid.uuid4().hex)

    def run(self, run_id: str) -> Run:
        """Use an existing or caller-chosen run id."""
        return Run(self, run_id)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        for attempt in range(len(BACKOFF) + 1):
            try:
                resp = self._http.post(path, json=body)
                break
            except RETRYABLE as exc:
                if attempt == len(BACKOFF):
                    raise VetoUnavailable(f"cannot reach Veto: {exc}") from exc
                self._sleep(BACKOFF[attempt])
            except httpx.TransportError as exc:
                raise VetoUnavailable(f"cannot reach Veto: {exc}") from exc
        if resp.status_code >= 500:
            raise VetoUnavailable(f"Veto answered {resp.status_code}")
        if resp.status_code >= 400:
            raise _request_error(resp)
        return resp


class Run:
    """One agent run. Every check in a run shares its history."""

    def __init__(self, veto: Veto, run_id: str) -> None:
        self.veto = veto
        self.run_id = run_id

    def check(
        self, tool: str, args: dict[str, Any] | None = None, *, idempotency_key: str | None = None
    ) -> Decision:
        """Ask Veto whether this tool call may run. A block is a normal return, not an error."""
        body = {
            "run_id": self.run_id,
            "agent_id": self.veto.agent_id,
            "tool": tool,
            "args": {} if args is None else normalize_args(args),
            "idempotency_key": idempotency_key or uuid.uuid4().hex,
        }
        resp = self.veto._post("/v1/check", body)
        return _parse_decision(resp)

    def report(
        self,
        call_id: str,
        status: Literal["succeeded", "failed"],
        result: dict[str, Any] | None = None,
    ) -> None:
        """Report how an allowed call went, so later policies can see it."""
        result = {} if result is None else result
        check_result(result)
        body = {"status": status, "result": result}
        self.veto._post(f"/v1/calls/{call_id}/result", body)

    @overload
    def guard[**P, R](self, fn: Callable[P, R], /) -> Callable[P, R]: ...
    @overload
    def guard(self, /, *, tool: str | None = None) -> GuardDecorator: ...
    def guard(
        self, fn: Callable[..., Any] | None = None, /, *, tool: str | None = None
    ) -> Callable[..., Any] | GuardDecorator:
        """Wrap a tool so every call is checked first and reported after.

        Use as `@run.guard` (the tool name is the function name) or `@run.guard(tool="x")`.
        """
        decorate = make_guard(self, tool)
        return decorate if fn is None else decorate(fn)


def _request_error(resp: httpx.Response) -> VetoRequestError:
    code, message = f"http_{resp.status_code}", resp.reason_phrase
    try:
        err = resp.json()["error"]
        if isinstance(err["code"], str) and isinstance(err["message"], str):
            code, message = err["code"], err["message"]
    except (ValueError, KeyError, TypeError):
        pass
    return VetoRequestError(resp.status_code, code, message)


def _parse_decision(resp: httpx.Response) -> Decision:
    try:
        data = resp.json()
        decision = Decision(
            call_id=_typed(data["call_id"], str),
            run_id=_typed(data["run_id"], str),
            seq=_typed(data["seq"], int),
            decision=_typed(data["decision"], str),
            violations=[
                Violation(
                    policy_id=_typed(v["policy_id"], str),
                    effect=_typed(v["effect"], str),
                    message=_typed(v["message"], str),
                    error=_typed(v["error"], bool),
                )
                for v in _typed(data["violations"], list)
            ],
            policy_version=_typed(data["policy_version"], str),
            latency_us=_typed(data["latency_us"], int),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise VetoUnavailable(f"unexpected response from Veto: {exc!r}") from None
    if decision.decision not in DECISIONS:
        raise VetoUnavailable(f"unexpected response from Veto: decision {decision.decision!r}")
    return decision


def _typed[T](value: object, kind: type[T]) -> T:
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise TypeError(f"expected {kind.__name__}, got {type(value).__name__}")
    return value
