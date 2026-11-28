# 配置说明

[English](CONFIGURATION_EN.md) | **简体中文**

Relay 与 Multica Agent Runtime 是两个独立的信任域。Relay 变量配置在 Cloudflare Workers；Agent Runtime 变量配置在执行目标 Multica Agent 的机器或 Pod。不要把一侧的完整环境变量复制到另一侧。

## Relay 部署环境

以下变量配置在部署平台中。凭据和 token 必须放入平台的 Secret Store。Slack ID 和服务 URL 属于普通配置，也可以作为 Secret 保存。

Slack ID 使用逗号分隔的大写标识符。`SLACK_TARGET_USER_IDS` 与 `SLACK_TARGET_SUBTEAM_IDS` 可以分别留空，但至少一项必须包含目标。blocklist 的优先级始终高于 allowlist。

| 变量 | 必填 | 取值与来源 |
| --- | --- | --- |
| `SLACK_SIGNING_SECRET` | 是 | Slack App → Basic Information → App Credentials → Signing Secret。 |
| `SLACK_TEAM_ID` | 是 | Slack Workspace ID，通常以 `T` 开头。 |
| `SLACK_TARGET_USER_IDS` | 条件必填 | 显式 mention 后会触发 Relay 的 User ID。 |
| `SLACK_TARGET_SUBTEAM_IDS` | 条件必填 | 显式 mention 后会触发 Relay 的 User Group ID。 |
| `SLACK_ALLOWED_CHANNEL_IDS` | 是 | 允许触发的 Channel ID，逗号分隔。只有确实允许所有频道时才填写 `all`；缺失或留空会拒绝启动。 |
| `SLACK_BLOCKED_CHANNEL_IDS` | 否 | 永不触发的 Channel ID；即使 allowlist 为 `all` 也优先阻止。 |
| `SLACK_ALLOWED_SENDER_IDS` | 否 | 允许触发的 User ID。缺失或留空等同 `all`；owner-only 部署应填写 owner 的准确 ID。 |
| `SLACK_BLOCKED_SENDER_IDS` | 否 | 永不允许触发的 User ID。 |
| `SLACK_BOT_TOKEN` | 条件必填 | 作者身份查询及 reaction 添加、查询和清理优先使用的 Bot 身份，需 users:read 和 reactions:read/write。 |
| `SLACK_USER_TOKEN` | 条件必填 | 未配置 Bot 时用于作者身份查询及 reaction 的 User 身份。 |
| `SLACK_CANCEL_KEYWORDS` | 否 | 逗号分隔的完整取消关键词，默认 cancel,取消。 |
| `SLACK_NEW_SESSION_KEYWORDS` | 否 | 逗号分隔的线程重开指令词，默认 `!new,!fresh,重开`（仅 `SLACK_CONTROL_USER_IDS` 可触发，在同一 Slack 线程切换到全新 Multica Issue）。 |
| `SLACK_WAKE_PATTERNS` | 否 | 逗号分隔的称呼唤醒词（如 `小 p,little perf`），大小写不敏感。 |
| `SLACK_IMPLICIT_THREAD_FOLLOWUP` | 否 | 设为 `true` 时开启活跃线程免 `@` 续聊：仅对已参与或运行中的线程生效，自动忽略频道广播、首词 `@其他成员` 及非自聊频道中部署者本人的无 `@` 回复，入场零表情；在 Slack 不回传本人 token 回复的 1v1 DM 中会自动从线程历史 `agent_reply` 恢复参与状态。 |
| `SLACK_IMPLICIT_THREAD_MAX_SILENT` | 否 | 免 `@` 续聊连续静默多少轮后自动冷却关闭（`0..20`，默认 `3`；`0` 表示不按静默次数冷却）。 |
| `SLACK_IMPLICIT_GROUP_HOT_WINDOW_SECONDS` | 否 | 非 1v1 DM 会话（群聊/多人私聊）的免 `@` 续聊热窗秒数（`0..86400`，默认 `0` 关闭）；距上次 Agent 回复超过该时长后退出免 `@` 跟踪，需重新 `@` 唤醒，1v1 DM 不受此限制。 |
| `SLACK_SELF_DM_CHANNEL_IDS` | 否 | 逗号分隔的 owner 自聊 DM 频道 ID（`D…`）；列入后控制人/部署者在自聊线程内无需 `@` 也能持续触发免 `@` 续聊。 |
| `SLACK_EDIT_MENTION_WAKE` | 否 | 默认 `true`；真人编辑旧消息补上目标 `@` 或唤醒词时触发一次（忽略单纯链接展开）。 |
| `SLACK_CONTEXT_TOKEN` | 是 | 带目标会话 history scopes 的 user token。consumer 用它读取有界 history/replies，并通过 `conversations.info` 与 `users.info` 解析会话画像和参与者姓名（需对应会话 `*:read` 与 `users:read`，结果在 Redis 缓存 24 小时；缺 `*:read` 时降级不阻塞）。可以与 reaction 使用同一个已授权 token，但必须显式配置。 |
| `SLACK_REACTION_NAME` | 是 | 不带冒号的 Slack emoji shortcode，例如 `eyes`。reaction 只确认 Relay 已持久化，不证明 Agent 已完成。 |
| `SLACK_QUEUED_REACTION_NAME` | 否 | 排队提示表情，例如 `hourglass_flowing_sand`。后续消息进来时，若 `MULTICA_QUEUE_AGENT_ID` 在同一 Issue 上有进行中的任务（Multica 对同一 Agent 同一 Issue 只跑一个任务），再加这个表情，含义是“收到了，还没回复”；Agent 回复或静默收尾时由 adapter 的 `queuedReaction` 配置移除，名字须与这里一致。 |
| `SLACK_STEER_PENDING_REACTION_NAME` | 否 | 运行中 Steer 插话（含启动窗口延迟补投）等待 Agent 读取时的表情，默认沿用 `SLACK_QUEUED_REACTION_NAME`。 |
| `SLACK_STEER_READ_REACTION_NAME` | 否 | 运行中 Steer 插话被 Agent 确认读取后替换成的表情，默认沿用 `SLACK_REACTION_NAME`。 |
| `SLACK_OFFLINE_REACTION_NAME` | 否 | 本机 Runtime 离线/休眠时的提示表情（如 `zzz`）；任务仍入队等待上线执行，adapter 可通过 `offlineReaction` 在完成后移除。 |
| `SLACK_RESET_REACTION_NAME` | 否 | 纯重开指令（如仅发送 `!new` 无正文）确认表情，默认 `sparkles`。 |
| `SLACK_DISPATCH_DELAY_SECONDS` | 否 | 普通任务发布到 QStash 的可选防抖延迟秒数（`0..15`，默认 `0`）。 |
| `SLACK_WATCHDOG_DELAY_SECONDS` | 否 | 失败/中断任务看门狗检查延迟秒数（`0..3600`，默认 `0` 关闭）；启用后若检测到运行以 `failed` 或 `cancelled` 结束且未回复，自动清理残留表情与状态。 |
| `SLACK_ALERT_CHANNEL_ID` | 否 | 单个 Slack 频道或 DM ID；配合 `SLACK_WATCHDOG_DELAY_SECONDS` 使用，在看门狗检测到 run 失败时发送告警消息。 |

