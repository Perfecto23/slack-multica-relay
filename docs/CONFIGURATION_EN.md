# Configuration

**English** | [简体中文](CONFIGURATION.md)

The Relay and the Multica Agent Runtime are separate trust domains. Relay variables belong to Cloudflare Workers. Agent Runtime variables belong to the machine or Pod that executes the selected Multica Agent. Do not copy one environment wholesale into the other.

## Relay deployment environment

Configure these variables on the deployment platform. Credentials and tokens belong in its secret store. Slack IDs and service URLs are ordinary configuration values, although storing them as secrets is acceptable.

Slack IDs are comma-separated uppercase identifiers. `SLACK_TARGET_USER_IDS` and `SLACK_TARGET_SUBTEAM_IDS` may each be empty, but at least one must contain a target. Blocklists always take precedence over allowlists.

| Variable | Required | Value and source |
| --- | --- | --- |
| `SLACK_SIGNING_SECRET` | Yes | Slack App → Basic Information → App Credentials → Signing Secret. |
| `SLACK_TEAM_ID` | Yes | Slack Workspace ID, normally beginning with `T`. |
| `SLACK_TARGET_USER_IDS` | Conditional | User IDs whose explicit mention triggers the Relay. |
| `SLACK_TARGET_SUBTEAM_IDS` | Conditional | User Group IDs whose explicit mention triggers the Relay. |
| `SLACK_ALLOWED_CHANNEL_IDS` | Yes | Comma-separated Channel IDs. Use `all` only when every channel is intentionally allowed; missing or empty values prevent startup. |
| `SLACK_BLOCKED_CHANNEL_IDS` | No | Channel IDs that must never trigger, including when the allowlist is `all`. |
| `SLACK_ALLOWED_SENDER_IDS` | No | User IDs allowed to trigger. Missing or empty values mean `all`; an owner-only deployment should set the exact owner ID. |
| `SLACK_BLOCKED_SENDER_IDS` | No | User IDs that must never trigger. |
| `SLACK_BOT_TOKEN` | Conditional | Preferred identity for author lookup and reaction add/read/remove; requires users:read, reactions:read and reactions:write. |
| `SLACK_USER_TOKEN` | Conditional | Used for author lookup and reactions when Bot is not configured. |
| `SLACK_CANCEL_KEYWORDS` | No | Comma-separated whole-command words; defaults to cancel,取消. |
| `SLACK_NEW_SESSION_KEYWORDS` | No | Comma-separated thread-reset keywords; defaults to `!new,!fresh,重开` (restricted to `SLACK_CONTROL_USER_IDS`, rotating the Slack thread onto a fresh Multica Issue). |
| `SLACK_WAKE_PATTERNS` | No | Comma-separated case-insensitive wake phrases. |
| `SLACK_IMPLICIT_THREAD_FOLLOWUP` | No | When `true`, admits unmentioned replies in active/participated threads while ignoring broadcasts, leading `@other` mentions, and unaddressed control-user replies outside `SLACK_SELF_DM_CHANNEL_IDS`, with zero entry reactions; in 1v1 DMs where Slack may omit event echoes for user-token replies, probes thread `agent_reply` blocks to recover participation. |
| `SLACK_IMPLICIT_THREAD_MAX_SILENT` | No | Consecutive unanswered turns before implicit thread follow-up cools down (`0..20`, default `3`; `0` disables silent-streak cooldown). |
| `SLACK_IMPLICIT_GROUP_HOT_WINDOW_SECONDS` | No | Hot-window TTL in seconds (`0..86400`, default `0` disabled) for non-1v1-DM channels (channels/mpims): if elapsed time since the last Agent reply exceeds this window, an explicit `@` mention is required again. 1v1 DMs are exempt. |
| `SLACK_SELF_DM_CHANNEL_IDS` | No | Comma-separated owner self-DM channel IDs (`D…`) where unaddressed replies from control users remain eligible for implicit thread follow-up. |
| `SLACK_EDIT_MENTION_WAKE` | No | Defaults to `true`; wakes once when a human edits an unmentioned message to add a target mention or wake phrase. |
| `SLACK_CONTEXT_TOKEN` | Yes | User token with history scopes for the selected conversation types. The consumer uses it for bounded history/reply reads and best-effort `conversations.info` / `users.info` directory resolution (`*:read` + `users:read`, cached in Redis for 24h; missing `*:read` degrades gracefully). It may contain the same authorized token as the reaction credential, but configure it explicitly. |
| `SLACK_REACTION_NAME` | Yes | Slack emoji shortcode without colons, such as `eyes`. The reaction confirms Relay persistence, not Agent completion. |
| `SLACK_QUEUED_REACTION_NAME` | No | Queued marker such as `hourglass_flowing_sand`. When a follow-up arrives while `MULTICA_QUEUE_AGENT_ID` has an active run on the same Issue (Multica runs one task per agent per Issue), the Relay adds this reaction too; it means "received, not answered yet", and the adapter's `queuedReaction` setting (same name) removes it when the agent replies or cleans up after silence. |
| `SLACK_STEER_PENDING_REACTION_NAME` | No | Reaction while a steered mid-run follow-up (including deferred steer during startup) awaits agent delivery; defaults to `SLACK_QUEUED_REACTION_NAME`. |
| `SLACK_STEER_READ_REACTION_NAME` | No | Reaction swapped in once a steered follow-up is confirmed read by the running turn; defaults to `SLACK_REACTION_NAME`. |
| `SLACK_OFFLINE_REACTION_NAME` | No | Reaction shown when the bound Multica runtime is offline/asleep (e.g. `zzz`), cleared via `offlineReaction` in the adapter. |
| `SLACK_RESET_REACTION_NAME` | No | Reaction confirming a bare thread-reset command (e.g. `!new` without body text); defaults to `sparkles`. |
| `SLACK_DISPATCH_DELAY_SECONDS` | No | Optional QStash publish delay (`0..15`, default `0`). |
| `SLACK_WATCHDOG_DELAY_SECONDS` | No | Optional watchdog delay (`0..3600`, default `0` disabled) to clean up stuck reactions/status if a run ends in `failed` or `cancelled`. |
| `SLACK_ALERT_CHANNEL_ID` | No | Optional Slack channel or DM ID notified when the watchdog detects a failed run. |

