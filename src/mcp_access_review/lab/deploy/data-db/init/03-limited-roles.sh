#!/bin/sh
# Limited database users for the "after" setup. Runs once on an empty volume.
# sourced by the postgres entrypoint, which already runs with -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname business <<SQL
-- Used by the guarded postgres-mcp: read business rows, delete invoices, nothing else.
CREATE ROLE guard_db LOGIN PASSWORD '${GUARD_DB_PASSWORD}';
GRANT CONNECT ON DATABASE business TO guard_db;
GRANT USAGE ON SCHEMA public TO guard_db;
GRANT SELECT ON tenants, employees, customers, invoices TO guard_db;
GRANT DELETE ON invoices TO guard_db;
-- Used by guard itself to check who is still employed and in which role.
CREATE ROLE directory_reader LOGIN PASSWORD '${DIRECTORY_READER_PASSWORD}';
GRANT CONNECT ON DATABASE business TO directory_reader;
GRANT USAGE ON SCHEMA public TO directory_reader;
GRANT SELECT ON employees TO directory_reader;
SQL
