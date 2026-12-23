#!/usr/bin/env bash
# Run a command against a throwaway Postgres, Redis and Garage: scripts/test_stores.sh <command> [argument...]
#
# The command finds the servers in BOARD_TEST_POSTGRES_URL and BOARD_TEST_REDIS_URL, the bucket in BOARD_TEST_S3_BUCKET
# and boto3's way to it in the three AWS_* names. The containers, the generated credentials included, are gone when the
# command ends, is stopped, or the caller dies. tests/test_store_images.py refuses Postgres and Redis images that differ
# from the ones CI runs, and a step of CI the Garage image that differs from the one it starts.
set -euo pipefail

POSTGRES_IMAGE='postgres:18.6-alpine3.24@sha256:123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395'
REDIS_IMAGE='redis:7.4.12-alpine@sha256:338fbfc036dc5517ac0b04d6de21521085935336e565f223406180e9d84166e2'
GARAGE_IMAGE='docker.io/dxflrs/garage:v2.5.0@sha256:677e5b758e4425a325b811c425c026bf35a4bf42f7ddbaa773de3f4fd779a5a5'
# The cap and its 30 s grace are the repository-wide rule; the container stops within the grace.
CAP_SECONDS=1800
GRACE_SECONDS=30
LOAD_WAIT_SECONDS=1800
READY_WAIT_SECONDS=60

if [[ "$#" -eq 0 ]]; then
    echo "usage: $0 <command> [argument...]" >&2
    exit 2
fi

# Re-run this script under the cap, so that the trap below also runs when the cap or the caller's death ends it.
if [[ -z "${BOARD_TEST_STORES_CAPPED:-}" ]]; then
    BOARD_TEST_STORES_CAPPED=1 exec setpriv --pdeathsig TERM timeout -k "${GRACE_SECONDS}" "${CAP_SECONDS}" "$0" "$@"
fi

wait_for_low_load() {
    local limit waited=0 load
    limit=$(awk -v cores="$(nproc)" 'BEGIN { print 1.5 * cores }')
    while load=$(cut -d' ' -f1 /proc/loadavg) && awk -v load="${load}" -v limit="${limit}" 'BEGIN { exit !(load > limit) }'; do
        if [[ "${waited}" -ge "${LOAD_WAIT_SECONDS}" ]]; then
            echo "load ${load} stayed above ${limit}" >&2
            exit 1
        fi
        sleep 10
        waited=$((waited + 10))
    done
}

wait_for_low_load

postgres_container="board-test-postgres-$$"
redis_container="board-test-redis-$$"
postgres_password=$(cat /proc/sys/kernel/random/uuid)
garage_container="board-test-garage-$$"
garage_directory=$(mktemp --directory)
# The Redis image declares a VOLUME; without --volumes every run leaks it as an anonymous volume.
trap 'docker rm --force --volumes "${postgres_container}" "${redis_container}" "${garage_container}" >/dev/null 2>&1 || true
      rm -rf "${garage_directory}"' EXIT TERM
# The server keeps password authentication, so the tests prove that the engine sends the password it reads from the file.
docker run --quiet --detach --name "${postgres_container}" \
    --env POSTGRES_PASSWORD="${postgres_password}" \
    --publish 127.0.0.1::5432 \
    --tmpfs /var/lib/postgresql \
    "${POSTGRES_IMAGE}" >/dev/null

# Redis keeps nothing on disk, as the platform's instance does.
docker run --quiet --detach --name "${redis_container}" \
    --publish 127.0.0.1::6379 \
    "${REDIS_IMAGE}" redis-server --save '' --appendonly no >/dev/null

# Garage as platform runs it, without fsync: nothing here outlives the run. It makes the key and the bucket itself,
# before it opens its S3 port.
cat >"${garage_directory}/garage.toml" <<'TOML'
replication_factor = 1
consistency_mode = "consistent"
db_engine = "sqlite"
metadata_dir = "/data/meta"
data_dir = "/data/data"
rpc_bind_addr = "127.0.0.1:3901"
rpc_public_addr = "127.0.0.1:3901"

[s3_api]
s3_region = "garage"
api_bind_addr = "0.0.0.0:3900"
TOML
bucket=board-test
key_id=GK$(openssl rand -hex 12)
secret_key=$(openssl rand -hex 32)
printf '[default]\naws_access_key_id = %s\naws_secret_access_key = %s\n' "${key_id}" "${secret_key}" \
    >"${garage_directory}/credentials"
# The secrets reach the container through a file, so no argument of docker or garage holds one.
printf 'GARAGE_DEFAULT_ACCESS_KEY=%s\nGARAGE_DEFAULT_SECRET_KEY=%s\nGARAGE_DEFAULT_BUCKET=%s\nGARAGE_RPC_SECRET=%s\n' \
    "${key_id}" "${secret_key}" "${bucket}" "$(openssl rand -hex 32)" >"${garage_directory}/environment"
docker run --quiet --detach --name "${garage_container}" \
    --env-file "${garage_directory}/environment" --env GARAGE_CONFIG_FILE=/etc/garage.toml \
    --volume "${garage_directory}/garage.toml:/etc/garage.toml:ro" \
    --publish 127.0.0.1::3900 \
    --tmpfs /data \
    "${GARAGE_IMAGE}" /garage server --single-node --default-bucket >/dev/null

# The image's init server listens on its socket only and restarts; the server that stays up is the one on TCP.
for _ in $(seq "${READY_WAIT_SECONDS}"); do
    docker exec "${postgres_container}" pg_isready --host 127.0.0.1 --username postgres >/dev/null 2>&1 && break
    sleep 1
done
docker exec "${postgres_container}" pg_isready --host 127.0.0.1 --username postgres >/dev/null
for _ in $(seq "${READY_WAIT_SECONDS}"); do
    docker exec "${redis_container}" redis-cli ping >/dev/null 2>&1 && break
    sleep 1
done
docker exec "${redis_container}" redis-cli ping >/dev/null
garage_port=$(docker port "${garage_container}" 3900/tcp | head -n 1 | sed 's/.*://')
# Any HTTP status is an answer: an unsigned request is refused.
garage_answers() {
    curl --silent --max-time 2 --output /dev/null "http://127.0.0.1:${garage_port}/"
}
for _ in $(seq "${READY_WAIT_SECONDS}"); do
    garage_answers && break
    sleep 1
done
garage_answers || {
    docker logs "${garage_container}" >&2
    exit 1
}

postgres_port=$(docker port "${postgres_container}" 5432/tcp | head -n 1 | sed 's/.*://')
redis_port=$(docker port "${redis_container}" 6379/tcp | head -n 1 | sed 's/.*://')
# Run as a child, not exec'd, so that the trap above survives the command.
BOARD_TEST_POSTGRES_URL="postgresql://postgres:${postgres_password}@127.0.0.1:${postgres_port}/postgres" \
    BOARD_TEST_REDIS_URL="redis://127.0.0.1:${redis_port}/0" \
    BOARD_TEST_S3_BUCKET="${bucket}" \
    AWS_ENDPOINT_URL_S3="http://127.0.0.1:${garage_port}" \
    AWS_DEFAULT_REGION=garage \
    AWS_SHARED_CREDENTIALS_FILE="${garage_directory}/credentials" "$@"
