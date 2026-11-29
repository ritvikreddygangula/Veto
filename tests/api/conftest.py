from collections.abc import AsyncIterator

import httpx
import pytest
from fake_store import FakeStore

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import load_policies


@pytest.fixture(scope="session")
def engine() -> Engine:
    return Engine.from_policy_set(load_policies("policies"))


@pytest.fixture
def store() -> FakeStore:
    return FakeStore()


@pytest.fixture
async def client(engine: Engine, store: FakeStore) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(engine, store)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c
