# Slack → Multica Relay

[English](README_EN.md) | **简体中文**

一个面向可靠交付的 Slack → Multica 桥接服务：接收经过签名验证的 Slack mention，经 QStash 持久化后，将每个 Slack thread 映射为一个 Multica Issue，并把后续消息作为 comment 送入同一个 Agent 工作流。

## 为什么需要它

直接把 Slack event 转成 Agent 任务，很容易混淆“Slack 已确认”“任务已持久化”“Agent 已完成”和“回复已送达”。本项目把这些阶段拆开，并分别处理准入、重试、上下文、幂等与最终回复：

- Slack 只有在 QStash 接受事件后才收到成功响应；
- queue consumer 再次执行相同准入策略；
- Redis 保存线程映射、事件快照和 Multica 写入状态；
- Multica Issue/comment 使用稳定 marker 恢复结果不明的写入；
- 本地 reply adapter 使用持久 delivery ledger，避免结果不明时重复发送 Slack 消息。

## 核心能力

- **严格准入**：校验 Slack 签名与时间戳，并支持 Team、mention target、channel、sender 的 allowlist/blocklist。
- **持久化接收**：使用 QStash 解耦 Slack 的短响应窗口与后续上下文读取、Multica 写入。
- **Thread → Issue 路由**：同一 Slack thread 首次创建 Issue，后续消息追加 comment；支持运行中 Steer 插话（含启动窗口延迟补投 Deferred Steer）、排队折叠、`!new` 原线程重开新会话与 Watchdog 失败清理告警。
- **自然唤醒与免 `@` 续聊**：支持称呼唤醒词（`SLACK_WAKE_PATTERNS`）、编辑旧消息补 `@` 唤醒，以及可选的活跃线程免 `@` 续聊（`SLACK_IMPLICIT_THREAD_FOLLOWUP`，含自聊 DM 豁免、群聊热窗与历史 `agent_reply` 参与度自恢复）。
- **场景化轻量上下文（v7）**：通过 24h Redis 缓存补齐频道名、会话类型（`im`/`mpim`/`private`/`public`）、人数、发送者及正文 `<@U...>` 姓名与可读时间；根消息首次触发附前 10 分钟最多 5 条紧邻主消息，后续追问仅带本线程新增回复，跨频道链接与长历史交由本机 `moe-slack` 按需主动拉取。
- **明确的缺失边界**：可选背景缺失显式标记；必需对话读取不完整或放不下时拒绝启动，不静默裁剪。
- **隐私最小化**：Slack file object 在进入 QStash 前完成字段投影；private URL、thumbnail、shares、下载内容和凭据不会进入队列 payload。
- **确定性 footer**：显示名、耗时、工具动作收据（`--note` / `defaultNotes` 兜底）、同仓归并 PR 状态与可选模型名由 adapter 代码生成，不依赖模型手写。
- **原线程取消**：目标用户可通过 mention + cancel/取消停止关联 run，持久化取消与 reaction 清理进度。
- **最终回复资料**：并行 Skill 统计、Multica 任务入口和 GitHub PR/分支关联；个人风格与表情由私有配置提供。
- **最终发送去重**：每个来源 Issue/comment 对应稳定 delivery block ID；本地 ledger 记录 `attempting → accepted → sent`。
- **Cloudflare Workers 单栈入口**：由 Cloudflare Workers 承载 `/api/slack/events`、`/api/queue/consume` 与 `/api/health`，默认开启 Workers Observability 结构化日志。

## 工作流程

```text
Slack mention
  │
  ├─ 签名、时间戳与准入校验
  ▼
QStash
  │  持久化、按 thread 串行、有限重试
  ▼
Queue consumer
  ├─ 再次校验准入策略
  ├─ 取消指令：固定目标 run、回读终态、清理自有 reaction
  ├─ 使用 Redis 和 marker 恢复线程、事件及已交付 mention 边界
  ├─ 普通请求：完整同线程区间、首次附近背景及明确链接
  └─ 创建 Multica Issue 或追加 comment
       │
       ▼
Configured Multica Agent
       │
       └─ 本地 scripts/slack-reply.py
            ├─ 回读来源 envelope
            ├─ 生成正文 blocks 与 footer
            ├─ 持久化 delivery ledger
            └─ 回复原 Slack thread
```