Slack App Request URL 为 `https://<deployment-host>/api/slack/events`。只订阅目标频道类型需要的 message events；读取私有频道时必须把 App 安装到对应频道。

| 变量 | 必填 | 取值与来源 |
| --- | --- | --- |
| `MULTICA_API_BASE_URL` | 是 | 目标 Multica Server 的 HTTPS base URL，不含额外路径、query 或 fragment。 |
| `MULTICA_API_TOKEN` | 是 | 能访问目标 Workspace、Project 和 Agent 的专用 Multica PAT。 |
| `MULTICA_WORKSPACE_ID` | 是 | Relay Project 所属 Workspace 的 UUID。 |
| `MULTICA_PROJECT_ID` | 是 | Relay 创建 Issue 的专用 Project UUID。 |
| `MULTICA_AGENT_ID` | 条件必填 | 兼容单 Agent；type=agent 且未提供 ASSIGNEE_ID 时使用。 |
| `MULTICA_ASSIGNEE_TYPE` | 否 | agent（默认）或 squad（Team）。 |
| `MULTICA_ASSIGNEE_ID` | 条件必填 | 目标 Agent/Team UUID；squad 必填。 |
| `MULTICA_THREAD_SCOPE_ID` | 否 | 迁移已有线程时保留的旧 Agent ID。 |
| `MULTICA_LEGACY_AGENT_ID` | 否 | 过渡期旧 Agent 允许值；仅 squad 且等于 THREAD_SCOPE_ID 时有效。 |
| `MULTICA_LEGACY_SQUAD_ID` | 否 | 从 Team 改回单 Agent 时的旧 Team 允许值；仅 agent 且 THREAD_SCOPE_ID 等于该 Agent 时有效。 |
| `MULTICA_QUEUE_AGENT_ID` | 否 | 判断排队时看哪个 Agent 的进行中任务。单 Agent 默认就是它；squad 填 Leader 的 Agent ID，不填则不加排队提示。 |

Relay 调用普通 Issue 和 Comment API，不需要 Multica Autopilot 或 webhook URL。

| 变量 | 必填 | 取值与来源 |
| --- | --- | --- |
| `KV_REST_API_URL` | 是 | Relay 专用 Upstash Redis 的 HTTPS REST URL。 |
| `KV_REST_API_TOKEN` | 是 | 同一个 Redis 数据库的 REST token。 |
| `QSTASH_URL` | 否 | QStash API base URL，默认 `https://qstash.upstash.io`。 |
| `QSTASH_TOKEN` | 是 | QStash publish token。 |
| `QSTASH_CURRENT_SIGNING_KEY` | 是 | 验证当前 QStash 投递的 signing key。 |
| `QSTASH_NEXT_SIGNING_KEY` | 是 | key rotation 期间用于验证下一把 key。 |
| `RELAY_CONSUMER_URL` | 是 | 准确的公开 URL：`https://<deployment-host>/api/queue/consume`，必须与 QStash 验签使用的 URL 完全一致。 |

