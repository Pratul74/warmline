#!/usr/bin/env bash
# Root-owned entry point for the forced SSH command used by GitHub Actions.
# Standard input carries two lines: a release request, then a read-only registry token.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
cd /opt/warmline

if (( $# != 0 )) || ! read -r -t 10 request; then
    echo "Expected a release request on standard input." >&2
    exit 2
fi
if [[ "$request" != rollback && ! "$request" =~ ^deploy\ [0-9a-f]{40}$ ]]; then
    echo "Expected rollback or deploy followed by a full commit SHA." >&2
    exit 2
fi
if ! read -r -t 10 token || [[ -z "$token" ]]; then
    echo "Missing the registry read token." >&2
    exit 2
fi

registry_image="$(sed -n 's/^REGISTRY_IMAGE=//p' .env | tr -d '\r' | tail -n 1)"
if [[ ! "$registry_image" =~ ^(docker\.io/)?([a-z0-9][a-z0-9_-]*)/warmline$ ]]; then
    echo "Expected REGISTRY_IMAGE to point to the Warmline repository on Docker Hub." >&2
    exit 2
fi
registry_user="${BASH_REMATCH[2]}"

exec 9>/run/lock/warmline-ci-release.lock
if ! flock -n 9; then
    echo "Another CI release is already running." >&2
    exit 1
fi

DOCKER_CONFIG="$(mktemp -d)"
export DOCKER_CONFIG
trap 'rm -f -- "$DOCKER_CONFIG/config.json"; rmdir -- "$DOCKER_CONFIG"' EXIT
# Keep the temporary login in this directory, even if a credential helper is installed.
printf '{"auths":{"https://index.docker.io/v1/":{}}}\n' > "$DOCKER_CONFIG/config.json"
printf '%s\n' "$token" |
    docker login --username "$registry_user" --password-stdin > /dev/null
unset token

if [[ "$request" == rollback ]]; then
    ./rollback.sh </dev/null
else
    ./deploy.sh "${request#deploy }" </dev/null
fi