Relay 部署环境和 Agent Runtime 是两个独立的信任域。Cloudflare Workers 负责入口、队列消费和 Multica 路由；私有 Agent Instructions、Skills、Slack user token 与 reply adapter 配置保存在执行 Agent 的 Runtime。

## 上下文模型

每条新触发生成冻结的 v7 envelope，上方以面向 Agent 阅读的 Markdown 现场头展示会话画像、人物姓名和有序对话，底部附精简路由与回复元数据 JSON。线程内首次触发读取根消息与最多 20 条前序回复；根消息触发附带前 10 分钟内最多 5 条紧邻根消息；同线程后续追问仅保留 `(lastDeliveredTs, messageTs)` 之间的增量回复（最多 30 条）。必需分页未完成或内容放不下时明确拒绝，不静默裁掉对话；可选背景或目录查询失败则 fail-open 降级。同一事件重试复用冻结输入。

完整数据结构、精确数量、分页和失败语义见 [Slack 上下文组装](docs/CONTEXT-ASSEMBLY-DESIGN.md)。

上下文策略由 Relay 代码负责，无需新增环境变量或修改 Agent 人格。发布后的新事件使用 v7，同时保持向后兼容 `v1..v6` 历史 Issue/comment 的游标恢复；冻结快照与目录画像在 24 小时缓存有效期内复用，历史记录保持原样。恢复失败会重试或拒绝，不当作“没有上次触发”。回读方法与错误分类见 [Multica 操作说明](docs/MULTICA-OPERATIONS.md)。

带明确 Relay 标记且符合 adapter 布局的 Agent 消息，会从 blocks 保留正文并去掉 Footer，标记 `footerOmitted`；无法确认布局时保留原文。模型配置快照使用 workerd 支持的非跟随重定向读取方式。

## 可靠性语义

项目明确区分以下状态：

1. Slack event 已通过准入；
2. QStash 已接受；
3. Multica Issue/comment 已持久化；
4. Agent 已运行；
5. Slack 最终回复已送达。

HTTP 200、reaction、Issue 创建或 deployment ready 都只证明对应阶段。

Multica 写入通过 Redis 状态和稳定 marker 处理重试。最终 Slack 回复由本地 ledger 管理：`sent` 会直接复用已核验结果；若 POST 结果未知，adapter 会回读原线程，但查询为空不会触发自动重发，而是返回 `slack_delivery_unknown`，等待独立核对。这一选择优先避免重复发言。

## 项目结构

```text
src/cloudflare.ts            Cloudflare Workers 入口
wrangler.jsonc               Workers 部署配置
src/                         共享 Relay、上下文、路由与持久化逻辑
scripts/slack-reply.py        本地 Slack 回复 adapter
public/                      静态 health 页面资源
docs/CONFIGURATION.md         完整配置与信任边界
docs/CONTEXT-ASSEMBLY-DESIGN.md
                              上下文、恢复与展示合同
tests/                       TypeScript 与 Python 测试
```

## 准备条件

第一次搭建时，按 [从零搭建](docs/SETUP.md) 一步步操作：用现成的 manifest 创建 Slack App、从 GitHub 导入部署到 Cloudflare Workers、开启事件订阅，再配置 Agent 回复。也可以把 [Agent 搭建指南](docs/AGENT-SETUP.md) 交给你的 Agent，让它带你走完全程。

部署 Relay 前需要：

- Node.js 22.12+（推荐 Node.js 24 LTS）与 pnpm 10；
- 一个配置了 Events API 的 Slack App；
- QStash；
- Relay 专用 Upstash Redis；
- 可访问目标 Workspace、Project 和 Agent 的 Multica PAT；
- Cloudflare Workers 部署环境。

如需通过本地 adapter 以指定 user identity 回复，还需要：

- Python 3；
- 已认证的 Multica CLI；
- 绑定到目标 Agent 的本地 Multica Runtime；
- 具有 `chat:write` 和目标会话 history scope 的 `SLACK_USER_TOKEN`。

仓库通过 `.nvmrc` 和 `.node-version` 默认选择 Node.js 24，同时支持 Node.js 22.12+。托管构建也推荐选择 24；Cloudflare Workers 使用 workerd 执行，构建用的 Node.js 版本与 Worker 运行时独立。

## 本地安装与验证

