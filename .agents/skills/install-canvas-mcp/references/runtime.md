# Node.js 与系统处理

只读取当前系统对应的部分。使用客户端实际运行所在系统的 Node；可用的包管理器和已有版本管理器优先复用。

## 环境检查

macOS / Linux：

```sh
uname -s
uname -m
command -v node
command -v npm
command -v npx
node --version
npm --version
```

Windows PowerShell：

```powershell
[System.Runtime.InteropServices.RuntimeInformation]::OSDescription
[System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture
Get-Command node, npm.cmd, npx.cmd -ErrorAction SilentlyContinue | Select-Object Name, Source
node --version
npm.cmd --version
```

Node.js 安装会提供 npm 和 npx。`@cherryai/canvas-agent@0.6.0` 声明 Node >=18；安装前仍以本次查询版本的 engines 为准。已有满足要求的运行时就复用，新安装优先选择仍维护的 LTS。不要因为示例使用某个版本就替换用户已有环境。

## 缺少或不满足要求

- 已有 `fnm`、`nvm` 等管理器：先识别实际工具及当前版本，再通过其受支持的 LTS 安装方式处理。Windows 的 nvm-windows 与 POSIX nvm 不是相同程序，不互套命令。
- Windows 已有 winget：可使用下方官方包标识安装；没有 winget 时使用 [Node.js 官方下载页](https://nodejs.org/en/download)。不因安装 MCP 而先安装另一套包管理器。
- macOS：复用已有版本管理器；也可使用官方 LTS 安装包。使用 Homebrew 时先查询当前 LTS 对应 formula，确认后安装，不把未查询的普通 `node` formula 称为 LTS。
- Linux：根据 `/etc/os-release`、架构和已有包管理器选择能提供满足要求的 Node LTS 的官方/受支持路径。先检查源中候选版本，不假设所有发行版的 `apt install nodejs npm` 都能安装合适版本。没有管理权限时使用现有用户级版本管理器或官方用户目录安装方式，不修改系统权限来绕过限制。

```powershell
winget install --id OpenJS.NodeJS.LTS --exact --source winget
```

安装器需要用户点击或系统提权时，给出正在进行的具体安装，让用户完成该交互。完成后在新的进程中重新检查 node/npm/npx 和实际路径。

## 常见分支

- Windows PowerShell 拒绝执行 npm.ps1/npx.ps1：使用 `npm.cmd`/`npx.cmd` 执行终端检查和预下载，MCP 配置仍使用 clients.md 的 `cmd.exe` 包装。不修改全局执行策略。
- 终端中可运行、桌面客户端提示程序找不到：先核对客户端进程继承的 PATH，必要时重载客户端。可根据本机实际路径配置可执行程序；路径含空格时保持参数数组，不把整条命令塞进 `command`。只有观察到该问题才调整 PATH，不写死其他电脑的安装路径。
- 原生 Windows 客户端不能使用 WSL 的 `/usr/bin/node`。WSL 内客户端应使用 WSL 的 Node；WSL 浏览器启动和回环互通需单独验收。原生 Linux 无桌面浏览器的机器也不能只凭 MCP 启动成功就报告网页已授权。
- registry 网络错误：检查当前 npm registry、网络/代理和具体错误，只改变本次必要设置；不清空用户全部配置、不关闭 TLS 校验，也不改用来路不明的镜像源或包。

参考：[Node.js 下载](https://nodejs.org/en/download)、[npm exec](https://docs.npmjs.com/cli/commands/npm-exec)。
