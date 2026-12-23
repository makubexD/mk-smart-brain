# Deliverable 5 — Domain model proposal

Status: Phase 0 validated the ledger rules, the ticker's claim-and-fire transaction and isolation of the ledger tables; nothing is implemented as product code.

The application is multi-user. **Every entity below except `user` carries `user_id`**, references between records include it, and row-level security enforces it (ADR-13). "Owner" in this document means the user who owns the records.

Each design choice below is tied to something observed in the investigated repositories. The references point to the notebooks in `research/notebook/`.

## 1. What the investigation says the model must do

| Observation in existing projects | Consequence for our model |
|---|---|
| Every money-owed model found is a flat row with a mutable amount or a `settled` boolean: PMS `MyPaymentsOwed` (float `amount`, overwritten on repayment), Monica 4.x `debts`, Monica 5.x `loans.settled`. Kindred has a `debt_payment` table but no route that writes to it. (notebooks 05, 08) | Balance is never stored. It is computed from an append-only ledger. |
| Task apps conflate "a new occurrence of a recurring task" with "another nudge about the same outstanding thing". tududi re-notifies overdue tasks, but on a hard-coded cadence. (notebooks 03, 04) | A follow-up policy is its own entity attached to one commitment. It produces attempts, never new commitments. |
| Agent frameworks make every scheduled run an LLM call: Nod, OpenJarvis, Khoj. An LLM outage stops follow-ups. (notebooks 01, 02, 06) | Scheduling state lives in plain rows (`next_fire_at`). The LLM is never in the firing path. |
| Agent "memory" is capped, evicting or LLM-written free text without provenance: OpenJarvis (1,000-fact cap), Nod (256 KB blob), Khoj memories, Letta blocks. (notebooks 01, 02, 06) | Memory is a typed, versioned relational record with a source reference. Search indexes are derived from it. |
| Monica's 6.0 preview has the cleanest reminder pipeline: rule → occurrence → notification, swept from the database, with an idempotent generation key. (notebook 05) | Same three-level shape: policy → attempt → notification, with a unique key per scheduled occurrence. |
| PMS "issues" carry dated contact attempts, progress entries and attachments. (notebook 08) | Attempts and events are first-class and can hold notes and attachments. This covers the provider-invoice scenario. |
| Super Productivity uses deterministic occurrence IDs and a pause with a resume day. (notebook 04) | The attempt idempotency key is `(policy_id, scheduled_for)`. Snooze is `paused_until` on the policy. |

## 2. Entities

The brief lists fourteen candidate entities. The proposal keeps all of the concepts but merges three of them into one table.

**Task, Commitment and Obligation become one table, `commitment`, with a `kind`.** They differ only in whether there is a counterparty, a ledger and a completion condition. Keeping them in one table means "show me everything pending" is one query, and a task can be upgraded to an obligation by filling in fields.

| Entity | Purpose | Key fields |
|---|---|---|
| `user` | An account. Owns every other record. | `display_name`, `timezone`, `created_at` |
| `user_identity` | A linked channel account of a user. | `channel` (telegram, whatsapp), `external_id` (unique per channel), `linked_at` |
| `contact_consent` | A contact's own opt-in to be messaged (ADR-14). | `person_id`, `channel`, `granted_at`, `revoked_at`, `evidence` |
| `person` | A person or organisation. | `display_name`, `kind` (person, organisation), `is_me`, `aliases[]`, `contact_points` (JSONB), `external_ref`, `notes` |
| `person_relationship` | Directed link between two people. | `from_person_id`, `to_person_id`, `role` (brother, mother, provider…) |
| `memory` | Permanent information. Never fires reminders by itself. | `title`, `body`, `kind` (fact, decision, reference, conversation, configuration), `structured` (JSONB), `source` (channel + message reference), `status` (active, archived) |
| `memory_revision` | Full history of a memory. | `memory_id`, `revision_no`, `body`, `structured`, `changed_by`, `changed_at` |
| `commitment` | Anything that stays open until a condition is met. | `kind`, `title`, `counterparty_id`, `direction`, `currency`, `due_at`, `due_precision`, `completion_condition`, `status`, `missing_fields[]` |
| `ledger_entry` | One financial movement on a commitment. Append-only. | `commitment_id`, `entry_type`, `amount`, `currency`, `occurred_at`, `reverses_entry_id`, `evidence_attachment_id`, `recorded_by`, `idempotency_key` |
| `follow_up_policy` | When and how to follow up on one commitment. | `commitment_id`, `phases` (JSONB), `timezone`, `next_fire_at`, `paused_until`, `attempt_count`, `max_attempts`, `escalation` (JSONB), `status`, `revision` |
| `follow_up_attempt` | One firing of a policy. | `policy_id`, `scheduled_for`, `fired_at`, `action` (remind_owner, message_counterparty), `outcome`, `note` |
| `notification` | One message to one channel. | `attempt_id`, `channel`, `recipient`, `payload`, `status`, `provider_message_id`, `error`, `sent_at` |
| `event` | Audit and domain history. Append-only. | `subject_type`, `subject_id`, `event_type`, `actor` (user, rule, ai, system), `rule_ref`, `payload` (JSONB), `occurred_at` |
| `attachment` | A file. | `storage_key`, `sha256`, `mime_type`, `size`, `original_name` |
| `category`, `tag` | Flexible classification. | `name`, `parent_id` (category only) |
| `link` | Typed relationship between any two records. | `from_type`, `from_id`, `to_type`, `to_id`, `relation` |
| `approval` | A pending confirmation for a risky action. | `action_type`, `proposed_payload`, `requested_by`, `status`, `decided_at`, `expires_at` |

