# Handoff

## State

- Research and Phase 0 are done on branch `claude/zealous-mccarthy-sztkp2`. No product code exists.
- Start with `11-phase0-results.md`, then `10-adrs.md`; `README.md` lists all files.
- Recommendation: build our own backend in Python on PostgreSQL, keeping REST, MCP and webhook attachment points
  (`08-recommendation.md`).
- `spikes/` is throwaway code.

## Decided

- Public and multi-user, each user's data separated (owner, 2026-12-22; ADR-13).
- Telegram and WhatsApp, both (owner, 2026-12-22; limits in ADR-14).
- Python (measured, `11-phase0-results.md`).

## Open decisions before Phase 1

1. **What replaces automatic reminders to contacts** (ADR-14). Options: the user sends a prefilled `wa.me` or Telegram
   link; or the bot messages only contacts who started it and agreed (Telegram). The feature does not work as first described: a Telegram bot cannot
   message a contact first, and on WhatsApp it is high risk (our inference).
2. **Whether to build on WhatsApp at all before asking Meta**, given that it prohibits debt collection and peer-to-peer
   lending and a loan tracker may be read as either (`notebook/10-channel-terms.md`).

## Still open, not blocking

- Which AI the application uses (ADR-03, open until Phase 7).
- Measure memory on the target server.

## Next

Phase 1 in `09-roadmap.md`, once decisions 1 and 2 are taken (1 does not block the schema).

The owner's last message of the research session was the single word "brainer"; its meaning was not clarified.
