-- Creates the database and its roles on Azure, like db/init/01-roles.sql does locally.
-- Runs as the Azure administrator, which is not a superuser. Safe to run again.
\getenv owner_pass DB_OWNER_PASSWORD
\getenv app_pass   DB_APP_PASSWORD

SELECT format('CREATE ROLE %I LOGIN', role)
FROM (VALUES ('ruletka_owner'), ('ruletka_app')) AS roles (role)
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = role)
\gexec
ALTER ROLE ruletka_owner PASSWORD :'owner_pass';
ALTER ROLE ruletka_app   PASSWORD :'app_pass';

SELECT 'CREATE DATABASE ruletka'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'ruletka')
\gexec
\connect ruletka

-- Only these two roles can connect to the database
REVOKE ALL ON DATABASE ruletka FROM PUBLIC;
GRANT CONNECT ON DATABASE ruletka TO ruletka_owner, ruletka_app;

-- The administrator joins the owner role only for the changes below
GRANT ruletka_owner TO CURRENT_USER;
SELECT 'ALTER SCHEMA public OWNER TO ruletka_owner'
WHERE NOT EXISTS (
  SELECT FROM pg_namespace WHERE nspname = 'public' AND nspowner = 'ruletka_owner'::regrole)
\gexec
SET ROLE ruletka_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ruletka_app;
-- Migrations grant table privileges explicitly
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM ruletka_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO ruletka_app;
RESET ROLE;
REVOKE ruletka_owner FROM CURRENT_USER;

\echo Database roles are ready