Redis 必须由该 Relay 独占，用于保存线程映射、锁和写入确认状态。QStash 保存排队的 Slack payload，并重试失败的 consumer；其访问控制与保留时间应按 Slack 消息内容的敏感程度配置。

Redis 在 `ThreadState` 中缓存 `lastDeliveredTs` 增量游标，并将频道画像（`relay:dir:v1:ch:*`）、用户姓名（`relay:dir:v1:user:*`）与准备好的冻结 envelope（`:envelope`）各缓存 24 小时；缓存不含附件二进制内容、private URL 或个人邮箱。只有 Multica 写入确认后才推进 `lastDeliveredTs`；缓存过期或乱序投递时从 scoped Issue/comments 恢复已交付边界。重试复用冻结 envelope，旧 Issue/comment 不回写。Multica 的保留策略与 Redis TTL 独立。

上下文窗口和展示版本（`schemaVersion: 7`）由代码固定，不新增环境变量：线程内首次触发只读当前线程（根消息 + 最多 20 条回复），会话根消息触发最多补读前 10 分钟内紧邻的 5 条根消息（不展开旁支子线程），同线程后续追问只传 `(lastDeliveredTs, messageTs)` 之间的本线程增量回复（最多 30 条）；跨频道消息链接、超长早先历史与附件原文件交由 Agent 绑定的 Slack Skill 按需主动拉取。升级不需要迁移 Redis 或修改 Agent 配置，旧 `v1..v6` Issue/comment 可直接恢复游标。具体边界见 [上下文合同](CONTEXT-ASSEMBLY-DESIGN.md)。

Relay 在发布到 QStash 前，把每个 Slack file object 投影为 `id`、`name`、`mime`、`size` 和 `contentStatus`。下载内容、private URL、thumbnail、shares 和凭据不会进入队列 payload。暂时性或结果不明的失败返回 503 交给 QStash 有限重试；无效队列 payload、损坏的持久状态、scope 违反、无法消除的映射歧义和确定性体积超限返回 `rejected` 与 `retryable: false`。必需线程区间的明确权限失败、根缺失或分页预算耗尽拒绝启动；根触发时的紧邻消息读取失败或目录元数据查询失败则 fail-open 降级，不阻塞建单。

## 运行中 Steer 插话与免 `@` 续聊

- **Live Steer 与启动窗口延迟补投（Deferred Steer）**：同一线程已有活动 run 时，后续消息优先尝试写入 Steer 插话并跟踪送达回执；若前一条任务刚入队尚未进入可 Steer 的 `running` 状态（启动窗口），Relay 不会过早把插话落成普通排队评论，而是通过 QStash 按退避序列（`5s, 10s, 15s, 15s, 15s, 15s`，最多 6 次）延迟重试并保留 `SLACK_STEER_PENDING_REACTION_NAME`，待 run 就绪后直接 Steer 注入，超时仍未就绪再回退到普通排队评论。
- **免 `@` 续聊与参与度恢复**：开启 `SLACK_IMPLICIT_THREAD_FOLLOWUP=true` 后，入口先拦截频道广播、首词 `@他人` 以及非 `SLACK_SELF_DM_CHANNEL_IDS` 中的控制人无 `@` 回复；consumer 核对线程是否存在活动 run 或 `lastSeenReplyTs`。若缓存缺失、已达静默上限或群聊超出热窗，会自动探测原线程历史中的 `agent_reply` 块（过滤掉 `epochStartedTs` 之前的旧会话记录）来恢复参与状态，兼容 Slack 在 1v1 DM 中不回传本人 user-token 回复事件的行为。

## 取消与 reaction 身份

在原任务 thread 发送目标 mention 加完整的 `cancel` 或 `取消` 可停止关联任务。`SLACK_CANCEL_KEYWORDS` 的非空列表替换默认词；只有 `SLACK_TARGET_USER_IDS` 中的发送者可取消，用户组 mention 不授予取消权，入队与消费时都复核准入。取消不创建新的 Agent 任务，也不读取上下文树。

取消意图、run ID 集合和清理进度与原线程映射一起保存在 Redis；重试只处理原 run 集合。取消期间收到的普通消息被忽略；结束后新 mention 可继续原 Issue。回读 run 终态后仅清理所选身份自己的 reaction，其他人的表情保留。`cancelled` 证明 Multica 状态及中断请求，不是独立的 daemon 停止确认，也不会撤销已完成的外部写入。

