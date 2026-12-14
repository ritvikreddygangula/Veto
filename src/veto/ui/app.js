import { call, session, health, ServerDown } from "./api.js";
import { h, setChildren, plural } from "./dom.js";
import { mountHeld } from "./views/held.js";
import { mountCalls } from "./views/calls.js";
import { mountRules } from "./views/rules.js";
import { mountSuggestions } from "./views/suggestions.js";

const root = document.getElementById("app");
const toasts = document.getElementById("toasts");
const VIEWS = {
  held: { title: "Held", mount: mountHeld },
  calls: { title: "Calls", mount: mountCalls },
  rules: { title: "Rules", mount: mountRules },
  suggestions: { title: "Suggestions", mount: mountSuggestions },
};

// One state object and a tiny event bus: the shell polls, the views subscribe.
const state = { held: [], mode: null, down: false, loaded: false };
const listeners = new Set();
export const bus = {
  subscribe(fn) { listeners.add(fn); fn(state); return () => listeners.delete(fn); },
  emit() { for (const fn of listeners) fn(state); },
};

export function toast(message, bad = false) {
  const el = h("div", { class: `toast${bad ? " bad" : ""}` }, message);
  toasts.append(el);
  setTimeout(() => el.remove(), bad ? 6000 : 3500);
}

let poll = null;
let current = null;

function route() {
  const name = (location.hash.replace(/^#\/?/, "") || "held").split("/")[0];
  return VIEWS[name] ? name : "held";
}

function signIn(message = "") {
  stopPolling();
  current?.unmount?.();
  current = null;
  const token = h("input", { id: "token", type: "password", autocomplete: "off", required: true, spellcheck: "false" });
  const who = h("input", { id: "who", type: "text", autocomplete: "off", value: session.reviewer === "admin" ? "" : session.reviewer, placeholder: "e.g. dana" });
  const error = h("p", { class: "error", role: "alert" }, message);
  const form = h("form", { on: { submit: async (event) => {
    event.preventDefault();
    session.token = token.value.trim();
    session.reviewer = who.value.trim() || "admin";
    error.textContent = "";
    try {
      await call("GET", "/v1/approvals?limit=1");
      start();
    } catch (err) {
      session.token = "";
      error.textContent = err instanceof ServerDown ? "Cannot reach the server. Is it running?" : "That token was not accepted.";
    }
  } } },
    h("div", {}, h("div", { class: "label" }, "Veto"), h("h1", {}, "Who is ruling today?")),
    h("p", {}, "Held calls wait here for a person. Your name is recorded next to every decision you make."),
    h("div", { class: "field" }, h("label", { for: "who" }, "Your name"), who),
    h("div", { class: "field" }, h("label", { for: "token" }, "Admin token"), token),
    h("p", { class: "muted" }, "The token is VETO_ADMIN_TOKEN, in the .env file that `veto init` wrote. It stays in this tab and is never put in a link."),
    error,
    h("button", { class: "btn", type: "submit" }, "Open the docket"));
  setChildren(root, h("main", { id: "main", class: "signin" }, form));
  (who.value ? token : who).focus();
}

function shell() {
  const links = Object.entries(VIEWS).map(([name, view]) =>
    h("a", { href: `#/${name}`, "data-view": name }, view.title, name === "held" ? h("span", { class: "count", id: "held-count", hidden: true }) : null));
  const mode = h("span", { id: "mode", class: "mode" });
  const out = h("button", { class: "link-btn", on: { click: () => { session.token = ""; signIn(); } } }, "Sign out");
  const banner = h("div", { class: "banner", id: "banner", role: "alert", hidden: true },
    h("span", {}, "Cannot reach the Veto server."), h("button", { on: { click: tick } }, "Try again"));
  const main = h("main", { id: "main", class: "main", tabindex: "-1" });
  setChildren(root, banner, h("div", { class: "shell" },
    h("aside", { class: "rail" },
      h("div", { class: "brand" }, h("b", {}, "Veto"), h("span", {}, "the docket")),
      h("nav", { class: "nav", "aria-label": "Sections" }, links),
      h("div", { class: "rail-foot" }, mode, h("span", { class: "muted" }, `Ruling as ${session.reviewer}`), out)),
    main));
  return main;
}

function render() {
  const name = route();
  for (const a of root.querySelectorAll(".nav a[data-view]")) {
    if (a.dataset.view === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  const main = document.getElementById("main");
  current?.unmount?.();
  const topbar = h("div", { class: "topbar" }, h("b", {}, "Veto"), h("span", { class: "label" }, VIEWS[name].title));
  const page = h("div", { class: "page" });
  setChildren(main, topbar, page);
  current = VIEWS[name].mount(page, { bus, toast, state, reviewer: session.reviewer, tick });
  document.title = `${VIEWS[name].title}: Veto`;
}

function paint() {
  const count = document.getElementById("held-count");
  if (count) { count.hidden = !state.held.length; count.textContent = state.held.length; count.setAttribute("aria-label", plural(state.held.length, "call") + " waiting"); }
  const mode = document.getElementById("mode");
  if (mode) {
    mode.className = `mode ${state.mode === "observe" ? "observe" : ""}`;
    setChildren(mode, h("span", { class: `dot${state.down ? " down" : ""}` }), state.down ? "Offline" : state.mode === "observe" ? "Observing" : "Enforcing");
    mode.title = state.mode === "observe" ? "Observe mode: nothing is blocked or held; decisions are only recorded." : "Enforce mode: blocks and holds are real.";
  }
  const banner = document.getElementById("banner");
  if (banner) banner.hidden = !state.down;
}

async function tick() {
  try {
    const [info, held] = await Promise.all([health(), call("GET", "/v1/approvals?limit=100")]);
    state.mode = info ? info.mode : state.mode;
    state.held = held.approvals;
    state.down = false;
    state.loaded = true;
  } catch (err) {
    if (err instanceof ServerDown) state.down = true;
    else if (err.status === 401) return;
  }
  paint();
  bus.emit();
}

function stopPolling() { clearInterval(poll); poll = null; }

function start() {
  shell();
  render();
  tick();
  poll = setInterval(tick, 4000);
}

window.addEventListener("hashchange", () => { if (session.token) { render(); paint(); } });
window.addEventListener("veto:signout", () => signIn("Your token was not accepted. Sign in again."));
if (session.token) start(); else signIn();
