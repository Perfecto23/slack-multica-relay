# PR Review 回执

审查及获授权的 GitHub 写回完成后，Slack 给出简短回执：结论、必要的问题数量、实际发布的 review 链接。非阻断建议不得写成必须修改。部分审查或写回失败时说明当前阶段，不把尚未发布的 review 写成已发布；只读审查按任务要求交付分析，不受“简短回执”限制。

PR 与分支由 Footer 展示：在 `github-context.json` 的对应 PR 项填入与实际已核验动作一致的 `state`（仅在本轮真实执行 `gh pr review --approve` 且回读成功，或 `gh pr view` 确认为 `APPROVED` 时填 `approved` 显示 `✓`；只留评论或要求修改填 `commented` / `changes_requested`；未写回则省略或填 `open`）。此文件不决定 Approve/Request changes 标准，不增加 GitHub 写入授权。