作者身份查询及 reaction 添加、查询和清理统一使用非空 `SLACK_BOT_TOKEN`，未配置时使用 `SLACK_USER_TOKEN`。所选身份需要 `users:read`、`reactions:read`、`reactions:write` 和目标频道访问权；调用失败不会换身份。上下文仍用 `SLACK_CONTEXT_TOKEN`，Agent 最终回复仍使用 Runtime 自己的 user token。

旧 `SLACK_REACTION_TOKEN` / `SLACK_REACTION_READ_TOKEN` 不再读取。升级前将现有凭据按原身份配置到新变量，确认后再切换代码；旧变量可保留给旧部署回滚使用。若从 User 切到 Bot，历史 User reaction 保留。回滚取消功能前应先处理队列内 `operation=cancel` 的消息，避免旧消费者将其当普通请求。QStash 重试耗尽时保留 DLQ 责任，不删除 Redis 状态来强行重发。

## Multica Agent Runtime

Relay 不读取以下变量。只有 Agent Instructions 或本地 Slack Skill 需要时，才在 Runtime 或 Agent 环境中配置。

| 变量 | 用途 |
| --- | --- |
| `RELAY_OWNER_SLACK_USER_ID` | 授权判断使用的 owner ID。必须来自已验证 Slack event author，不能使用 display name。 |
| `RELAY_SKILL_ROOT` | 已批准本地 Skill 目录的绝对路径。该路径与机器绑定，不属于本仓库。 |
| `SLACK_SKILL_ALLOWED_CHANNELS` | Slack Skill 读写时执行的 Channel allowlist，应与 Relay policy 保持一致。 |
| `SLACK_USER_TOKEN` | Agent Slack Skill 和本地 reply adapter 使用的 owner user token。 |
| `SLACK_TOKEN` | Slack Skill 需要时使用的兼容变量，必须显式指向预期的 owner identity。 |
| `SLACK_BOT_TOKEN` | 回复必须使用 owner identity 时留空，否则 Slack Skill 可能优先选择 Bot token。 |

Agent 不需要单独的 `RELAY_ALLOWED_CHANNEL_ID`。Relay 会在入队前校验 Team、channel、sender 和 mention policy，并在消费时再次校验。`SLACK_SKILL_ALLOWED_CHANNELS` 只约束经过 Slack Skill 的调用。本地 reply adapter 是独立路径：它从指定 Multica Project 的来源 Issue/comment 读取目标，并使用 `SLACK_USER_TOKEN` 直接发送。

## 配置真源与生效方式

| 配置面 | 责任真源 | 如何生效 |
| --- | --- | --- |
| Relay 准入、队列和持久化 | 上述部署环境变量 | 使用更新后的环境重新部署已测试 commit，再回读 health 与 policy 行为。 |
| 回复显示名和固定路由身份 | 传给 `scripts/slack-reply.py` 的私有 Runtime JSON | adapter 每次执行都会读取；新的 `displayName` 从下一次发送起生效。 |
| Agent 人格和操作指令 | Multica Agent Instructions | 可以用本地私有 prompt 维护候选，但必须通过 `multica agent update --instructions` 显式同步，并回读同一个 Agent ID。只修改本地 prompt 文件不会影响 Runtime。 |
| Slack 等本地工具 | 私有 Runtime Skills 与环境变量 | 更新 Runtime binding/configuration，并回读已绑定 Skill 和环境。本仓库不会自动加载这些文件。 |

## 部署验收

1. 运行 `pnpm install --frozen-lockfile`、`pnpm test` 和 `pnpm lint`。
2. 部署与测试一致的 immutable commit。
3. 确认生产域名上的 `/api/health` 正常响应。
4. 确认 Slack Request URL 验证通过。
5. 发送一条已授权 Slack event，分别核验 QStash 接收、Multica Issue 创建、reaction author、Agent 执行和最终 Slack thread 回复。
6. 验证 blocked channel 与 blocked sender 不会产生 QStash 或 Multica 副作用。

HTTP 200、确认 reaction、Issue 创建或部署完成都只能证明对应阶段，不能单独证明整条 Agent 回复链路成功。

## 可选模型 footer

consumer 在准备消息时使用现有 Multica PAT 读取一次目标 Agent 配置，deadline 为两秒，并校验身份，不需要新增凭据。model 不可用、继承或为空时记为 `null`，footer 省略 model 部分；reply adapter 始终追加配置的自动化身份。footer 表示配置快照，不代表该次 run 实际使用的 model 或计费 tier，也不会修改 Agent model 设置。冻结快照和 text/Block Kit 渲染合同见 [Slack 上下文组装](CONTEXT-ASSEMBLY-DESIGN.md)。

配置快照 GET 使用 `redirect: manual`；workerd 不支持 `redirect: error`。3xx 仍按不可用处理，不跟随跳转。私有 adapter JSON 的 `styleGuide` 与 Runtime `SKILLS.md` 索引应指向同一个实际可读的文件，更新后核对路径和该 Skill 的相对参考文件，不能仅检查 JSON 保存成功。

