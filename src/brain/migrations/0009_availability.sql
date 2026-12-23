-- spec-availability.md section 2. Every key starts with user_id: key errors and foreign key checks bypass row security.

CREATE TABLE week_block (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    kind text NOT NULL CHECK (kind IN ('sleep', 'work', 'lunch')),
    -- ISO days, 1 is Monday. A CHECK passes on null, so a null element is refused by name.
    -- Counting each day once refuses a day out of range and a repeated one.
    weekdays smallint[] NOT NULL CHECK (
        array_ndims(weekdays) = 1
        AND cardinality(weekdays) > 0
        AND array_position(weekdays, NULL) IS NULL
        AND cardinality(weekdays) = (1 = ANY (weekdays))::int + (2 = ANY (weekdays))::int + (3 = ANY (weekdays))::int
            + (4 = ANY (weekdays))::int + (5 = ANY (weekdays))::int + (6 = ANY (weekdays))::int
            + (7 = ANY (weekdays))::int
    ),
    -- `ends` before `starts` means the next day. 24:00 has no Python value.
    starts time NOT NULL CHECK (starts < '24:00' AND extract(second FROM starts) = 0),
    ends time NOT NULL CHECK (ends < '24:00' AND extract(second FROM ends) = 0),
    PRIMARY KEY (user_id, id),
    CHECK (starts <> ends)
);

CREATE TABLE day_change (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    first_day date NOT NULL,
    last_day date NOT NULL,
    kind text NOT NULL CHECK (kind IN ('off', 'work')),
    note text,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, id),
    CHECK (first_day <= last_day)
);

CREATE TABLE trip (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    first_day date NOT NULL,
    last_day date NOT NULL,
    name text,
    PRIMARY KEY (user_id, id),
    CHECK (first_day <= last_day)
);

CREATE TABLE item_availability (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    item_id uuid NOT NULL,
    -- Null means 'free'.
    moment text CHECK (moment IN ('free', 'work', 'office', 'any')),
    needs_home boolean,
    confirmed_trip_id uuid,
    confirmed_due date,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, item_id),
    FOREIGN KEY (user_id, item_id) REFERENCES item (user_id, id),
    FOREIGN KEY (user_id, confirmed_trip_id) REFERENCES trip (user_id, id) ON DELETE SET NULL (confirmed_trip_id),
    CHECK (needs_home IS TRUE OR (confirmed_trip_id IS NULL AND confirmed_due IS NULL))
);

ALTER TABLE week_block ENABLE ROW LEVEL SECURITY;
ALTER TABLE week_block FORCE ROW LEVEL SECURITY;
ALTER TABLE day_change ENABLE ROW LEVEL SECURITY;
ALTER TABLE day_change FORCE ROW LEVEL SECURITY;
ALTER TABLE trip ENABLE ROW LEVEL SECURITY;
ALTER TABLE trip FORCE ROW LEVEL SECURITY;
ALTER TABLE item_availability ENABLE ROW LEVEL SECURITY;
ALTER TABLE item_availability FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON week_block
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON day_change
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON trip
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON item_availability
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

GRANT SELECT, INSERT ON week_block, day_change, trip, item_availability TO app;
GRANT DELETE ON week_block, day_change, trip TO app;
GRANT UPDATE (first_day, last_day, name) ON trip TO app;
GRANT UPDATE (moment, needs_home, confirmed_trip_id, confirmed_due) ON item_availability TO app;

GRANT SELECT ON week_block, day_change, trip, item_availability TO ticker;
