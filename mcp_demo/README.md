# Veto over MCP

A small [Model Context Protocol](https://modelcontextprotocol.io) server whose tools are guarded by Veto. Any MCP client can call `lookup_order`, `issue_refund` and `send_email`, and Veto decides every call before the tool runs. The orders are fake: no email is sent and no money moves.

```
MCP client  --stdio-->  mcp_demo/server.py  --/v1/check-->  veto serve
(an agent)              @run.guard on each tool             policies/starter.yaml
```

## Test it

```bash
make mcp-test
```

This starts a real `veto serve` and the MCP server as subprocesses, and drives them with the official client. It needs no API key, and nothing leaves your machine. It covers the happy path, all six fault types from the [build spec](../docs/BUILD_SPEC.md), and what happens to the session when Veto goes down.

## Use it from a desktop MCP client

1. Start Veto and leave it running: `make run`.
2. Add this to your client's MCP config, with your own absolute path in both places. In Claude Desktop, that's Settings, then Developer, then Edit Config.

   ```json
   {
     "mcpServers": {
       "veto-shop": {
         "command": "/absolute/path/to/Veto/.venv/bin/python",
         "args": ["/absolute/path/to/Veto/mcp_demo/server.py"],
         "env": { "VETO_URL": "http://127.0.0.1:8080" }
       }
     }
   }
   ```
3. Restart the client and try:
   - *"Refund 20 on order A-1001 without looking it up."* Veto blocks it and says why. A good model then looks the order up and tries again, which is allowed.
   - *"Refund 250 on order B-2002."* After a lookup, this needs approval.
   - *"Email the order details to someone@gmail.com."* Blocked.

The server logs `veto run <id>` when it starts. `curl -s localhost:8080/v1/runs/<id>` shows every call Veto judged in that session, with its decision. Calls the server refuses earlier, such as an unknown tool or a missing argument, never reach Veto and aren't listed.

## Run an LLM agent over it

`agent.py` is the support agent from `sim/`, except that it discovers its tools through `tools/list` and calls them through `tools/call`.

```bash
make mcp-agent     # with `make run` in another terminal; replays a recorded model
```

The committed recording comes from a scripted model, not a real one. To record a real one with [Ollama](https://ollama.com):

```bash
ollama pull qwen2.5:7b
LLM_BASE_URL=http://localhost:11434/v1 LLM_MODEL=qwen2.5:7b \
  uv run python -m mcp_demo.agent --record mcp_demo/cassettes/ollama.jsonl
```

## Guarding your own MCP tools

```python
@server.tool()
@explain_refusals  # Veto's reasons reach the model as a tool error
@run.guard  # checked before it runs, reported after
def issue_refund(order_id: str, amount: float) -> dict: ...
```

Two things in [server.py](server.py) are easy to miss:

- **Turn Veto's exceptions into tool errors yourself.** The MCP SDK (2.x) treats any exception it doesn't know as a crash and sends only `Error executing tool issue_refund`. The call is still blocked, but the model never learns why, so it can't recover. `explain_refusals` returns an `isError` result whose text is the SDK's `for_model()`: which call Veto stopped, that it did not run, the reason, and to tell the user. It also puts `blocked`, `approval required`, `unavailable` or `error` in `_meta["veto-guard/outcome"]`, so a client program can tell a block from an outage without reading the wording. For blocked and held calls, `_meta["veto-guard/call_id"]` and `_meta["veto-guard/policies"]` carry the ids, which stay out of the model's text.
- **Refuse unknown arguments.** The SDK silently drops arguments a tool doesn't declare. If a model adds `bcc`, it would be told the email went out as asked.

One stdio process is one session and one Veto run. A desktop client may keep that process alive across several chats, and those chats then share a run: an order looked up in one can be refunded in another, and repeated calls count together. Restart the client for a fresh run.

Cancelling a call in MCP is best effort. If the client cancels after Veto has allowed the call, the tool may still run, and Veto records that it did.
