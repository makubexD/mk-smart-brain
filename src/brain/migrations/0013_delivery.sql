-- spec-delivery.md sections 2 and 3. `app` already reads and updates `outbox`: no new grant.

-- Set when a sent message has to be edited; the sender clears it.
ALTER TABLE outbox ADD COLUMN stale_at timestamptz;

CREATE INDEX outbox_item ON outbox (user_id, item_id);
CREATE INDEX outbox_pending ON outbox (user_id, next_try_at) WHERE status = 'pending';
CREATE INDEX outbox_stale ON outbox (user_id, stale_at) WHERE stale_at IS NOT NULL;
