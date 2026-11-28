# Footer 展示

adapter 从结构化文件与命令行参数生成 context blocks 及等价的 fallback text，Agent 不在正文里手写 Footer。

- **固定 1–2 行结构**：日常回复为 1 行 `署名 · 耗时 · [模型简称] · 动作收据 · 工单号`；涉及 PR 或分支时在其上方追加 1 行按仓库归并的 GitHub 交付行。
- **Agent 动作收据（`--note`）与默认兜底（`defaultNotes`）**：Agent 做过查证、审 PR、改代码等工具调用后，通过 `--note` 传入一句简短纯文本收据（建议 ≤ 20 字，最长 36 字自动截断；禁止换行、`<@...>`、`|`、`` ` `` 和 URL）。未传 `--note`（如短闲聊）时自动回退到私有 JSON 的 `defaultNotes` 词库；与 `--progress` 进度卡形成「进行中 → 结束后底栏留痕」闭环。
- **统计与真实模型（默认只显示耗时）**：`footerStats` 默认 `["time"]`；仅当显式开启 `"model"` 或当前频道列入 `showModelChannels` 时才展示真实模型（可用 `modelAliases` 映射短名称）；`service_tier` 为同源 `priority` 时在模型后追加 `⚡ Fast`。
- **短闲聊轻量化（`compactShortChat`）**：默认开启；当本轮无 PR/分支、`tools == 0`（且未显式展示 skills）且耗时 `< 25s` 时，省略耗时并把 Multica 工单收成仅保留图标的可点击链接。
- **PR 同仓归并与状态标**：`github-context.json` 去重后最多 8 项，`branch` 对 PR 可选，并支持白名单 `state` 枚举（`approved` → `✓`、`commented`/`changes_requested` → `💬`、`merged` → `⤴`、`closed` → `(closed)`、`draft` → `(draft)`、`open` 无后缀）。同仓 PR 合并为 `repo #324✓ #333✓ #344💬`，跨仓用 `·` 分隔；仅推分支未开 PR 时展示截断分支名（≤ 24 字符）。显示省略 owner，校验和去重仍用完整 `owner/repo` 与规范 PR URL。
- **确定性边界**：路由、delivery marker（末尾 `relay-delivery-<sha256>` context block）、at-most-once ledger 与发送后回读始终由 adapter 负责。
