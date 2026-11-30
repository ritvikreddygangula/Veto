"""Fixtures for the veto-guard tests."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fakes import FakeServer, respond

from veto_guard import Veto


@pytest.fixture
def server() -> FakeServer:
    return FakeServer(checks=[respond("allow")])


@pytest.fixture
def make_veto(server: FakeServer) -> Iterator[Callable[..., Veto]]:
    made: list[Veto] = []

    def make(**kw: Any) -> Veto:
        veto = Veto("http://veto.test", transport=httpx.MockTransport(server), **kw)
        veto._sleep = lambda _s: None
        made.append(veto)
        return veto

    yield make
    for v in made:
        v.close()
