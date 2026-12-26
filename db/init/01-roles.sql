-- Creates database roles on first start-up (runs only when the data volume is empty).
--   DB_OWNER_USER - schema owner, used only for migrations
--   DB_APP_USER   - application role, data access only (no DDL)

-- Read role names and passwords from the container's environment (.env)
\getenv owner_user DB_OWNER_USER
\getenv owner_pass DB_OWNER_PASSWORD
\getenv app_user   DB_APP_USER
\getenv app_pass   DB_APP_PASSWORD
\getenv db_name    POSTGRES_DB

-- Roles
CREATE ROLE :"owner_user" LOGIN PASSWORD :'owner_pass';
CREATE ROLE :"app_user"   LOGIN PASSWORD :'app_pass';

-- Only the owner can create objects in the public schema
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO :"owner_user";
GRANT USAGE ON SCHEMA public TO :"app_user";

-- Only these two roles can connect to the database
REVOKE ALL ON DATABASE :"db_name" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db_name" TO :"owner_user", :"app_user";

-- Application-table privileges are granted explicitly by migrations.
-- Do not grant the app role access to alembic_version via default privileges.
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_user" IN SCHEMA public
  REVOKE ALL ON TABLES FROM :"app_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_user" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO :"app_user";