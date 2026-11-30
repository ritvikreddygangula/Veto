# Benchmarks

Every number here was produced by the command next to it. Nothing is a target. Raw results are not committed: `.benchmarks/` and `loadtest/results/` are gitignored, so re-run the command to check a number.

**Machine for every run below:** Apple M5, 24 GB, macOS 27.2.1, Python 3.12.11, cel-expr-python 0.1.4. Postgres 17 (alpine) runs in Docker Desktop 29.10.1 on the same laptop. Date: 2026-11-30.

## 1. Engine: `Engine.evaluate`

- **Command:** `make bench` (`pytest tests/bench --benchmark-only`).
- **What it measures:** one call evaluated against the starter-shaped policies. Every policy applies to the call, and the test asserts both that and the decision.
- **History entries:** each has args, a nested result and a timestamp. Attempts mirror the history.
- **Commits:** "before" is `cd4e2bd`, "after" is `e6569c9`, which adds the conversion fast path (D-019).

| History | Policies | Before median (µs) | After median (µs) | After p-IQR (µs) | Speedup |
|---:|---:|---:|---:|---:|---:|
| 0 | 1 | 9.7 | 7.8 | 0.1 | 1.24x |
| 0 | 5 | 15.1 | 13.6 | 0.2 | 1.11x |
| 0 | 20 | 32.3 | 31.9 | 0.4 | 1.01x |
| 10 | 1 | 112.4 | 58.0 | 1.1 | 1.94x |
| 10 | 5 | 124.3 | 70.8 | 0.8 | 1.76x |
| 10 | 20 | 149.1 | 95.7 | 1.0 | 1.56x |
| 100 | 1 | 1,003.9 | 479.4 | 5.5 | 2.09x |
| 100 | 5 | 1,067.4 | 554.1 | 5.5 | 1.93x |
| 100 | 20 | 1,155.8 | 640.6 | 17.1 | 1.80x |
| 1000 | 1 | 9,968.3 | 4,748.2 | 55.6 | 2.10x |
| 1000 | 5 | 10,629.3 | 5,512.5 | 70.2 | 1.93x |
| 1000 | 20 | 11,834.9 | 6,189.5 | 72.8 | 1.91x |


How to read it:
- **Cost grows with run length, not with policy count.** Going from 1 to 20 policies adds about 25 µs. Each history entry adds about 5 µs, down from about 10 µs before.
- **Where the time goes:** profiling the 1000-entry case showed the cost is building the policy input. Python converts history and attempts into CEL values, and that conversion was over 80% of the time before the fix. Evaluating the policies themselves takes 0.3 to 0.4 ms.
- **Warm timestamp cache:** the benchmark reuses one run, so every timestamp hits the conversion's cache (8,192 instants). A server holding more distinct history instants than that, across all runs, misses the cache. With the cache cleared before every call, the 1000/5 case took 6.34 ms against 5.48 ms warm (review probe, same machine), so expect about 1.6x, not 1.9x, on a server with that many instants.
- **D-009 (no evaluation timeout):** the slowest single evaluation in the whole after-matrix was 10.8 ms, at history 1000 with 20 policies. CEL's fixed iteration budget bounds a single expression. What a timeout would need to guard is run length, so D-019's per-run budget is the right fix, not a timeout.

## 2. End to end: `veto serve` under load

- **Command:** `loadtest/run.sh` with `RATE`, `DURATION=60s`, `STORE` and `LABEL` (`make loadtest`), against `veto serve --addr 127.0.0.1:18600`, adding `--store postgres --database-url ...` for Postgres. Commit `4e005cf`.
- **One iteration** is a realistic agent step on a fresh run: `check lookup_order`, then `report succeeded`, then `check issue_refund`. That's 3 requests.
- **Measurement:** k6 uses a constant arrival rate. Latency is for the two `/v1/check` requests, measured client side. Every response is checked for status and decision.
- **Generator:** k6 2.4.0 runs in Docker (`grafana/k6:2.4.0`), because k6 is not installed natively. Requests cross from the Docker VM to the host through `host.docker.internal`.

| Store | Iterations/s | Target req/s | Achieved req/s | Check p50 (ms) | p95 (ms) | p99 (ms) | max (ms) | Failed requests | Checks passed | Dropped iterations |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| memory | 100 | 300 | 300 | 1.42 | 2.07 | 2.60 | 29.5 | 0.00% | 100.00% | 0 |
| memory | 250 | 750 | 750 | 0.97 | 1.88 | 2.81 | 85.4 | 0.00% | 100.00% | 0 |
| memory | 500 | 1,500 | 1,500 | 0.40 | 0.80 | 4.40 | 58.8 | 0.00% | 100.00% | 0 |
| memory | 1000 | 3,000 | 3,000 | 0.33 | 0.72 | 24.88 | 102.9 | 0.00% | 100.00% | 6 |
| memory | 1500 | 4,500 | 4,494 | 0.37 | 3.43 | 37.05 | 157.8 | 0.00% | 100.00% | 126 |
| postgres | 100 | 300 | 300 | 2.57 | 3.96 | 15.11 | 209.7 | 0.00% | 100.00% | 0 |
| postgres | 250 | 750 | 750 | 1.93 | 2.97 | 4.48 | 16.0 | 0.00% | 100.00% | 0 |
| postgres | 500 | 1,500 | 1,497 | 2.63 | 6.06 | 151.59 | 292.2 | 0.00% | 100.00% | 66 |

Where it degrades:
- **Memory store:** fine at 1,500 req/s (p99 4.4 ms, nothing dropped). At 3,000 req/s, p99 jumps to 24.9 ms and 6 iterations are dropped. At 4,500 req/s, p99 is 37.1 ms and 126 are dropped. So one process handles about 1,500 req/s comfortably and degrades somewhere between 1,500 and 3,000.
- **Postgres store:** fine at 750 req/s (p99 4.5 ms). At 1,500 req/s, p99 is 151.6 ms and 66 iterations are dropped. Every check is a transaction with a row lock plus a read of the run's calls, so it saturates at about half the memory store's rate.
- **Errors:** no run had a failed request or a failed check. Overload shows as latency and dropped iterations, never as wrong answers.

Caveats, read these before quoting a number:
- **The load generator is on the same machine.** k6 in the Docker VM competes with `veto serve` and Postgres for the same CPU cores. Near the top rates, some of the latency may be the generator's, not Veto's. These are lower bounds on capacity, not ceilings. A native k6 run (`brew install k6`, and `run.sh` picks it up) or a separate load machine would separate the two.
- **Single samples:** each row is one 60 s run, not an average of repeats.
- **Lower median at higher rates:** p50 falls as the rate rises (1.42 ms at 300 req/s, 0.37 ms at 4,500). The likely cause is connection reuse and warm paths at higher arrival rates; the VM-to-host network hop dominates at low rates. Only p95 and p99 are used above to find where it degrades.
- **Short runs:** every iteration uses a fresh run with at most two earlier calls, so this measures the HTTP, store and engine path, not long-run history cost. Section 1 covers that.
- **Single process:** this is one uvicorn worker. More processes are only safe with the Postgres store (D-022), and that is backlog work.
