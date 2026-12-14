import { call, ApiError } from "../api.js";
import { h, setChildren, plural, pill } from "../dom.js";

export function mountSuggestions(root, ctx) {
  const hints = h("section", { class: "card" });
  const cards = h("div", { class: "cards" });
  const auto = h("section", { class: "card" });
  setChildren(root,
    h("header", {}, h("h1", {}, "Suggestions"), h("p", { class: "lede" }, "Rules Veto proposes from how you decided. Nothing changes until you accept it.")),
    hints, cards, auto);

  async function load() {
    try {
      const [h1, s, a, acts] = await Promise.all([
        call("GET", "/v1/admin/hints"), call("GET", "/v1/suggestions"),
        call("GET", "/v1/auto").catch(() => ({ tools: [] })), call("GET", "/v1/auto/activations").catch(() => ({ activations: [] }))]);
      setChildren(hints, hintsView(h1));
      setChildren(cards, s.suggestions.length ? s.suggestions.map((x) => card(x)) : h("div", { class: "empty" }, h("h2", {}, "No suggestions yet."), h("p", {}, "Approve or deny with “Approve all like this” and a suggestion shows up here.")));
      setChildren(auto, autoView(a, acts));
    } catch (err) { ctx.toast(err.message || "Could not load suggestions.", true); }
  }

  function card(s) {
    const act = async (path, body, ok) => {
      try { await call("POST", `/v1/suggestions/${s.id || s.suggestion_id}/${path}`, body); ctx.toast(ok); load(); }
      catch (err) { ctx.toast(err instanceof ApiError ? err.message : "That did not go through.", true); }
    };
    const body = { reviewer: ctx.reviewer, reason: "from dashboard" };
    return h("article", { class: "card" },
      h("h2", {}, s.tool || "Suggestion"), pill(s.status || "pending"),
      h("p", { class: "muted" }, s.summary || s.reason || "A proposed rule from repeated decisions."),
      s.stale ? h("p", { class: "note" }, "The rules changed since this was proposed.") : null,
      h("div", { class: "row" },
        h("button", { class: "btn quiet", type: "button", on: { click: () => act("shadow", { actor: ctx.reviewer }, "Shadowing. It compares without changing answers.") } }, "Shadow"),
        h("button", { class: "btn allow", type: "button", on: { click: () => act("accept", body, "Accepted.") } }, "Accept"),
        h("button", { class: "btn deny", type: "button", on: { click: () => act("reject", body, "Rejected.") } }, "Reject")));
  }

  load();
  return { unmount() {} };
}

function hintsView(d) {
  if (!d.hints.length) return [h("h2", {}, "Hints"), h("p", { class: "muted" }, "When you decide the same kind of call the same way three times, a hint shows up here with the exact command to apply it.")];
  return [h("h2", {}, "Hints"), h("ul", { class: "recent" }, d.hints.map((x) => h("li", {},
    h("span", {}, `${x.tool}: ${plural(x.count, "matching decision")} said ${x.outcome}. ${x.reason || ""}`),
    h("span", { class: "cmd" }, x.next_step || ""))))];
}

function autoView(a, acts) {
  return [h("h2", {}, "Auto-activation"),
    h("p", { class: "muted" }, "Read only here. Change it with the CLI."),
    (a.tools || []).length ? h("ul", { class: "recent" }, a.tools.map((t) => h("li", {}, h("span", {}, t.tool), h("span", { class: "muted" }, t.mode)))) : h("p", { class: "muted" }, "No tool is set to auto-activate."),
    (acts.activations || []).length ? h("p", { class: "muted" }, `${plural(acts.activations.length, "activation")} so far.`) : null];
}