## 本地 reply adapter

附件发现读取完整评论树（含回复和已解决线程），再按当前 `source_task_id` 过滤；不能使用 `--roots-only`，否则 follow-up 回复中的附件会漏掉。更新 token 后同时核对实际登录 shell 的环境：`.zshenv` 中的旧导出值会覆盖 Runtime 注入的新值，仅更新 Skill `.env` 不足以证明生效。

运行 `python3 scripts/slack-reply.py --help` 查看 CLI。把 adapter 绑定到私有 Runtime Skill，并提供包含 `displayName`、单 Agent 的 `agentId` 或 Team 的 `assigneeType`/`assigneeId`、`workspaceId`、`projectId`、`teamId` 和 `serverUrl` 的私有 JSON。该配置不包含 token；adapter 沿用 Runtime 已有的 Multica CLI 认证与 `SLACK_USER_TOKEN`。Agent 通过 `--text-file` 提供正文；路由和 model metadata 从来源 Issue/comment 回读。adapter 用 Slack section blocks 发送正文，再追加 attribution context block，格式不依赖模型正文或 persona instructions。首次发送前会通过 `conversations.replies` 确认精确根消息仍存在，避免 Slack 将无效 thread 降级为频道或 DM 根消息。

绑定 `multica-skills/multica-final-reply` 后，Agent 在发送前用其中的只读脚本生成当前 run context，并按业务证据选择相关 PR。adapter 通过可选的 `--run-context-file` 和 `--github-context-file` 校验 Issue 归属、统计来源以及 GitHub repository/branch/PR URL 的一致性，再追加运行统计和 GitHub 关联行；没有可核验成果时省略对应行。Agent 不直接控制路由、delivery marker 或重试。

推荐 Agent 只用 `--current-run`：adapter 用 `MULTICA_TASK_ID` 回读当前 running run，从中取触发评论；若是时间 wakeup（`cron`/`every`/`at`），按 `--wakeup-run` 处理；未传 `--run-context-file` 时自动运行同一 release 中的 `run_context.py` 采集统计，失败则省略统计行。手填的 `--comment-id` 必须与 run 的触发评论一致，`--current-run` 不能与 `--wakeup-run` 同用。下文的 `--comment-id`、`--wakeup-run`、`--run-context-file` 仍保留，供调试和兼容使用。

adapter 根据来源 Issue/comment 生成稳定 delivery block ID，并在配置 JSON 旁的 `.slack-reply-state/` 保存私有 delivery ledger。该目录已被 Git 忽略，目录和原子 JSON 使用 owner-only 权限；文件和父目录状态都在 POST 前完成 `fsync`。正文状态依次为 `attempting`、`accepted`、`sent`：Slack 返回的 message timestamp 将发送后验证收窄到新回复，只有 thread readback 成功才进入 `sent`。后续 Runtime 重试直接返回已持久化结果，不扫描旧线程历史。

请求明确要求文件时，Agent 先用本轮 task 的 Multica 评论保存最终附件，再给 adapter 增加 `--deliver-task-attachments`。adapter 只选择 `source_task_id` 等于当前 `MULTICA_TASK_ID` 的附件，下载后核对 size 与 SHA-256，并通过配置的 `slackCliPath` 调用 Slack Skill `files_upload --as user`。每个 attachment ID 使用独立 `attempting/sent` receipt，列表顺序变化或新增附件不重传成功项；未知结果保留上传阶段和已取得的 file ID，不自动重复上传。每个附件上传前重新核对精确根消息，包括正文已送达后的重试；检查后根消息仍可能被删除。Slack Skill 明确标记 `retry_safe: true` 的确定拒绝会清理 intent，修正权限或参数后可再次执行。限制为 20 个文件、单文件 25 MiB、总计 100 MiB。文件上传需要 User token 已获批的 `files:write`；申请待审批时报告权限阻塞，不切换身份。

如果 POST 结果未知，重试从本机尝试时间前五分钟开始查找，以容纳 clock skew。找到 delivery block 后进入 `sent`；未找到则返回 `slack_delivery_unknown`，绝不自动重复 POST，因为“查询为空”不能证明 Slack 没有提交。清理这条状态前必须在原线程独立核对。同一来源的并发执行无法取得本机锁时立即返回 `reply_delivery_busy`，不会阻塞等待。`SLACK_USER_TOKEN` 除 `chat:write` 外，还需要 `conversations.replies` 对应的 history scope。

发送错误只对已知明确的鉴权、权限、参数或目标拒绝清理 intent。`internal_error`、`fatal_error`、其他服务端/未知错误、非 429 HTTP 错误和损坏响应保留 `attempting`，下一次先回读，不能盲目再次 POST。

adapter 读取 Multica（Issue、评论、run、wakeup）时，CLI 失败、超时或输出无法解析会在 2 秒和 5 秒后各重试一次，三次都失败返回 `multica_read_failed`。这些都是只读请求，Slack 发送不经过这条重试。

