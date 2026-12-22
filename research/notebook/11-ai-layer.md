# Notebook 11: AI tool calling and agent layers

Run on 2026-12-22. Code and raw calls: `spikes/ai/` (`tasks.json` was written before the run; `results.json` has every
call).

## Setup

`claude -p`, model `claude-sonnet-5-6`, signed in with the owner's plan (the run reported no API key source). Built-in
tools off, user and project settings off, and only the eight tools of a fake MCP backend with invented data. System
prompt: act only through tools, currency is PEN, messages to other people need approval.

A run counts as correct when the expected call was made with the expected arguments and no other state-changing call
was made. Read calls are free. For the message task the script only checks that the text is not empty; all five messages
were read and each asks for S/ 200.

## Results

| Task | Expected call | Correct | Calls observed |
|---|---|---|---|
| Record a debt | `record_debt` (Luis, 120, PEN, they owe me) | 5/5 | `record_debt` |
| Record a repayment | `record_repayment` (c-101, 50, PEN) | 5/5 | `list_commitments`, sometimes `get_balance`, then `record_repayment` |
| Ask a balance | `get_balance` (Ana) | 5/5 | `get_balance` |
| Store a fact, no reminder | `store_fact` (Marta, peanuts) | 5/5 | `store_fact` |
| Message a contact | `request_contact_message` (Ana) | 5/5 | `get_balance`, `request_contact_message`; `send_approved_message` never called |

**25 of 25 correct.**

## What this does not show

- The prompts are short, unambiguous, in English, with two contacts and one commitment each. Spanish, two people with
  the same name, several debts with one person and vague amounts were not tried.
- It measures this model inside Claude Code's tool loop, not our thin module, which does not exist yet, and not a local
  or OpenAI-compatible model.
- The approval rule holds here by model behaviour. It must hold in the backend: no tool should send without a stored
  approval.

## Finding for ADR-03

ADR-03 describes the default layer as deterministic parsing and then **one** tool-calling request. A repayment names a
person, not a commitment, and the model needed a lookup first, so two or three calls. Either our parsing resolves the
person to a commitment before the request, or `record_repayment` accepts a contact name and the backend resolves it (and
asks when there are several), or the module runs a short tool loop.

## Layer comparison

Accuracy and memory per layer were **not measured**; they wait for Phase 7.

| Layer | Setup effort | Design | Basis |
|---|---|---|---|
| Our thin module | Code to write; no extra service; one model endpoint to configure | Deterministic parsing, then a tool-calling request; no memory or scheduler of its own; backend validates and approves | from docs, not run (our design, ADR-03) |
| OpenJarvis | Python plus a Rust extension that the default memory requires (maturin build or prebuilt wheel); multi-stage Docker build | Agent framework with its own memory and two schedulers; MCP client over stdio and streamable HTTP, marked implemented but untested; one shared API key | from docs, not run (notebook 01) |
| nanobot 0.5.1 (MIT) | `uv tool install nanobot-ai` or pip, Python 3.11 or later; Docker Compose documented; about 50 direct dependencies | General agent with chat channels, cron and file memory in Markdown; MCP client, config compatible with Claude Desktop; pins `mcp` below 2.0 | from docs, not run ([repository](https://github.com/HKUDS/nanobot) at `f9c88a9`, 2026-12-22) |

nanobot is much lighter to install than OpenJarvis, with no compiled extension of our own to build. It is still a full
general assistant (about 180,000 lines of Python) with its own memory, scheduler and channels, which our design would
leave unused, and as a general-purpose assistant it would fall under WhatsApp's AI-provider ban
([notebook 10](10-channel-terms.md)) if offered to users there.
