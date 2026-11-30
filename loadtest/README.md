# Load test

`check.js` is a [k6](https://k6.io) script for `veto serve`. Each iteration is one agent run on a
fresh `run_id`: a `lookup_order` check, a result report, then an `issue_refund` check.

**1 iteration = 3 HTTP requests.** `RATE` is iterations per second, so `RATE=100` sends about
300 requests per second. The summary prints both rates.

Every request is checked for its status code (200 or 204) and, for checks, `decision == allow`,
so an error storm shows up as failed checks instead of a fast p99. `check_latency` is the latency
of the two `/v1/check` calls only; `http_req_duration` also includes the report. Thresholds are
shown in the summary but never fail or abort the run.

## Run

```sh
uv run veto serve                                  # in one terminal
make loadtest RATE=100 DURATION=60s LABEL=memory-100
```

Env vars: `BASE_URL` (default `http://127.0.0.1:8080`), `RATE` (100), `DURATION` (60s),
`VUS` (200 preallocated), `MAX_VUS` (1000), `STORE` and `LABEL` (used to name the output).
The JSON summary goes to `loadtest/results/<LABEL>.json`, which is gitignored.

## k6 in Docker

`run.sh` uses a native `k6` if one is on `PATH`, otherwise the pinned `grafana/k6` image. On
macOS, Docker runs in a VM, so `run.sh` rewrites `127.0.0.1`/`localhost` in `BASE_URL` to
`host.docker.internal`. That path crosses the VM's network bridge, which adds latency, and k6
shares the VM's CPUs. For numbers you publish, install k6 natively (`brew install k6`). On
Linux, the container uses `--network host`.