```bash
git clone https://github.com/Perfecto23/slack-multica-relay.git
cd slack-multica-relay
pnpm install --frozen-lockfile
pnpm test
pnpm lint
```

`.env.example` 列出 Relay 部署所需变量。部署或本地联调时，将需要的值配置到目标平台或私有环境；不要提交 `.env.local`、prompt、persona、私有部署记录或任何凭据。

完整变量来源、Runtime 配置和部署验收步骤见 [配置说明](docs/CONFIGURATION.md)。

## 部署入口（Cloudflare Workers）

| 路由 | 用途 |
| --- | --- |
| `/api/slack/events` | Slack Events 入口 |
| `/api/queue/consume` | QStash 队列消费入口 |
| `/api/health` | 健康检查 |

使用 `pnpm dev:cf` 本地运行、`pnpm build:cf` 离线构建；配置账号和 Secrets 后使用 `pnpm deploy:cf` 发布。完整步骤见 [Cloudflare 配置](docs/CONFIGURATION.md#cloudflare-workers)。Workers 承载 Relay；QStash、Upstash Redis 和私有 Multica Runtime 仍为必要组件。

## 本地 reply adapter

```bash
python3 scripts/slack-reply.py --help
```

adapter 从来源 Issue/comment 回读 route 与 `replyContext`，从私有 JSON 读取固定 `displayName` 和绑定 ID，再使用 `SLACK_USER_TOKEN` 发送 Block Kit 消息。Agent 只撰写正文；attribution、model 与 Fast 标记由代码追加。

私有 JSON、Runtime Skills 和 Agent prompt 不属于本仓库。修改本地 prompt 文件不会自动改变 Multica Agent；必须通过 `multica agent update --instructions` 显式同步并回读。

## 验证

```bash
pnpm test   # Vitest + Python unittest
pnpm lint   # TypeScript typecheck
```

测试覆盖签名、准入、免 `@` 续聊与热窗/自聊豁免、Deferred Steer、QStash 投影、v7 现场上下文与目录缓存、缓存丢失和乱序恢复、失败不推进游标边界、历史 `v1..v6` 兼容、附件引用、动作收据 footer 与 `defaultNotes` 兜底，以及本地 delivery ledger 的结果不明和并发边界。Worker 相关改动另运行 `pnpm build:cf` 检查部署包。

离线测试证明代码合同，不证明实际 deployment、Agent execution 或 Slack 用户可见回复。真实发布验收必须使用授权测试频道逐阶段回读。

## 安全与隐私

- 凭据只通过部署平台 Secret Store 或私有 Runtime 环境提供；
- Slack 原始附件对象不会进入 QStash；
- 日志记录摘要、计数、耗时和稳定错误码，不记录聊天正文、姓名、附件内容或 token；
- Redis 与 QStash 会处理选中的 Slack 文本，应按消息敏感度配置访问和保留策略；
- 私有 prompt、persona、Skills 和 reply adapter 配置不得提交到公开仓库。

## 文档

- [从零搭建](docs/SETUP.md) · [Agent 搭建指南](docs/AGENT-SETUP.md)
- [配置说明](docs/CONFIGURATION.md)
- [Slack 上下文组装合同](docs/CONTEXT-ASSEMBLY-DESIGN.md)
- [Multica 操作说明](docs/MULTICA-OPERATIONS.md)
- [贡献指南](CONTRIBUTING_ZH.md)


## Team 路由

支持单 Agent 和 Team（squad），可显式保留旧 Agent 线程 scope 迁移；已有上下文组装、确定性回复、附件回执与 Cloudflare Workers 支持继续保留。配置见 [Agent / Team 路由](docs/CONFIGURATION.md#agent--team-路由)，上游同步边界见 [上游版本与维护边界](docs/UPSTREAM.md)。

## 许可证

本仓库当前尚未声明开源许可证。源码公开可见不等同于自动授予使用、修改或分发权；在维护者选择并提交 `LICENSE` 前，请勿假定存在这些授权。

## 触发与授权

mention 准入按 Slack 用户身份区分真人与 Bot。静默任务通过配置的原添加身份清理启动表情。Reaction 确认与发布后 Jira 处理见 [设计方案](docs/TRIGGER-AUTHORIZATION.md)，当前尚未接入 reaction 事件触发。