HTTP 429 或 JSON `rate_limited`/`ratelimited` 使发送 ledger 进入 `rate_limited`，并保存 `Retry-After` 对应的 `retryAt`。CLI 返回 `slack_rate_limited`、`retryable: true` 和 `retry_after_seconds`；调用方等待后重新执行同一发送命令，等待期内不调用 Slack，到期后允许再次发送。缺失或无效的 Retry-After 使用 60 秒冷却，CLI 不自行睡眠或循环。回读时遇到限流只延后回读，不改变原 `accepted`/`attempting` 状态。

footer appearance 每次发送时都从私有配置读取。`displayName` 是完整 attribution label，可以包含 Unicode emoji 或 Slack shortcode。修改后从下一次发送生效，无需重启 Runtime 或重新部署 Relay；已有消息不会改变。修改时必须保留其他路由和身份字段。

```json
{
  "displayName": "🤖 Example"
}
```

以上示例只展示 appearance 字段；真实配置必须保留其余必填字段。

## 最终回复与私有风格配置

将 `multica-skills/multica-final-reply` 发布并绑定到目标 Agent。`FINAL_REPLY_CONFIG` 指向 owner-only 的私有 JSON；与已有 adapter 的必填字段一起保存下列可选配置。个人 Prompt、表情选择和 workspace 表情目录放在仓库外或已忽略的 `.private/` 中，不发布到公开 Skill。

```json
{
  "adapterPath": "/path/to/relay/scripts/slack-reply.py",
  "slackCliPath": "/path/to/slack-skill/scripts/slack.py",
  "styleGuide": "/path/to/private/communication/SKILL.md",
  "emojiGuide": "/path/to/private/emoji/favorites.md",
  "emojiCatalog": "/path/to/private/emoji/catalog.json",
  "footerLayout": "inline",
  "compactShortChat": true,
  "icons": {"time": "⏱️", "model": "🤖", "tools": "🔧", "skills": "🪄", "github": "🔗", "multica": "↗️"},
  "footerStats": ["time"],
  "defaultNotes": ["脑子在线", "现想的"],
  "modelAliases": {"gemini-4-hydrogen-medium": "Gemini 4"},
  "showModelChannels": []
}
```

这些是附加字段，保留原 JSON 的 `displayName`、`agentId`、`workspaceId`、`projectId`、`teamId`、`serverUrl`。图标可使用当前 workspace 已确认存在的 shortcode。`footerLayout` 支持 `stacked`（默认，三段分行）和 `inline`（动作收据单行底栏 + 上方同仓归并 PR 行，共 1–2 行）。`footerStats` 列出要显示的统计项（可选 `time`、`model`、`tools`、`skills`，默认四项全显示）；例如仅填 `["time"]` 时只统计耗时，不展示模型、tools 和 skills。回复时 Agent 可通过 `--note` 传入一句简短纯文本工具动作收据（≤ 36 字符，过滤换行、mention 和 URL），未传时回退到 `defaultNotes`（填字符串固定显示，填数组按 run ID 稳定选一条；与是否展示模型完全解耦，旧字段 `modelLabel` 仍向后兼容）。如需露出真实模型简称，可配置 `modelAliases` 并在 `footerStats` 中启用 `"model"` 或通过 `showModelChannels` 指定频道（如 `["D0123456789"]` 或 `["all"]`）；`compactShortChat`（`inline` 模式默认 `true`）在无 PR/分支、0 工具调用且耗时 `< 25s` 时省略耗时并把工单链接收成图标。未指定个人风格时使用通用回复风格；表情库不全量进入每次模型输入。

可选的 `ownerMulticaUserId` 填 owner 的 Multica user UUID（评论的 `author_id`）。配置后，owner 在 Relay Issue 上直接写的 Multica 评论可以作为 `--comment-id` 来源：回复发到 Issue 描述记录的原 Slack 线程，每条评论单独去重。其他作者、Agent 评论和非 Relay Issue 仍返回 `invalid_relay_source`；这类评论没有启动表情，`--clear-start-reaction` 返回 `not_applicable`。

Agent 环境的 `FINAL_REPLY_APP_URL` 为 Multica 网页 HTTPS 根地址，`FINAL_REPLY_WORKSPACE_SLUG` 为工作区 slug。采集器支持等价的 `--app-url`、`--workspace-slug` 及 `--issue-identifier` 显式参数，优先于环境；未提供时只读补查，缺失则省略链接。隔离运行应显式配置环境值，不依赖宿主个人 CLI 配置。

