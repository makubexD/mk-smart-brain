-- `ticker` reads every user's rows, so it gets only the columns its passes use: no chat ids, trip names or notes.
REVOKE SELECT ON user_identity, day_change, trip FROM ticker;
GRANT SELECT (user_id, channel, linked_at, blocked_at) ON user_identity TO ticker;
GRANT SELECT (id, user_id, kind, first_day, last_day, created_at) ON day_change TO ticker;
GRANT SELECT (id, user_id, first_day, last_day) ON trip TO ticker;
