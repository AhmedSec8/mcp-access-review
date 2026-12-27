#!/bin/sh
# Runs once, on an empty data volume, as the postgres superuser.
# Passwords come from the environment (generated into deploy/.env by up.sh).
# sourced by the postgres entrypoint, which already runs with -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE ROLE app_owner LOGIN PASSWORD '${APP_OWNER_PASSWORD}';
CREATE ROLE guard_owner LOGIN PASSWORD '${GUARD_OWNER_PASSWORD}';
CREATE DATABASE business OWNER app_owner;
CREATE DATABASE guard OWNER guard_owner;
REVOKE ALL ON DATABASE business FROM PUBLIC;
REVOKE ALL ON DATABASE guard FROM PUBLIC;
SQL
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname business -c "ALTER SCHEMA public OWNER TO app_owner;"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname guard -c "ALTER SCHEMA public OWNER TO guard_owner;"