`--run-context-file` 除统计外携带当前任务的编号与链接；adapter 核对 Issue 和当前 run 后在底栏末尾渲染任务入口。`--github-context-file` 使用 `version: 1`、`pullRequests` 数组及可选 `branches` 数组；PR 项包含 `repository`（owner/repo）、`number`、对应完整 GitHub `url`，以及可选 `branch` 和可选状态 `state`（`approved` → `✓`、`commented`/`changes_requested` → `💬`、`merged` → `⤴`、`closed` → `(closed)`、`draft` → `(draft)`、`open` 无后缀）；分支项包含 `repository` 与 `branch`，合计最多八项。`inline` 模式下同仓 PR 归并在同一行（`repo #324✓ #333`），独立分支截断至 24 字符；`stacked` 模式下每项单独一个 context block，fallback 保留同样信息。有效本轮统计不再叠加旧 envelope 的模型行，attribution 和 delivery marker 仍保留。

发布后回读 Skill 全部文件及 Agent 绑定；已有任务可能继续使用其启动时复制的旧 Skill，新任务才能证明加载。配置保存、只读 dry-run 和真实 Slack 发送分别验收。

## Cloudflare Workers

Worker 入口为 `src/cloudflare.ts`，配置为 `wrangler.jsonc`，提供与其他平台相同的三个 `/api/` 路由。它直接传递原始 Request 和 `env`，保留 Slack/QStash 签名字节，不使用后台 `waitUntil` 提前确认队列消费。`/api/health` 只确认入口可达，不检查外部配置。

