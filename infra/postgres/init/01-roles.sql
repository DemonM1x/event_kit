\set ON_ERROR_STOP on
\getenv database POSTGRES_DB
\getenv migrator_password EVENTKIT_MIGRATION_PASSWORD
\getenv runtime_password EVENTKIT_RUNTIME_PASSWORD

BEGIN;
CREATE ROLE eventkit_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
    PASSWORD :'migrator_password';
CREATE ROLE eventkit_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
    PASSWORD :'runtime_password';

REVOKE ALL ON DATABASE :"database" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database" TO eventkit_migrator, eventkit_runtime;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO eventkit_migrator;
GRANT USAGE ON SCHEMA public TO eventkit_runtime;
COMMIT;
