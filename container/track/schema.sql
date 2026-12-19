-- The research tracking database: seven tables in two halves.
--   The work:    vocabulary, work, link, blob      -- self-contained: nothing here points at a worker or an event
--   The workers: worker, message, event            -- point at the work, never the other way
-- Only store.py runs this file, once, when it creates the database, inside one transaction; it then stamps
-- the layout version (PRAGMA user_version). Foreign keys are switched on by the store at every open
-- (the setting lasts one connection, so it is not set here). At every later open for writing, the store brings the
-- record's rows of the words seeded at the end of this file to what this file seeds: a missing row is added, a row
-- that differs is changed, and no row is deleted (kinds a project added stay). So a new word or field here reaches
-- the records made before it, without a change of the layout version.
-- Ids of work, link and worker are UUID version 7 text given by the store, so the work of one project can be
-- copied into another as it is. Every CHECK has a name: the store turns a refusal into a sentence by that name.

-- ======================= the work =======================

-- The words. A type of work, a kind of thing, a kind of worker or a relation exists once it has a row here.
--   type = 'type':     a type of work (scope, question, finding, ...); `fields` says what its `data` holds
--   type = 'relation': a relation, with what it may join and how it reads back from the other end
--   type = 'worker':   a kind of worker
--   otherwise:         a kind of work, under the type of work named in `type`
CREATE TABLE vocabulary (
  word        TEXT NOT NULL,
  type        TEXT NOT NULL,
  from_type   TEXT,              -- a relation: what it may start from (NULL = anything)
  to_type     TEXT,              -- a relation: what it may point at (NULL = anything)
  reads_back  TEXT,              -- a relation: how it reads from the other end ("rests on" / "what rests on this")
  -- a type of work, as JSON: {"main": <its main text field or null>, "fields": {<field>: {
  --   "json": text | integer | array | object,   the field's JSON type
  --   "required": true,                          when the field must be there (absent = optional)
  --   "optional_in": [<state>, ...],             the states in which a required field may be missing
  --   "values": [<value>, ...],                  the values it may take (absent = any)
  --   "amend": true                              free text that `amend` may change (absent = it may not)
  -- }}}. A field not listed is refused.
  fields      TEXT,
  description TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (word, type),
  CONSTRAINT relation_reads_back CHECK ((type = 'relation') = (reads_back IS NOT NULL)),
  CONSTRAINT type_has_fields CHECK ((type = 'type') = (fields IS NOT NULL)),
  CONSTRAINT fields_are_json CHECK (fields IS NULL OR json_valid(fields))
);

-- Everything that is content: the project and its packages, questions, findings, reports, decisions,
-- checks (what a referee, a re-run or a second reading concluded), journal notes, sources, definitions, files, tags.
-- What `data` must hold for each type is in that type's `vocabulary` row; the store checks every write against it.
CREATE TABLE work (
  id          TEXT PRIMARY KEY,
  type        TEXT NOT NULL,
  kind        TEXT NOT NULL,                               -- the open word: "figure", "referee reading", "source"
  name        TEXT NOT NULL,                               -- short, plain words; what the surface shows
  state       TEXT NOT NULL,
  parent_id   TEXT REFERENCES work(id),                    -- a package: what it is part of
  scope_id    TEXT REFERENCES work(id),                    -- the package (or the project) it belongs to
  question_id TEXT REFERENCES work(id),                    -- the question it was made for. A finding must have one
  made_at     TEXT NOT NULL,
  blob_hash   TEXT REFERENCES blob(hash),                  -- a file kept as bytes (a figure, a source's file)
  data        TEXT NOT NULL DEFAULT '{}',                  -- what only this type has; never a reference
  FOREIGN KEY (kind, type) REFERENCES vocabulary(word, type),
  CONSTRAINT work_type CHECK (type NOT IN ('relation', 'worker', 'type')),
  CONSTRAINT work_name CHECK (length(name) > 0),
  CONSTRAINT work_data_json CHECK (json_valid(data)),
  CONSTRAINT parent_only_on_scope CHECK (parent_id IS NULL OR type = 'scope'),
  -- context is not optional: everything sits in a package, and a finding names the question that spawned it
  CONSTRAINT in_a_package CHECK (scope_id IS NOT NULL OR type = 'tag' OR (type = 'scope' AND parent_id IS NULL)),
  CONSTRAINT finding_has_question CHECK (type <> 'finding' OR question_id IS NOT NULL)
);
CREATE INDEX work_filter ON work(type, kind, state);
CREATE INDEX work_scope  ON work(scope_id, type);
CREATE INDEX work_level  ON work(json_extract(data, '$.level')) WHERE type = 'finding';   -- a data field the surface filters on
CREATE INDEX work_question ON work(question_id);
CREATE TRIGGER question_is_a_question_i BEFORE INSERT ON work WHEN NEW.question_id IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'question_id must name a question') WHERE NOT EXISTS (SELECT 1 FROM work q WHERE q.id = NEW.question_id AND q.type = 'question'); END;
CREATE TRIGGER question_is_a_question_u BEFORE UPDATE OF question_id ON work WHEN NEW.question_id IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'question_id must name a question') WHERE NOT EXISTS (SELECT 1 FROM work q WHERE q.id = NEW.question_id AND q.type = 'question'); END;
CREATE UNIQUE INDEX tag_name ON work(name) WHERE type = 'tag';

