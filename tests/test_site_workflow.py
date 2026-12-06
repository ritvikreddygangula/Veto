"""The product page may only be published from main, after its own tests pass."""

import json
import re
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "site.yml"
WRANGLER = REPO / "ui" / "wrangler.jsonc"


def _load() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text())
    return data


def _wrangler() -> dict[str, Any]:
    # JSONC: drop whole-line comments, then it is JSON.
    text = re.sub(r"^\s*//.*$", "", WRANGLER.read_text(), flags=re.M)
    data: dict[str, Any] = json.loads(text)
    return data


def test_only_main_can_deploy_and_only_after_the_build() -> None:
    deploy = _load()["jobs"]["deploy"]
    assert deploy["if"] == "github.ref == 'refs/heads/main' && github.event_name != 'pull_request'"
    assert deploy["needs"] == "build"
    assert deploy["environment"]["name"] == "cloudflare"


def test_nothing_in_the_workflow_can_write_to_the_repo() -> None:
    wf = _load()
    assert wf["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in wf["jobs"].values())


def test_the_built_site_is_tested_before_it_is_uploaded() -> None:
    steps = _load()["jobs"]["build"]["steps"]
    runs = [str(s.get("run", "")) for s in steps]
    tested = runs.index("npm test")
    assert runs.index("npm run build") < tested
    uploaded = next(i for i, s in enumerate(steps) if "upload-artifact" in s.get("uses", ""))
    assert tested < uploaded
    assert steps[uploaded]["with"]["path"] == "ui/dist"


def test_the_deploy_ships_exactly_the_tested_files() -> None:
    steps = _load()["jobs"]["deploy"]["steps"]
    uses = [str(s.get("uses", "")) for s in steps]
    assert not any("setup-node" in u for u in uses), "the deploy must not build again"
    fetched = next(s for s in steps if "download-artifact" in s.get("uses", ""))
    assert fetched["with"]["path"] == "ui/dist"
    wrangler = next(s for s in steps if "wrangler-action" in s.get("uses", ""))
    assert wrangler["with"]["workingDirectory"] == "ui"
    assert wrangler["with"]["command"] == "deploy"
    assert wrangler["with"]["apiToken"] == "${{ secrets.CLOUDFLARE_API_TOKEN }}"


def test_the_site_is_served_only_at_its_own_domain_with_its_own_404() -> None:
    w = _wrangler()
    assert w["assets"] == {
        "directory": "./dist",
        "not_found_handling": "404-page",
        "html_handling": "auto-trailing-slash",
    }
    assert w["routes"] == [{"pattern": "veto.ritvikreddy.dev", "custom_domain": True}]
    assert w["workers_dev"] is False
    assert "main" not in w, "static files only, no Worker code"


def test_the_page_is_built_for_that_domain() -> None:
    config = (REPO / "ui" / "astro.config.mjs").read_text()
    assert "site: 'https://veto.ritvikreddy.dev'" in config
    assert "base:" not in config


def test_a_rule_or_data_change_rebuilds_the_page() -> None:
    triggers = _load()[True]  # YAML 1.1 reads the bare key `on` as True
    for event in ("push", "pull_request"):
        assert {"ui/**", "policies/starter.yaml"} <= set(triggers[event]["paths"])
    assert triggers["push"]["branches"] == ["main"]
