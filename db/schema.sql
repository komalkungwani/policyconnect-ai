-- PolicyConnect AI: scheme tables. Safe to run again (IF NOT EXISTS).
-- Source of truth = these tables; the .md files are generated views for reading.
CREATE EXTENSION IF NOT EXISTS pg_trgm;  -- scheme name lookup (similarity of names)

-- One row per scheme. Things we show in lists or sort on are columns;
-- long text sections are Markdown text; nested parts (FAQs, steps) are JSONB.
CREATE TABLE IF NOT EXISTS schemes (
    id                    text PRIMARY KEY,          -- myScheme _id
    slug                  text NOT NULL UNIQUE,      -- "kssk"
    url                   text NOT NULL,
    name                  text NOT NULL,
    short_title           text,
    level                 text NOT NULL,             -- central | state
    state                 text,                      -- NULL for central schemes
    ministry              text,
    department            text,
    implementing_agency   text,
    scheme_type           text,
    scheme_for            text,                      -- Individual | Family | Infra
    target_beneficiaries  text[] NOT NULL DEFAULT '{}',
    categories            text[] NOT NULL DEFAULT '{}',
    sub_categories        text[] NOT NULL DEFAULT '{}',
    tags                  text[] NOT NULL DEFAULT '{}',
    benefit_type          text,                      -- Cash | In Kind | Composite
    dbt                   boolean NOT NULL DEFAULT false,
    open_date             date,
    close_date            date,
    brief_description     text NOT NULL DEFAULT '',
    description           text NOT NULL DEFAULT '',  -- Markdown
    benefits              text NOT NULL DEFAULT '',  -- Markdown
    eligibility           text NOT NULL DEFAULT '',  -- Markdown
    exclusions            text NOT NULL DEFAULT '',  -- Markdown
    documents_required    text NOT NULL DEFAULT '',  -- Markdown
    application           jsonb NOT NULL DEFAULT '[]',  -- [{mode, url, steps}]
    faqs                  jsonb NOT NULL DEFAULT '[]',  -- [{q, a}]
    "references"          jsonb NOT NULL DEFAULT '[]',  -- [{title, url}]
    definitions           jsonb NOT NULL DEFAULT '[]',
    eligibility_check_url text,
    incomplete_sections   text[] NOT NULL DEFAULT '{}',
    content_hash          text NOT NULL,             -- changes only when the content changes
    fetched_at            timestamptz,
    updated_at            timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS schemes_state_idx      ON schemes (state);
CREATE INDEX IF NOT EXISTS schemes_categories_idx ON schemes USING GIN (categories);

-- Who a scheme is for: one row per scheme, each filter an array column.
-- Matching rule: a user value matches if the list contains it OR 'All';
-- an empty list means "not specified" and must not exclude anyone.
CREATE TABLE IF NOT EXISTS scheme_filters (
    scheme_id          text PRIMARY KEY REFERENCES schemes(id) ON DELETE CASCADE,
    states             text[] NOT NULL DEFAULT '{}',   -- {Karnataka} or {All}
    gender             text[] NOT NULL DEFAULT '{}',   -- {Female}
    caste              text[] NOT NULL DEFAULT '{}',   -- {Scheduled Caste (SC)}
    residence          text[] NOT NULL DEFAULT '{}',   -- {Both} / {Rural} / {Urban}
    marital_status     text[] NOT NULL DEFAULT '{}',
    employment_status  text[] NOT NULL DEFAULT '{}',
    occupation         text[] NOT NULL DEFAULT '{}',
    age_min            int,                            -- lowest age any group may have
    age_max            int,                            -- highest age any group may have
    age_by_group       jsonb NOT NULL DEFAULT '{}',    -- exact ranges, e.g. {"sc": {"gte":18,"lte":55}}
    minority           boolean NOT NULL DEFAULT false, -- true = specifically for this group
    disability         boolean NOT NULL DEFAULT false,
    bpl                boolean NOT NULL DEFAULT false,
    economic_distress  boolean NOT NULL DEFAULT false,
    gov_employee       boolean NOT NULL DEFAULT false,
    student            boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS filters_states_idx     ON scheme_filters USING GIN (states);
CREATE INDEX IF NOT EXISTS filters_gender_idx     ON scheme_filters USING GIN (gender);
CREATE INDEX IF NOT EXISTS filters_caste_idx      ON scheme_filters USING GIN (caste);
CREATE INDEX IF NOT EXISTS filters_occupation_idx ON scheme_filters USING GIN (occupation);

-- myScheme's "Check Eligibility" questions, in the order the form asks them.
CREATE TABLE IF NOT EXISTS eligibility_questions (
    scheme_id      text NOT NULL REFERENCES schemes(id) ON DELETE CASCADE,
    position       int  NOT NULL,                 -- 1, 2, 3 … in asking order
    question_id    text NOT NULL,                 -- myScheme's id, e.g. "areYou" (can be empty)
    question       text NOT NULL,
    type           text NOT NULL,                 -- string | boolean
    options        text[] NOT NULL DEFAULT '{}',  -- {Yes,No} / {true,false} / other choices
    required       boolean NOT NULL DEFAULT true,
    shown_if       jsonb,                         -- {"areYou": "Yes"}; NULL = always asked
    profile_field  text,                          -- the profile fact it repeats (state, age…)
    pass_answer    text,                          -- not published by myScheme; labelled later
    notes          text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (scheme_id, position)
);

-- The ONE search chunk per scheme (header + description + benefits + eligibility), for
-- keyword search (tsv) and as the input to every embedding model.
CREATE TABLE IF NOT EXISTS search_chunks (
    scheme_id  text PRIMARY KEY REFERENCES schemes(id) ON DELETE CASCADE,
    text       text NOT NULL,
    text_hash  text NOT NULL,                       -- re-embed only when this changes
    tsv        tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX IF NOT EXISTS search_chunks_tsv_idx ON search_chunks USING GIN (tsv);

-- Vector tables are one per embedding model (scheme_vectors_<model>), created by
-- scripts/embed.py from config/models.toml, because each model has its own vector size.

-- Conditions written only in a scheme's eligibility text ("only for religious minorities",
-- "leather artisans", "40% disability"), extracted once by an LLM (scripts/tag_conditions.py) so
-- the chat can show them as "Only if …" tags and the eval can tell "might be true" from "can't get".
-- text_hash: re-tag only when the eligibility text changes. review: unreviewed | ok | fixed.
CREATE TABLE IF NOT EXISTS scheme_conditions (
    scheme_id      text PRIMARY KEY REFERENCES schemes(id) ON DELETE CASCADE,
    data           jsonb NOT NULL,
    model          text NOT NULL,
    text_hash      text NOT NULL,
    input_tokens   integer,
    output_tokens  integer,
    tagged_at      timestamptz NOT NULL DEFAULT now(),
    review         text NOT NULL DEFAULT 'unreviewed'
);