-- Every relation between two pieces of work: rests on, contradicts, led to, shows, keeps, checks, tagged,
-- and a report's bullets (a report "includes" findings, in order).
CREATE TABLE link (
  id            TEXT PRIMARY KEY,
  from_id       TEXT NOT NULL REFERENCES work(id),
  to_id         TEXT NOT NULL REFERENCES work(id),
  relation      TEXT NOT NULL,
  relation_type TEXT NOT NULL DEFAULT 'relation',
  position      INTEGER,                                   -- where order matters (a report's bullets)
  note          TEXT NOT NULL DEFAULT '',
  made_at       TEXT NOT NULL,
  FOREIGN KEY (relation, relation_type) REFERENCES vocabulary(word, type),
  CONSTRAINT link_relation_type CHECK (relation_type = 'relation'),
  UNIQUE (from_id, to_id, relation)
);
CREATE INDEX link_to ON link(to_id, relation);
CREATE TRIGGER link_allowed BEFORE INSERT ON link
BEGIN
  SELECT RAISE(ABORT, 'link: an end is not a piece of work')
  WHERE NOT EXISTS (SELECT 1 FROM work WHERE id = NEW.from_id) OR NOT EXISTS (SELECT 1 FROM work WHERE id = NEW.to_id);
  SELECT RAISE(ABORT, 'link: not a relation')
  WHERE NOT EXISTS (SELECT 1 FROM vocabulary WHERE word = NEW.relation AND type = 'relation');
  SELECT RAISE(ABORT, 'link: the relation cannot join these two types')
  WHERE NOT EXISTS (SELECT 1 FROM vocabulary v, work a, work b
                    WHERE v.word = NEW.relation AND v.type = 'relation' AND a.id = NEW.from_id AND b.id = NEW.to_id
                      AND (v.from_type IS NULL OR v.from_type = a.type) AND (v.to_type IS NULL OR v.to_type = b.type));
END;

-- Bytes, stored once per content: figures and sources' files.
CREATE TABLE blob (
  hash        TEXT PRIMARY KEY,                            -- sha256 of the bytes before packing
  size        INTEGER NOT NULL,                            -- before packing
  packing     TEXT NOT NULL DEFAULT 'none',                -- none | zlib
  bytes       BLOB NOT NULL
);

-- ======================= the workers =======================

-- The execution tree: the researcher, sessions, subagents, detached jobs.
CREATE TABLE worker (
  id           TEXT PRIMARY KEY,
  mode         TEXT NOT NULL,                              -- researcher | session | subagent | job
  kind         TEXT NOT NULL,                              -- the open word: "work session", "helper", "referee"
  kind_type    TEXT NOT NULL DEFAULT 'worker',
  name         TEXT NOT NULL,
  state        TEXT NOT NULL,                              -- running | waiting | done
  parent_id    TEXT REFERENCES worker(id),                 -- launched by
  continues_id TEXT REFERENCES worker(id),                 -- a session that picks up an earlier one
  scope_id     TEXT REFERENCES work(id),                   -- the package it works in
  holds_id     TEXT REFERENCES work(id),                   -- the package (or the project) it holds: it owns that package's rows
  runtime      TEXT,                                       -- claude | pi
  runtime_id   TEXT,                                       -- the id the runtime gives it: the door to its chat
  model        TEXT,
  brief        TEXT NOT NULL DEFAULT '',                   -- what it was asked, captured by the harness
  last_message TEXT,                                       -- a subagent's reply to its session, as it was
  started_at   TEXT NOT NULL,
  ended_at     TEXT,
  seen_event   INTEGER NOT NULL DEFAULT 0,                 -- "what others changed since your last call" is the events after this
  data         TEXT NOT NULL DEFAULT '{}',                 -- terminal, workflow block, cost
  FOREIGN KEY (kind, kind_type) REFERENCES vocabulary(word, type),
  CONSTRAINT worker_mode CHECK (mode IN ('researcher', 'session', 'subagent', 'job')),
  CONSTRAINT worker_kind_type CHECK (kind_type = 'worker'),
  CONSTRAINT worker_name CHECK (length(name) > 0),
  CONSTRAINT worker_data_json CHECK (json_valid(data)),
  CONSTRAINT launched CHECK ((mode = 'researcher') = (parent_id IS NULL))
);
CREATE INDEX worker_parent ON worker(parent_id);
CREATE UNIQUE INDEX one_holder ON worker(holds_id) WHERE holds_id IS NOT NULL;      -- a package has one holder at a time
CREATE UNIQUE INDEX worker_runtime ON worker(runtime, runtime_id) WHERE runtime_id IS NOT NULL;

-- A session's or subagent's record, as the runtime's file was when it was saved: one row per save.
-- Never changed or deleted once written.
CREATE TABLE message (
  id          INTEGER PRIMARY KEY,
  worker_id   TEXT NOT NULL REFERENCES worker(id),
  saved_at    TEXT NOT NULL,
  packing     TEXT NOT NULL,                               -- none | zlib
  size        INTEGER NOT NULL,                            -- before packing
  bytes       BLOB NOT NULL
);
CREATE INDEX message_worker ON message(worker_id);
CREATE TRIGGER message_kept_u BEFORE UPDATE ON message BEGIN SELECT RAISE(ABORT, 'message rows are never changed'); END;
CREATE TRIGGER message_kept_d BEFORE DELETE ON message BEGIN SELECT RAISE(ABORT, 'message rows are never deleted'); END;

-- Everything that happened, appended. This is the only place that says who did what to the work, and every
-- version of every field. A piece's handle is w<id> of its 'recorded' event.
CREATE TABLE event (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,           -- the order things happened in, in this project
  at          TEXT NOT NULL,
  actor_id    TEXT NOT NULL REFERENCES worker(id),
  session_id  TEXT REFERENCES worker(id),                  -- the session the actor belongs to (itself, for a session), or the session the change was done for: on an answer, the session that asked the decision or the latest one continuing it
  verb        TEXT NOT NULL,                               -- recorded, raised, lowered, amended, linked, tagged, answered, ...
  work_id     TEXT REFERENCES work(id),
  other_id    TEXT REFERENCES work(id),                    -- the other piece involved: a link's far end, the finding behind a report's update
  field       TEXT,                                        -- for a change: which field; for a link: which relation
  before      TEXT, after TEXT,                            -- a text field as it is; any other field as JSON; NULL = absent
  note        TEXT NOT NULL DEFAULT ''                     -- the reason given
);
CREATE INDEX event_work    ON event(work_id, verb);
CREATE INDEX event_session ON event(session_id, verb);
CREATE INDEX event_actor   ON event(actor_id, verb);
CREATE INDEX event_at      ON event(at);
CREATE TRIGGER event_kept_u BEFORE UPDATE ON event BEGIN SELECT RAISE(ABORT, 'event rows are never changed'); END;
CREATE TRIGGER event_kept_d BEFORE DELETE ON event BEGIN SELECT RAISE(ABORT, 'event rows are never deleted'); END;

-- Who made what, read from the events.
CREATE VIEW made AS SELECT work_id, actor_id, session_id, at FROM event WHERE verb = 'recorded';

-- ======================= the words it starts with =======================

-- The types of work. Rules beyond "a field must be there" (a decision has two options, each with its cost)
-- are the verbs'.
INSERT INTO vocabulary (word, type, fields, description) VALUES
 ('scope', 'type', '{"main": "charter", "fields": {
     "charter": {"json": "text", "amend": true},
     "switches": {"json": "object"},
     "page": {"json": "text"},
     "page_problems": {"json": "array"}}}',
  'the project and its packages; its page (Markdown), which the editor amends after each report, and what that page still lacks when it was kept although it failed the check'),
 ('question', 'type', '{"main": "text", "fields": {
     "text": {"json": "text", "required": true, "amend": true},
     "expect": {"json": "text", "amend": true}}}',
  'a research question, with what was expected before the look'),
 ('finding', 'type', '{"main": "statement", "fields": {
     "statement": {"json": "text", "required": true, "amend": true},
     "level": {"json": "text", "required": true, "values": ["minor", "major"]},
     "covers": {"json": "text", "amend": true},
     "hedge": {"json": "text", "amend": true},
     "rerun": {"json": "text"},
     "mark": {"json": "text"},
     "mark_reason": {"json": "text"},
     "kept_over": {"json": "array"}}}',
  'something found, with its package and its question; its check mark and the reason for it, and the referee''s checks the user kept it over, as it read, against their objection'),
 ('report', 'type', '{"main": "headline", "fields": {
     "headline": {"json": "text", "required": true, "amend": true},
     "context": {"json": "text", "required": true, "amend": true},
     "unsure": {"json": "text", "amend": true},
     "body": {"json": "text", "amend": true},
     "updates": {"json": "array"},
     "page": {"json": "text"},
     "page_problems": {"json": "array"}}}',
  'a session''s headline, context, what is unsure and its full report (body, Markdown); its bullets are the findings it includes; its page (Markdown), which the editor writes from it, and what that page still lacks when it was kept although it failed the check'),
 ('decision', 'type', '{"main": "ask", "fields": {
     "ask": {"json": "text", "required": true, "amend": true},
     "options": {"json": "array", "required": true},
     "recommended": {"json": "integer"},
     "chosen": {"json": "array"},
     "finding": {"json": "text"},
     "objection": {"json": "text"}}}',
  'a choice the user is asked to make, with its options; one the service asks on a disputed objection of the referee names the finding and the referee''s check it is about, and each of its options what choosing it does'),
 ('check', 'type', '{"main": "body", "fields": {
     "outcome": {"json": "text", "required": true, "optional_in": ["running", "no result"]},
     "body": {"json": "text", "amend": true}}}',
  'what a referee, a re-run or a second reading of a referee''s objection concluded about a finding'),
 ('note', 'type', '{"main": "body", "fields": {
     "body": {"json": "text", "amend": true}}}',
  'the working record'),
 ('reference', 'type', '{"main": "body", "fields": {
     "body": {"json": "text", "amend": true},
     "locator": {"json": "text", "amend": true}}}',
  'what findings rest on: a source or a definition'),
 ('file', 'type', '{"main": "caption", "fields": {
     "path": {"json": "text"},
     "media_type": {"json": "text"},
     "size": {"json": "integer"},
     "caption": {"json": "text", "amend": true}}}',
  'a file kept with the work: a figure, or the file a source is'),
 ('tag', 'type', '{"main": null, "fields": {}}',
  'a word that filters every view');