The Slack App Request URL is `https://<deployment-host>/api/slack/events`. Subscribe only to message events required by the selected conversation types. Install the App in private channels when needed.

| Variable | Required | Value and source |
| --- | --- | --- |
| `MULTICA_API_BASE_URL` | Yes | HTTPS base URL of the target Multica Server, without a path suffix, query, or fragment. |
| `MULTICA_API_TOKEN` | Yes | Dedicated Multica PAT with access to the target Workspace, Project, and Agent. |
| `MULTICA_WORKSPACE_ID` | Yes | UUID of the Workspace that owns the Relay Project. |
| `MULTICA_PROJECT_ID` | Yes | UUID of the dedicated Project in which Relay Issues are created. |
| `MULTICA_AGENT_ID` | Conditional | Legacy Agent UUID, used when type=agent and ASSIGNEE_ID is absent. |
| `MULTICA_ASSIGNEE_TYPE` | No | agent (default) or squad (Team). |
| `MULTICA_ASSIGNEE_ID` | Conditional | Target Agent/Team UUID; required for squad. |
| `MULTICA_THREAD_SCOPE_ID` | No | Stable original Agent ID when migrating existing threads. |
| `MULTICA_LEGACY_AGENT_ID` | No | Temporary old Agent allowance; squad only, matching THREAD_SCOPE_ID. |
| `MULTICA_LEGACY_SQUAD_ID` | No | Former Team allowance when moving back to a single Agent; agent only, with THREAD_SCOPE_ID equal to that Agent. |
| `MULTICA_QUEUE_AGENT_ID` | No | Agent whose active runs mean a follow-up waits. Defaults to the agent in agent mode; for a squad set the leader's agent ID, otherwise no queued marker is added. |

The Relay calls ordinary Issue and Comment APIs. It does not require a Multica Autopilot or webhook URL.

| Variable | Required | Value and source |
| --- | --- | --- |
| `KV_REST_API_URL` | Yes | HTTPS REST URL of a Redis database dedicated to this Relay. |
| `KV_REST_API_TOKEN` | Yes | REST token for the same Redis database. |
| `QSTASH_URL` | No | QStash API base URL. Defaults to `https://qstash.upstash.io`. |
| `QSTASH_TOKEN` | Yes | QStash publish token. |
| `QSTASH_CURRENT_SIGNING_KEY` | Yes | Current signing key used to verify QStash delivery. |
| `QSTASH_NEXT_SIGNING_KEY` | Yes | Next key used for verification during rotation. |
| `RELAY_CONSUMER_URL` | Yes | Exact public URL `https://<deployment-host>/api/queue/consume`. It must match the consumer URL used for QStash delivery and signature verification. |

