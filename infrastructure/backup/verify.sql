-- Checks run against a freshly restored database. Any failure aborts with a non-zero exit (ON_ERROR_STOP).
\set QUIET on
\pset footer off

-- 1. The schema is at a known migration.
SELECT 'alembic_version' AS check, version_num AS value FROM alembic_version;

-- 2. Tenant isolation survived the restore: every table with a workspace_id column has RLS enabled AND forced,
--    except the identity tables read before a workspace is chosen (sign-in and membership lookup), which are
--    protected by explicit user_id predicates instead (docs/DATABASE.md). Adding a table here is a security review.
DO $$
DECLARE missing text;
BEGIN
  SELECT string_agg(c.relname, ', ' ORDER BY c.relname) INTO missing
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'workspace_id' AND NOT a.attisdropped
  WHERE c.relkind = 'r' AND NOT (c.relrowsecurity AND c.relforcerowsecurity)
    AND c.relname NOT IN ('authentication_sessions', 'workspace_members');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'tables without forced row-level security after restore: %', missing;
  END IF;
END $$;
-- Per-table state, compared line by line with the source by restore_drill.sh.
SELECT 'rls:' || c.relname AS check,
       CASE WHEN c.relrowsecurity THEN 'enabled' ELSE 'off' END
       || CASE WHEN c.relforcerowsecurity THEN ',forced' ELSE '' END AS value
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
WHERE c.relkind = 'r'
ORDER BY 1;
SELECT 'rls_policies' AS check, count(*)::text AS value FROM pg_policies WHERE schemaname = 'public';

-- 3. Indexes the product depends on are present and valid (search, vectors, uniqueness).
DO $$
DECLARE bad int;
BEGIN
  SELECT count(*) INTO bad FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
  JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
  WHERE NOT i.indisvalid;
  IF bad > 0 THEN RAISE EXCEPTION '% invalid indexes after restore', bad; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_indexes WHERE indexname = 'ix_resource_segments__tsv') THEN
    RAISE EXCEPTION 'full-text index missing';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_indexes WHERE tablename = 'resource_embeddings' AND indexdef ILIKE '%USING hnsw%') THEN
    RAISE EXCEPTION 'vector (HNSW) index missing';
  END IF;
END $$;
SELECT 'extensions' AS check, string_agg(extname || ' ' || extversion, ', ' ORDER BY extname) AS value
FROM pg_extension WHERE extname <> 'plpgsql';

-- 4. Exact row counts per table, for comparison with the source (restore_drill.sh compares them).
SELECT 'rows:' || c.relname AS check,
       (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM public.%I', c.relname), false, true, '')))[1]::text AS value
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
WHERE c.relkind = 'r'
ORDER BY 1;
