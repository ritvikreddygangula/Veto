"""The docs pages hold everything the README used to, and nothing points at a missing place."""

import json
import re
from pathlib import Path

import pytest

from veto.policy import loader

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "ui" / "src" / "pages" / "docs"
NAV = json.loads((ROOT / "ui" / "src" / "data" / "docs.json").read_text())

# Every section the README had before it was cut down, and the docs page that now holds it.
MOVED = {
    "Try it from a clone": "from-a-clone",
    "Rules": "rules",
    "Python SDK": "python-sdk",
    "Observe first": "observe-mode",
    "Dashboard": "dashboard",
    "Approvals": "approvals",
    "Rules that help you write rules": "rule-assistant",
    "Rule versions": "versions",
    "Trusted facts": "trusted-context",
    "Shadow testing": "shadow-testing",
    "Rule suggestions": "suggestions",
    "Automatic activation": "suggestions",
    "Deploying": "deploying",
}
INTEGRATIONS = ["tool-loop", "langchain", "crewai", "mcp-proxy"]


def _pages() -> dict[str, str]:
    return {str(p.relative_to(PAGES).with_suffix("")): p.read_text() for p in PAGES.rglob("*.md")}


def _title(text: str) -> str:
    return re.search(r"^title: (.+)$", text, re.M).group(1).strip("\"'")  # type: ignore[union-attr]


def _headings(text: str) -> set[str]:
    return {h.strip() for h in re.findall(r"^#{2,3} (.+)$", text, re.M)}


def _slug(heading: str) -> str:
    return re.sub(r"[^\w\- ]", "", heading.lower()).strip().replace(" ", "-")


def test_every_old_readme_section_is_on_its_docs_page() -> None:
    pages = _pages()
    for heading, slug in MOVED.items():
        assert slug in pages, f"{slug}.md is missing"
        text = pages[slug]
        assert heading == _title(text) or heading in _headings(text), f"{heading!r} not in {slug}"


def test_there_is_one_page_per_integration() -> None:
    pages = _pages()
    for name in INTEGRATIONS:
        assert f"integrations/{name}" in pages


def test_every_page_is_in_the_sidebar_and_every_sidebar_page_exists() -> None:
    listed = {
        i["href"] for g in NAV["groups"] for i in g["items"] if i["href"].startswith("/docs/")
    }
    on_disk = {"/docs/" if s == "index" else f"/docs/{s}/" for s in _pages()}
    assert listed == on_disk


def test_every_rule_field_is_documented_on_the_rules_page() -> None:
    text = _pages()["rules"]
    for key in sorted(loader._KEYS):
        assert f"`{key}`" in text, f"rule field {key!r} is not documented in rules.md"


@pytest.mark.parametrize("slug", sorted(_pages()))
def test_links_work_on_the_site(slug: str) -> None:
    text = _pages()[slug]
    anchors = {_slug(h) for h in _headings(text)}
    known = {i["href"] for g in NAV["groups"] for i in g["items"]} | {"/numbers/"}
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if target.startswith("#"):
            assert target[1:] in anchors, f"{slug}: no heading for {target}"
        elif target.startswith("/"):
            assert target.split("#")[0] in known, f"{slug}: {target} is not a page on the site"
        else:
            assert target.startswith(("https://", "http://", "mailto:")), (
                f"{slug}: {target} is a path in the repository; link to GitHub instead"
            )


def test_readme_links_every_docs_page_and_only_real_ones() -> None:
    """The short README is the front door: each docs page is one link away, none is stale."""
    site = "https://veto.ritvikreddy.dev"
    readme = (ROOT / "README.md").read_text()
    linked = set(re.findall(re.escape(site) + r"(/[^)\s\]]*)", readme))
    pages = {i["href"] for g in NAV["groups"] for i in g["items"]}
    assert pages - linked == set(), "docs pages the README does not link"
    assert linked - pages - {"/numbers/"} == set(), "README links to pages that do not exist"
    assert len(readme.splitlines()) <= 80
    for local in re.findall(r"\]\((?!https?:|#)([^)]+)\)", readme):
        assert (ROOT / local).exists(), local