Notes on specific fields:

- **`commitment.kind`:** `task`, `payable` (I owe), `receivable` (owed to me), `waiting_for` (I expect to receive something non-financial, such as an invoice), `promise` (someone promised something).
- **`commitment.due_precision`:** `datetime`, `date`, `month_end`, `none`. "A pending matter without an exact due date" is a valid record.
- **`commitment.missing_fields`:** lets an incomplete record exist. "Pay my brother at month-end" is stored with `amount` listed as missing and no ledger entry.
- **`commitment.completion_condition`:** one of `manual_confirmation`, `ledger_balance_zero`, `event_received:<type>` (for example `invoice_received`). The backend evaluates it deterministically.
- **`link`:** this is the only graph-like structure. A graph database is not justified: every traversal in the acceptance scenarios is one or two hops.

## 3. Entity-relationship diagram

```mermaid
erDiagram
    USER ||--o{ USER_IDENTITY : "links"
    USER ||--o{ PERSON : "owns"
    USER ||--o{ COMMITMENT : "owns"
    USER ||--o{ MEMORY : "owns"
    PERSON ||--o{ CONTACT_CONSENT : "grants"
    PERSON ||--o{ PERSON_RELATIONSHIP : "from"
    PERSON ||--o{ COMMITMENT : "counterparty"
    COMMITMENT ||--o{ LEDGER_ENTRY : "has"
    COMMITMENT ||--o{ FOLLOW_UP_POLICY : "followed by"
    FOLLOW_UP_POLICY ||--o{ FOLLOW_UP_ATTEMPT : "produces"
    FOLLOW_UP_ATTEMPT ||--o{ NOTIFICATION : "delivers"
    LEDGER_ENTRY }o--o| ATTACHMENT : "evidence"
    LEDGER_ENTRY }o--o| LEDGER_ENTRY : "reverses"
    MEMORY ||--o{ MEMORY_REVISION : "versions"
    COMMITMENT ||--o{ EVENT : "history"
    MEMORY ||--o{ EVENT : "history"
    APPROVAL }o--|| COMMITMENT : "about"

    PERSON {
        uuid id PK
        text display_name
        text kind
        bool is_me
        text[] aliases
        jsonb contact_points
    }
    MEMORY {
        uuid id PK
        text title
        text body
        text kind
        jsonb structured
        jsonb source
        tsvector search
    }
    COMMITMENT {
        uuid id PK
        text kind
        text title
        uuid counterparty_id FK
        char3 currency
        timestamptz due_at
        text due_precision
        text completion_condition
        text status
        text[] missing_fields
    }
    LEDGER_ENTRY {
        uuid id PK
        uuid commitment_id FK
        text entry_type
        numeric amount
        char3 currency
        timestamptz occurred_at
        uuid reverses_entry_id FK
        text idempotency_key "unique per user"
    }
    FOLLOW_UP_POLICY {
        uuid id PK
        uuid commitment_id FK
        jsonb phases
        text timezone
        timestamptz next_fire_at
        timestamptz paused_until
        int attempt_count
        text status
        int revision
    }
    FOLLOW_UP_ATTEMPT {
        uuid id PK
        uuid policy_id FK
        timestamptz scheduled_for
        text action
        text outcome
    }
    NOTIFICATION {
        uuid id PK
        uuid attempt_id FK
        text channel
        text status
        text provider_message_id
    }
    EVENT {
        uuid id PK
        text subject_type
        uuid subject_id
        text event_type
        text actor
        text rule_ref
        jsonb payload
    }
```

`category`, `tag`, `link` and `attachment` can attach to any record and are left out of the diagram for readability.

