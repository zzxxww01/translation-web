# Slack 翻译审核工作台实施计划

**目标** 持续补齐已授权的消息及讨论串，把新翻译需求和未完成的译稿做成可审、可复制的成品。Slack 只读，复制不代表发布。

**实现** 在现有 Slack 缓存和初译流程上增加限速的补齐任务、可续跑的译稿队列、独立审核记录及 React 审核页。保留旧工作台和原稿。

- [ ] 在 src/services/slack_store.py、slack_backfill.py 和 slack_inbox.py 补充历史分页、讨论串校验、账号隔离与限流测试。验证断点重启、删除和部分回复。
- [ ] 在 src/services/review_translation.py 复用初译与三轮优化模板、术语、三层模型和分段机制。测试阶段恢复及事实变化提示。
- [ ] 在 src/services/review.py、src/api/routers/review.py 和 src/api/app.py 注册异步任务和审核接口。先写去重、人工稿保护、变更、暂停、越权与复制状态测试，再实现按来源和版本隔离的持久化队列。
- [ ] 在 web/frontend 实现已确认的工作台原型，保留旧入口。运行前端测试与构建，浏览器检查编辑、对照、来源、剪贴板成功与失败。
- [ ] 执行 pytest、git diff --check、PR 及主线 CI。按 docs/production-release.md 备份并发布，核对线上版本、自动译稿、历史覆盖和服务健康。只输出聚合统计，不在生产替用户确认。
