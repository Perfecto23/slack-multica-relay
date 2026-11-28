# Slack → Multica Relay

**English** | [简体中文](README.md)

A reliability-focused Slack → Multica bridge. It accepts signed Slack mentions, persists them through QStash, maps each Slack thread to a Multica Issue, and delivers later mentions as comments to the same Agent workflow.

## Why this project exists

A direct Slack-to-Agent integration easily conflates “Slack acknowledged the event,” “the task was persisted,” “the Agent completed,” and “the reply reached the user.” This project separates those stages and gives admission, retries, context, idempotency, and final delivery explicit owners:

- Slack receives success only after QStash accepts the event.
- The queue consumer applies the same admission policy again.
- Redis stores thread mappings, frozen event snapshots, and Multica write state.
- Stable markers reconcile Multica Issue/comment writes whose result is unknown.
- A durable local delivery ledger prevents the reply adapter from blindly repeating an uncertain Slack send.

## Highlights

- **Strict admission** — validates Slack signatures and timestamps, with Team, mention target, channel, and sender allowlists/blocklists.
- **Durable ingestion** — uses QStash to separate Slack's short response window from context collection and Multica writes.
- **Thread → Issue routing** — creates one Issue for the first accepted mention in a Slack thread and appends later messages as comments, with live steer (plus startup-window deferred steer), queued coalescing, `!new` session reset, and watchdog failure cleanup/alerts.
- **Natural wake-up & implicit thread follow-ups** — optional wake phrases (`SLACK_WAKE_PATTERNS`), edit-to-mention wake-up, and unmentioned follow-ups in active/participated threads (`SLACK_IMPLICIT_THREAD_FOLLOWUP`, with self-DM exemption, group hot window, and `agent_reply` participation recovery).
- **Agent-friendly scene context (v7)** — enriches channel name, conversation type (`im`/`mpim`/`private`/`public`), member count, speaker/inline-mention names (cached 24h in Redis), and `Asia/Singapore` timestamps as clean Markdown above a minimal routing JSON footer; deeper history and permalinks are pulled on demand via `moe-slack`.
- **Explicit missing-context boundaries** — optional gaps are marked; incomplete or oversized required conversation rejects dispatch instead of being silently truncated.
- **Privacy minimization** — Slack file objects are projected before QStash; private URLs, thumbnails, shares, downloaded content, and credentials never enter the queue payload.
- **Deterministic footer** — display identity, duration, action receipt (`--note` with `defaultNotes` fallback), grouped PR states, and optional model label are rendered by code rather than written by the model.
- **Thread cancellation** — target users can cancel associated runs with a mention plus cancel/取消; run targets and reaction cleanup are persisted.
- **Final-reply context** — parallel Skill statistics, Multica task links, and GitHub PR/branch associations, with private style and emoji configuration.
- **Final-send deduplication** — every source Issue/comment gets a stable delivery block ID and a local `attempting → accepted → sent` ledger.
- **Cloudflare Workers deployment** — runs directly on Cloudflare Workers behind `/api/slack/events`, `/api/queue/consume`, and `/api/health`, with Workers Observability structured logging enabled by default.

## How it works

```text
Slack mention
  │
  ├─ signature, timestamp, and admission checks
  ▼
QStash
  │  durable delivery, per-thread serialization, bounded retries
  ▼
Queue consumer
  ├─ admission policy recheck
  ├─ cancellation: fixed run targets, terminal readback, own reaction cleanup
  ├─ Redis and marker recovery of thread, event, and persisted mention boundary
  ├─ ordinary request: complete thread interval, initial background, and explicit links
  └─ Multica Issue creation or comment append
       │
       ▼
Configured Multica Agent
       │
       └─ local scripts/slack-reply.py
            ├─ read back the source envelope
            ├─ render body blocks and footer
            ├─ persist the delivery ledger
            └─ reply in the original Slack thread
```

The Relay deployment and the Agent Runtime are separate trust domains. Cloudflare Workers owns ingress, queue consumption, and Multica routing. Private Agent Instructions, Skills, the Slack user token, and reply-adapter configuration stay on the Runtime that executes the Agent.

