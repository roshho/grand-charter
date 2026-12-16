CREATE SCHEMA catalog_fixture;
CREATE SCHEMA isolated_fixture;
CREATE SCHEMA patient_fixture;

CREATE TYPE patient_fixture.intake_status AS ENUM ('draft', 'ready');
CREATE TABLE patient_fixture.patients (
  id integer PRIMARY KEY,
  status patient_fixture.intake_status NOT NULL
);
CREATE TABLE patient_fixture.patient_demographics (
  patient_id integer PRIMARY KEY REFERENCES patient_fixture.patients,
  preferred_language text
);
CREATE TABLE patient_fixture.patient_preferences (
  id integer PRIMARY KEY,
  patient_id integer NOT NULL REFERENCES patient_fixture.patients,
  contact_method text
);
CREATE UNIQUE INDEX patient_preferences_per_patient
  ON patient_fixture.patient_preferences (patient_id) INCLUDE (contact_method);
CREATE TABLE patient_fixture.encounters (
  id integer PRIMARY KEY,
  patient_id integer NOT NULL REFERENCES patient_fixture.patients,
  visit_date date NOT NULL
);
CREATE TABLE patient_fixture.patient_notes (
  id integer PRIMARY KEY,
  patient_id integer NOT NULL REFERENCES patient_fixture.patients,
  note text
);
CREATE TABLE patient_fixture.providers (id integer PRIMARY KEY);
CREATE TABLE patient_fixture.patient_providers (
  patient_id integer REFERENCES patient_fixture.patients,
  provider_id integer REFERENCES patient_fixture.providers,
  PRIMARY KEY (patient_id, provider_id)
);
INSERT INTO patient_fixture.patients VALUES (1, 'ready');
INSERT INTO patient_fixture.patient_demographics VALUES (1, 'en');
INSERT INTO patient_fixture.patient_preferences VALUES (1, 1, 'mail');
INSERT INTO patient_fixture.encounters VALUES (1, 1, '2026-11-01'), (2, 1, '2026-11-15');
INSERT INTO patient_fixture.patient_notes VALUES (1, 1, 'synthetic-note-example');
INSERT INTO patient_fixture.providers VALUES (1), (2);
INSERT INTO patient_fixture.patient_providers VALUES (1, 1), (1, 2);
CREATE VIEW patient_fixture.patient_summary AS
  SELECT p.id, p.status, d.preferred_language, prefs.contact_method,
    coalesce(visits.encounter_count, 0) AS encounter_count
  FROM patient_fixture.patients p
  LEFT JOIN patient_fixture.patient_demographics d ON d.patient_id = p.id
  LEFT JOIN patient_fixture.patient_preferences prefs ON prefs.patient_id = p.id
  LEFT JOIN (
    SELECT patient_id, count(*) AS encounter_count FROM patient_fixture.encounters GROUP BY patient_id
  ) visits ON visits.patient_id = p.id;
CREATE VIEW patient_fixture.ready_patients AS SELECT id FROM patient_fixture.patient_summary WHERE status = 'ready';

CREATE TABLE isolated_fixture.notes (
  id integer PRIMARY KEY,
  note text NOT NULL
);

CREATE TABLE catalog_fixture.work_items (
  organization_id integer,
  item_number integer,
  PRIMARY KEY (organization_id, item_number)
);

CREATE TABLE catalog_fixture.work_item_comments (
  item_number integer,
  organization_id integer,
  CONSTRAINT work_item_fk FOREIGN KEY (organization_id, item_number)
    REFERENCES catalog_fixture.work_items (organization_id, item_number)
);

INSERT INTO catalog_fixture.work_items VALUES (1, 1), (2, 1), (2, 2);
INSERT INTO catalog_fixture.work_item_comments VALUES (1, 1);

CREATE TYPE catalog_fixture.project_status AS ENUM ('draft', 'active', 'complete');
CREATE TYPE catalog_fixture.legacy_status AS ENUM ('complete', 'active', 'draft');
CREATE TYPE catalog_fixture.queue_status AS ENUM ('queued', 'QUEUED ', 'running');
CREATE TYPE catalog_fixture.review_state AS ENUM ('requested', 'accepted');

CREATE TABLE catalog_fixture.organizations (
  id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name text NOT NULL
);

CREATE TABLE catalog_fixture.projects (
  id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  organization_id integer NOT NULL REFERENCES catalog_fixture.organizations (id),
  status catalog_fixture.project_status NOT NULL DEFAULT 'draft',
  review_states catalog_fixture.review_state[],
  metadata jsonb NOT NULL
);

CREATE INDEX active_projects_by_organization ON catalog_fixture.projects (organization_id)
  WHERE status = 'active';
CREATE INDEX projects_by_organization ON catalog_fixture.projects (organization_id);
CREATE INDEX projects_by_organization_copy ON catalog_fixture.projects (organization_id);
CREATE INDEX projects_by_organization_desc ON catalog_fixture.projects (organization_id DESC);
CREATE INDEX projects_by_organization_with_status ON catalog_fixture.projects (organization_id) INCLUDE (status);

