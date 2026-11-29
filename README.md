# Veto

Veto stops AI agents from making bad tool calls. It runs as a small service between an agent and its tools. Before each tool call, the agent asks Veto, which checks the call against policies written in CEL and answers `allow`, `block`, or `require_approval`. Policies can depend on what happened earlier in the same run. For example, a refund is blocked unless the same order was looked up successfully first. Every decision is logged.

Status: pre-alpha. The project scaffold is in place; the policy engine is next. See `PROGRESS.md`.

```bash
make install   # create the environment with uv
make test      # run the test suite
make run       # start veto serve on 127.0.0.1:8080
curl -s localhost:8080/healthz
```

Design: `docs/Veto.md`. Decisions: `docs/DECISIONS.md`.
