SELECT DISTINCT source.attname AS source_column, n.nspname AS target_schema,
  target.relname AS target_table, destination.attname AS target_column
FROM pg_attribute source
JOIN pg_attribute destination ON destination.atttypid = source.atttypid
  AND destination.attcollation = source.attcollation
  AND destination.attnum > 0 AND NOT destination.attisdropped
JOIN pg_index i ON i.indrelid = destination.attrelid AND i.indkey[0] = destination.attnum
  AND i.indisunique AND i.indisvalid AND i.indisready AND i.indislive
  AND i.indnkeyatts = 1 AND i.indpred IS NULL AND i.indexprs IS NULL
-- shortcut: custom equality is skipped until evidence can use the target index operator.
JOIN pg_type key_type ON key_type.oid = source.atttypid AND key_type.typnamespace = 'pg_catalog'::regnamespace
JOIN pg_opclass comparison ON comparison.oid = i.indclass[0] AND comparison.opcdefault
JOIN pg_class target ON target.oid = destination.attrelid AND target.relkind IN ('r', 'p')
JOIN pg_namespace n ON n.oid = target.relnamespace
WHERE source.attrelid = $1 AND source.attnum > 0 AND NOT source.attisdropped
  AND target.oid <> source.attrelid
  AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
  AND ($2 = '' OR n.nspname::text = $2)
  AND right(lower(source.attname), 3) = '_id'
  AND (
    lower(source.attname) = lower(destination.attname)
    OR (lower(destination.attname) = 'id' AND lower(source.attname) IN (
      lower(target.relname) || '_id',
      CASE WHEN right(lower(target.relname), 3) = 'ies' THEN left(lower(target.relname), -3) || 'y'
        ELSE regexp_replace(lower(target.relname), 's$', '') END || '_id'
    ))
  )
  AND NOT EXISTS (
    SELECT 1 FROM pg_constraint declared
    WHERE declared.conrelid = source.attrelid AND declared.contype = 'f'
      AND declared.confrelid = target.oid AND declared.conkey = ARRAY[source.attnum]
      AND declared.confkey = ARRAY[destination.attnum]
  )
ORDER BY source_column, target_schema, target_table, target_column
LIMIT $3;
