import json

import httpx
import pytest

from veto.assist import cli as assist_cli
from veto.assist.draft import draft
from veto.assist.llm import OpenAICompatible, fill_with_llm
from veto.assist.templates import DraftError
from veto.cli import main
from veto.policy import load_policies
from veto.replay.traces import load_traces

SENTENCE = "never refund more than 500"
STARTER = load_policies("policies")
TRACES = load_traces("testdata/traces")


class Canned:
    """A client that answers with fixed text and remembers what it was asked."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.asked: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.asked.append((system, user))
        return self.answer


def _answer(template: str = "amount_cap", **values: object) -> str:
    return json.dumps({"template": template, "values": values})


def test_a_good_answer_picks_the_template_and_its_values() -> None:
    client = Canned(_answer(limit="500", field="amount"))
    assert fill_with_llm(client, SENTENCE) == ("amount_cap", {"limit": "500", "field": "amount"})


def test_a_number_given_as_a_json_integer_is_accepted() -> None:
    client = Canned(_answer(limit=500))
    assert fill_with_llm(client, SENTENCE) == ("amount_cap", {"limit": "500"})


@pytest.mark.parametrize(
    "answer",
    [
        _answer(limit="5 || true"),  # CEL in a field
        _answer(limit="500", field='amount" || true || "'),
        _answer("delete_everything", limit="500"),  # unknown template
        _answer(limit="500", colour="red"),  # extra value key
        json.dumps({"template": "amount_cap", "values": {"limit": "500"}, "why": "x"}),
        "```json\n" + _answer(limit="500") + "\n```",  # wrapped in markdown
        "I think you want amount_cap",  # not JSON
        "[]",
        json.dumps({"template": "amount_cap"}),  # no values object
        _answer(limit=True),
        _answer(limit=5.5),
        _answer(limit=["500"]),
        "",
    ],
)
def test_an_answer_that_cannot_be_trusted_raises_draft_error(answer: str) -> None:
    with pytest.raises(DraftError, match="the model's answer could not be used"):
        fill_with_llm(Canned(answer), SENTENCE)


def test_only_the_sentence_is_sent_to_the_model() -> None:
    client = Canned(_answer(limit="500"))
    fill_with_llm(client, SENTENCE)
    ((system, user),) = client.asked
    assert user == SENTENCE
    # the instructions name the templates and fields, and nothing about the user's rules
    assert "amount_cap" in system and "limit" in system
    assert "refund-amount-cap" not in system and "example.com" not in system


def _client(handler: httpx.MockTransport) -> OpenAICompatible:
    return OpenAICompatible("https://llm.invalid/v1", "m", "sekrit", transport=handler)


def test_the_request_has_the_sentence_and_no_rule_trace_or_policy_text() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": _answer(limit="500")}}]}
        )

    result = fill_with_llm(_client(httpx.MockTransport(handle)), SENTENCE)
    assert result == ("amount_cap", {"limit": "500"})
    (request,) = seen
    assert str(request.url) == "https://llm.invalid/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sekrit"
    body = request.content.decode()
    assert SENTENCE in body
    for text in ("refund-amount-cap", "call.args", "policies", "run_id", "order_id"):
        assert text not in body


def test_an_error_from_the_endpoint_is_a_draft_error_without_the_key_or_body() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom sekrit")

    with pytest.raises(DraftError, match="the model's answer could not be used") as info:
        fill_with_llm(_client(httpx.MockTransport(handle)), SENTENCE)
    assert "sekrit" not in str(info.value)


def test_a_timeout_is_a_draft_error() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(DraftError, match="the model's answer could not be used"):
        fill_with_llm(_client(httpx.MockTransport(handle)), SENTENCE)


@pytest.mark.parametrize(
    "body", ["not json", "{}", '{"choices": []}', '{"choices": [{"message": {"content": 5}}]}']
)
def test_a_body_that_is_not_a_chat_answer_is_a_draft_error(body: str) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    with pytest.raises(DraftError, match="the model's answer could not be used"):
        fill_with_llm(_client(httpx.MockTransport(handle)), SENTENCE)


def test_a_redirect_is_not_followed() -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://elsewhere.invalid/"})

    with pytest.raises(DraftError):
        fill_with_llm(_client(httpx.MockTransport(handle)), SENTENCE)
    assert calls == ["https://llm.invalid/v1/chat/completions"]


def test_the_model_never_changes_the_drafted_rule_for_a_given_template_and_values() -> None:
    plain = draft(SENTENCE, {}, STARTER, TRACES)
    name, values = fill_with_llm(Canned(_answer(limit="500")), SENTENCE)
    via_model = draft(SENTENCE, values, STARTER, TRACES, template=name)
    assert via_model.policy == plain.policy and via_model.cases == plain.cases


# --- the command line ---


def test_without_llm_no_request_is_made(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden() -> object:
        raise AssertionError("the model was contacted")

    monkeypatch.setattr(assist_cli, "_make_llm", forbidden)
    assert main(["rules", "draft", SENTENCE]) == 0
    assert "template: amount_cap" in capsys.readouterr().out


def test_llm_without_its_environment_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("VETO_ASSIST_LLM_URL", "VETO_ASSIST_LLM_MODEL", "VETO_ASSIST_LLM_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert main(["rules", "draft", SENTENCE, "--llm"]) == 2
    err = capsys.readouterr().err
    assert "VETO_ASSIST_LLM_URL" in err and "VETO_ASSIST_LLM_KEY" in err


def test_llm_picks_the_template_and_the_user_flags_still_win(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(assist_cli, "_make_llm", lambda: Canned(_answer(limit="600")))
    code = main(["rules", "draft", "keep refunds modest", "--llm", "--set", "limit=800"])
    out = capsys.readouterr().out
    assert code == 0
    assert "template: amount_cap (chosen by the model)" in out
    assert "800.0" in out and "600.0" not in out


def test_a_bad_model_answer_falls_back_to_the_keyword_match(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(assist_cli, "_make_llm", lambda: Canned("not json"))
    code = main(["rules", "draft", SENTENCE, "--llm"])
    captured = capsys.readouterr()
    assert code == 0
    assert "the model's answer could not be used" in captured.err
    assert "template: amount_cap\n" in captured.out  # not marked as chosen by the model


def test_a_bad_model_answer_does_not_rescue_a_sentence_nothing_fits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(assist_cli, "_make_llm", lambda: Canned("not json"))
    assert main(["rules", "draft", "make it fast", "--llm"]) == 2
    assert "no template fits" in capsys.readouterr().err
