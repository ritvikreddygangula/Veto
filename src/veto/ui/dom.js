// Text-only DOM building. Strings become text nodes, never markup: tool names, arguments and
// reasons are chosen by the agent or by people and must never be parsed as HTML.
export function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === false || value == null) continue;
    if (key === "class") el.className = value;
    else if (key === "on") for (const [ev, fn] of Object.entries(value)) el.addEventListener(ev, fn);
    else if (key === "vars") for (const [k, v] of Object.entries(value)) el.style.setProperty(k, String(v));
    else if (value === true) el.setAttribute(key, "");
    else el.setAttribute(key, String(value));
  }
  append(el, kids);
  return el;
}

function append(el, kids) {
  for (const kid of kids.flat(Infinity)) {
    if (kid === false || kid == null) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
}

export function setChildren(el, ...kids) {
  el.replaceChildren();
  append(el, kids);
}

export const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;

export function ordinal(n) {
  const rest = n % 100;
  if (rest >= 11 && rest <= 13) return `${n}th`;
  return `${n}${{ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th"}`;
}

export function money(n) {
  return Number(n).toLocaleString(undefined, { minimumFractionDigits: Number.isInteger(n) ? 0 : 2, maximumFractionDigits: 2 });
}

export function timeAgo(iso) {
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 45) return "just now";
  if (seconds < 3600) return plural(Math.round(seconds / 60), "min") + " ago";
  if (seconds < 86400) return plural(Math.round(seconds / 3600), "hour") + " ago";
  return plural(Math.round(seconds / 86400), "day") + " ago";
}

export const clock = (iso) => new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
export const shortId = (id) => String(id).replace(/^(call_|sha256:)/, "").slice(0, 8);
export const argText = (args) => Object.entries(args || {}).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join("  ");

export function chips(args) {
  return h("div", { class: "chips" }, Object.entries(args || {}).map(([k, v]) => h("span", { class: "chip" }, `${k} `, h("b", {}, typeof v === "string" ? v : JSON.stringify(v)))));
}

const VERDICT = { allow: "allow", block: "deny", require_approval: "hold", approved: "allow", denied: "deny", blocked: "deny", pending_approval: "hold", allowed: "allow", succeeded: "allow", failed: "deny" };
const WORDS = { allow: "allowed", block: "blocked", require_approval: "held", pending_approval: "held" };
export const pill = (value, word) => h("span", { class: `pill ${VERDICT[value] || ""}` }, word || WORDS[value] || String(value).replaceAll("_", " "));
