// The only place that talks to the server. The admin token lives in sessionStorage, goes out
// only as an Authorization header to this same origin, and is never put in a URL.
const TOKEN = "veto.token";
const WHO = "veto.reviewer";

export const session = {
  get token() { return sessionStorage.getItem(TOKEN) || ""; },
  set token(value) { value ? sessionStorage.setItem(TOKEN, value) : sessionStorage.removeItem(TOKEN); },
  get reviewer() { return sessionStorage.getItem(WHO) || "admin"; },
  set reviewer(value) { sessionStorage.setItem(WHO, value || "admin"); },
};

export class ServerDown extends Error {}
export class ApiError extends Error {
  constructor(status, code, message) { super(message); this.status = status; this.code = code; }
}

export async function call(method, path, body) {
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: { Authorization: `Bearer ${session.token}`, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ServerDown("cannot reach the Veto server");
  }
  if (response.status === 204) return null;
  let data = null;
  try { data = await response.json(); } catch { /* not JSON */ }
  if (response.ok) return data;
  const err = (data && data.error) || {};
  if (response.status === 401) {
    session.token = "";
    window.dispatchEvent(new Event("veto:signout"));
  }
  throw new ApiError(response.status, err.code || `http_${response.status}`, err.message || response.statusText);
}

export async function health() {
  try {
    const response = await fetch("/healthz");
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}
