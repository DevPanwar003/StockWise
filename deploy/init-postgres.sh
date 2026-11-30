#!/bin/sh
(
    set -eu
    STOCKWISE_APP_PASSWORD="$(cat /run/secrets/postgres_app_password)"
    test -n "$STOCKWISE_APP_PASSWORD"
    export STOCKWISE_APP_PASSWORD
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_password STOCKWISE_APP_PASSWORD
CREATE ROLE stockwise LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
ALTER DATABASE stockwise OWNER TO stockwise;
SQL
)
