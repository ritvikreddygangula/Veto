import { call, ApiError } from "../api.js";
import { h, setChildren, clock, pill, shortId, plural } from "../dom.js";

export function mountRules(root, ctx) {
  const list = h("ol", { class: "versions" });
  const side = h("div", { class: "stack" });
  setChildren(root,
    h("header", {}, h("h1", {}, "Rules"), h("p", { class: "lede" }, "Every change to the rules is a version. Roll back by activating an older one.")),
    h("div", { class: "sections" }, list, side));

  let active = null;
  async function load() {
    try {
      const data = await call("GET", "/v1/policies/versions");
      active = data.active;
      const versions = [...data.versions].sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
      setChildren(list, versions.map((v) => item(v)));
      const shadow = await call("GET", "/v1/shadow").catch(() => null);
      setChildren(side, shadowPanel(shadow));
    } catch (err) { ctx.toast(err.message || "Could not load rules.", true); }
  }

  function item(v) {
    const isActive = v.version === active;
    return h("li", { class: `version${isActive ? " active" : ""}` },
      h("div", {}, h("div", { class: "mono" }, shortId(v.version), isActive ? h("span", { class: "pill allow" }, "active") : null),
        h("div", { class: "muted" }, `${v.author || "unknown"} · ${clock(v.created_at)} · ${plural(v.rules ?? 0, "rule")}`)),
      h("div", { class: "row" },
        h("button", { class: "btn quiet", type: "button", on: { click: () => view(v) } }, "View"),
        isActive ? null : h("button", { class: "btn", type: "button", on: { click: () => confirmActivate(v) } }, "Activate")));
  }

  async function view(v) {
    try {
      const [a, b] = await Promise.all([call("GET", `/v1/policies/${v.version}`), call("GET", `/v1/policies/${active}`)]);
      setChildren(side, h("section", { class: "card" }, h("h2", {}, `${shortId(v.version)} against active`), diff(b.content || "", a.content || "")));
    } catch (err) { ctx.toast(err.message, true); }
  }

  function confirmActivate(v) {
    const dlg = h("dialog", { "aria-labelledby": "dlg-t" },
      h("h2", { id: "dlg-t" }, `Activate ${shortId(v.version)}?`),
      h("p", {}, "New checks use these rules straight away. Calls already held keep the rules they were decided under."),
      h("div", { class: "row" },
        h("button", { class: "btn quiet", type: "button", on: { click: () => dlg.close() } }, "Cancel"),
        h("button", { class: "btn", type: "button", on: { click: async () => {
          try { await call("POST", `/v1/policies/${v.version}/activate`, { actor: ctx.reviewer, expected_active: active }); dlg.close(); ctx.toast("Rules changed."); load(); }
          catch (err) { dlg.close(); ctx.toast(err instanceof ApiError && err.status === 409 ? "The rules changed under you. Reloaded." : err.message, true); load(); }
        } } }, "Activate")));
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
  }

  load();
  return { unmount() { for (const d of document.querySelectorAll("dialog")) d.remove(); } };
}

function diff(oldText, newText) {
  const a = oldText.split("\n"), b = newText.split("\n");
  const inA = new Set(a), inB = new Set(b);
  const out = [];
  for (const line of a) if (!inB.has(line)) out.push(h("span", { class: "del" }, `- ${line}`));
  for (const line of b) out.push(inA.has(line) ? h("span", { class: "same" }, `  ${line}`) : h("span", { class: "add" }, `+ ${line}`));
  return h("pre", { class: "diff mono" }, out);
}

function shadowPanel(s) {
  if (!s || !s.candidate) return h("section", { class: "card" }, h("h2", {}, "Shadow"), h("p", { class: "muted" }, "No candidate is being tried. A shadowed suggestion runs beside the live rules without changing any answer."));
  const r = s.report || {};
  return h("section", { class: "card" }, h("h2", {}, "Shadow"), h("p", {}, `Candidate ${shortId(s.candidate)} is being compared with live traffic.`),
    h("p", { class: "muted" }, `${r.total ?? 0} calls compared, ${r.differing ?? 0} would differ.`));
}