## Context model

Each new trigger produces a frozen v7 envelope with an Agent-readable Markdown scene header (conversation profile, resolved speaker names, ordered turns) above a minimal routing and reply-context JSON footer. First mentions inside a thread include the root plus up to 20 prior replies; channel-root triggers include up to 5 preceding root messages from the last 10 minutes; follow-ups carry only intervening same-thread replies in `(lastDeliveredTs, messageTs)` (up to 30 replies). Incomplete mandatory pagination or size overflow rejects dispatch instead of silently dropping conversation; optional nearby reads and directory lookups degrade gracefully (fail-open). Retries reuse frozen input.

See [Slack Context Assembly](docs/CONTEXT-ASSEMBLY-DESIGN_EN.md) for the complete data shape, exact limits, pagination rules, and failure semantics.

The Relay code owns this policy; no new environment variables or Agent personality changes are needed. New events use v7 after deployment while keeping cursor recovery compatible with historical `v1..v6` Issues/comments. Frozen snapshots and directory profiles are reused while their 24-hour cache is valid, and historical bodies remain unchanged. Failed recovery retries or rejects instead of assuming no previous trigger. See [Multica Operations](docs/MULTICA-OPERATIONS_EN.md) for readback and error classification.

Agent messages with an explicit Relay marker and recognized adapter layout retain their block body without footer metadata, marked footerOmitted. Unrecognized layouts keep original text. Model snapshots use workerd-compatible requests that do not follow redirects.

## Reliability semantics

The project keeps these states separate:

1. The Slack event passed admission.
2. QStash accepted the event.
3. The Multica Issue/comment was persisted.
4. The Agent ran.
5. The final Slack reply was delivered.

An HTTP 200, acknowledgement reaction, created Issue, or ready deployment proves only its own stage.

Multica writes use Redis state and stable markers for retry recovery. Final Slack replies use a durable local ledger. A verified `sent` result is reused directly. If a POST result is unknown, the adapter reads the original thread; an empty read does not authorize another POST. It returns `slack_delivery_unknown` for independent verification instead, prioritizing duplicate prevention.

## Repository layout

```text
src/cloudflare.ts            Cloudflare Workers entry point
wrangler.jsonc               Workers deployment configuration
src/                         shared Relay, context, routing, and persistence logic
scripts/slack-reply.py        local Slack reply adapter
public/                      static health-page assets
docs/CONFIGURATION_EN.md      full configuration and trust boundaries
docs/CONTEXT-ASSEMBLY-DESIGN_EN.md
                              context, recovery, and presentation contract
tests/                       TypeScript and Python tests
```

## Prerequisites

For a first-time setup, follow the step-by-step [setup guide](docs/SETUP.md) (Chinese): create the Slack App from the bundled manifest, deploy to Cloudflare Workers by importing from GitHub, enable event subscriptions, then configure the Agent reply path. You can also hand the [agent setup guide](docs/AGENT-SETUP.md) (Chinese) to your Agent and let it walk you through.

To deploy the Relay, you need:

- Node.js 22.12+ (Node.js 24 LTS recommended) and pnpm 10;
- a Slack App configured for the Events API;
- QStash;
- a dedicated Upstash Redis database;
- a Multica PAT that can access the target Workspace, Project, and Agent;
- a Cloudflare Workers deployment environment.

To reply through the local adapter with a selected user identity, you also need:

- Python 3;
- an authenticated Multica CLI;
- a local Multica Runtime bound to the target Agent;
- a `SLACK_USER_TOKEN` with `chat:write` and the history scope for the selected conversation type.

The repository defaults to Node.js 24 via `.nvmrc` and `.node-version`; Node.js 22.12+ remains supported. Select Node.js 24 for hosted builds. Cloudflare Workers executes on workerd, independently of the Node.js build version.

## Local installation and validation

```bash
git clone https://github.com/Perfecto23/slack-multica-relay.git
cd slack-multica-relay
pnpm install --frozen-lockfile
pnpm test
pnpm lint
```

