# 线上站点配置

首次部署支持运行时品牌配置的镜像时，把服务器上的整个 `runtime-config` 目录只读挂载到容器：

```yaml
volumes:
  - ./runtime-config:/etc/infinite-canvas:ro
```

仓库的 `docker-compose.local.yml` 已包含此挂载。容器把公开的 `/config.js` 链接到挂载目录中的文件；后续直接编辑服务器上的 `runtime-config/config.js`，刷新页面即可生效，无需重新构建镜像、重建或重启容器。挂载整个目录可支持编辑器通过替换文件保存。

服务器配置目录使用 `755` 权限，`config.js` 使用 `644` 权限，供 Nginx 读取。

```js
window.__RUNTIME_CONFIG__ = {
    APP_NAME: "cherryAI",
    APP_LOGO: "🍒",
    HOME_TITLE: "无限画布",
    ANALYTICS_GA4_ID: "",
    ANALYTICS_BAIDU_ID: "",
};
```

- `APP_NAME`：导航和浏览器标题中的站点名称。
- `APP_LOGO`：导航、浏览器标题和页签图标使用的 Emoji，留空隐藏。
- `HOME_TITLE`：首页大标题，留空时中文为“无限画布”、英文为“Infinite Canvas”；自定义值用于所有语言。
- 统计 ID 也在此文件配置，留空不启用。

配置文件承载公开站点信息。运行时字段优先于 `web/.env.local` / 镜像中的构建默认值。使用挂载文件后，统计 ID 也以该文件为准；未挂载时，原有统计环境变量生成流程仍可使用。

首次部署及浏览器显示仍需按待测试清单验收。

## 图片来源转发

`image-sources.json` 是图片转发规则的唯一来源。默认保留既有供货商和小猫的 HTTP 来源，其他图片沿用直连或用户已开启的本地代理；图片保存到浏览器后继续优先读取本地原件。规则不影响模型 API 白名单，也不转发 API Key 或浏览器 Cookie。

| 操作 | 配置生效方式 |
| --- | --- |
| 供货商换域名、IP 或图片路径 | 更新来源配置、校验并平滑 reload Nginx，刷新网页 |
| 开启或关闭某个来源的转发 | 修改 `enabled`，执行相同的配置应用流程 |
| 新增特殊鉴权或新的处理逻辑 | 仍可能需要修改代码、构建和部署 |

首次需要部署支持此功能的新镜像；之后普通来源变更不需要重建镜像、替换或重启容器。规则由宿主机 Python 3 工具生成，运行镜像仍只有 Nginx。

### 来源格式

```json
{
  "sources": [
    {
      "id": "mo",
      "enabled": true,
      "origin": "http://70.39.183.98:8088",
      "path": "/images/{year}/{month}/{day}/{file}.png",
      "preview": true
    }
  ]
}
```

- `id`：唯一的小写字母、数字和连字符标识。
- `enabled`：是否启用该来源的转发；关闭后恢复该来源原有读取方式，不会转发其他来源。
- `origin`：明确的 HTTP(S) 域名或公网 IPv4，可包含非默认端口；不含路径、凭据、查询串。拒绝回环、内网 IP 和本地域名；只应填入管理员确认的供货商地址，不接受普通用户提交的目标 URL。
- `path`：固定图片路径模板。`{year}` 匹配四位数字，`{month}` / `{day}` 匹配两位数字；`{file}` 匹配字母、数字、下划线、连字符；`{token}` 另允许后续的点字符。其余部分只接受普通路径字符，不接受任意正则、点目录或编码斜杠。
- `preview`：是否让画布显示也经过转发。HTTP 来源用 `true` 解决混合内容；既有 HTTPS 供货商默认 `false`，只转发原图文件读取以减少流量。

原始图片路径与查询串保持不变，转发仅 GET/HEAD，清除请求凭据与上游 CORS/Cookie，保持 HTTPS 证书校验，拒绝跳转。HTTP 上游一段仍是 HTTP。过期或已删除的原图无法靠转发恢复。

### 首次准备

把 `image-sources.json` 和 `image-proxy.py` 放入服务器的站点配置目录，在该目录执行：

```bash
python3 image-proxy.py check image-sources.json
python3 image-proxy.py prepare image-sources.json --directory .
```

工具生成 `image-proxy/revisions/<版本>/` 并建立 `image-proxy/current`。继续将整个配置目录只读挂载到两色容器的 `/etc/infinite-canvas`；`docker-compose.local.yml` 已有这个目录挂载。启动脚本将 Nginx include 链接到挂载版本；有来源文件但未准备、活动链接损坏时会拒绝启动，不静默使用其他规则。没有挂载图片配置的镜像使用 `image-proxy-defaults/` 中生成的默认规则。

首次还要调整本站最外层 Nginx：将 `/image-proxy.js`、`/canvas/image-proxy.js` 以不缓存的方式转到当前 Canvas upstream；将根路径和 `/canvas/` 下的整个 `/_image/` 保留前缀转到同一 upstream，并关闭该前缀的访问与错误日志。此层不再逐个写供货商规则，路径限制由容器内生成的 Nginx 配置执行。保留本站现有文档 404、TLS 和其他路由。完成这一次接入后，新增来源不需要再修改站点外层配置。

### 后续更新

在 **Linux Docker 宿主机**修改 `image-sources.json` 后执行。下面两个容器名应替换为现场确认的本站 Canvas Blue/Green 名称，不把其他服务加入操作列表：

```bash
python3 image-proxy.py apply image-sources.json --directory . \
  --container <Canvas-Blue容器名> \
  --container <Canvas-Green容器名>
```

工具锁定本站配置目录，生成不可变版本，核对两个容器实际挂载，再依次执行所有目标容器的 `nginx -t`。全部校验通过后才分别执行 `nginx -s reload`；任一校验失败则恢复旧链接且不 reload，部分 reload 失败则恢复旧配置并对所有目标发出回滚 reload。输入的 `image-sources.json` 保留本次编辑，失败恢复的是活动版本；旧版本目录保存当时的来源 JSON，可用于恢复来源文件后再次应用。回滚 reload 也失败时命令明确报错，保留配置版本供人工检查。命令不会重建容器或修改其他站点。

成功输出表示校验完成且 reload 信号已发出。随后分别读取两色容器的 `http://127.0.0.1:3000/image-proxy.js`，核对 `revision` 与命令输出一致，再检查公网脚本并刷新网页；信号发送成功不能替代 HTTP 验收。浏览器脚本直接由已加载的 Nginx 配置返回并禁止缓存，前端和转发规则使用同一版本。旧页面的旧版本路径会被拒绝，避免来源变更后将旧图片路径发往新目标；刷新后原始来源仍保留，可继续保存和下载。

只准备了 Blue/Green 中一色会使流量切换后的规则不一致，所以本站两色必须一起列出。应用工具不自动发现或扩大容器操作范围。配置仅接收固定目标字段；新增鉴权、跳转处理或其他协议需要单独修改代码，不能在 JSON 里注入 Nginx 指令或请求头。

修改仓库默认规则时，同步生成用于首次启动和静态托管的产物：

```bash
python3 runtime-config/image-proxy.py render \
  runtime-config/image-sources.json runtime-config/image-proxy-defaults
```

`image-proxy-defaults/` 是生成产物，不直接编辑。开发/静态产物中的 `/image-proxy.js` 使用同一份默认文件；单独运行 Vite 或部署纯静态文件时，还需提供对应 Nginx 转发入口。挂载配置与默认规则都不提供任意 URL 代理。