The Redis database must be dedicated to this Relay. It stores thread mappings, locks, and write-confirmation state. QStash stores queued Slack payloads and retries failed consumers; configure its access and retention for the sensitivity of Slack content.

Redis stores `lastDeliveredTs` inside `ThreadState` and caches channel profiles (`relay:dir:v1:ch:*`), user display names (`relay:dir:v1:user:*`), and frozen prepared envelopes (`:envelope`) for 24 hours. Cached values never include attachment bytes, private URLs, or personal email addresses. `lastDeliveredTs` advances only after confirmed Multica persistence; expired or out-of-order state recovers from the scoped Issue/comments. Retries reuse frozen input and historical bodies are never rewritten. Multica retention is independent of Redis TTL.

Context limits and presentation (`schemaVersion: 7`) are code-owned rather than new environment variables: first mentions inside a thread read only that thread (root + up to 20 replies), channel-root triggers read at most 5 preceding root messages from the last 10 minutes without expanding side threads, and follow-ups carry only intervening same-thread replies in `(lastDeliveredTs, messageTs)` (up to 30 replies), leaving deeper history, Slack permalinks, and file downloads to the Agent's bound Slack Skill on demand. Upgrades require no Redis migration or Agent configuration changes, and `v1..v6` Multica records remain readable during cursor recovery. See the [context contract](CONTEXT-ASSEMBLY-DESIGN_EN.md) for exact boundaries.

Before publishing to QStash, the Relay projects every Slack file object to `id`, `name`, `mime`, `size`, and `contentStatus`. Downloaded content, private URLs, thumbnails, shares, and credentials never enter the queue payload. Transient or unknown-result failures return 503 for bounded QStash retry. An invalid queued payload, corrupt persisted state, scope violation, unresolvable mapping ambiguity, or deterministic size overflow returns `rejected` with `retryable: false`. Definite access failures, missing roots, and exhausted pagination in a required thread reject dispatch; optional nearby root reads and directory lookups degrade gracefully (fail-open).

## Live steer and implicit thread follow-ups

- **Live steer and deferred steer during startup**: When a follow-up arrives while the same thread already has an active run, the Relay delivers it as a live steer comment and tracks read acknowledgement. If a freshly created run has not yet reached a steerable `running` state, the Relay defers dispatch via QStash backoff (`5s, 10s, 15s, 15s, 15s, 15s`, up to 6 attempts) while showing `SLACK_STEER_PENDING_REACTION_NAME`, injecting the steer as soon as the run becomes ready and falling back to an ordinary queued comment only if the startup window expires.
- **Implicit thread follow-ups and participation recovery**: With `SLACK_IMPLICIT_THREAD_FOLLOWUP=true`, ingress drops broadcasts, leading `@other` mentions, and unaddressed control-user replies outside `SLACK_SELF_DM_CHANNEL_IDS`. The consumer checks active runs and `lastSeenReplyTs`; when cached reply state is missing, cooled down, or past the group hot window, it probes recent thread `agent_reply` blocks (after `epochStartedTs`) to recover participation even when Slack omits Events API echoes for app-authored user-token replies in 1v1 DMs.

## Cancellation and reaction identity

A target mention followed by the complete `cancel` or `取消` keyword in the original task thread stops the associated runs. A non-empty `SLACK_CANCEL_KEYWORDS` list replaces those defaults. Only senders listed in `SLACK_TARGET_USER_IDS` may cancel; user-group mentions do not grant that permission. Admission is checked before enqueueing and again during consumption. Cancellation creates no Agent task and reads no context tree.

Redis persists cancellation intent, the fixed run-ID set, and remaining reaction cleanup with the thread mapping. Retries keep the original targets. Ordinary messages received during cancellation are ignored; later mentions can continue the same Issue. Terminal-state readback precedes cleanup of only the selected identity's own reactions. Multica's cancelled state and interruption request do not independently confirm daemon termination or undo completed external writes.

