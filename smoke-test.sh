#!/usr/bin/env bash
# Checks running services with real requests. Needs bash, curl and python3.
#
#   ./smoke-test.sh          test both services on this machine
#   ./smoke-test.sh ocr      test only one: ocr or bg
#
# To test through a tunnel, set any of these first:
#   BG_URL, OCR_URL                                   default to 127.0.0.1
#   BG_REMOVAL_API_KEY, OCR_API_KEY                   default to each .env file
#   CF_ACCESS_CLIENT_ID, CF_ACCESS_CLIENT_SECRET      Cloudflare Access token
set -u
cd "$(dirname "$0")" || exit 1

which=${1:-all}
case $which in all | ocr | bg) ;; *) echo "Usage: $0 [ocr|bg]" >&2; exit 2 ;; esac

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failures=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; failures=$((failures + 1)); }

key_from() { # file, variable
  [ -r "$1" ] && sed -n "s/^$2=//p" "$1" | tail -n 1 | tr -d "\"'\r"
}

# request KEY URL [curl options]: sets $status and $seconds, saves the body.
# Secrets go in through stdin so they don't show up in the process list.
request() {
  local key=$1 url=$2 result
  shift 2
  : > "$work/body"
  result=$(
    {
      [ -z "$key" ] || printf 'header = "Authorization: Bearer %s"\n' "$key"
      [ -z "${CF_ACCESS_CLIENT_ID:-}" ] || printf 'header = "CF-Access-Client-Id: %s"\nheader = "CF-Access-Client-Secret: %s"\n' \
        "$CF_ACCESS_CLIENT_ID" "${CF_ACCESS_CLIENT_SECRET:-}"
    } | curl -sS -K - --max-time 130 -o "$work/body" -w '%{http_code} %{time_total}' "$@" "$url" 2> "$work/error"
  )
  status=${result%% *} seconds=${result##* }
}

reason() {
  if [ "$status" = 000 ]; then head -c 200 "$work/error"; else
    printf 'HTTP %s: ' "$status"
    head -c 200 "$work/body" | tr -cd '[:print:]'
  fi
}

# check_basics NAME URL HEALTH_PATH ENDPOINT METHOD: health, then a wrong key.
check_basics() {
  request "" "$2$3"
  if [ "$status" != 200 ] || ! grep -q '"modelLoaded":true' "$work/body"; then
    fail "$1 health: $(reason)"
    [ "$status" != 503 ] || echo "      The model may still be loading. Check the logs, or try again in a minute."
    return 1
  fi
  pass "$1 health"
  request wrong-key "$2$4" -X "$5"
  if [ "$status" = 401 ] && grep -q invalid_token "$work/body"; then
    pass "$1 rejects a wrong key"
  else
    fail "$1 should reject a wrong key: $(reason)"
  fi
}

test_bg() {
  local url=${BG_URL:-http://127.0.0.1:8000} key
  url=${url%/}
  key=${BG_REMOVAL_API_KEY:-$(key_from bg-remove/.env BG_REMOVAL_API_KEY)}
  echo "bg-remove at $url"
  check_basics bg-remove "$url" /healthz /v1/remove-background POST || return
  [ -n "$key" ] || { fail "bg-remove: no BG_REMOVAL_API_KEY set or in bg-remove/.env"; return; }
  request "$key" "$url/v1/remove-background" -F "image=@bg-remove/tests/data/product.png;type=image/png"
  if [ "$status" != 200 ]; then
    fail "bg-remove image: $(reason)"
  elif detail=$(check_cutout "$work/body"); then
    pass "bg-remove image in ${seconds}s"
  else
    fail "bg-remove image: $detail"
  fi
}

# The sample's corner is background and its center is the product.
check_cutout() {
  python3 - "$1" <<'PY'
import struct, sys, zlib
data = open(sys.argv[1], "rb").read()
if data[:8] != b"\x89PNG\r\n\x1a\n":
    sys.exit(print("the response is not a PNG") or 1)
pos, packed = 8, b""
while pos < len(data):
    size, kind = struct.unpack(">I4s", data[pos:pos + 8])
    chunk = data[pos + 8:pos + 8 + size]
    if kind == b"IHDR":
        width, height, depth, color = struct.unpack(">IIBB", chunk[:10])
    elif kind == b"IDAT":
        packed += chunk
    pos += size + 12
if (depth, color) != (8, 6):
    sys.exit(print("the PNG has no transparency") or 1)
raw, stride, above, rows = zlib.decompress(packed), width * 4, bytearray(width * 4), []
for y in range(height):
    start = y * (stride + 1)
    mode, row = raw[start], bytearray(raw[start + 1:start + 1 + stride])
    for i in range(stride):
        a = row[i - 4] if i > 3 else 0
        b, c = above[i], above[i - 4] if i > 3 else 0
        p = a + b - c
        paeth = min((a, b, c), key=lambda v: abs(p - v))
        row[i] = (row[i] + (0, a, b, (a + b) // 2, paeth)[mode]) & 255
    rows.append(row)
    above = row
corner, center = rows[2][11], rows[height // 2][width // 2 * 4 + 3]
if corner > 25 or center < 230:
    sys.exit(print(f"wrong cutout: corner opacity {corner}, center {center} (want 0 and 255)") or 1)
PY
}

test_ocr() {
  local url=${OCR_URL:-http://127.0.0.1:8001} key provider sample=rapidocr-service/tests/data/en.jpg
  url=${url%/}
  key=${OCR_API_KEY:-$(key_from rapidocr-service/.env OCR_API_KEY)}
  echo "rapidocr-service at $url"
  check_basics rapidocr-service "$url" /health /v1/ocr POST || return
  request "" "$url/health"
  provider=$(sed -n 's/.*"provider":"\([A-Za-z]*\)ExecutionProvider".*/\1/p' "$work/body")
  echo "      running on ${provider:-unknown}"
  [ -n "$key" ] || { fail "rapidocr-service: no OCR_API_KEY set or in rapidocr-service/.env"; return; }
  request "$key" "$url/v1/ocr" -F "image=@$sample"
  if [ "$status" = 200 ] && grep -q 7858 "$work/body"; then
    pass "rapidocr-service image in ${seconds}s"
  else
    fail "rapidocr-service image: $(reason)"
  fi
  request "$key" "$url/process" -X PUT -H "Content-Type: image/jpeg" --data-binary "@$sample"
  if [ "$status" = 200 ] && grep -q '"page_content":.*7858' "$work/body"; then
    pass "rapidocr-service Open WebUI endpoint in ${seconds}s"
  else
    fail "rapidocr-service Open WebUI endpoint: $(reason)"
  fi
}

[ "$which" = ocr ] || test_bg
[ "$which" = bg ] || test_ocr

if [ "$failures" -gt 0 ]; then
  echo "$failures failed"
  exit 1
fi
echo "All passed"