## 4. Financial transaction model

A single-entry ledger per commitment is enough. Double-entry accounting (Firefly III, Formance, TigerBeetle) solves multi-account bookkeeping, which is not a requirement here (notebook 09).

| `entry_type` | Effect on outstanding balance |
|---|---|
| `principal` | + amount |
| `repayment` | − amount |
| `adjustment_up` | + amount |
| `adjustment_down` | − amount |
| `write_off` | − amount (forgiven) |
| `reversal` | cancels the entry named in `reverses_entry_id` |

Rules:

- **Amounts** are `NUMERIC(18,4)`, always positive, with an ISO 4217 currency code. PEN has two decimal places; the application rounds for display.
- **One currency per commitment.** A loan in another currency is another commitment. Cross-currency totals are reported per currency, never converted silently.
- **Append-only.** No update or delete on `ledger_entry`; a database trigger enforces it. Corrections are `reversal` entries.
- **Balance is a query, not a column:**

```sql
CREATE VIEW commitment_balance AS
SELECT c.id AS commitment_id,
       c.currency,
       COALESCE(SUM(CASE e.entry_type
           WHEN 'principal'       THEN  e.amount
           WHEN 'adjustment_up'   THEN  e.amount
           WHEN 'repayment'       THEN -e.amount
           WHEN 'adjustment_down' THEN -e.amount
           WHEN 'write_off'       THEN -e.amount
       END), 0) AS outstanding,
       COUNT(e.id) FILTER (WHERE e.entry_type = 'principal') AS principal_entries
FROM commitment c
LEFT JOIN ledger_entry e
       ON e.commitment_id = c.id
      AND e.entry_type <> 'reversal'
      AND NOT EXISTS (SELECT 1 FROM ledger_entry r WHERE r.reverses_entry_id = e.id)
WHERE c.kind IN ('payable', 'receivable')
GROUP BY c.id, c.currency;
```

Worked example from the brief: principal 500, repayment 200, repayment 100 gives `outstanding = 200`, and the commitment stays `open`.

- **Settlement is a rule, not a judgement.** When an entry is inserted and the resulting balance is zero, the same database transaction sets `status = 'settled'`, stops the policy and writes an `event` with `rule_ref = 'ledger_balance_zero'`. When no live principal remains (it was reversed), the status is `cancelled`, not `settled`.
- **Overpayment** (balance below zero) is rejected by default and requires an explicit adjustment.
- **Idempotency.** Every write carries an `idempotency_key`, so a retried Telegram message or API call cannot record the same repayment twice. It is unique per user. The balance check runs before the unique constraint, so the API looks the key up after taking the commitment lock, or again on an overpayment error, in a new transaction or after a savepoint.
- **Concurrency.** The commitment row is locked and the balance validated in a trigger. This requires `read committed`.

## 5. Commitment state machine

```mermaid
stateDiagram-v2
    [*] --> draft: captured with missing essentials
    [*] --> open: captured complete
    draft --> open: missing fields supplied
    open --> open: partial repayment (balance above zero)
    open --> settled: completion condition met
    open --> cancelled: explicit cancel (confirmed)
    open --> written_off: forgiven (confirmed)
    settled --> open: reopened by reversal (confirmed)
    cancelled --> open: reopened (confirmed)
    settled --> [*]
    cancelled --> [*]
    written_off --> open: reopened by reversal (confirmed)
    written_off --> [*]
```

- "Partially paid" and "overdue" are **derived**, not stored: partially paid means `0 < outstanding < principal`; overdue means `status = 'open'` and `due_at` is in the past.
- Every transition writes an `event` naming the actor and the rule. This is what lets the system explain why a reminder was sent or stopped.

## 6. Follow-up policy model

A policy is a list of phases plus control fields. Each phase says when it applies and how often it fires.

```json
{
  "timezone": "America/Lima",
  "phases": [
    { "from": "due_at",          "rrule": "FREQ=DAILY;BYHOUR=9;BYMINUTE=0", "until": "due_at+7d" },
    { "from": "due_at+7d",       "rrule": "FREQ=WEEKLY;BYDAY=MO;BYHOUR=9" }
  ],
  "action": "remind_owner",
  "max_attempts": null,
  "escalation": { "after_attempts": 10, "then": "notify_owner_priority" },
  "quiet_hours": ["22:00", "07:00"]
}
```

How the policies in the brief map onto this:

