// k6 load test for `veto serve` (spec section 18).
//
// One iteration is one virtual agent run on a fresh run_id, and makes 3 HTTP requests:
//   1. POST /v1/check            lookup_order  -> expect 200, decision allow
//   2. POST /v1/calls/{id}/result succeeded    -> expect 204
//   3. POST /v1/check            issue_refund  -> expect 200, decision allow
// RATE is iterations per second, so the server sees about 3 x RATE requests per second.
//
// Env: BASE_URL, RATE, DURATION, VUS, MAX_VUS, LABEL, STORE (label only), RESULTS_DIR.
// Thresholds are reported in the summary but never abort the run.

import http from "k6/http";
import exec from "k6/execution";
import { check } from "k6";
import { Rate, Trend } from "k6/metrics";
import { textSummary } from "https://jslib.k6.io/k6-summary/0.1.0/index.js";

const BASE_URL = (__ENV.BASE_URL || "http://127.0.0.1:8080").replace(/\/+$/, "");
const RATE = parseInt(__ENV.RATE || "100", 10);
const DURATION = __ENV.DURATION || "60s";
const VUS = parseInt(__ENV.VUS || "200", 10);
const MAX_VUS = parseInt(__ENV.MAX_VUS || String(Math.max(VUS, 1000)), 10);
const STORE = __ENV.STORE || "memory";
const LABEL = __ENV.LABEL || `${STORE}-${RATE}ips`;
const RESULTS_DIR = (__ENV.RESULTS_DIR || "loadtest/results").replace(/\/+$/, "");
const REQUESTS_PER_ITERATION = 3;

// Latency of the two /v1/check calls only; http_req_duration also includes the report.
const checkLatency = new Trend("check_latency", true);
const iterationOk = new Rate("iteration_ok");

export const options = {
  scenarios: {
    agent_runs: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: VUS,
      maxVUs: MAX_VUS,
    },
  },
  // Reported, not enforced: none has abortOnFail, and run.sh does not fail on exit 99.
  thresholds: {
    iteration_ok: ["rate>0.999"],
    http_req_failed: ["rate<0.001"],
    check_latency: ["p(95)<50", "p(99)<100"],
    "http_req_duration{name:check_lookup}": ["p(99)<100"],
    "http_req_duration{name:report}": ["p(99)<100"],
    "http_req_duration{name:check_refund}": ["p(99)<100"],
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

const JSON_HEADERS = { "Content-Type": "application/json" };

// One prefix per test run, so a second run against the same server never reuses a run_id.
export function setup() {
  return { prefix: `k6-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}` };
}

function post(path, body, name) {
  return http.post(`${BASE_URL}${path}`, JSON.stringify(body), {
    headers: JSON_HEADERS,
    tags: { name },
  });
}

function decisionOf(res) {
  try {
    return res.json("decision");
  } catch (_) {
    return undefined;
  }
}

export default function (data) {
  const n = exec.scenario.iterationInTest;
  const runId = `${data.prefix}-${n}`;
  const orderId = `O-${n}`;

  const lookup = post(
    "/v1/check",
    { run_id: runId, tool: "lookup_order", args: { order_id: orderId } },
    "check_lookup",
  );
  checkLatency.add(lookup.timings.duration);
  const lookupOk = check(lookup, {
    "lookup status 200": (r) => r.status === 200,
    "lookup decision allow": (r) => decisionOf(r) === "allow",
  });
  if (!lookupOk) {
    iterationOk.add(false);
    return;
  }

  const report = post(
    `/v1/calls/${lookup.json("call_id")}/result`,
    { status: "succeeded", result: { order_id: orderId, total: 120.0 } },
    "report",
  );
  const reportOk = check(report, { "report status 204": (r) => r.status === 204 });

  const refund = post(
    "/v1/check",
    { run_id: runId, tool: "issue_refund", args: { order_id: orderId, amount: 42.5 } },
    "check_refund",
  );
  checkLatency.add(refund.timings.duration);
  const refundOk = check(refund, {
    "refund status 200": (r) => r.status === 200,
    "refund decision allow": (r) => decisionOf(r) === "allow",
  });

  iterationOk.add(reportOk && refundOk);
}

function metric(data, name, stat) {
  const m = data.metrics[name];
  return m && m.values && stat in m.values ? m.values[stat] : null;
}

export function handleSummary(data) {
  const requestsPerS = metric(data, "http_reqs", "rate");
  const iterationsPerS = metric(data, "iterations", "rate");
  const derived = {
    label: LABEL,
    base_url: BASE_URL,
    store: STORE,
    target_iterations_per_s: RATE,
    target_requests_per_s: RATE * REQUESTS_PER_ITERATION,
    requests_per_iteration: REQUESTS_PER_ITERATION,
    duration: DURATION,
    achieved_iterations_per_s: iterationsPerS,
    achieved_requests_per_s: requestsPerS,
    iterations: metric(data, "iterations", "count"),
    requests: metric(data, "http_reqs", "count"),
    dropped_iterations: metric(data, "dropped_iterations", "count") || 0,
    http_req_failed_rate: metric(data, "http_req_failed", "rate"),
    checks_pass_rate: metric(data, "checks", "rate"),
    iteration_ok_rate: metric(data, "iteration_ok", "rate"),
    check_latency_ms: data.metrics.check_latency ? data.metrics.check_latency.values : null,
  };
  const fmt = (x) => (x === null ? "n/a" : x.toFixed(1));
  const banner =
    `\nveto load test [${LABEL}]: 1 iteration = ${REQUESTS_PER_ITERATION} HTTP requests\n` +
    `  target   ${RATE} iterations/s = ${RATE * REQUESTS_PER_ITERATION} requests/s\n` +
    `  achieved ${fmt(iterationsPerS)} iterations/s = ${fmt(requestsPerS)} requests/s` +
    ` (dropped iterations: ${derived.dropped_iterations})\n`;
  return {
    stdout: textSummary(data, { indent: " ", enableColors: false }) + banner,
    [`${RESULTS_DIR}/${LABEL}.json`]:
      JSON.stringify({ veto: derived, k6: data }, null, 2),
  };
}
