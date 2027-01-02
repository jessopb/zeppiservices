#!/usr/bin/env bash
# Runs all tests. Needs only bash, curl, openssl and Docker.
#
#   ./test.sh            unit tests, then the container test
#   ./test.sh unit       gofmt, go vet and go test -race
#   ./test.sh container  real curl uploads against a container that is replaced
set -euo pipefail
cd "$(dirname "$0")"

unit() { docker build --target test --output type=cacheonly --progress plain .; }

container() {
  local name=shareburn-test-$$ url a b c work
  work=$(mktemp -d)
  # shellcheck disable=SC2064
  trap "docker rm -f $name >/dev/null 2>&1; docker volume rm $name >/dev/null 2>&1; rm -rf '$work'" EXIT
  docker build -t shareburn:test .
  SHAREBURN_ENCRYPTION_KEY=$(openssl rand -hex 32)
  export SHAREBURN_ENCRYPTION_KEY

  launch() {
    docker run -d --name "$name" -p 127.0.0.1::8080 -v "$name:/data" \
      --read-only --cap-drop ALL --security-opt no-new-privileges \
      -e SHAREBURN_ENCRYPTION_KEY -e SHAREBURN_ANON_UPLOADS_PER_MINUTE=0 shareburn:test > /dev/null
    url=http://$(docker port "$name" 8080/tcp)
    curl -sSf --retry 20 --retry-delay 1 --retry-all-errors -o /dev/null "$url/healthz" 2> "$work/wait" ||
      { docker logs "$name"; return 1; }
  }
  expect() { # description, wanted, actual
    if [ "$2" = "$3" ]; then echo "PASS  $1"; else echo "FAIL  $1: got '$3', want '$2'"; exit 1; fi
  }
  path() { sed 's|^http://[^/]*||'; }
  code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

  launch
  printf 'line 1\nline 2\n' > "$work/file"
  a=$(curl -sS -d 'Hello world' "$url" | path)
  b=$(curl -sS --data-binary "@$work/file" "$url" | path)
  c=$(curl -sS -u burn:pw --data-binary @- "$url" < "$work/file" | path)
  docker exec "$name" /shareburn healthcheck
  echo "PASS  health check inside the container"

  docker rm -f "$name" > /dev/null
  launch
  expect "string survives a new container" "Hello world" "$(curl -sS "$url$a/raw")"
  expect "and is gone afterwards" 404 "$(code "$url$a/raw")"
  curl -sS "$url$b/raw" | cmp - "$work/file"
  echo "PASS  file is unchanged"
  expect "wrong password" 401 "$(code -u burn:no "$url$c/raw")"
  curl -sS -u burn:pw "$url$c/raw" | cmp - "$work/file"
  echo "PASS  stdin upload with a password"

  docker restart "$name" > /dev/null
  url=http://$(docker port "$name" 8080/tcp)
  curl -sSf --retry 20 --retry-delay 1 --retry-all-errors -o /dev/null "$url/healthz" 2> "$work/wait"
  expect "consumed messages stay gone after a restart" 404 "$(code "$url$b/raw")"
  expect "stopped cleanly" 0 "$(docker stop "$name" > /dev/null; docker inspect -f '{{.State.ExitCode}}' "$name")"
}

case ${1:-all} in
  unit) unit ;;
  container) container ;;
  all) unit; container ;;
  *) echo "Usage: $0 [unit|container]" >&2; exit 2 ;;
esac
