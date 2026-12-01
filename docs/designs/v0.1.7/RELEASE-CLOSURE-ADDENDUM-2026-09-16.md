# V0.1.7 产品文档收口附录（2026-09-16）

> 本附录记录 2026-09-16 的 V0.1.7 候选及 CI 结果。后续 UI 改造与验收情况见 [V0.1.7 UI 改造补充说明](UI-REDESIGN-FOLLOWUP.md)。

## 当前版本事实

- V0.1.7 最终分支 `feature/v0.1.7-final` 的修复提交为 `68a351c1c09b207fc5a3dda915e896d5ab73cfe1`。
- PR #11 已合并到远端 `develop`，当前合并提交为 `bb71a8c28d86ea04da6c5ff73680ec497b3bf035`；这两个提交的 SHA 不同，但 `develop` 已包含该最终分支内容。
- develop Run `35032080545` 的 `Test` 和 `Windows portable package` 均成功。
- 构建日志记录 `Version: 0.1.7`、`Commit: bb71a8c`。Artifact 为 `DouK-Manager_Windows_X64-v0.1.7-develop-run-112-bb71a8c`，大小 61.5 MB，摘要为 `sha256:73bc8354f629fe7aa97de2b9b0a91de203a3cdcb77f3de92e25a53f0cd2aec2a`，并同时生成 ZIP 与 `.sha256` 文件。
- 该 Artifact 是从 `develop` 合并提交生成的 CI 便携版包；本轮没有下载、解压、启动或替换本机现有程序，因此文档不宣称本机已经切换到该 EXE。
- 未创建或移动 `v0.1.7` Tag，未创建 GitHub Release，`main` 未变。

## 范围与证据边界

- 已完成内容仍按各设计稿、C 证据和用户本人前台 D 记录的限定范围解释；自动测试、离屏探针和 CI 成功不替代用户前台验收，也不扩展为真实抖音、正式账号或正式数据验收。
- 结果看板排序 `V017-OPT-DASH-SORT-001` 与观察名单排序 `V017-OPT-WATCH-SORT-001` 均按用户决定延期，未实现、未验收、不计 PASS，仅供后续开发。
- 顶部账号/任务搜索 `V017-OPT-SEARCH-001` 继续延期；多缩放实机矩阵 `V017-THEME-D05` 按 `V017-DEC-004` 记为 `CANCELLED`，不是 PASS，也不是本轮发布门禁。
- Startup 的恢复检查使用隔离的合成观察数据。完整 Volume 或安装恢复性能仍待实际测量。

## 后续动作边界

1. 如需验证包级运行，可在工作区隔离目录下载 Artifact、核对 `.sha256`、解压并由用户按 D 阶段规则前台启动验收；此动作尚未执行。
2. 如需正式 Tag/Release 或替换本机运行目录，须取得新的明确授权，并分别记录备份、部署和回退证据。