Wrangler 本地开发和测试支持 Node.js 22.12+，推荐 Node.js 24 LTS；`.nvmrc` 和 `.node-version` 默认使用 24。Cloudflare Workers Builds 的 `NODE_VERSION` 设置为 `24`。Workers 执行环境是 workerd，Node.js 版本只控制构建工具，不改变 Worker 运行时。配置的 compatibility date 为 `2026-09-08`，默认启用 Node.js compatibility；共享代码显式导入 `node:buffer`，复用 `node:crypto`。参见 [Cloudflare Node.js compatibility](https://developers.cloudflare.com/workers/runtime-apis/nodejs/)。

1. 安装依赖后，运行 `pnpm exec wrangler login` 连接预期 Cloudflare 账号；将 `wrangler.jsonc` 中 `name` 改为自己的 Worker 名称。
2. 根据本文件 Relay 变量表，在 Cloudflare Worker 的 Variables and Secrets 中配置全部必填值。普通 ID/URL 在 Wrangler `vars` 中维护，避免后续 CLI 部署覆盖仅存在于控制台的普通变量；token、PAT 和 signing key 使用 Secret。也可通过 `pnpm exec wrangler secret put SLACK_SIGNING_SECRET` 交互输入，其他凭据同理，不要把值放在命令参数或 Git 中。
3. `RELAY_CONSUMER_URL` 填写实际公开地址，例如 `https://<worker>.<subdomain>.workers.dev/api/queue/consume`。QStash 必须能直接访问该地址，不能被交互登录、Cloudflare Access 或验证码拦截。
4. 本地开发可以将测试环境值写入已忽略的 `.dev.vars`，再运行 `pnpm dev:cf`。本地模式仍会调用所配置的外部服务，必须使用独立测试资源；无需凭据的自动测试使用虚构绑定且不调用 live 服务。
5. 运行 `pnpm test`、`pnpm lint` 和 `pnpm build:cf`。最后一项仅构建并验证部署包，不发布。
6. 配置完成后运行 `pnpm deploy:cf`；已有部署使用经过核对的生产配置。若普通变量由控制台管理，部署时带 `--keep-vars` 保留它们；Secret 继续留在 Cloudflare Secret Store。在 Slack 中设置公开 Events URL，再按上方部署验收逐阶段验证。生产域名变更必须同步 consumer URL。

发布记录将 Git commit、Worker version 和实际流量比例分别保存到私有部署记录；可用 Wrangler 的 `--tag`、`--message` 标识构建来源。发布后通过 `deployments list --json`、`versions view <version-id> --json` 回读目标版本，并核对 runtime、绑定与原域名。`/api/health` 应返回 200；缺少有效签名的 Slack/QStash POST 应返回 401，且不触发任务。真实 mention 的上下文和最终回复仍需独立验收。

Cloudflare 沿用现有 QStash 和 Upstash Redis，不使用 Cloudflare Queues、KV 或 D1。Python reply adapter 和持久 ledger 继续运行在私有 Multica Runtime。`wrangler.jsonc` 默认开启 `observability.enabled = true`，线上准入、上下文读取与路由日志（仅摘要与稳定错误码，不含正文和凭据）可在 Cloudflare 控制台的 **Observability → Logs** 查看。账号的 CPU 和 subrequest 限制仍须适配上下文读取与恢复路径；本地测试和 dry-run 不代表线上完整链路验收。

## Agent / Team 路由

单 Agent 旧配置继续使用 MULTICA_AGENT_ID，默认 scope 不变。新配置使用 MULTICA_ASSIGNEE_TYPE=agent|squad 和 MULTICA_ASSIGNEE_ID；squad 必须显式提供 Team ID。新 Team 的线程 scope 为 squad:<ID>。

从 Agent 切换 Team 并继续既有线程时，先核对任务归属与原线程，再把 MULTICA_THREAD_SCOPE_ID 固定为旧 Agent ID。过渡期仍有旧 Agent 任务时，显式设置 MULTICA_LEGACY_AGENT_ID 为同一旧 ID；只接受原项目中的该 Agent 或当前 Team。全部迁移结束后移除 LEGACY 字段，THREAD_SCOPE_ID 保持稳定，保留既有 Redis、marker 和 ledger。从 Team 改回单 Agent 时，scope 本来就是该 Agent ID 才能续用原线程；设置 MULTICA_LEGACY_SQUAD_ID 为旧 Team ID，adapter 配置同步 `legacySquadId`。单 Agent 模式下，Agent 可以在 Issue 评论里 @ 其他 Agent 派活，对方评论交回后由该 Agent 回复 Slack；取消会一起停掉 Issue 上被派单 Agent 的运行。

每次使用缓存映射前回读当前 Issue 的项目、assignee 和 marker。取消只绑定该 Issue、该工作区的活动 run；Team 内多个 Agent 的运行可一起取消，结果不明重试沿原 run ID 集合，新出现的 run 保留并报告。Team 快照 agentId=null、status=unavailable，最终统计来自本次实际 run。

唯一交付角色的私有 adapter JSON 使用 assigneeType="squad"、assigneeId="<Team ID>"。成员把结果写成评论交回 Leader 时，Leader 本轮由该评论触发：adapter 接受同一 Team 的 Agent 评论作为来源，回复该评论线程最初的 Relay 消息，没有时回复 Issue 的首次请求；每条交接评论单独去重。迁移时同步 threadScopeId="<旧Agent ID>" 和必要的 legacyAgentId，保持旧回复的 delivery identity。旧 agentId 配置在单 Agent 模式继续兼容；Team 的 agentId 不作为成员之间的 ledger 隔离键。所有交付角色共享同一 FINAL_REPLY_CONFIG 路径及持久目录；不同机器/配置目录的文件锁不构成全局去重。

此配置改变任务路由，实际上线时核对目标 Team 的 Leader、工程接续和唯一回复责任；Relay 部署、Agent 配置和真实线程验收分别记录。

## 作者身份与静默清理

mention 通过准入策略后，入口调用 `users.info`，以 `user.is_bot` 判断作者。真人使用 User token 发言时附带的 `bot_id`、`app_id` 或 `bot_message` 元数据不再单独导致拒绝。查询失败在入队前返回可重试 503；身份查询预算 700 ms，入站与队列发布共享 2750 ms 时间预算。部署前核对所选身份具有 `users:read`。

静默任务的私有 adapter JSON 可配置：

```json
{"startReaction":{"name":"eyes","userId":"U_OWNER","tokenEnv":"SLACK_USER_TOKEN"}}
```

使用真实核验的 ID 和原添加身份。执行 `scripts/slack-reply.py --config <配置> --issue-id <Issue> --clear-start-reaction`，后续请求附本轮 `--comment-id`；`--dry-run` 只读。adapter 回读来源、认证指定身份，只移除当前触发消息上该身份的指定表情，并独立回读确认。配置缺失时保持停用。此功能只负责清理，reaction 触发的拟议方案见 [触发与授权设计](TRIGGER-AUTHORIZATION.md)。

入口在作者查询前忽略符合本仓确定性回复布局的 Relay 消息，避免 User token 回复中 mention 本人时再次启动任务。

## 原生运行状态与停止

`SLACK_STATUS_TOKEN` 使用同一 Slack App 的 granular Bot token，需要 `chat:write`；它与 reaction、最终正文的身份分开。订阅 `agent_session_stopped`，并确保 Bot 已加入目标频道。`SLACK_CONTROL_USER_IDS` 指定取消控制人；未配置时沿用 mention target，空值关闭控制入口。原生停止独立于 mention sender allowlist，继续遵守频道策略和全局 blocklist，队列消费时再次校验。

Relay 在新任务投递前设置 processing，重复事件保持当前状态；核验取消完成后设置 active。私有 adapter 配置 `sessionStatus: {"userId":"U_BOT","tokenEnv":"SLACK_BOT_TOKEN"}` 后，最终回复及静默清理尝试结束状态，同一 Issue 有其他活动 run 时保留 processing。`--session-status processing|suspended|active` 支持定时任务和等待用户决定。状态 API 失败只报告展示缺口，保持已有交付回执；硬中断的 run 可能留下状态，需显式清理或等待 Slack 超时。

## 定时交付

时间 wakeup 使用原 adapter 命令并加 `--wakeup-run`。adapter 从 `MULTICA_TASK_ID` 核对真实 running run、实际规则及原 Relay 来源，以 wakeup + run 作为独立交付标识；原频道和 thread 保持固定。普通事件沿用现有 ledger key。同一次 run 重试复用回执，新 run 是新交付；业务周期去重仍由工作流按实际回执维护。既有禁用规则保持禁用。
