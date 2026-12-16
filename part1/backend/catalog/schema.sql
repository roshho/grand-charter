WITH namespaces AS (
  SELECT oid, nspname FROM pg_namespace
  WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'
), relations AS (
  SELECT c.*, n.nspname AS schema_name
  FROM pg_class c JOIN namespaces n ON n.oid = c.relnamespace
  WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
), matching_indexes AS (
  SELECT r.schema_name, r.relname, array_agg(ic.relname ORDER BY ic.relname) AS names
  FROM relations r JOIN pg_index i ON i.indrelid = r.oid
  JOIN pg_class ic ON ic.oid = i.indexrelid
  JOIN pg_am am ON am.oid = ic.relam
  WHERE r.relkind = 'r' AND NOT r.relispartition AND am.amname = 'btree'
    AND i.indisvalid AND i.indisready AND i.indislive
    AND NOT (i.indisunique OR i.indisexclusion OR i.indisclustered OR i.indisreplident)
    AND i.indexprs IS NULL AND i.indpred IS NULL
    AND NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = ic.oid AND a.attoptions IS NOT NULL)
    AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass
      AND d.objid = ic.oid AND d.deptype = 'e')
  GROUP BY r.oid, r.schema_name, r.relname, i.indkey::text, i.indnkeyatts,
    i.indclass::text, i.indcollation::text, i.indoption::text, ic.reltablespace, ic.reloptions
  HAVING count(*) > 1
)
SELECT jsonb_build_object(
  'formatVersion', 1,
  'database', current_database(),
  'serverVersion', current_setting('server_version'),
  'capturedAt', transaction_timestamp(),
  'schemas', (SELECT coalesce(jsonb_agg(nspname ORDER BY nspname), '[]') FROM namespaces),
  'relations', (
    SELECT coalesce(jsonb_agg(jsonb_build_object(
      'schema', r.schema_name, 'name', r.relname,
      'kind', CASE r.relkind WHEN 'r' THEN 'table' WHEN 'p' THEN 'partitioned table'
        WHEN 'v' THEN 'view' WHEN 'm' THEN 'materialized view' ELSE 'foreign table' END,
      'comment', obj_description(r.oid, 'pg_class'),
      'owner', pg_get_userbyid(r.relowner), 'privileges', r.relacl,
      'persistence', CASE r.relpersistence WHEN 'u' THEN 'unlogged' ELSE 'permanent' END,
      'viewDefinition', CASE WHEN r.relkind IN ('v', 'm') THEN pg_get_viewdef(r.oid) END,
      'partitionKey', pg_get_partkeydef(r.oid),
      'partitionBound', pg_get_expr(r.relpartbound, r.oid),
      'parents', (
        SELECT coalesce(jsonb_agg(jsonb_build_object('schema', pn.nspname, 'name', p.relname)
          ORDER BY i.inhseqno), '[]')
        FROM pg_inherits i JOIN pg_class p ON p.oid = i.inhparent
        JOIN pg_namespace pn ON pn.oid = p.relnamespace WHERE i.inhrelid = r.oid
      ),
      'columns', (
        SELECT coalesce(jsonb_agg(jsonb_build_object(
          'name', a.attname, 'type', format_type(a.atttypid, a.atttypmod),
          'typeSchema', tn.nspname, 'typeName', t.typname,
          'nullable', NOT (a.attnotnull OR t.typnotnull),
          'default', pg_get_expr(d.adbin, d.adrelid),
          'identity', nullif(a.attidentity, ''), 'generated', nullif(a.attgenerated, ''),
          'collation', CASE WHEN a.attcollation <> t.typcollation THEN a.attcollation::regcollation::text END,
          'comment', col_description(r.oid, a.attnum), 'privileges', a.attacl
        ) ORDER BY a.attnum), '[]')
        FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
        JOIN pg_namespace tn ON tn.oid = t.typnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE a.attrelid = r.oid AND a.attnum > 0 AND NOT a.attisdropped
      ),
      'constraints', (
        SELECT coalesce(jsonb_agg(jsonb_build_object(
          'name', c.conname, 'type', CASE c.contype WHEN 'p' THEN 'primary key'
            WHEN 'f' THEN 'foreign key' WHEN 'u' THEN 'unique' WHEN 'c' THEN 'check'
            WHEN 'x' THEN 'exclusion' WHEN 'n' THEN 'not null' ELSE c.contype::text END,
          'definition', pg_get_constraintdef(c.oid), 'validated', c.convalidated,
          'deferrable', c.condeferrable, 'initiallyDeferred', c.condeferred,
          'columns', ARRAY(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY AS k(num, ord)
            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.num ORDER BY k.ord),
          'references', CASE WHEN c.contype = 'f' THEN jsonb_build_object(
            'schema', fn.nspname, 'table', f.relname,
            'columns', ARRAY(SELECT a.attname FROM unnest(c.confkey) WITH ORDINALITY AS k(num, ord)
              JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.num ORDER BY k.ord)
          ) END,
          'referencedKey', CASE WHEN fi.oid IS NOT NULL THEN jsonb_build_object(
            'name', coalesce(fk_key.conname, fi.relname),
            'type', CASE WHEN fk_key.contype = 'p' THEN 'primary key'
              WHEN fk_key.contype = 'u' THEN 'unique constraint' ELSE 'unique index' END
          ) END
        ) ORDER BY c.conname), '[]')
        FROM pg_constraint c LEFT JOIN pg_class f ON f.oid = c.confrelid
        LEFT JOIN pg_namespace fn ON fn.oid = f.relnamespace
        LEFT JOIN pg_class fi ON c.contype = 'f' AND fi.oid = c.conindid
        LEFT JOIN pg_constraint fk_key ON fk_key.conrelid = c.confrelid
          AND fk_key.conindid = fi.oid AND fk_key.contype IN ('p', 'u')
        WHERE c.conrelid = r.oid
      ),
      'indexes', (
        SELECT coalesce(jsonb_agg(jsonb_build_object(
          'name', ic.relname, 'method', am.amname,
          'unique', i.indisunique, 'primary', i.indisprimary, 'valid', i.indisvalid,
          'definition', pg_get_indexdef(i.indexrelid),
          'predicate', pg_get_expr(i.indpred, r.oid)
        ) ORDER BY ic.relname), '[]')
        FROM pg_index i JOIN pg_class ic ON ic.oid = i.indexrelid
        JOIN pg_am am ON am.oid = ic.relam WHERE i.indrelid = r.oid
      ),
      'rowSecurity', r.relrowsecurity, 'forceRowSecurity', r.relforcerowsecurity,
      'policies', (
        SELECT coalesce(jsonb_agg(jsonb_build_object(
          'name', p.polname, 'permissive', p.polpermissive,
          'command', CASE p.polcmd WHEN 'r' THEN 'select' WHEN 'a' THEN 'insert'
            WHEN 'w' THEN 'update' WHEN 'd' THEN 'delete' ELSE 'all' END,
          'roles', ARRAY(SELECT CASE WHEN oid = 0 THEN 'public' ELSE pg_get_userbyid(oid) END
            FROM unnest(p.polroles) AS roles(oid)),
          'using', pg_get_expr(p.polqual, r.oid), 'check', pg_get_expr(p.polwithcheck, r.oid)
        ) ORDER BY p.polname), '[]') FROM pg_policy p WHERE p.polrelid = r.oid
      ),
      'triggers', (
        SELECT coalesce(jsonb_agg(jsonb_build_object(
          'name', t.tgname, 'enabled', t.tgenabled, 'definition', pg_get_triggerdef(t.oid)
        ) ORDER BY t.tgname), '[]') FROM pg_trigger t WHERE t.tgrelid = r.oid AND NOT t.tgisinternal
      )
    ) ORDER BY r.schema_name, r.relname), '[]') FROM relations r
  ),
  'types', (
    SELECT coalesce(jsonb_agg(jsonb_build_object(
      'schema', n.nspname, 'name', t.typname,
      'kind', CASE t.typtype WHEN 'e' THEN 'enum' WHEN 'd' THEN 'domain' WHEN 'c' THEN 'composite'
        WHEN 'r' THEN 'range' WHEN 'm' THEN 'multirange' WHEN 'p' THEN 'pseudo' ELSE 'base' END,
      'comment', obj_description(t.oid, 'pg_type'),
      'labels', CASE WHEN t.typtype = 'e' THEN (
        SELECT coalesce(jsonb_agg(e.enumlabel ORDER BY e.enumsortorder), '[]')
        FROM pg_enum e WHERE e.enumtypid = t.oid
      ) END,
      'enumDependents', CASE WHEN t.typtype = 'e' THEN (
        SELECT count(DISTINCT (d.classid, d.objid, d.objsubid)) FROM pg_depend d
        WHERE d.refclassid = 'pg_type'::regclass AND d.refobjid IN (t.oid, t.typarray)
          AND NOT (d.classid = 'pg_type'::regclass AND d.objid = t.typarray AND d.deptype = 'i')
      ) END,
      'extension', CASE WHEN t.typtype = 'e' THEN (
        SELECT e.extname FROM pg_depend d JOIN pg_extension e ON e.oid = d.refobjid
        WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid
          AND d.refclassid = 'pg_extension'::regclass AND d.deptype = 'e'
      ) END,
      'baseType', format_type(nullif(t.typbasetype, 0), t.typtypmod),
      'rangeSubtype', format_type(r.rngsubtype, NULL),
      'rangeType', format_type(m.rngtypid, NULL),
      'nullable', NOT t.typnotnull, 'default', t.typdefault,
      'columns', (
        SELECT coalesce(jsonb_agg(jsonb_build_object(
          'name', a.attname, 'type', format_type(a.atttypid, a.atttypmod)
        ) ORDER BY a.attnum), '[]') FROM pg_attribute a
        WHERE a.attrelid = t.typrelid AND a.attnum > 0 AND NOT a.attisdropped
      ),
      'constraints', (
        SELECT coalesce(jsonb_agg(jsonb_build_object('name', c.conname,
          'definition', pg_get_constraintdef(c.oid)) ORDER BY c.conname), '[]')
        FROM pg_constraint c WHERE c.contypid = t.oid
      )
    ) ORDER BY n.nspname, t.typname), '[]')
    FROM pg_type t JOIN namespaces n ON n.oid = t.typnamespace
    LEFT JOIN pg_class c ON c.oid = t.typrelid
    LEFT JOIN pg_range r ON r.rngtypid = t.oid
    LEFT JOIN pg_range m ON m.rngmultitypid = t.oid
    WHERE (t.typrelid = 0 OR c.relkind = 'c')
      AND NOT EXISTS (SELECT 1 FROM pg_type element WHERE element.typarray = t.oid)
  ),
  'sequences', (
    SELECT coalesce(jsonb_agg(jsonb_build_object(
      'schema', n.nspname, 'name', c.relname, 'type', format_type(s.seqtypid, NULL),
      'start', s.seqstart::text, 'min', s.seqmin::text, 'max', s.seqmax::text,
      'increment', s.seqincrement::text, 'cache', s.seqcache::text, 'cycles', s.seqcycle,
      'ownedBy', CASE WHEN a.attname IS NOT NULL THEN jsonb_build_object(
        'schema', tn.nspname, 'table', t.relname, 'column', a.attname
      ) END
    ) ORDER BY n.nspname, c.relname), '[]')
    FROM pg_sequence s JOIN pg_class c ON c.oid = s.seqrelid
    JOIN namespaces n ON n.oid = c.relnamespace
    LEFT JOIN pg_depend d ON d.classid = 'pg_class'::regclass AND d.objid = c.oid
      AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i') AND d.refobjsubid > 0
    LEFT JOIN pg_class t ON t.oid = d.refobjid
    LEFT JOIN pg_namespace tn ON tn.oid = t.relnamespace
    LEFT JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid
  ),
  'routines', (
    SELECT coalesce(jsonb_agg(jsonb_build_object(
      'schema', n.nspname, 'name', p.proname,
      'arguments', pg_get_function_identity_arguments(p.oid),
      'returns', pg_get_function_result(p.oid), 'language', l.lanname,
      'kind', CASE p.prokind WHEN 'p' THEN 'procedure' WHEN 'a' THEN 'aggregate'
        WHEN 'w' THEN 'window function' ELSE 'function' END,
      'definition', CASE WHEN p.prokind <> 'a' THEN pg_get_functiondef(p.oid) END
    ) ORDER BY n.nspname, p.proname, pg_get_function_identity_arguments(p.oid)), '[]')
    FROM pg_proc p JOIN namespaces n ON n.oid = p.pronamespace JOIN pg_language l ON l.oid = p.prolang
  ),
  'extensions', (
    SELECT coalesce(jsonb_agg(jsonb_build_object('schema', n.nspname, 'name', e.extname,
      'version', e.extversion) ORDER BY e.extname), '[]')
    FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
  ),
  'dependencies', (
    SELECT coalesce(jsonb_agg(to_jsonb(d) ORDER BY d.category, d.schema, d.name,
      d."dependentSchema", d."dependentName", d."column"), '[]')
    FROM (
      SELECT DISTINCT 'relations' AS category, base.schema_name AS schema, base.relname AS name,
        v.schema_name AS "dependentSchema", v.relname AS "dependentName",
        NULL::text AS "column", 'view' AS kind
      FROM relations v
      JOIN pg_rewrite rw ON rw.ev_class = v.oid AND rw.rulename = '_RETURN'
      JOIN pg_depend recorded ON recorded.classid = 'pg_rewrite'::regclass AND recorded.objid = rw.oid
        AND recorded.refclassid = 'pg_class'::regclass
      JOIN relations base ON base.oid = recorded.refobjid AND base.oid <> v.oid
      WHERE v.relkind IN ('v', 'm')
      UNION ALL
      SELECT 'types', enum_schema.nspname, enum_type.typname, r.schema_name, r.relname, a.attname, 'column'
      FROM relations r
      JOIN pg_attribute a ON a.attrelid = r.oid AND a.attnum > 0 AND NOT a.attisdropped
      JOIN pg_type actual_type ON actual_type.oid = a.atttypid
      JOIN pg_type enum_type ON enum_type.oid IN (actual_type.oid, actual_type.typelem) AND enum_type.typtype = 'e'
      JOIN namespaces enum_schema ON enum_schema.oid = enum_type.typnamespace
    ) d
  )
) AS snapshot, (
  SELECT coalesce(jsonb_agg(jsonb_build_object('schema', m.schema_name, 'table', m.relname, 'names', m.names)
    ORDER BY m.schema_name, m.relname, m.names), '[]') FROM matching_indexes m
) AS matching_indexes;
