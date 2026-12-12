import json
import shutil
from pathlib import Path

import pytest

from veto.cli import main
from veto.policy import load_policies
from veto.replay.traces import load_traces

SENTENCE = "only email addresses at our domain"


def _draft(*extra: str) -> int:
    return main(["rules", "draft", *extra])


def test_the_done_when_sentence_prints_the_rule_its_cases_and_the_gate_and_writes_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path.parent)  # nothing may be created in the working directory
    before = sorted(p.name for p in tmp_path.parent.iterdir())
    code = main(
        [
            "rules",
            "draft",
            SENTENCE,
            "--set",
            "domain=example.com",
            "--policies",
            str(Path(__file__).parents[2] / "policies"),
            "--traces",
            str(Path(__file__).parents[2] / "testdata/traces"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "template: email_domain" in out
    assert "id: email-only-example-com" in out
    assert "gate: own cases 13/13 pass, existing traces" in out
    assert "0 decisions change" in out
    assert sorted(p.name for p in tmp_path.parent.iterdir()) == before


def test_the_printed_cases_are_json_lines_a_person_can_save(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _draft(SENTENCE, "--set", "domain=example.com") == 0
    out = capsys.readouterr().out
    cases = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
    assert len(cases) == 13
    assert {c["expect"] for c in cases} == {"allow", "block"}


def test_write_rule_adds_it_to_a_copy_of_the_starter_and_the_tests_still_pass(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    copy = tmp_path / "starter.yaml"
    shutil.copy("policies/starter.yaml", copy)
    code = _draft(SENTENCE, "--set", "domain=example.com", "--write-rule", str(copy))
    assert code == 0
    assert "wrote email-only-example-com" in capsys.readouterr().out
    assert "email-only-example-com" in [p.id for p in load_policies(copy).policies]
    assert main(["validate", "--policies", str(copy)]) == 0
    assert main(["test", "--policies", str(copy), "--traces", "testdata/traces"]) == 0


def test_writing_the_same_rule_twice_is_refused_and_exits_1(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    copy = tmp_path / "starter.yaml"
    shutil.copy("policies/starter.yaml", copy)
    args = [SENTENCE, "--set", "domain=example.com", "--write-rule", str(copy)]
    assert _draft(*args) == 0
    after_first = copy.read_text()
    capsys.readouterr()
    assert _draft(*args) == 1  # --policies is ./policies, which lacks it; the file has it
    assert "already exists" in capsys.readouterr().err
    assert copy.read_text() == after_first


def test_write_cases_writes_traces_that_load(tmp_path: Path) -> None:
    cases = tmp_path / "email.jsonl"
    assert _draft(SENTENCE, "--set", "domain=example.com", "--write-cases", str(cases)) == 0
    loaded = load_traces(cases)
    assert len(loaded) == 13


def test_a_missing_value_exits_2_and_names_the_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert _draft(SENTENCE) == 2
    err = capsys.readouterr().err
    assert "--set domain=example.com" in err


def test_a_sentence_no_template_fits_exits_2_and_lists_the_templates(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _draft("make it fast") == 2
    assert "email_domain" in capsys.readouterr().err


def test_a_malformed_set_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert _draft(SENTENCE, "--set", "domain") == 2
    assert "--set" in capsys.readouterr().err


def test_a_failed_gate_prints_why_exits_1_and_writes_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # A rule that blocks refunds over 1 changes decisions the traces already label allow.
    copy = tmp_path / "starter.yaml"
    shutil.copy("policies/starter.yaml", copy)
    before = copy.read_text()
    cases = tmp_path / "cases.jsonl"
    code = _draft(
        "never refund more than 1",
        "--write-rule",
        str(copy),
        "--write-cases",
        str(cases),
    )
    out = capsys.readouterr().out
    assert code == 1
    assert "gate: FAILED" in out
    assert copy.read_text() == before
    assert not cases.exists()


def test_write_rule_into_a_missing_file_exits_1(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code = _draft(
        SENTENCE, "--set", "domain=example.com", "--write-rule", str(tmp_path / "no.yaml")
    )
    assert code == 1
    assert "not a file" in capsys.readouterr().err