| Requested behaviour | Representation |
|---|---|
| Every day until paid | One phase with `FREQ=DAILY`; stops through the commitment's completion condition |
| Month-end, then weekly | Phase 1 fires once at `due_at`; phase 2 is weekly from `due_at` |
| Change frequency after the deadline | Two phases split at `due_at` |
| Pause during a period; "not until Friday, then daily" | `paused_until` set; phases unchanged |
| Escalate after N attempts | `escalation.after_attempts` |
| Stop on explicit cancel | `status = 'stopped'` with an event |

### Policy state machine

```mermaid
stateDiagram-v2
    [*] --> active
    active --> active: attempt fired, next_fire_at advanced
    active --> paused: snooze or pause (paused_until set)
    paused --> active: paused_until reached or resumed
    active --> escalated: attempt_count reaches threshold
    escalated --> active: owner acknowledges
    active --> stopped: commitment settled, cancelled or written off
    paused --> stopped: commitment closed
    escalated --> stopped: commitment closed
    stopped --> [*]
```

### Firing algorithm

A single ticker runs every 30 to 60 seconds, as its own process with its own database credential (ADR-13):

1. Select policies where `status = 'active'`, `next_fire_at <= now()` and `paused_until` is null or past, using `FOR UPDATE SKIP LOCKED`.
2. In the same transaction, for each policy:
   - Check the commitment is still `open`. If not, stop the policy.
   - Insert a `follow_up_attempt` with a unique key on `(policy_id, scheduled_for)`. A duplicate insert means it already fired; skip.
   - Insert the `notification` rows (an outbox).
   - Compute the next occurrence from the phases and write `next_fire_at`. Increment `revision`.
3. A delivery worker sends outbox rows, retries with backoff and records the provider's message ID and outcome.

Properties this gives, and the scenarios they serve:

- **Restart recovery (I):** all state is in rows. On start, overdue `next_fire_at` values are simply due.
- **Misfire policy (I):** if several occurrences were missed, fire once and record the skipped ones in an event. Nod's scheduler does the same (notebook 02).
- **No duplicates (I, K):** the unique key on the attempt, plus the `revision` check when a policy is edited mid-flight.
- **No LLM in the path (J):** the ticker reads rows and writes rows.
- **Explainability:** each attempt records which phase produced it.

## 7. Completion criteria

| Condition | Evaluated when | Who can trigger |
|---|---|---|
| `manual_confirmation` | The owner marks it done | Owner through any channel; the AI only after confirmation |
| `ledger_balance_zero` | A ledger entry is inserted | Backend rule only |
| `event_received:<type>` | An event of that type is recorded, for example `invoice_received` with an attachment | Owner, or an integration (an inbound email or WhatsApp webhook) subject to confirmation policy |

**The AI never closes a commitment directly.** It can propose a ledger entry or a completion; the backend creates an `approval`, and the owner confirms. A per-action confirmation policy decides which actions need this. The defaults are: all ledger entries, cancel, write-off, delete, and any outbound message to a third party.

## 8. Event history

`event` is append-only and is the audit log. Typical types: `commitment.created`, `commitment.field_added`, `ledger.entry_recorded`, `commitment.settled`, `policy.created`, `policy.snoozed`, `policy.fired`, `policy.stopped`, `notification.sent`, `notification.failed`, `approval.requested`, `approval.granted`, `memory.revised`.

Each carries `actor` (`user`, `rule`, `ai`, `system`, `integration`) and, for rule-driven transitions, `rule_ref`.

## 9. Search

- `memory`, `commitment` and `person` each carry a generated `tsvector` column with a GIN index, using the `spanish` and `simple` configurations.
- `pg_trgm` handles fuzzy name matching for people ("my brother", "mom", a misspelt provider name) alongside `aliases` and `person_relationship.role`.
- Optional: a `memory_embedding` table using pgvector, built by a background job. It is a derived index and can be dropped and rebuilt. It is not needed for any acceptance scenario.
- Retrieval answers always return record IDs, so the assistant can cite stored facts and keep them apart from inference (scenario G).

## 10. Storage decision

| Option | Assessment |
|---|---|
| **Relational PostgreSQL** | Chosen. ACID for the ledger, `NUMERIC` for money, JSONB for flexible fields, built-in full-text search, `SKIP LOCKED` for the ticker, one backup target. |
| Document store | Rejected. The ledger and state machines need constraints and transactions across records. |
| Graph database | Rejected. Relationships are shallow; the `link` table covers them. |
| Vector database | Rejected as a separate service. pgvector inside PostgreSQL is enough if semantic search is added. |

## 11. Open questions

- Should `task`-kind commitments with true recurrence (a chore that repeats forever) generate occurrences in this model, or is that out of scope for the first version?
- How long are `notification.payload` and attachments retained?
- Should inbound messages from third parties ever close a commitment without owner confirmation?
