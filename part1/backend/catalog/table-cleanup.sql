WITH standalone AS MATERIALIZED (
  SELECT c.oid, c.relname AS name, n.nspname AS schema, c.reltype
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind = 'r' AND c.relpersistence <> 't'
    AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
    AND ($1 = '' OR n.nspname::text = $1)
    AND NOT EXISTS (SELECT 1 FROM pg_inherits i WHERE c.oid IN (i.inhrelid, i.inhparent))
    AND NOT EXISTS (
      SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
        AND d.refclassid = 'pg_extension'::regclass AND d.deptype = 'e'
    )
), independent AS (
  SELECT t.oid::bigint AS oid, t.schema, t.name
  FROM standalone t JOIN pg_type rt ON rt.oid = t.reltype
  WHERE NOT EXISTS (
    SELECT 1 FROM pg_constraint c WHERE c.contype = 'f' AND t.oid IN (c.conrelid, c.confrelid)
  ) AND NOT EXISTS (
    SELECT 1 FROM pg_depend d
    WHERE d.deptype = 'n'
      AND ((d.refclassid = 'pg_class'::regclass AND d.refobjid = t.oid)
        OR (d.refclassid = 'pg_type'::regclass AND d.refobjid IN (t.reltype, rt.typarray)))
      AND NOT EXISTS (
        SELECT 1 FROM pg_constraint c WHERE d.classid = 'pg_constraint'::regclass
          AND c.oid = d.objid AND c.conrelid = t.oid AND c.contype <> 'f'
      )
  )
), batch AS (
  SELECT *, count(*) OVER () AS total FROM independent
  ORDER BY schema, name LIMIT $2 OFFSET $3
), shapes AS (
  SELECT t.schema, t.name, jsonb_agg(jsonb_build_object(
    'name', a.attname, 'type', format_type(a.atttypid, a.atttypmod), 'nullable', NOT a.attnotnull
  ) ORDER BY a.attname) AS columns
  FROM standalone t JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
  GROUP BY t.schema, t.name
  HAVING count(*) >= 2
), matching AS (
  SELECT schema, (array_agg(name ORDER BY name))[1:5] AS names, count(*) AS "tableCount",
    jsonb_array_length(columns) AS "columnCount", jsonb_path_query_array(columns, '$[0 to 11]') AS columns
  FROM shapes
  GROUP BY schema, columns
  HAVING count(*) > 1
  ORDER BY schema, min(name)
  LIMIT $4
)
SELECT
  (SELECT coalesce(jsonb_agg(to_jsonb(b) ORDER BY b.schema, b.name), '[]') FROM batch b) AS batch,
  (SELECT coalesce(jsonb_agg(to_jsonb(m) ORDER BY m.schema, m.names), '[]') FROM matching m) AS matching;
