-- domains/acme/seed.sql — Acme seed data.
--
-- STEP 03 SCAFFOLD: no rows yet. Deterministic seed customers/issues land in step 05.
-- Mounted at /docker-entrypoint-initdb.d/02-seed.sql (runs after 01-schema.sql, and
-- only on a fresh volume — see schema.sql). `make seed` re-applies it idempotently.
SELECT 'acme seed placeholder — real seed data arrives in step 05' AS scaffold_note;
