-- spec-items.md section 2.
-- Every key starts with user_id: key errors and foreign key checks bypass row security.

CREATE TABLE category (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    name text NOT NULL CHECK (name ~ '\S'),
    also_called text[] NOT NULL DEFAULT '{}' CHECK (array_position(also_called, NULL) IS NULL),
    PRIMARY KEY (user_id, id)
);

CREATE UNIQUE INDEX category_name ON category (user_id, lower(name));

CREATE TABLE project (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    name text NOT NULL CHECK (name ~ '\S'),
    also_called text[] NOT NULL DEFAULT '{}' CHECK (array_position(also_called, NULL) IS NULL),
    archived_at timestamptz,
    PRIMARY KEY (user_id, id)
);

CREATE UNIQUE INDEX project_name ON project (user_id, lower(name));

CREATE TABLE person (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    name text NOT NULL CHECK (name ~ '\S'),
    also_called text[] NOT NULL DEFAULT '{}' CHECK (array_position(also_called, NULL) IS NULL),
    phone text,
    telegram_username text,
    note text,
    archived_at timestamptz,
    PRIMARY KEY (user_id, id)
);

CREATE TABLE item (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    title text NOT NULL CHECK (title ~ '\S'),
    note text,
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'done', 'dropped')),
    closed_at timestamptz,
    category_id uuid,
    project_id uuid,
    is_private boolean NOT NULL DEFAULT false,
    urgent boolean NOT NULL DEFAULT false,
    proof text NOT NULL DEFAULT 'none' CHECK (proof IN ('none', 'ask', 'required')),
    also_called text[] NOT NULL DEFAULT '{}' CHECK (array_position(also_called, NULL) IS NULL),
    source_text text NOT NULL DEFAULT '',
    source_key text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, source_key),
    CHECK ((state = 'open') = (closed_at IS NULL)),
    FOREIGN KEY (user_id, category_id) REFERENCES category (user_id, id) ON DELETE SET NULL (category_id),
    FOREIGN KEY (user_id, project_id) REFERENCES project (user_id, id)
);

CREATE TABLE item_date (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    item_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('start', 'due', 'on')),
    first_day date,
    last_day date,
    at timestamptz,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, item_id, role),
    FOREIGN KEY (user_id, item_id) REFERENCES item (user_id, id),
    CHECK (
        (at IS NOT NULL AND first_day IS NULL AND last_day IS NULL)
        -- A CHECK passes on null, so each day is tested.
        OR (at IS NULL AND first_day IS NOT NULL AND last_day IS NOT NULL AND first_day <= last_day)
    )
);

CREATE TABLE item_person (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    item_id uuid NOT NULL,
    person_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('counterparty', 'from', 'for', 'with')),
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, item_id, person_id, role),
    FOREIGN KEY (user_id, item_id) REFERENCES item (user_id, id),
    FOREIGN KEY (user_id, person_id) REFERENCES person (user_id, id)
);

CREATE TABLE item_link (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    item_a uuid NOT NULL,
    item_b uuid NOT NULL,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, item_a, item_b),
    CHECK (item_a < item_b),
    FOREIGN KEY (user_id, item_a) REFERENCES item (user_id, id),
    FOREIGN KEY (user_id, item_b) REFERENCES item (user_id, id)
);

CREATE INDEX item_link_item_b ON item_link (user_id, item_b);

CREATE TABLE completion (
    id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES app_user (id),
    item_id uuid NOT NULL,
    done_on date NOT NULL,
    occurrence_on date,
    request_key text NOT NULL,
    note text,
    recorded_at timestamptz NOT NULL,
    undone_at timestamptz,
    PRIMARY KEY (user_id, id),
    UNIQUE (user_id, request_key),
    FOREIGN KEY (user_id, item_id) REFERENCES item (user_id, id)
);

CREATE INDEX completion_item ON completion (user_id, item_id);

ALTER TABLE category ENABLE ROW LEVEL SECURITY;
ALTER TABLE category FORCE ROW LEVEL SECURITY;
ALTER TABLE project ENABLE ROW LEVEL SECURITY;
ALTER TABLE project FORCE ROW LEVEL SECURITY;
ALTER TABLE person ENABLE ROW LEVEL SECURITY;
ALTER TABLE person FORCE ROW LEVEL SECURITY;
ALTER TABLE item ENABLE ROW LEVEL SECURITY;
ALTER TABLE item FORCE ROW LEVEL SECURITY;
ALTER TABLE item_date ENABLE ROW LEVEL SECURITY;
ALTER TABLE item_date FORCE ROW LEVEL SECURITY;
ALTER TABLE item_person ENABLE ROW LEVEL SECURITY;
ALTER TABLE item_person FORCE ROW LEVEL SECURITY;
ALTER TABLE item_link ENABLE ROW LEVEL SECURITY;
ALTER TABLE item_link FORCE ROW LEVEL SECURITY;
ALTER TABLE completion ENABLE ROW LEVEL SECURITY;
ALTER TABLE completion FORCE ROW LEVEL SECURITY;

CREATE POLICY per_user ON category
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON project
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON person
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON item
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON item_date
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON item_person
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON item_link
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY per_user ON completion
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

GRANT SELECT ON category, project, person, item, item_date, item_person, item_link, completion TO app;
GRANT INSERT ON category, project, person, item_date, item_person, item_link TO app;
GRANT DELETE ON category, item_date, item_person, item_link TO app;
GRANT UPDATE (name, also_called) ON category TO app;
GRANT UPDATE (name, also_called, archived_at) ON project TO app;
GRANT UPDATE (name, also_called, phone, telegram_username, note, archived_at) ON person TO app;
-- Not `state` or `closed_at`.
GRANT INSERT (id, user_id, title, note, category_id, project_id, is_private, urgent, proof, also_called,
    source_text, source_key, created_at, updated_at) ON item TO app;
GRANT UPDATE (title, note, category_id, project_id, is_private, urgent, proof, also_called, updated_at) ON item TO app;
GRANT UPDATE (note) ON completion TO app;
