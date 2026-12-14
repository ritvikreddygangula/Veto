import { call } from "../api.js";
import { h, setChildren, argText, clock, pill, shortId, timeAgo, chips, ordinal, money } from "../dom.js";

const DECISIONS = ["", "allow", "block", "require_approval"];
const STATUSES = ["", "succeeded", "failed", "pending_approval", "approved", "denied"];

export function mountCalls(root, ctx) {
  const f = { tool: "", decision: "", status: "", run_id: "" };
  const tbody = h("tbody");
  const more = h("div", { class: "more" });
  let cursor = null;
  let opener = null;

  const field = (label, name, options) => {
    const id = `f-${name}`;
    const input = options
      ? h("select", { id, on: { change: (e) => { f[name] = e.target.value; load(true); } } }, options.map((o) => h("option", { value: o }, o ? o.replaceAll("_", " ") : "any")))
      : h("input", { id, type: "text", autocomplete: "off", placeholder: "any", on: { change: (e) => { f[name] = e.target.value.trim(); load(true); } } });
    return h("div", { class: "field" }, h("label", { for: id }, label), input);
  };

  setChildren(root,
    h("header", {}, h("h1", {}, "Calls"), h("p", { class: "lede" }, "Every check, newest first. Open one for the full receipt.")),
    h("div", { class: "filters" }, field("Tool", "tool"), field("Decision", "decision", DECISIONS), field("Status", "status", STATUSES), field("Run", "run_id")),
    h("table", { class: "table" },
      h("thead", {}, h("tr", {}, ["When", "Tool", "Arguments", "Decision", "Status"].map((t) => h("th", { scope: "col" }, t)))), tbody),
    more);

  async function load(reset) {
    if (reset) { cursor = null; tbody.replaceChildren(); }
    const q = new URLSearchParams({ limit: "50" });
    for (const [k, v] of Object.entries(f)) if (v) q.set(k, v);
    if (cursor) q.set("before", cursor);
    try {
      const data = await call("GET", `/v1/admin/calls?${q}`);
      for (const c of data.calls) tbody.append(row(c));
      cursor = data.next;
      if (!tbody.children.length) setChildren(more, h("div", { class: "empty" }, h("h2", {}, "No calls match."), h("p", {}, "Change a filter, or wait for an agent to call /v1/check.")));
      else setChildren(more, cursor ? h("button", { class: "btn quiet", type: "button", on: { click: () => load(false) } }, "Load more") : null);
    } catch (err) { ctx.toast(err.message || "Could not load calls.", true); }
  }

  function row(c) {
    const open = () => drawer(c.call_id, tr);
    const tr = h("tr", { on: { click: open } },
      h("td", { class: "mono muted" }, clock(c.created_at)),
      h("td", {}, h("button", { class: "row-btn", type: "button", "aria-label": `Open ${c.tool} call ${shortId(c.call_id)}`, on: { click: (e) => { e.stopPropagation(); open(); } } }, c.tool)),
      h("td", { class: "args mono", title: argText(c.args) }, argText(c.args)),
      h("td", {}, pill(c.decision), c.observed ? h("span", { class: "would" }, `would have been ${c.observed === "block" ? "blocked" : "held"}`) : null),
      h("td", {}, pill(c.status)));
    return tr;
  }

  function drawer(id, from) {
    opener = from;
    const body = h("div", { class: "stack" }, h("div", { class: "skeleton" }));
    const close = () => { wrap.remove(); document.removeEventListener("keydown", onKey); const b = from.querySelector("button"); if (b) b.focus(); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    const wrap = h("div", { class: "drawer-wrap", on: { click: (e) => { if (e.target === wrap) close(); } } },
      h("aside", { class: "drawer", role: "dialog", "aria-modal": "true", "aria-label": "Call receipt" },
        h("button", { class: "btn quiet", type: "button", on: { click: close } }, "Close"), body));
    document.addEventListener("keydown", onKey);
    document.body.append(wrap);
    wrap.querySelector("button").focus();
    call("GET", `/v1/admin/calls/${id}`).then((r) => setChildren(body, receipt(r))).catch((err) => setChildren(body, h("p", { class: "error" }, err.message)));
  }

  load(true);
  return { unmount() { for (const d of document.querySelectorAll(".drawer-wrap")) d.remove(); } };
}

function kv(label, value) { return h("div", {}, h("dt", { class: "label" }, label), h("dd", {}, value)); }

function receipt(r) {
  const hist = r.user_history;
  return [
    h("h2", {}, r.tool),
    h("div", { class: "row" }, pill(r.decision), pill(r.status), r.observed ? h("span", { class: "would" }, `observe mode: rules said ${r.observed}`) : null),
    chips(r.args),
    h("dl", { class: "kv" },
      kv("Call", r.call_id), kv("Run", r.run_id || "none"), kv("Agent", r.agent_id || "unnamed"),
      kv("Asked", `${clock(r.created_at)} (${timeAgo(r.created_at)})`), kv("Policy version", r.policy_version ? shortId(r.policy_version) : "none"),
      r.reviewer ? kv("Reviewed by", `${r.reviewer}${r.review_reason ? `: ${r.review_reason}` : ""}`) : null),
    h("h3", {}, "Why"),
    (r.violations || []).length
      ? h("ul", { class: "recent" }, r.violations.map((v) => h("li", {}, h("span", {}, v.message || v.policy_id, v.fix ? h("span", { class: "muted" }, ` Next step told to the agent: ${nextStep(v.fix)}`) : null), h("span", { class: "muted mono" }, v.policy_id))))
      : h("p", { class: "muted" }, "No rule fired."),
    (r.run_before || []).length ? [h("h3", {}, "Earlier in this run"), h("ul", { class: "recent" }, r.run_before.map((p) => h("li", {}, h("span", {}, p.tool), h("span", { class: "muted" }, pill(p.status)))))] : null,
    hist ? [h("h3", {}, `${ordinal(hist.nth)} ${hist.tool} from this user in ${hist.days} days`),
      h("p", { class: "muted" }, `${hist.counts.total} earlier calls${hist.amount_total !== null ? `, ${money(hist.amount_total)} in amounts` : ""}.`)] : null,
  ];
}

function nextStep(fix) {
  return [fix.tool ? `call ${fix.tool}.` : "", fix.hint || ""].filter(Boolean).join(" ");
}
