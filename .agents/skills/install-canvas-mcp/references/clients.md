# 客户端安装方式

只读取并执行选定客户端对应的部分。示例固定 `@cherryai/canvas-agent@0.6.0`；安装其他经官方 registry 确认的版本时统一替换版本号。

## Codex CLI / Codex 桌面应用

先检查当前客户端的配置作用域和 `codex mcp add --help`。通常使用用户级配置；用户明确要求项目级时沿用项目范围。当前实现若使用自定义 `CODEX_HOME`，从实际客户端环境定位配置，不硬编码其他电脑的路径。

以下 CLI 添加示例用于用户级配置。用户选择项目级时，不执行这些添加命令，直接在受信任项目的 `.codex/config.toml` 中局部合并下方 TOML 条目；项目尚未受信任时，说明需用户通过客户端的项目信任流程启用，不擅自更改信任设置。

macOS / Linux：

```sh
codex mcp add cherry-canvas --env CANVAS_CONTROL_SITE_URL=https://image.cherryai.cc/ -- npx -y --registry=https://registry.npmjs.org/ @cherryai/canvas-agent@0.6.0 mcp --control
```

Windows 原生 PowerShell / CMD：

```powershell
codex mcp add cherry-canvas --env CANVAS_CONTROL_SITE_URL=https://image.cherryai.cc/ -- cmd.exe /d /c npx -y --registry=https://registry.npmjs.org/ @cherryai/canvas-agent@0.6.0 mcp --control
```

用户级 CLI 安装后读回目标配置：

```text
codex mcp get cherry-canvas
```

项目级安装，或用户级没有 CLI 但能编辑实际配置时，将下列 TOML 条目合并到选定的 `config.toml`。用户级默认位置为 `~/.codex/config.toml`，自定义 `CODEX_HOME` 时以实际路径为准；项目级为项目根目录的 `.codex/config.toml`。不要把其他客户端的 `mcpServers` JSON 写入 Codex TOML。

```toml
[mcp_servers.cherry-canvas]
command = "npx"
args = ["-y", "--registry=https://registry.npmjs.org/", "@cherryai/canvas-agent@0.6.0", "mcp", "--control"]

[mcp_servers.cherry-canvas.env]
CANVAS_CONTROL_SITE_URL = "https://image.cherryai.cc/"
```

项目级安装后直接读回项目文件中的目标表，确认客户端在该受信任项目实际加载它。

Windows 条目中的 command 改为 `cmd.exe`，args 改为 `["/d", "/c", "npx", "-y", "--registry=https://registry.npmjs.org/", "@cherryai/canvas-agent@0.6.0", "mcp", "--control"]`。保留现有条目时只更新已确认需要变更的字段，不删除用户自定义参数。

按当前 Codex 客户端提供的方式重连 MCP；若新工具尚未进入会话，提示用户重载或新开会话。配置里存在条目不等于当前会话已加载工具。

仅撤销本次通过 CLI 全新添加的用户级条目时：`codex mcp remove cherry-canvas`。项目级或手工合并的条目只在原配置文件中撤销本次变更，不运行用户级删除命令；若本次修改的是原有条目，应恢复对应作用域的条目备份。

官方参考：[Codex MCP 配置](https://developers.openai.com/codex/mcp)。

## Claude Code

先读取 `claude mcp add --help` 并确认当前作用域。下面以用户级安装为例；用户选择项目级时使用当前客户端支持的对应 scope。已有同名条目时先比较目标配置，不先 remove 再发现无法恢复。

macOS / Linux：

```sh
claude mcp add --scope user --env CANVAS_CONTROL_SITE_URL=https://image.cherryai.cc/ --transport stdio cherry-canvas -- npx -y --registry=https://registry.npmjs.org/ @cherryai/canvas-agent@0.6.0 mcp --control
```

Windows 原生 PowerShell / CMD：

```powershell
claude mcp add --scope user --env CANVAS_CONTROL_SITE_URL=https://image.cherryai.cc/ --transport stdio cherry-canvas -- cmd.exe /d /c npx -y --registry=https://registry.npmjs.org/ @cherryai/canvas-agent@0.6.0 mcp --control
```

`--env` 后面放置 `--transport stdio`，再写服务器名，避免可变长度的环境变量参数吞掉 `cherry-canvas`。`--` 后的内容才是服务器启动命令。

用 `claude mcp get cherry-canvas` 读回目标条目。通过当前 Claude Code 的 `/mcp` 界面重连；仍未加载时再提示用户重载会话。不要把终端直接运行一个长期无输出的 stdio 进程当作安装验收。

仅撤销本次用户级全新条目时：`claude mcp remove cherry-canvas --scope user`；实际作用域不同时对应调整。原有条目使用备份恢复。

官方参考：[Claude Code MCP](https://code.claude.com/docs/en/mcp)。

## 其他支持本地 stdio 的客户端

先确认客户端确实支持本机 stdio 进程。只能填写远程 HTTP URL 的客户端不能直接连接这个模式，不把网页地址伪装成 MCP 服务地址。

如果客户端使用 `mcpServers` JSON，将目标条目合并到它实际使用的设置文件；保留其他服务器和顶层字段。配置位置由所选客户端及作用域确定，不猜测一个路径后覆盖文件。可用 MCP 设置界面时，也可逐项填入同样参数。

macOS / Linux：

```json
{
  "mcpServers": {
    "cherry-canvas": {
      "command": "npx",
      "args": ["-y", "--registry=https://registry.npmjs.org/", "@cherryai/canvas-agent@0.6.0", "mcp", "--control"],
      "env": { "CANVAS_CONTROL_SITE_URL": "https://image.cherryai.cc/" }
    }
  }
}
```

Windows 原生：

```json
{
  "mcpServers": {
    "cherry-canvas": {
      "command": "cmd.exe",
      "args": ["/d", "/c", "npx", "-y", "--registry=https://registry.npmjs.org/", "@cherryai/canvas-agent@0.6.0", "mcp", "--control"],
      "env": { "CANVAS_CONTROL_SITE_URL": "https://image.cherryai.cc/" }
    }
  }
}
```

通用 JSON 是设置示例，不代表所有客户端都支持直接导入；按当前客户端文档选择导入或合并方式。配置后回到主 Skill 的握手和网页授权验收。