Author lookup and reaction add/read/remove consistently select a non-empty `SLACK_BOT_TOKEN`, otherwise `SLACK_USER_TOKEN`. The chosen identity needs `users:read`, `reactions:read`, `reactions:write`, and channel access; API failure never switches identity. Context uses `SLACK_CONTEXT_TOKEN`, while the Agent reply uses its separate Runtime user token.

The old `SLACK_REACTION_TOKEN` and `SLACK_REACTION_READ_TOKEN` are no longer read. Configure the new variable for the existing identity before switching code; retain old variables for rollback if needed. Switching from User to Bot leaves historical User reactions intact. Drain or isolate queued `operation=cancel` events before rolling back, because an old consumer would dispatch them as ordinary tasks. Exhausted retries remain in QStash's DLQ; do not delete Redis state to force a resend.

## Multica Agent Runtime

The Relay does not read the variables below. Configure them only on the Runtime or Agent when Agent Instructions or the local Slack Skill require them.

| Variable | Purpose |
| --- | --- |
| `RELAY_OWNER_SLACK_USER_ID` | Owner ID used for authorization decisions. Derive it from the verified Slack event author, never from a display name. |
| `RELAY_SKILL_ROOT` | Absolute path to the approved local Skill directory. It is machine-specific and does not belong in this repository. |
| `SLACK_SKILL_ALLOWED_CHANNELS` | Channel allowlist enforced by the Slack Skill for reads and replies. Keep it aligned with Relay policy. |
| `SLACK_USER_TOKEN` | Owner user token used by the Agent Slack Skill and local reply adapter. |
| `SLACK_TOKEN` | Compatibility variable for Skills that require it. Point it explicitly at the intended owner identity. |
| `SLACK_BOT_TOKEN` | Leave empty when replies must use the owner identity; otherwise the Slack Skill may prefer the Bot token. |

The Agent does not need a separate `RELAY_ALLOWED_CHANNEL_ID`. The Relay validates Team, channel, sender, and mention policy before enqueueing and checks them again during consumption. `SLACK_SKILL_ALLOWED_CHANNELS` applies only to calls made through the Slack Skill. The local reply adapter is a separate path: it reads the destination from the source Issue/comment in the configured Multica Project and sends directly with `SLACK_USER_TOKEN`.

## Configuration ownership and activation

| Surface | Source of truth | How changes become active |
| --- | --- | --- |
| Relay admission, queueing, and persistence | Deployment variables listed above | Redeploy the tested commit with the updated environment, then read back health and policy behavior. |
| Reply display name and fixed routing identity | Private Runtime JSON passed to `scripts/slack-reply.py` | The adapter reads it on every invocation; a new `displayName` applies to the next send. |
| Agent personality and operating instructions | Multica Agent Instructions | A private local prompt may hold the candidate, but it must be synchronized explicitly with `multica agent update --instructions` and read back from the same Agent ID. Editing the file alone has no Runtime effect. |
| Slack and other local tools | Private Runtime Skills and environment | Update the Runtime binding/configuration and read back the bound Skill and environment. This repository does not load those files. |

## Deployment verification

1. Run `pnpm install --frozen-lockfile`, `pnpm test`, and `pnpm lint`.
2. Deploy the same immutable commit that passed validation.
3. Confirm `/api/health` on the production domain.
4. Confirm Slack accepts the Request URL.
5. Send one authorized Slack event and verify QStash acceptance, Multica Issue creation, reaction author, Agent execution, and the final Slack thread reply as separate stages.
6. Verify that a blocked channel and blocked sender produce no QStash or Multica side effect.

An HTTP 200, acknowledgement reaction, created Issue, or ready deployment proves only its corresponding stage. None proves the complete Agent reply path.

## Optional model footer

During preparation, the consumer uses the existing Multica PAT to read the selected Agent once, with a two-second deadline and identity validation. No new credential is required. An unavailable, inherited, or empty model becomes `null`, omitting only the model portion of the footer. The reply adapter always appends the configured automation identity. The footer is a configuration snapshot, not evidence of the model or billing tier used by the run, and it never changes Agent model settings. See [Slack Context Assembly](CONTEXT-ASSEMBLY-DESIGN_EN.md) for the frozen-snapshot and rendering contract.

Snapshot GET requests use `redirect: manual`; workerd does not support `redirect: error`. A 3xx response remains unavailable and is never followed. The private adapter styleGuide and Runtime SKILLS.md index should point to the same readable file. Verify the path and relative Skill references after updates, not merely a successful JSON save.

