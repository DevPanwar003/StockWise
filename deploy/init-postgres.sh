#!/bin/sh
(
    set -eu
    STOCKWISE_APP_PASSWORD="$(cat /run/secrets/postgres_app_password)"
    test -n "$STOCKWISE_APP_PASSWORD"
    STOCKWISE_RUNTIME_PASSWORD="$(cat /run/secrets/postgres_runtime_password)"
    test -n "$STOCKWISE_RUNTIME_PASSWORD"
    export STOCKWISE_APP_PASSWORD STOCKWISE_RUNTIME_PASSWORD
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_password STOCKWISE_APP_PASSWORD
CREATE ROLE stockwise LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
\getenv runtime_password STOCKWISE_RUNTIME_PASSWORD
CREATE ROLE stockwise_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'runtime_password';
ALTER DATABASE stockwise OWNER TO stockwise;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CONNECT, TEMPORARY ON DATABASE stockwise FROM PUBLIC;
GRANT CONNECT ON DATABASE stockwise TO stockwise_runtime;
SQL
)
