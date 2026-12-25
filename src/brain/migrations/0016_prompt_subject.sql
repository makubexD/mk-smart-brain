-- spec-telegram.md section 2: the questions of an item's view, and what each one is about.

ALTER TABLE bot_prompt DROP CONSTRAINT bot_prompt_kind_check;
ALTER TABLE bot_prompt ADD CONSTRAINT bot_prompt_kind_check CHECK (kind IN (
    'title', 'snooze', 'reschedule', 'trip', 'pay_day', 'amount', 'note', 'date', 'new_name', 'handled'
));

-- A code name of the code (`view`, a date role, `person_with`), never what a user typed.
ALTER TABLE bot_prompt ADD COLUMN subject text CHECK (subject ~ '^[a-z_]{1,32}$');