## Local reply adapter

Attachment discovery reads the complete comment tree, including replies and resolved threads, then filters by the current source_task_id. Do not use --roots-only: follow-up attachments may belong to replies. After token changes, verify the actual login-shell environment; stale exports in .zshenv can override Runtime-injected values, so updating the Skill dotenv file alone does not establish effectiveness.

Run `python3 scripts/slack-reply.py --help` for the CLI. Bind the adapter in the private Runtime Skill and provide private JSON containing `displayName`, the Agent `agentId` or Team `assigneeType`/`assigneeId`, `workspaceId`, `projectId`, `teamId`, and `serverUrl`. The JSON contains no token. The adapter reuses the Runtime's Multica CLI authentication and `SLACK_USER_TOKEN`. The Agent supplies body text through `--text-file`; route and model metadata are read back from the source Issue/comment. The adapter sends body sections plus an attribution context block, independent of model text or persona instructions. Before a first POST, it confirms that the exact Slack root message still exists so an invalid thread cannot be downgraded to a channel or DM root.

After binding `multica-skills/multica-final-reply`, the Agent uses its read-only helper to create current-run context before sending and selects only GitHub PRs supported by the business task evidence. The adapter accepts optional `--run-context-file` and `--github-context-file` inputs, validates Issue ownership, statistic provenance, and repository/branch/PR URL consistency, then appends run statistics and GitHub association rows. It omits fields that cannot be verified. The Agent does not control routing, delivery markers, or retries.

Agents should use `--current-run`: the adapter reads the running run named by `MULTICA_TASK_ID`, takes its trigger comment, treats time wakeups (`cron`/`every`/`at`) as `--wakeup-run`, and, when `--run-context-file` is absent, runs the release's `run_context.py` itself; collection failure only drops the statistics line. A manual `--comment-id` must match the run's trigger comment, and `--current-run` cannot be combined with `--wakeup-run`. The explicit `--comment-id`, `--wakeup-run` and `--run-context-file` flags remain for debugging and compatibility. A warm pooled Runtime (persistent Claude Code, Codex app-server) keeps `MULTICA_TASK_ID` out of the process environment and writes it to the task env file named by `MULTICA_TASK_ENV_FILE`; when the variable is absent, the adapter and `run_context.py` take the task id from that file while it is `active`. Only the task id is read; the task token never enters the environment.

The adapter derives a stable delivery block ID from the source Issue/comment and stores a private delivery ledger in `.slack-reply-state/` beside the JSON configuration. The directory is ignored by Git. Its directory and atomic JSON files use owner-only permissions; file and parent-directory state are both synced before the POST. Body state advances through `attempting`, `accepted`, and `sent`. Slack's returned message timestamp narrows post-send verification to the new reply, and only successful thread readback advances to `sent`. Later Runtime retries return the persisted result without scanning old history.

When the request explicitly requires files, the Agent first stores the final artifacts on a comment created by the current task, then passes `--deliver-task-attachments`. The adapter selects only attachments whose `source_task_id` equals the current `MULTICA_TASK_ID`, downloads them, validates metadata size and SHA-256, and calls the Slack Skill configured by `slackCliPath` through `files_upload --as user`. Each attachment ID has its own `attempting`/`sent` receipt, so reordering or adding files does not upload successful items again. Unknown results retain the upload stage and any returned file ID and never authorize re-upload. The exact root is checked before each upload, including retries after the body was sent; deletion after that check remains a race. A definite Slack Skill rejection marked `retry_safe: true` clears the intent so the same source can be retried after permissions or parameters are corrected. Limits are 20 files, 25 MiB per file, and 100 MiB total. Upload requires an approved User token with `files:write`; a pending request is a permission blocker, not a reason to switch identity.

If the POST result is unknown, a retry searches from five minutes before the local attempt time to allow for clock skew. A found delivery block advances to `sent`. An empty read returns `slack_delivery_unknown` and never repeats the POST automatically, because absence does not prove Slack failed to commit. Independently verify the original thread before clearing that state. Concurrent execution for the same source returns `reply_delivery_busy` immediately rather than waiting on a blocking lock. In addition to `chat:write`, `SLACK_USER_TOKEN` needs the history scope required by `conversations.replies`.

