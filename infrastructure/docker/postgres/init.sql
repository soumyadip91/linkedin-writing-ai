-- Local development / CI bootstrap. Runs once as the superuser when the container is created.
-- The application must never connect as a superuser: superusers bypass Row-Level Security.
CREATE ROLE writing_ai LOGIN PASSWORD 'writing_ai' NOSUPERUSER NOBYPASSRLS NOCREATEROLE;
CREATE DATABASE writing_ai OWNER writing_ai;
CREATE DATABASE writing_ai_test OWNER writing_ai;
-- Browser end-to-end tests (frontend/e2e) run against their own database.
CREATE DATABASE writing_ai_e2e OWNER writing_ai;
\connect writing_ai
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;
\connect writing_ai_test
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;
\connect writing_ai_e2e
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;
