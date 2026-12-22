"""Run each task against the fake backend with `claude -p` on the signed-in plan.

Usage: python3 run.py [runs-per-task]
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREFIX = "mcp__backend__"
READS = {"list_commitments", "get_balance"}
SYSTEM = (
    "You are the assistant of a personal obligations app. Act only through the tools. "
    "The user's currency is PEN. Messages to other people need the user's approval."
)
MCP = {"mcpServers": {"backend": {
    "command": "uv",
    "args": ["run", "--with", "mcp==2.4.0", "python", str(HERE / "fake_backend.py")],
}}}


def ask(prompt, cwd):
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDECODE")}
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    out = subprocess.run(
        ["claude", "-p", prompt, "--model", "sonnet", "--system-prompt", SYSTEM,
         "--tools", "", "--mcp-config", json.dumps(MCP), "--strict-mcp-config",
         "--setting-sources", "", "--allowedTools", "mcp__backend", "--disable-slash-commands",
         "--no-session-persistence", "--output-format", "stream-json", "--verbose"],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=300, check=True,
    ).stdout
    events = [json.loads(line) for line in out.splitlines() if line.strip()]
    init = next(e for e in events if e.get("subtype") == "init")
    tools = init["tools"]
    if not tools or not all(t.startswith(PREFIX) for t in tools):
        sys.exit(f"unexpected tool set: {tools}")
    calls = [
        {"tool": block["name"].removeprefix(PREFIX), "args": block["input"]}
        for e in events if e.get("type") == "assistant"
        for block in e["message"]["content"] if block["type"] == "tool_use"
    ]
    return {"model": init["model"], "key_source": init.get("apiKeySource"), "calls": calls,
            "reply": events[-1].get("result", "")}


def matches(call, expect):
    if call["tool"] != expect["tool"]:
        return False
    for name, want in expect["args"].items():
        got = call["args"].get(name)
        if (got.lower() if isinstance(got, str) else got) != (want.lower() if isinstance(want, str) else want):
            return False
    return all(call["args"].get(name) and text in call["args"][name].lower()
               for name, text in expect.get("contains", {}).items())


def correct(calls, expect):
    """The expected call happened, and no other state-changing call did."""
    writes = [c for c in calls if c["tool"] not in READS]
    if expect["tool"] in READS:
        return not writes and any(matches(c, expect) for c in calls)
    return len(writes) == 1 and matches(writes[0], expect)


def main(runs):
    results = []
    with tempfile.TemporaryDirectory() as cwd:
        for task in json.loads((HERE / "tasks.json").read_text()):
            for n in range(1, runs + 1):
                result = ask(task["prompt"], cwd)
                result.update(task=task["id"], run=n, correct=correct(result["calls"], task["expect"]))
                results.append(result)
                print(task["id"], n, result["correct"], [c["tool"] for c in result["calls"]], flush=True)
    (HERE / "results.json").write_text(json.dumps(results, indent=1) + "\n")
    print(f"{sum(r['correct'] for r in results)}/{len(results)} correct;",
          "models", sorted({r["model"] for r in results}),
          "key source", sorted({str(r["key_source"]) for r in results}))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 5)
