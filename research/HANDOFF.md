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
- Messages to contacts are sent by the user: the app prefills a `wa.me` or Telegram link and the user taps send.
  Contacts are not asked to install or join anything (owner, 2026-12-22; ADR-14).
- Python (measured, `11-phase0-results.md`).

## Open decisions before Phase 1

1. **Whether to build on WhatsApp at all before asking Meta**, given that it prohibits debt collection and peer-to-peer
   lending and a loan tracker may be read as either (`notebook/10-channel-terms.md`).

## Still open, not blocking

- Which AI the application uses (ADR-03, open until Phase 7).
- Measure memory on the target server.

## Next

Phase 1 in `09-roadmap.md`, once that decision is taken.

The owner's last message of the research session was the single word "brainer"; its meaning was not clarified.
