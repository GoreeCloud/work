#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Runs once, when the database is made. Work owns its database and is no administrator of the server.
set -eu
psql -v ON_ERROR_STOP=1 -U postgres -d postgres -q <<'SQL'
\set word `cat /run/secrets-of-database/database_password`
CREATE ROLE work LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'word';
CREATE DATABASE work OWNER work;
REVOKE ALL ON DATABASE work FROM PUBLIC;
SQL