Only known, definite authentication, permission, validation, or destination rejections clear the send intent. Internal/fatal server errors, unknown results, non-429 HTTP errors, and malformed responses retain `attempting`; later invocations reconcile by marker before any resend.

When the adapter reads Multica (Issue, comments, runs, wakeups), a CLI failure, timeout or unparsable output is retried after 2 s and again after 5 s; three failures return `multica_read_failed`. These reads are idempotent, and Slack sends never go through this retry.

HTTP 429 or JSON `rate_limited`/`ratelimited` puts the send ledger in `rate_limited` with a persisted `retryAt` derived from `Retry-After`. The CLI reports `slack_rate_limited`, `retryable: true`, and `retry_after_seconds`. The caller waits before running the same source command again; no Slack call occurs during the cooldown, and a send becomes eligible after it expires. Missing or invalid Retry-After uses a 60-second cooldown. The CLI does not sleep or loop. A rate-limited readback preserves the original `accepted`/`attempting` state and only delays reconciliation.

Footer appearance is read from the private configuration on every send. `displayName` is the complete attribution label and may contain Unicode emoji or Slack shortcodes. A change applies to the next send without a Runtime restart or Relay redeploy; existing messages remain unchanged. Preserve every other routing and identity field.

```json
{
  "displayName": "🤖 Example"
}
```

The example shows only the appearance field. Preserve the remaining required fields in the real configuration.

## Final replies and private style configuration

Publish `multica-skills/multica-final-reply` and bind it to the target Agent. Set `FINAL_REPLY_CONFIG` to an owner-only private JSON file. Add the following optional fields alongside the existing adapter identity fields. Store personal prompts, favorite emojis, and workspace catalogs outside the repository or under ignored `.private/`; do not publish them with the public Skill.

```json
{
  "adapterPath": "/path/to/relay/scripts/slack-reply.py",
  "slackCliPath": "/path/to/slack-skill/scripts/slack.py",
  "styleGuide": "/path/to/private/communication/SKILL.md",
  "emojiGuide": "/path/to/private/emoji/favorites.md",
  "emojiCatalog": "/path/to/private/emoji/catalog.json",
  "compactShortChat": true,
  "icons": {"github": "🔗", "multica": "↗️"},
  "footerStats": ["time"],
  "defaultNotes": ["Thinking cap on", "Freshly thought"],
  "modelAliases": {"gemini-4-hydrogen-medium": "Gemini 4"},
  "showModelChannels": []
}
```

Retain `displayName`, `agentId`, `workspaceId`, `projectId`, `teamId`, and `serverUrl`. Icons may use verified workspace shortcodes. The footer always uses a 1–2 line Action Receipt layout (optional grouped PR/branch row above a single `displayName · duration · [model] · note · issue` row). `footerStats` defaults to `["time"]` (optionally add `model`, `tools`, `skills`). The Agent may pass a short plain-text `--note` tool-call receipt (up to 36 chars; newlines, mentions, and URLs rejected), falling back to `defaultNotes` when omitted (a string renders as-is; an array picks deterministically by run ID; independent of model display). To expose the real model name, map short labels in `modelAliases` and enable `"model"` in `footerStats` or list channels in `showModelChannels` (e.g. `["D0123456789"]` or `["all"]`). `compactShortChat` (defaults to `true`) omits duration and collapses the issue link to a clickable icon when there are no GitHub entries, `tools == 0`, and `duration_seconds < 25`. A generic reply style applies when no private style is configured; catalogs are searched on demand rather than loaded for every reply.

Optional `ownerMulticaUserId` is the owner's Multica user UUID (a comment's `author_id`). When set, a Multica comment the owner writes directly on a Relay Issue is a valid `--comment-id` source: the reply goes to the original Slack thread recorded in the Issue description and each comment is deduplicated on its own. Other authors, Agent comments, and non-Relay Issues still return `invalid_relay_source`; these comments have no start reaction, so `--clear-start-reaction` returns `not_applicable`.

Agent variables `FINAL_REPLY_APP_URL` and `FINAL_REPLY_WORKSPACE_SLUG` provide the Multica HTTPS web origin and workspace slug. Explicit `--app-url`, `--workspace-slug`, and `--issue-identifier` arguments take precedence; missing values use read-only discovery, and incomplete links are omitted. Isolated tasks should receive these values explicitly instead of relying on personal host CLI configuration.