CREATE VIEW catalog_fixture.active_projects AS
  SELECT id, organization_id FROM catalog_fixture.projects WHERE status = 'active';

INSERT INTO catalog_fixture.organizations (name) VALUES ('Example Org');
INSERT INTO catalog_fixture.projects (organization_id, status, review_states, metadata) VALUES
  (1, 'active', '{requested}', '{"label":"fixture-sample-value","rank":1,"flags":[true,false]}'),
  (1, 'draft', NULL, '{"label":"draft label","rank":null}');

CREATE SCHEMA overview_fixture;
CREATE TABLE overview_fixture.organizations (id integer PRIMARY KEY);
CREATE TABLE overview_fixture.partner_notes (
  id integer PRIMARY KEY,
  organization_id integer REFERENCES catalog_fixture.organizations (id)
);

CREATE TABLE catalog_fixture.teams (
  id integer PRIMARY KEY,
  parent_team_id integer,
  primary_organization_id integer,
  backup_organization_id integer,
  CONSTRAINT team_parent_fk FOREIGN KEY (parent_team_id) REFERENCES catalog_fixture.teams (id),
  CONSTRAINT team_primary_organization_fk FOREIGN KEY (primary_organization_id) REFERENCES catalog_fixture.organizations (id)
);
ALTER TABLE catalog_fixture.teams ADD CONSTRAINT team_backup_organization_fk
  FOREIGN KEY (backup_organization_id) REFERENCES catalog_fixture.organizations (id) NOT VALID;

CREATE TABLE catalog_fixture.cycle_a (id integer PRIMARY KEY, b_id integer);
CREATE TABLE catalog_fixture.cycle_b (id integer PRIMARY KEY, a_id integer REFERENCES catalog_fixture.cycle_a (id));
ALTER TABLE catalog_fixture.cycle_a ADD CONSTRAINT cycle_a_fk FOREIGN KEY (b_id) REFERENCES catalog_fixture.cycle_b (id);

CREATE SCHEMA large_fixture;
DO $$
BEGIN
  FOR item IN 1..560 LOOP
    EXECUTE format('CREATE TABLE large_fixture.%I (id integer)', 'relation_' || item);
  END LOOP;
END;
$$;

CREATE SCHEMA suggestion_fixture;
CREATE TABLE suggestion_fixture.projects (id integer PRIMARY KEY);
CREATE TABLE suggestion_fixture.invoices (id integer PRIMARY KEY);
CREATE TABLE suggestion_fixture.archives (id integer);
CREATE UNIQUE INDEX partial_archive_id ON suggestion_fixture.archives (id) WHERE id > 0;
CREATE TABLE suggestion_fixture.notes (project_id integer, archive_id integer, body text);
CREATE TABLE suggestion_fixture.empty_notes (project_id integer);
CREATE TABLE suggestion_fixture.few_notes (project_id integer);
INSERT INTO suggestion_fixture.projects SELECT generate_series(1, 30);
INSERT INTO suggestion_fixture.invoices SELECT generate_series(1, 30);
INSERT INTO suggestion_fixture.notes
  SELECT value, value, 'suggestion-fixture-row-value' FROM generate_series(1, 31) AS value;
INSERT INTO suggestion_fixture.notes VALUES (1, 1, 'duplicate'), (NULL, NULL, 'null');
INSERT INTO suggestion_fixture.empty_notes VALUES (NULL);
INSERT INTO suggestion_fixture.few_notes VALUES (1), (99);

CREATE ROLE charter_graph_reader LOGIN PASSWORD 'graph_fixture_reader';
GRANT USAGE ON SCHEMA suggestion_fixture TO charter_graph_reader;
GRANT SELECT ON suggestion_fixture.notes TO charter_graph_reader;
GRANT USAGE ON SCHEMA patient_fixture TO charter_graph_reader;
GRANT SELECT ON patient_fixture.patients TO charter_graph_reader;

CREATE SCHEMA alternatives_fixture;
CREATE TABLE alternatives_fixture.projects (id integer PRIMARY KEY);
CREATE TABLE alternatives_fixture.legacy_projects (project_id integer PRIMARY KEY);
CREATE TABLE alternatives_fixture.notes (project_id integer REFERENCES alternatives_fixture.projects (id));
INSERT INTO alternatives_fixture.projects VALUES (1);
INSERT INTO alternatives_fixture.legacy_projects VALUES (1);
INSERT INTO alternatives_fixture.notes VALUES (1);

CREATE SCHEMA budget_fixture;
CREATE TABLE budget_fixture.entries (test_id integer);
INSERT INTO budget_fixture.entries SELECT generate_series(1, 300);
DO $$
BEGIN
  FOR item IN 1..11 LOOP
    EXECUTE format('CREATE TABLE budget_fixture.%I (test_id integer PRIMARY KEY)', 'candidate_' || lpad(item::text, 2, '0'));
  END LOOP;
END;
$$;