-- The kinds of work and of worker.
INSERT INTO vocabulary (word, type, description) VALUES
 ('project', 'scope', 'the whole project'),
 ('package', 'scope', 'a unit of work with a charter'),
 ('question', 'question', ''),
 ('finding', 'finding', ''),
 ('report', 'report', ''),
 ('decision', 'decision', ''),
 ('referee reading', 'check', 'a referee read the finding and its evidence'),
 ('re-run', 'check', 'the finding''s command was run again'),
 ('second reading', 'check', 'a second reader read a referee''s objection to the finding against the files'),
 ('note', 'note', ''),
 ('editor''s flag', 'note', 'what the editor found missing, unclear or contradictory for a reader of the pages, on the Discussion of the report it wrote them from'),
 ('reply', 'note', 'a session''s reply to an editor''s flag, on the report''s Discussion'),
 ('source', 'reference', 'where something comes from'),
 ('definition', 'reference', 'what a word means here'),
 ('figure', 'file', 'an image'),
 ('document', 'file', 'a file a source is: a paper, a table'),
 ('tag', 'tag', ''),
 ('researcher', 'worker', 'the user'),
 ('planning session', 'worker', 'a session that plans the packages'),
 ('work session', 'worker', 'a session that works a package'),
 ('helper', 'worker', 'a subagent of a session'),
 ('editor', 'worker', 'a run that writes the pages of a report and of its package (or the project) after the report');

-- The relations: what each may join (NULL = anything) and how it reads back from the other end.
-- `shows` starts from any type here; the service lets only a finding, a note, a question, a source and a report
-- show a figure.
INSERT INTO vocabulary (word, type, from_type, to_type, reads_back, description) VALUES
 ('rests on', 'relation', 'finding', NULL, 'what rests on this', 'a finding and what it is built on'),
 ('contradicts', 'relation', 'finding', 'finding', 'contradicted by', 'two findings that cannot both hold'),
 ('led to', 'relation', NULL, NULL, 'came from', 'one piece of work prompted another'),
 ('shows', 'relation', NULL, 'file', 'shown under', 'a piece and its figure'),
 ('keeps', 'relation', 'reference', 'file', 'kept with', 'a source and its file'),
 ('checks', 'relation', 'check', 'finding', 'checked by', 'a check and the finding it concluded on'),
 ('includes', 'relation', 'report', 'finding', 'in the report', 'a report''s bullets, in order'),
 ('tagged', 'relation', NULL, 'tag', 'on', 'a piece of work and its tag');