`--run-context-file` carries the current Issue identifier/link alongside statistics. After checking Issue and current-run identity, the adapter appends the task link to the footer. `--github-context-file` uses `version: 1`, a `pullRequests` array, and an optional `branches` array (up to eight deduplicated entries total). PR entries carry `repository` (`owner/repo`), `number`, the matching full GitHub `url`, plus optional `branch` and optional `state` (`approved` → `✓`, `commented`/`changes_requested` → `💬`, `merged` → `⤴`, `closed` → `(closed)`, `draft` → `(draft)`, `open` for no suffix). Branch entries carry `repository` and `branch`. Same-repo PRs group onto one line (`repo #324✓ #333`) and standalone branches truncate to 24 chars, with equivalent fallback text. Valid current-run statistics replace the older envelope model display; attribution and the delivery marker remain.

Read back published Skill files and Agent bindings. Existing tasks may retain their startup copy; a new task proves loading. Configuration persistence, read-only dry-run, and real Slack delivery are separate validation stages.

## Cloudflare Workers

The Worker entry is `src/cloudflare.ts`, configured by `wrangler.jsonc`, with the same three `/api/` routes as the other platforms. It forwards the original Request and `env`, preserving Slack/QStash signature bytes, and does not acknowledge queue consumption early through `waitUntil`. `/api/health` checks endpoint availability, not external configuration.

