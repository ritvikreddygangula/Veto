import { call, ApiError } from "../api.js";
import { h, chips, money, ordinal, pill, plural, timeAgo, setChildren } from "../dom.js";

const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)");

export function mountHeld(root, ctx) {
  const list = h("div", { class: "stack", "aria-live": "off" });
  setChildren(root,
    h("header", {}, h("div", {}, h("h1", {}, "Held"), h("p", { class: "lede" }, "Calls a rule will not let through without a person. The agent is waiting."))),
    list);
  const cases = new Map(); // call_id -> { wrap, card, sig }

  function reconcile(state) {
    if (!state.loaded) {
      if (!list.firstChild) setChildren(list, h("div", { class: "skeleton" }));
      return;
    }
    if (list.querySelector(".skeleton")) list.replaceChildren();
    const ids = new Set(state.held.map((a) => a.call_id));
    for (const [id, entry] of cases) {
      if (!ids.has(id) && !entry.stamping) { entry.wrap.remove(); cases.delete(id); }
    }
    for (const approval of state.held) {
      const entry = cases.get(approval.call_id);
      if (!entry) {
        const wrap = h("div", { class: "collapse" }, card(approval));
        cases.set(approval.call_id, { wrap, stamping: false });
        list.append(wrap);
      }
    }
    const empty = list.querySelector(".empty");
    if (!cases.size && !empty) list.append(emptyState());
    if (cases.size && empty) empty.remove();
  }

  function card(a) {
    const reason = h("input", { type: "text", id: `why-${a.call_id}`, autocomplete: "off", placeholder: "Reason (kept with the decision)" });
    const amount = typeof a.args.amount === "number" ? a.args.amount : null;
    const wide = amount !== null && typeof a.args.category === "string";
    const buttons = [];
    const settle = async (outcome, scope, conditions) => {
      for (const b of buttons) b.disabled = true;
      try {
        const body = { reviewer: ctx.reviewer, reason: reason.value.trim() || (scope === "category" ? "category approved" : ""), scope };
        if (conditions) body.conditions = conditions;
        await call("POST", `/v1/calls/${a.call_id}/${outcome}`, body);
        await verdict(el, a.call_id, outcome === "approve" ? "allow" : "deny");
        ctx.toast(outcome === "approve" ? "Approved. The agent can carry on." : "Denied. The agent is told no.");
        ctx.tick();
      } catch (err) {
        for (const b of buttons) b.disabled = false;
        if (err instanceof ApiError && err.status === 409) { ctx.toast("Someone already decided this call.", true); ctx.tick(); }
        else ctx.toast(err.message || "That did not go through.", true);
      }
    };
    const approve = h("button", { class: "btn allow", type: "button", on: { click: () => settle("approve", "this_call") } }, "Approve");
    const deny = h("button", { class: "btn deny", type: "button", on: { click: () => settle("deny", "this_call") } }, "Deny");
    buttons.push(approve, deny);
    if (wide) {
      const like = h("button", { class: "btn quiet", type: "button", title: `Also approve future ${a.tool} calls up to ${money(amount)} where category is ${a.args.category}`,
        on: { click: () => settle("approve", "category", { arg_max: { amount }, arg_equals: { category: a.args.category } }) } }, "Approve all like this");
      buttons.push(like);
    }
    const el = h("article", { class: "case", "aria-labelledby": `t-${a.call_id}` },
      h("div", { class: "case-main" },
        h("div", { class: "case-top" },
          h("span", { class: "tool", id: `t-${a.call_id}` }, a.tool),
          h("span", { class: "muted" }, `held ${timeAgo(a.created_at)}`)),
        h("div", { class: "amount" }, amount !== null ? money(amount) : a.tool.replaceAll("_", " "), amount !== null ? h("small", {}, "amount") : null),
        chips(a.args),
        h("p", { class: "why" }, (a.violations[0] || {}).message || "A rule holds this call for a person."),
        h("div", { class: "who" },
          h("div", {}, h("span", { class: "label" }, "Agent"), h("span", {}, a.agent_id || "unnamed")),
          h("div", {}, h("span", { class: "label" }, "User"), h("span", {}, (a.context && a.context.user_id) || "not sent"))),
        h("div", { class: "decide" },
          h("label", { class: "sr", for: `why-${a.call_id}` }, "Reason"),
          reason,
          h("div", { class: "row" }, approve, wide ? buttons[2] : null, deny))),
      history(a));
    return el;
  }

  const unsubscribe = ctx.bus.subscribe(reconcile);
  return { unmount() { unsubscribe(); } };

  async function verdict(el, id, kind) {
    const entry = cases.get(id);
    if (entry) entry.stamping = true;
    el.classList.add("stamped");
    el.append(h("div", { class: `stamp ${kind}`, "aria-hidden": "true" }, kind === "allow" ? "Approved" : "Denied"));
    await new Promise((r) => setTimeout(r, REDUCED.matches ? 450 : 750));
    if (!entry) return;
    entry.wrap.classList.add("filing");
    await new Promise((r) => setTimeout(r, REDUCED.matches ? 0 : 280));
    entry.wrap.remove();
    cases.delete(id);
    if (!cases.size) list.append(emptyState());
  }
}

function emptyState() {
  return h("div", { class: "empty" },
    h("h2", {}, "Nothing is waiting for you."),
    h("p", {}, "When a rule holds a call for a person, it shows up here as a case file, with what that user did before."));
}

function history(a) {
  const hist = a.user_history;
  if (!hist) {
    return h("aside", { class: "history" },
      h("span", { class: "label" }, "History"),
      h("p", { class: "muted" }, "No user id came with this call."),
      h("p", { class: "muted" }, "Send context.user_id from your backend and this panel shows how often this user asked before."));
  }
  const user = a.context.user_id;
  const verb = hist.nth === 1 ? `First ${hist.tool} from ${user}` : `${ordinal(hist.nth)} ${hist.tool} from ${user}`;
  return h("aside", { class: "history", "aria-label": `History of ${user}` },
    h("span", { class: "label" }, `Last ${plural(hist.days, "day")}`),
    h("div", { class: `nth${hist.nth >= 3 ? " repeat" : ""}` }, verb),
    h("div", { class: "ticks" },
      tick(hist.counts.allowed, "let through"), tick(hist.counts.held, "held"), tick(hist.counts.denied, "denied"), tick(hist.counts.blocked, "blocked")),
    hist.amount_total !== null ? h("p", { class: "muted" }, `${money(hist.amount_total)} in earlier ${hist.tool} amounts`) : null,
    hist.recent.length ? h("ul", { class: "recent" }, hist.recent.map((r) =>
      h("li", {}, h("span", {}, r.tool, typeof r.args.amount === "number" ? ` · ${money(r.args.amount)}` : ""), h("span", { class: "muted" }, pill(r.status), " ", timeAgo(r.created_at))))) : h("p", { class: "muted" }, "Nothing earlier from this user."));
}

const tick = (n, label) => h("div", { class: "tick" }, h("b", {}, n), h("span", {}, label));
