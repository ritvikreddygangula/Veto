#!/usr/bin/env bash
# Run loadtest/check.js with k6: natively if k6 is on PATH, otherwise in Docker.
# Usage: RATE=100 DURATION=60s LABEL=memory-100 loadtest/run.sh
# Start `veto serve` first. Exit status 99 (a threshold crossed) is reported, not fatal.
set -euo pipefail

K6_IMAGE="grafana/k6:2.4.0"

cd "$(dirname "$0")/.."
mkdir -p loadtest/results

export BASE_URL="${BASE_URL:-http://127.0.0.1:8080}"
export RATE="${RATE:-100}"
export DURATION="${DURATION:-60s}"
export STORE="${STORE:-memory}"
export LABEL="${LABEL:-${STORE}-${RATE}ips}"
export VUS="${VUS:-200}"
export MAX_VUS="${MAX_VUS:-1000}"

status=0
if command -v k6 >/dev/null 2>&1; then
  export RESULTS_DIR="loadtest/results"
  k6 run loadtest/check.js || status=$?
else
  docker_args=(--rm -i)
  if [ "$(uname -s)" = "Darwin" ]; then
    # Docker Desktop runs containers in a VM: the host's loopback is host.docker.internal.
    BASE_URL="$(printf '%s' "$BASE_URL" | sed -E 's#//(127\.0\.0\.1|localhost)([:/]|$)#//host.docker.internal\2#')"
    export BASE_URL
  else
    # On Linux the container can share the host network, so 127.0.0.1 works as is.
    docker_args+=(--network host)
  fi
  export RESULTS_DIR="/loadtest/results"
  echo "k6 not on PATH; running ${K6_IMAGE} in Docker against ${BASE_URL}" >&2
  docker run "${docker_args[@]}" \
    -e BASE_URL -e RATE -e DURATION -e LABEL -e STORE -e VUS -e MAX_VUS -e RESULTS_DIR \
    -v "$PWD/loadtest:/loadtest" \
    "$K6_IMAGE" run /loadtest/check.js || status=$?
fi

if [ "$status" -eq 99 ]; then
  echo "note: a k6 threshold was crossed (reported, not enforced)" >&2
  status=0
fi
if [ "$status" -eq 0 ]; then
  echo "summary written to loadtest/results/${LABEL}.json" >&2
fi
exit "$status"
