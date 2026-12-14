import os
from pathlib import Path

import pytest
from hypothesis import settings

# dev: quick local runs. ci: what CI runs (spec section 17 asks for at least 2000).
# long: occasional deep run, HYPOTHESIS_PROFILE=long make test.
settings.register_profile("dev", max_examples=200, deadline=None)
settings.register_profile("ci", max_examples=2000, deadline=None)
settings.register_profile("long", max_examples=20000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))


@pytest.fixture(autouse=True)
def _ignore_the_checkouts_own_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """`veto init` in a clone writes ./.env; `main()` loads it, which would hand the CLI tests
    an admin token they expect to be missing. Tests that load a .env use their own folder."""
    from veto import cli

    real = cli.load_dotenv
    own = (Path(__file__).resolve().parent.parent / ".env").resolve()

    def load(path: Path) -> None:
        if Path(path).resolve() != own:
            real(path)

    monkeypatch.setattr(cli, "load_dotenv", load)
