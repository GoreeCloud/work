#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Usage: container_pg_tools.sh CONTAINER DIRECTORY
# Create pg_dump and pg_restore commands that run inside the fixture's database container,
# so their version always matches its server.
set -eu
mkdir -p "$2"
for tool in pg_dump pg_restore; do
    cat > "$2/$tool" <<END
#!/bin/sh
exec docker exec -i -e PGHOST=127.0.0.1 -e PGPORT=5432 -e PGUSER -e PGPASSWORD -e PGDATABASE $1 $tool "\$@"
END
    chmod 700 "$2/$tool"
done