Wrangler development and tests support Node.js 22.12+; Node.js 24 LTS is recommended and selected by `.nvmrc` and `.node-version`. Set `NODE_VERSION=24` in Cloudflare Workers Builds. Workers executes on workerd: this Node.js version controls build tools, not the Worker runtime. The configured compatibility date, `2026-09-08`, enables Node.js compatibility by default. Shared code explicitly imports `node:buffer` and reuses `node:crypto`. See [Cloudflare Node.js compatibility](https://developers.cloudflare.com/workers/runtime-apis/nodejs/).

1. Install dependencies, run `pnpm exec wrangler login` for the intended Cloudflare account, and set your Worker name in `wrangler.jsonc`.
2. Configure every required Relay variable listed above in the Worker's Variables and Secrets. Maintain ordinary IDs/URLs in Wrangler `vars` so later CLI deployments do not overwrite dashboard-only plain variables; tokens, PATs, and signing keys must use Secrets. Alternatively, enter credentials interactively with commands such as `pnpm exec wrangler secret put SLACK_SIGNING_SECRET`; never put values in command arguments or Git.
3. Set `RELAY_CONSUMER_URL` to the actual public endpoint, such as `https://<worker>.<subdomain>.workers.dev/api/queue/consume`. QStash must reach it directly without an interactive login, Cloudflare Access, or CAPTCHA.
4. For local development, put test values in the ignored `.dev.vars` file and run `pnpm dev:cf`. Local mode still calls configured external services, so use isolated test resources. Credential-free automated tests use fake bindings without live service calls.
5. Run `pnpm test`, `pnpm lint`, and `pnpm build:cf`. The last command builds and validates the deployment bundle without publishing.
6. After configuration, run `pnpm deploy:cf`; existing deployments use their verified production configuration. Pass `--keep-vars` when ordinary variables are managed through the dashboard; secrets remain in Cloudflare Secret Store. Configure the public Slack Events URL and perform the staged verification above. Domain changes require updating the consumer URL.

Private deployment records track the Git commit, Worker version, and actual traffic percentage separately. Wrangler `--tag` and `--message` can identify the build source. After publishing, use `deployments list --json` and `versions view <version-id> --json` to confirm the target version, runtime, bindings, and original domain. Health returns 200; Slack/QStash POSTs without valid signatures return 401 without starting a task. Real mention context and final replies still require independent acceptance.

Cloudflare retains QStash and Upstash Redis; it does not replace them with Cloudflare Queues, KV, or D1. The Python reply adapter and durable ledger stay on the private Multica Runtime. `wrangler.jsonc` enables Cloudflare Workers `observability` by default so redacted structured admission, context-cache, and routing logs are available under **Observability → Logs**. Account CPU and subrequest limits must accommodate context reads and recovery paths. Local tests and dry-run builds do not prove a live end-to-end deployment.

## Agent / Team routing

Existing MULTICA_AGENT_ID configurations retain their Agent scope. New configurations use MULTICA_ASSIGNEE_TYPE (agent or squad) and MULTICA_ASSIGNEE_ID; Teams require an explicit ID. A new Team uses squad:<ID> as its thread scope.

To preserve existing threads during an Agent-to-Team migration, set MULTICA_THREAD_SCOPE_ID to the old Agent ID after verifying the target issues. Set MULTICA_LEGACY_AGENT_ID to the same ID only while old Agent assignments must remain accepted. Remove the legacy allowance after migration; retain the thread scope and all Redis, marker and delivery records. Moving back from a Team to a single Agent keeps existing threads only when the scope already equals that Agent ID; set MULTICA_LEGACY_SQUAD_ID to the former Team ID and mirror it as `legacySquadId` in the adapter config. In single-Agent mode the Agent can @mention other Agents in Issue comments to delegate; their reply comments come back to it for the Slack reply, and cancellation also stops delegated runs on the Issue.

Cached mappings are revalidated against the current project, assignee and marker. Cancellation binds the current Issue/workspace run set, including multiple Team members; later runs are preserved and reported. Team reply snapshots have agentId=null and status=unavailable. Final model statistics come from the current run's actual Agent.

The designated reply adapter uses private assigneeType="squad" and assigneeId fields. Match threadScopeId and legacyAgentId during migration to preserve existing delivery identities. Existing single-Agent agentId configurations remain supported. Team members must share one FINAL_REPLY_CONFIG path and persistent ledger directory; per-host file locks do not deduplicate across separate machines or directories. Keep one designated delivery role.

## Author identity and silent cleanup

Ingress calls `users.info` for admitted mention authors. `user.is_bot` determines Bot identity; `bot_id`, `app_id`, and `bot_message` source metadata alone do not exclude a human using a User token. Lookup failure returns retryable 503 before queue publication. The lookup budget is 700 ms; admission shares a 2750 ms budget with the queue publish. Verify `users:read` on the selected identity before deploying.

For silent tasks, the private adapter configuration may include:

```json
{"startReaction":{"name":"eyes","userId":"U_OWNER","tokenEnv":"SLACK_USER_TOKEN"}}
```

Use real verified IDs and the original reaction actor. Invoke `scripts/slack-reply.py --config <config> --issue-id <issue> --clear-start-reaction`, adding this event's `--comment-id` for a follow-up. `--dry-run` reads without writing. The adapter resolves the source, authenticates the configured actor, removes only its configured emoji on the triggering message, and independently verifies absence. Missing configuration disables this operation. This cleanup does not subscribe to reaction events. See [trigger and authorization design](TRIGGER-AUTHORIZATION.md) for the proposed event workflow.

Messages matching the existing Relay reply block layout are ignored before author lookup, so a User-token reply that mentions its owner cannot start a reply loop.

## Native status and stop

Set `SLACK_STATUS_TOKEN` to the same Slack App's granular Bot token with `chat:write`. It is separate from reaction and final-reply identities. Subscribe to `agent_session_stopped`; the Bot must be a member of the target channel. `SLACK_CONTROL_USER_IDS` selects stop/cancel users; absent inherits mention targets, an empty value disables controls. Native stops bypass the mention sender allowlist, retain channel and global blocklists, and are checked again after queue delivery.

Relay sets `processing` before dispatching new work; duplicates do not reset it. The verified cancellation path sets `active` after stopping runs. Configure private adapter `sessionStatus` with `{"userId":"U_BOT","tokenEnv":"SLACK_BOT_TOKEN"}`. Final replies and silent cleanup attempt to clear status; another active run on the same Issue preserves processing. `--session-status processing|suspended|active` supports scheduled work and waiting for user input. Status errors report a presentation failure without replaying successful delivery. A crashed run may retain the indicator until explicit cleanup or Slack's timeout.

## Scheduled delivery

For a time wakeup, add `--wakeup-run` to the existing adapter command. The adapter reads `MULTICA_TASK_ID`, verifies the running task, its actual wakeup rule and original Relay source, and uses wakeup + run identity for the receipt. The original channel/thread remain fixed. Normal events retain their existing receipt keys. Duplicate sends in one run reuse its receipt; distinct runs are separate occurrences. Business-period deduplication remains the scheduled workflow's responsibility. Existing disabled rules remain disabled.
