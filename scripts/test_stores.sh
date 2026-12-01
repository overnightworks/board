#!/usr/bin/env bash
# Run a command against a throwaway Postgres: scripts/test_stores.sh <command> [argument...]
#
# The command finds the server in BOARD_TEST_POSTGRES_URL. The container, its generated password included, is gone when
# the command ends, is stopped, or the caller dies. Keep the image equal to the one CI's service runs.
set -euo pipefail

POSTGRES_IMAGE='postgres:18.6-alpine3.24@sha256:123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395'
# The cap and its 30 s grace are the repository-wide rule; the container stops within the grace.
CAP_SECONDS=1800
GRACE_SECONDS=30
LOAD_WAIT_SECONDS=1800
READY_WAIT_SECONDS=60

if [ "$#" -eq 0 ]; then
    echo "usage: $0 <command> [argument...]" >&2
    exit 2
fi

# Re-run this script under the cap, so that the trap below also runs when the cap or the caller's death ends it.
if [ -z "${BOARD_TEST_STORES_CAPPED:-}" ]; then
    BOARD_TEST_STORES_CAPPED=1 exec setpriv --pdeathsig TERM timeout -k "${GRACE_SECONDS}" "${CAP_SECONDS}" "$0" "$@"
fi

wait_for_low_load() {
    local limit waited=0 load
    limit=$(awk -v cores="$(nproc)" 'BEGIN { print 1.5 * cores }')
    while load=$(cut -d' ' -f1 /proc/loadavg) && awk -v load="${load}" -v limit="${limit}" 'BEGIN { exit !(load > limit) }'; do
        if [ "${waited}" -ge "${LOAD_WAIT_SECONDS}" ]; then
            echo "load ${load} stayed above ${limit}" >&2
            exit 1
        fi
        sleep 10
        waited=$((waited + 10))
    done
}

wait_for_low_load

postgres_container="board-test-postgres-$$"
postgres_password=$(cat /proc/sys/kernel/random/uuid)
trap 'docker rm --force "${postgres_container}" >/dev/null 2>&1 || true' EXIT TERM
# The server keeps password authentication, so the tests prove that the engine sends the password it reads from the file.
docker run --quiet --detach --name "${postgres_container}" \
    --env POSTGRES_PASSWORD="${postgres_password}" \
    --publish 127.0.0.1::5432 \
    --tmpfs /var/lib/postgresql \
    "${POSTGRES_IMAGE}" >/dev/null

# The image's init server listens on its socket only and restarts; the server that stays up is the one on TCP.
for _ in $(seq "${READY_WAIT_SECONDS}"); do
    docker exec "${postgres_container}" pg_isready --host 127.0.0.1 --username postgres >/dev/null 2>&1 && break
    sleep 1
done
docker exec "${postgres_container}" pg_isready --host 127.0.0.1 --username postgres >/dev/null

postgres_port=$(docker port "${postgres_container}" 5432/tcp | head -n 1 | sed 's/.*://')
# Run as a child, not exec'd, so that the trap above survives the command.
BOARD_TEST_POSTGRES_URL="postgresql://postgres:${postgres_password}@127.0.0.1:${postgres_port}/postgres" "$@"