`.env.example` lists every Relay deployment variable. For deployment or local integration work, provide the required values through the target platform or a private environment. Never commit `.env.local`, prompts, persona material, private deployment records, or credentials.

See [Configuration](docs/CONFIGURATION_EN.md) for variable sources, Runtime configuration, and deployment verification.

## Deployment entry points (Cloudflare Workers)

| Route | Purpose |
| --- | --- |
| `/api/slack/events` | Slack Events ingress |
| `/api/queue/consume` | QStash queue consumer |
| `/api/health` | Health check |

Use `pnpm dev:cf` for local development, `pnpm build:cf` for an offline deployment build, and `pnpm deploy:cf` to publish after configuring your account and Secrets. See [Cloudflare configuration](docs/CONFIGURATION_EN.md#cloudflare-workers) for the complete setup. Workers hosts the Relay only; QStash, Upstash Redis, and the private Multica Runtime remain required.

## Local reply adapter

```bash
python3 scripts/slack-reply.py --help
```

The adapter reads route and `replyContext` data from the source Issue/comment, reads the fixed `displayName` and binding IDs from private JSON, and sends Block Kit messages with `SLACK_USER_TOKEN`. The Agent writes only the body; code appends attribution, model, and Fast labels.

Private JSON, Runtime Skills, and the Agent prompt do not belong in this repository. Editing a local prompt file alone does not change the Multica Agent. Synchronize it explicitly with `multica agent update --instructions`, then read back the same Agent ID.

## Validation

```bash
pnpm test   # Vitest + Python unittest
pnpm lint   # TypeScript typecheck
```

Tests cover signatures, admission, implicit thread follow-ups (including self-DM exemption, group hot window, and `agent_reply` recovery), deferred steer, QStash projection, v7 scene context and directory caching, cache loss and out-of-order recovery, failed writes that do not advance the cursor boundary, `v1..v6` backward compatibility, attachment references, action-receipt footers with `defaultNotes` fallback, and uncertain-result/concurrency boundaries of the local delivery ledger. Worker changes also run `pnpm build:cf` to validate the deployment bundle.

Offline tests prove code contracts. They do not prove a real deployment, Agent execution, or a user-visible Slack reply. Release verification must exercise each stage in an authorized test channel.

## Security and privacy

- Credentials are supplied only through the deployment platform's secret store or the private Runtime environment.
- Raw Slack attachment objects never enter QStash.
- Logs contain digests, counts, timings, and stable error codes rather than message text, names, attachment contents, or tokens.
- Redis and QStash process selected Slack text; configure access and retention according to message sensitivity.
- Private prompts, persona material, Skills, and reply-adapter configuration must not be committed to the public repository.

## Documentation

- [Setup Guide (ZH)](docs/SETUP.md) · [Agent Setup Guide (ZH)](docs/AGENT-SETUP.md)
- [Configuration](docs/CONFIGURATION_EN.md)
- [Slack Context Assembly Contract](docs/CONTEXT-ASSEMBLY-DESIGN_EN.md)
- [Multica Operations](docs/MULTICA-OPERATIONS_EN.md)
- [Contributing Guide](CONTRIBUTING.md)


## Team routing

Single-Agent and Team (squad) routing support explicit migration of existing thread scopes. Context assembly, deterministic replies, attachment receipts, and Cloudflare Workers compatibility remain intact. See [routing configuration](docs/CONFIGURATION_EN.md#agent--team-routing) and [upstream maintenance](docs/UPSTREAM.md).

## License

This repository does not currently declare an open-source license. Public source visibility does not automatically grant permission to use, modify, or distribute the code. Do not assume those rights until the maintainer selects and commits a `LICENSE`.

## Trigger authorization

Mention author admission checks Slack user identity. Silent cleanup uses the configured original reaction actor. Reaction confirmation and post-deploy Jira actions are described in the [proposed design](docs/TRIGGER-AUTHORIZATION.md); event-triggered confirmation is not implemented yet.
