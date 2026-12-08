---
name: install-canvas-mcp
description: 帮助 Windows、macOS 和 Linux 用户安装、更新或排查 CherryAI 独立画布控制 MCP，检查 Node.js 并配置 Codex、Claude Code 或其他本地 stdio MCP 客户端。适用于“安装控制画布的 MCP”“连接 image.cherryai.cc”等请求，不用于部署网页或启动网页内置 AI Agent。
---

# 安装画布控制 MCP

把已发布的 `@cherryai/canvas-agent` 配置为用户选定客户端的本地 stdio MCP。
默认站点是 `https://image.cherryai.cc/`，服务器名称是 `cherry-canvas`，启动参数必须包含 `mcp --control`。

## 确定安装位置

- 先检测执行环境和目标 AI 客户端。Windows 原生终端、macOS、Linux、WSL 分别识别；不要把 WSL 的 Node 路径写入 Windows 客户端。
- 客户端能从用户请求或当前会话确定时直接沿用。仍不确定且会影响配置位置时，只问“安装到 Codex、Claude Code，还是其他哪个客户端？”。不要给所有检测到的客户端同时安装。
- 先检查选定作用域是否已有 `cherry-canvas`。已健康且站点和独立控制模式正确、用户未要求更新时，保留现有版本，跳过版本升级和预下载，直接进行连接验收。
- MCP 和打开画布的浏览器需要能在本机回环网络通信。只有云端聊天或远程执行器、无法操作用户电脑时，说明需要本机执行环境，不要在云端假装完成安装。
- 安装请求已授权必要的本机环境检查、包下载及目标 MCP 配置；在既有工具权限内继续执行。系统安装器、管理员授权或网页画布授权需要用户亲自处理时，再给出具体操作，不重复索要笼统确认。

## 检查运行环境与包

按当前系统读取 [Node.js 与系统处理](references/runtime.md)。复用满足要求的 Node/npm/npx；需要安装或修复时按该文件处理。

首次安装或明确要求更新时，查询官方 registry：

```text
npm view @cherryai/canvas-agent@latest version engines --json --registry=https://registry.npmjs.org/
```

将查询到的完整版本用于配置，固定本次安装来源。下方参考示例使用已发布的 `0.6.0`；如果查询结果不同，统一替换示例中的版本并检查对应 `engines.node`。查询失败就诊断真实错误，不改用上游其他组织的同名包。

先预下载，避免客户端首次连接时还在安装依赖：

```text
npm exec --yes --package=@cherryai/canvas-agent@0.6.0 --registry=https://registry.npmjs.org/ -- node --version
```

Windows PowerShell 需要时使用 `npm.cmd`。预下载成功只证明包可安装，不证明 MCP 已连接。初次下载可能包含完整 Agent 附带的原生依赖；跟进当前进程，不并发重跑安装，不静默修改客户端超时或永久省略依赖。公开包安装不需要 `npm login`、npm Token 或模型 API Key。

## 配置选定客户端

读取 [客户端安装方式](references/clients.md)，只执行选定客户端和当前系统对应的分支。

- 使用 `cherry-canvas` 独立条目，保留现有 `infinite-canvas` 插件和其他 MCP。健康且配置一致的条目直接复用；只有用户要求更新时才升级已正常使用的版本。
- 修改前对实际受影响的配置做本机备份，保留原有访问权限。优先使用客户端原生 CLI；手工编辑时只合并目标条目，保留其他配置、注释和配置作用域。损坏文件或与无关条目重名时先说明具体冲突，不能重建整份配置。
- 预下载与客户端启动均在本次命令参数中指定官方 npm registry，保留用户全局 registry 设置，避免镜像同步差异造成启动失败。
- 保持 stdio 模式，显式配置 `CANVAS_CONTROL_SITE_URL=https://image.cherryai.cc/`。这个网址是网页入口，不是远程 MCP HTTP 端点，不使用 `--url` 添加它。
- Windows 原生客户端用 `cmd.exe /d /c npx ...`；macOS/Linux 用 `npx ...`。不要把 `.cmd` 当成所有客户端都能直接执行的二进制。
- 此模式不需要另开完整 Agent、填写 Local URL / Connect token 或安装旧插件。不要把安装命令替换成不带 `mcp --control` 的完整 Agent 启动命令。
- 不输出整份客户端配置或凭据。控制 Token 与带连接凭据的 URL 片段不得复制到聊天、配置文件或诊断记录。

## 验证并交付

1. 读回目标 MCP 条目，确认程序、参数、精确包版本和站点。普通 `node --version`、配置列表和进程 running 都不能单独作为 MCP 验证通过。
2. 使用客户端支持的 MCP 重连/重载。若当前会话不能动态加载新工具，告诉用户需要重载哪个客户端或新开会话，并停留在“配置完成、等待客户端重载”。不要关闭用户其他窗口或持续运行的任务。
3. 工具可用后调用 `canvas_get_connection_status`，确认 `mode=control`、站点为 `.cc`。`waiting_for_browser` 表示 MCP 已握手，网页尚未连接；不能描述为“已经可以操作当前画布”。
4. 安装流程需要连接网页时，调用 `canvas_open`，默认让用户选择画布。用户亲自允许浏览器访问本机网络，并在顶部“AI 控制”授权目标画布；再次查询连接状态，只有 `authorized` 才报告已授权。
5. 安装验收不自动创建、移动、删除节点或触发生成。后续操作依用户的具体任务和网页授予的读取、编辑、生成权限进行。

交付时说明系统/客户端、实际安装版本、修改的目标配置及备份位置，并分别列出已验证的“配置”“握手”“网页授权”。未在 Windows/Linux 实机运行时，不把配置示例或 macOS 结果写成三端实测通过。

失败时保留错误原因和验证状态；只撤销本次新增或变更的 `cherry-canvas` 条目。不要覆盖别人随后修改的配置，也不要删除共享 npm 缓存、Node.js 或其他 MCP。
