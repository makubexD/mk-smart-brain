-- spec-telegram.md section 2: the questions of `/ajustes` and `/horario`. A question about a trip goes with its trip.

ALTER TABLE bot_prompt DROP CONSTRAINT bot_prompt_kind_check;
ALTER TABLE bot_prompt ADD CONSTRAINT bot_prompt_kind_check CHECK (kind IN (
    'title', 'snooze', 'reschedule', 'trip', 'pay_day', 'amount', 'note', 'date', 'new_name', 'money', 'setting',
    'zone', 'hours', 'days', 'trip_days', 'handled'
));

ALTER TABLE bot_prompt ADD COLUMN trip_id uuid;
ALTER TABLE bot_prompt ADD FOREIGN KEY (user_id, trip_id) REFERENCES trip (user_id, id) ON DELETE CASCADE;
