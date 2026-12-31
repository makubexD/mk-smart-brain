-- spec-follow-up.md section 5: «1 hora» is a clock time, the other snoozes wait for an allowed one.
ALTER TABLE follow_up ADD COLUMN paused_exact boolean NOT NULL DEFAULT false;
