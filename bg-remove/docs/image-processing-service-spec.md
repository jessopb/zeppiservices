# Background-removal service: API spec

## Scope

This specs out the one external service `docs/adr/007-postgres-outbox-polled-by-vercel-cron.md`
calls out to: a self-hosted background-removal transform, running on the
store owner's own machine, reached from the Vercel-hosted worker through a
tunnel at `PRODUCT_IMAGE_BG_REMOVAL_API_URL`.

It is intentionally narrow. Everything else in
`tmp/image-upload-backend-project-plan.md`'s "Processing worker" section —
decoding the original upload, orientation correction, EXIF/metadata
stripping, the initial sanitizing re-encode, final derivative generation,
and the post-removal re-encode/re-validate — happens in the Node worker
itself (Slice 1's job), not here. This service does exactly one thing: given
an already-sanitized still image, return the same image with its background
removed. Building it in a separate project/repo is correct — nothing below
requires knowledge of this monorepo, Supabase, GTINs, or products.

## Non-goals (read this before designing the other project)

- **No storage.** This service holds no database, no bucket, no persistent
  disk state. It is a pure request-in/response-out transform. Any temp file
  it writes during inference must be deleted before the response is sent —
  treat every request as if it must leave no trace once handled.
- **No Supabase credentials, ever.** The Node worker already holds
  service-role Storage access (`docs/adr/004-server-only-guard-for-service-role-credentials.md`).
  It fetches the sanitized source itself, sends the raw bytes over HTTP, and
  writes the result back itself. Giving this service any Supabase credential
  would put a production secret on a personal machine for no benefit —
  don't add one, and don't design an endpoint that would need one.
- **No business context.** No GTIN, product ID, submission ID, user
  identity, or match-type concept should ever reach this service. It only
  ever sees pixels. This is deliberate: it keeps the service generic and
  reusable, and it means a compromise of this service leaks no store data.
- **No thumbnailing, no format-standardization duty.** The worker re-decodes
  and re-encodes whatever this service returns before it becomes a stored
  derivative (plan step 6, "Validate and re-encode the result"). This
  service's output format only needs to be *something the worker's chosen
  decoder can read* (see Output below), not the final storage format.
- **No batching in v1.** One image in, one image out, per request.

## Transport and reachability

- Plain HTTPS, one base URL, no gRPC/WebSocket — a single synchronous
  request/response per image is the whole protocol.
- The machine sits behind a home/office network with no stable public IP by
  default. Recommended: an outbound-initiated tunnel (Cloudflare Tunnel or
  Tailscale Funnel) terminating TLS in front of this service, rather than
  port-forwarding + a self-managed cert. The tunnel gives you the stable
  `PRODUCT_IMAGE_BG_REMOVAL_API_URL`.
- If you use Tailscale, its own device/ACL model is a second real layer of
  access control in front of this service — worth relying on in addition to,
  not instead of, the API key below (defense in depth, not a reason to skip
  the key).

## Auth

- One shared secret, sent as `Authorization: Bearer <token>`, checked with a
  constant-time comparison against the value the service was started with.
  This corresponds to `PRODUCT_IMAGE_BG_REMOVAL_API_KEY` on the caller side.
- No per-user auth, no OAuth, no mTLS required for v1 — the threat model is
  "one trusted caller, one private endpoint," not a multi-tenant API.
- Never log the key. Reject with `401` (see Error contract) if missing or
  wrong; don't distinguish "missing" from "wrong" in the response body.

## Endpoints

### `POST /v1/remove-background`

Request:

```http
POST /v1/remove-background HTTP/1.1
Authorization: Bearer <token>
Content-Type: multipart/form-data; boundary=...
X-Request-Id: <opaque caller-supplied string, optional>
```

Body: `multipart/form-data` with:

- `image` (required) — the file part. One still-image file. See Input below
  for accepted content types and limits.
- `options` (optional) — a JSON text part for future extension (e.g. an
  output mode switch later). v1 callers don't need to send it; the service
  must accept its absence.

Multipart (not a raw binary body) so `options` can grow later without a
wire-format break — matching the shape reference self-hosted
background-removal servers (e.g. `rembg`'s bundled HTTP server) already use,
rather than inventing a new convention.

`X-Request-Id` is opaque on purpose — the caller may put a submission ID in
it for its own log correlation, but this service must never interpret,
validate, or store it as anything other than an echoed string (see
Non-goals: no business context).

Success response:

```http
HTTP/1.1 200 OK
Content-Type: image/png
X-Processing-Version: <service/model identifier, e.g. "rembg-2.x+isnet-general">
X-Request-Id: <echoed back unchanged if the request sent one>
X-Confidence: <optional 0-1 float, best-effort, omit if not meaningful>

<raw PNG bytes, RGBA, background transparent>
```

`X-Processing-Version` matters beyond debugging: the main plan's schema
carries a `processing_version` column on both `product_image_submissions`
and `product_images` specifically so a future re-processing pass can tell
which images used which model version. Populate it with something that
actually changes when the underlying model/weights change, not a constant.

Failure response (any non-2xx):

```http
HTTP/1.1 422 Unprocessable Entity
Content-Type: application/json

{
  "error": {
    "code": "no_foreground_detected",
    "message": "No distinct foreground subject was found.",
    "requestId": "<echoed X-Request-Id, or a generated one if none was sent>"
  }
}
```

Same shape as the main plan's own error contract
(`tmp/image-upload-backend-project-plan.md`'s "Error contract" section), so
the worker can log/handle both with one code path.

### `GET /healthz`

- No auth required (or a much weaker check) — this is a liveness probe for
  monitoring/tunnel-health checks, not a data endpoint.
- `200` plus a minimal JSON body (`{"status":"ok","modelLoaded":true}`) once
  the model is loaded and the service can actually serve
  `/v1/remove-background`; `503` before that (e.g. still loading weights at
  cold start).
- Deliberately separate from a `/readyz` concept for v1 — one endpoint,
  meaning "can serve requests right now," is enough at this scale.

## Input

| Property | Value |
|---|---|
| Accepted `Content-Type` | `image/webp`, `image/png` |
| Rejected | anything else — `415` |
| Max request body size | 12 MiB (safety margin above the main plan's 10 MiB original-upload cap; the sanitized copy sent here should already be smaller) |
| Max dimension | 4096 px longest edge — **recommended default, not settled by the main plan**; downscale before sending if the sanitized source is larger, since mask quality past this size rarely improves for a product photo and GPU inference time scales with it |
| Frames | single static frame only — reject animated WebP/APNG with `415` |
| Color | 8-bit sRGB; reject CMYK |

By the time an image reaches this service it has already been decoded,
reoriented, stripped of metadata, and re-encoded by the worker's own Slice 1
pipeline — this service never sees an original phone photo, EXIF data, or
GPS coordinates, and doesn't need to defend against decompression bombs the
way the plan's upload boundary does (that check already happened upstream).
Still validate size/dimension/frame-count defensively — don't trust the
caller unconditionally just because it's "internal."

## Output

| Property | Value |
|---|---|
| `Content-Type` | `image/png` always |
| Pixel format | RGBA, 8-bit per channel, transparent background |
| Frames | single frame |

PNG, not WebP, as the required output: it's the format essentially every
background-removal tool/model produces natively for an alpha-channel cutout,
and it removes a format decision from this service's scope entirely. The
worker re-encodes to whatever the storefront's final derivative format is
(`docs/adr/007-postgres-outbox-polled-by-vercel-cron.md`'s storage layout
currently assumes WebP) as part of its own already-planned re-encode/
re-validate step — don't duplicate that conversion here.

## Concurrency and backpressure

- Recommended starting limit: **1-2 concurrent `/v1/remove-background`
  requests**, matching a single personal GPU's real throughput — this
  mirrors the client-side cap `docs/adr/007-postgres-outbox-polled-by-vercel-cron.md`
  already places on the worker, but the service should enforce its own
  ceiling too rather than trust the caller.
- Beyond that limit: respond `429 Too Many Requests` with `Retry-After`
  (seconds), don't queue internally. Retry/backoff is already the outer
  Postgres outbox's job (the whole submission-processing job gets
  reclaimed and retried later per its lease) — this service doesn't need
  its own queue on top of that.
- No batching, no request coalescing in v1.

## Timeouts

- Target: respond within **30 seconds** per image on the intended hardware.
  If routine processing regularly exceeds that, it's a signal to either
  reduce the max input dimension above or reconsider the model, not to
  raise this number indefinitely.
- The worker's HTTP client should apply its own timeout in the same
  ballpark (e.g. 45s) and treat an expired timeout as a retryable failure —
  it must **not** retry the same request inline; the outer outbox lease
  already provides retry-with-backoff at the job level, and stacking a
  second retry loop here risks doubling load on a machine that's already
  slow.

## Error contract

| Status | Code | Retryable? | Meaning |
|---|---|---|---|
| `400` | `invalid_request` | no | Malformed multipart body, missing `image` part |
| `401` | `invalid_token` | no | Missing/wrong bearer token |
| `413` | `image_too_large` | no | Exceeds max request body size |
| `415` | `unsupported_image_type` | no | Wrong content type, animated/multi-frame, CMYK |
| `422` | `image_dimensions_exceeded` | no | Exceeds max dimension after decode |
| `422` | `no_foreground_detected` | no | Model ran, found no usable subject |
| `429` | `too_busy` | yes (`Retry-After`) | Over the concurrency limit |
| `500` | `processing_failed` | yes | Unclassified internal error during inference |
| `503` | `model_unavailable` | yes | Still loading at startup, or model crashed and needs a restart |

This lines up with the main plan's own terminal/retryable split for
processing failures ("terminal: invalid or corrupt decoded source,
unsupported input... retryable: worker timeout, transient storage failure,
transient database failure, background-removal dependency outage") — the
worker maps this table onto that same classification rather than inventing
a second one.

## Observability

- Structured request logs (method, path, status, duration, `X-Request-Id`)
  are fine and expected. **Never log image bytes, decoded pixel data, or
  the bearer token.** This service has no product/user context to
  accidentally leak, which is the direct payoff of the "no business
  context" non-goal above — keep it that way by never adding a field that
  would change that.
- Expose whatever the runtime's natural process metrics are (request
  count/latency/error rate) for whoever monitors the machine; nothing
  bespoke is required beyond `/healthz`.

## Reference starting points (not prescriptive)

The model/library choice itself is explicitly out of scope here (per
`docs/adr/007-postgres-outbox-polled-by-vercel-cron.md`'s "still Slice 4's
job") — a few real options worth knowing about while designing the other
project's build plan, not a recommendation to lock in now:

- `rembg` — ships its own reference HTTP server with a very similar
  file-in/file-out shape to this spec; often the fastest path to a working
  v1, with u2net/isnet-general model variants.
- `briaai/RMBG-1.4` / `RMBG-2.0` — commercial-friendly-licensed models with
  generally stronger cutout quality than u2net on product photography.
- Wrap whichever model behind a small FastAPI/Express app that just
  enforces this spec (auth header, size/dimension/frame checks, the error
  table, `/healthz`) — the spec is deliberately model-agnostic so swapping
  the underlying model later doesn't change the contract the Vercel worker
  depends on.

## Still open when you build this

- Exact tunnel provider/setup (tracked as an anticipated input in
  `docs/decisions-needed.md`).
- Whether `X-Confidence` ends up meaningful enough to act on (e.g. auto-flag
  low-confidence cutouts for review) — v1 can omit the header entirely if
  the chosen model doesn't expose a usable score; nothing here depends on
  it being present.
- Real-world tuning of the 30s timeout / 4096px cap / 1-2 concurrency
  numbers once actual hardware and image sizes are in front of you — all
  three are marked as recommended defaults above, not settled figures.
