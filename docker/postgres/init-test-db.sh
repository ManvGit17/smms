#!/bin/sh
# Runs once, when the PostgreSQL volume is first created.
# Creates a separate database for the test suite so tests never touch app data.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE DATABASE "${POSTGRES_DB}_test" OWNER "$POSTGRES_USER";
SQL
