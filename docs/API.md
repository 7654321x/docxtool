# 公文排版 Web 服务接口说明

本文档是一键排版工具 HTTP 外部契约的唯一文档，适用于本机开发和 Cloudflare Pages Worker → HTTPS Origin → Nginx 的生产代理接入。

路由匹配由 `src/docxtool/web/routing.py` 负责；网关、管理员和 CSRF 鉴权由
`src/docxtool/web/route_authorization.py`、`admin_auth.py` 等模块负责；具体业务行为由
对应的 `src/docxtool/web/*_route_handlers.py` 和 `src/docxtool/web/handler.py` 负责。
`server.py` 仅保留兼容启动入口。任何接口路径、HTTP method、鉴权、请求参数、响应字段、
状态码或错误码发生变化，必须在同一任务中同步更新本文档。

默认服务地址：

```text
http://127.0.0.1:9527
```

本机开发默认监听 `127.0.0.1:9527`；生产模式默认监听 `0.0.0.0:9527`，由 `PRODUCTION_MODE` 决定。`BIND_HOST` 若显式设置，必须与模式对应的地址一致，否则启动失败。生产环境的安全组/主机防火墙仍须阻止公网直接访问 `9527`，公网用户只能经 Cloudflare Worker → Nginx → Backend 进入：

```bash
# Development
PRODUCTION_MODE=false PORT=9527 python3 server.py

# Production
PRODUCTION_MODE=true PORT=9527 python3 server.py
```

本地前端开发可额外设置 `DOCXTOOL_DEV_MODE=true`。启用后，HTML/CSS/JS/JSON 使用即时读取的
`no-store` 缓存策略，公开页面会连接 `GET /__dev/reload`，监听
`src/frontend/site/` 下相关文件变化并自动刷新。该配置默认关闭，且生产模式禁止启用；
生产环境不提供此路径。

## 1. 鉴权与访问约定

### 1.1 普通文件接口鉴权

上传、查询状态、下载文件接口属于“文件接口”，包括：

- `PUT /upload`
- `PUT /api/upload`
- `GET /status/{task_id}`
- `GET /api/status/{task_id}`
- `GET /download/{task_id}`
- `GET /api/download/{task_id}`

文件接口始终要求请求头携带 `X-Proxy-Secret`，值必须等于服务端环境变量 `PROXY_SECRET`。不要依赖 `Host`、`localhost`、服务器本机地址或来源 IP 作为鉴权依据。Web 上传可选携带 `X-DocxTool-Web-Device-ID`，值为浏览器本地存储生成的随机设备标识（`device_...`），仅用于管理员任务记录关联，不是硬件机器码、身份凭据或授权依据；服务端只接受符合格式的值。

Web 任务记录另外保存服务端解析的客户端 IP 和 IP 归属地估算。归属地由后台异步请求 [IPWho.is](https://ipwho.is/) 的 HTTPS JSON API 获取，仅发送公网 IP 和通用服务端请求标识，不发送浏览器设备标识、客户端浏览器 User-Agent、文件名或账号；接口失败不会阻塞上传或排版。成功结果在本地 SQLite 缓存 30 天，管理员查看任务列表或历史任务详情时会为缺失记录排队补查。归属地是 IP 数据库估算，不代表 GPS 或精确物理位置。IPWho.is 官方免费服务说明为每日 1,000 次请求、允许商业用途且不提供 SLA；因此归属地属于尽力提供的辅助信息，外部服务不可用时可能暂时为空。使用该功能意味着客户端 IP 会发送给第三方 IPWho.is 服务进行查询。可在项目根目录运行 `python scripts/lookup_ip_location.py 8.8.8.8` 单独验证查询接口，输出 JSON。

生产模式下，统一 HTTP 入口的所有请求（包括 `/health`、`/ready`）都必须携带正确的
`X-Proxy-Secret`；缺少或错误时返回 `403 PUBLIC_GATEWAY_REQUIRED`，业务路由不会执行。非生产模式仅在 loopback 监听时允许本地直连；任何非 loopback 监听都必须通过网关鉴权。此网关门禁与文件接口自身的 `PROXY_REQUIRED` 鉴权是两层独立责任。

后端启动前必须显式设置：

```bash
export PROXY_SECRET='换成足够长的随机字符串'
```

### 1.2 管理接口鉴权

监控、统计、日志等管理查询接口需要管理员权限。管理员权限可以来自当前管理员 session，
也兼容旧 token 入口：

- 请求头：`X-Admin-Token: 你的_ADMIN_TOKEN`
- Cookie：`admin_token=你的_ADMIN_TOKEN`
- URL 参数：`?token=你的_ADMIN_TOKEN`

当前管理员 session 通过 `POST /admin/login` 建立。请求体是
`application/x-www-form-urlencoded`，字段为 `admin_token`（也兼容 `token`）；成功后服务端
以 HttpOnly Cookie `docxtool_admin_session` 建立 session。数据库只保存 Session Cookie bearer token 的 SHA-256 摘要；首次启动时会将旧版明文 session ID 原地迁移为摘要，原浏览器 Cookie 仍然有效，无需重新登录。`ADMIN_SESSION_TTL_SECONDS` 控制服务端续期与 Cookie `Max-Age`，默认 43200 秒，必须为正整数。`GET /admin/session` 返回当前 session
的 `csrf_token`，后续管理员写操作应通过 `X-CSRF-Token` 请求头或表单/JSON 字段
`csrf_token` 传回。`POST /admin/logout` 删除当前 session。

`POST /ban`、`POST /unban`、`POST /limit` 和 `POST /cleanup` 是 POST-only 管理动作；它们除
管理员 session 外还必须通过 CSRF 校验，单独携带旧的 `X-Admin-Token`、`admin_token` Cookie
或 `?token=` 不能执行这些写操作。

后端启动前必须显式设置：

```bash
export ADMIN_TOKEN='换成后台管理密码或随机 token'
```

管理接口鉴权失败时返回：

```json
{
  "error": "需要管理员权限",
  "code": "UNAUTHORIZED"
}
```

HTTP 状态码为 `403`。

### 1.2.1 写请求体积与读体前限流

所有 `POST` / `PUT` / `DELETE` 请求在读取请求体前先经过统一成本门。普通 JSON/表单请求的 `Content-Length` 上限为 128 KiB；`/api/presets/sync`、`/api/paper/overlays/sync` 的同步载荷上限为 2 MiB；上传接口继续使用 `MAX_UPLOAD_SIZE_MB` 对应的独立二进制上限。声明长度无效或超过上限时，业务 handler 不读取请求体，分别返回 `400 INVALID_CONTENT_LENGTH` 或 `413 REQUEST_BODY_TOO_LARGE`。

登录、注册、管理员登录和 WPS 设备/账号会话入口还会在读体前按 socket 对端 IP 执行一层轻量限流；通过受信公网网关时才使用经既有代理信任链解析后的客户端 IP。命中时返回 `429 RATE_LIMITED` 并携带重试秒数。业务 handler 内已有的账号/IP 限流继续保留，二者分别约束“未认证请求成本”和“业务认证尝试”。

### 1.2.2 管理员工作台页面

管理页面使用现有管理员 Session，不属于公开 JSON API：

```http
GET /admin
GET /admin/growth
GET /admin/system
GET /admin/web/tasks
GET /admin/web/security
GET /admin/web/runtime
GET /admin/wps
GET /admin/wps/machines
GET /admin/wps/tasks
```

`GET /admin/system` 是精确白名单页面，只有管理员 Session 鉴权通过后才采集并返回服务器资源快照。Worker 只代理该路径的 GET 请求；不提供对应的公开指标 JSON 接口。CPU、内存、磁盘、进程 RSS、数据库文件/WAL 和目录占用不会加入公开 `/health`、`/ready`、`/version` 或 `/stats` 响应。

WPS 设备登记页支持 `version` 筛选；WPS 任务页的 `source` 可为 `current`（现行机器码任务）或 `legacy`（历史账号档案），省略时查看全部记录。历史账号记录只读保留，不参与当前 WPS 运营 KPI 和趋势。旧 `/monitor` 继续跳转至 Web 任务中心；`/admin/web/runtime` 原 URL 保持不变，导航归属系统运维。

### 1.3 CORS

服务会返回跨域响应头：

- `Access-Control-Allow-Origin`
- `Access-Control-Allow-Credentials: true`
- `Access-Control-Allow-Methods: GET, POST, PUT, DELETE, OPTIONS`
- `Access-Control-Allow-Headers: Content-Type, X-Filename, X-Proxy-Secret, X-Docxtool-Proxy, X-Preset-Id, X-Preset-Name, X-Template-Type, X-Processing-Mode, X-Format-Config, X-Format-Config-Encoding, X-Format-Mode, X-Paper-Template-Id, X-Paper-Format-Config, X-Paper-Format-Config-Encoding, X-CSRF-Token, X-DocxTool-Web-Device-ID`

`OPTIONS` 预检请求固定返回 `204`。

## 1.4 普通用户账号

普通用户与管理员会话相互独立。用户登录成功后，服务设置 `docxtool_user_session` HttpOnly Cookie；数据库只保存 Session Token 的 SHA-256 摘要。密码使用 Argon2id 保存。

```http
GET  /api/auth/me
POST /api/auth/register
POST /api/auth/login
POST /api/auth/logout
```

注册和登录请求必须使用 `application/json`，并通过配置的 `FRONTEND_ORIGIN` 来源校验。退出以及已登录用户的模板写操作还必须携带 `/api/auth/me` 返回的 `X-CSRF-Token`。CSRF Token 仅保存在页面内存中。

用户登录后，个人模板、任务状态和下载文件按账号隔离；未登录用户继续使用签名匿名 Cookie。公共模板和系统模板仍可被所有用户读取。

生产环境建议配置：

```text
ADMIN_SESSION_TTL_SECONDS=43200
DOCXTOOL_USER_SESSION_DAYS=30
COOKIE_SECURE=1
FRONTEND_ORIGIN=https://docx.toolpp.cn
```

## 2. 健康检查与页面接口

### 2.1 官网首页

```http
GET /
GET /index.html
```

返回轻量 HTML 入口，在浏览器端跳转到 `/format`（保留查询参数和 hash），让首页直接进入全宽在线排版工具。旧 `/index.html` 入口同样跳转；服务端仍按原受限资源路由返回 HTML。

### 2.2 在线排版页面

```http
GET /format
GET /format.html
```

返回统一全宽在线排版工作区 HTML，承载公文/论文顶部切换、粘贴纯文本/上传 Word、底部模板选择、原有完整格式设置弹窗、任务状态和结果下载。页面操作继续使用本节的文件接口，不新增后端上传接口或排版引擎。

粘贴模式由浏览器端 `format-app/src/text-docx.js` 先生成最小有效 `.docx`：原文换行、空行与制表符会转为 OOXML 段落/制表符，HTML 富文本、表格/图片/公式不会按原始格式保留；客户端校验 XML 非法字符、文本长度（最多 500000 个 UTF-16 码元）及生成的文件是否超过服务端上传限制。点击「开始排版并下载」后，该临时 DOCX 与真实上传 DOCX 共用现有 `PUT /api/upload`、排版配置、状态轮询和下载流程；不额外创建文本接口，也不在本地持久化粘贴内容。页面的「内容预览」只反映本机原始段落，不代表正式结构识别结果。所有上传与留存规则仍按 §3 执行；用户应避免提交涉密内容。

客户端下载为 `/download`，最近更新仅显示 `data/changelog.json` 中最新一条公开更新，旧 `/changelog`、`/changelog.html` 页面跳转 `/download#latest-updates`；不删历史说明数据，不将源码版本直接当作已经发布的客户端安装包版本。

### 2.3 健康检查

```http
GET /health
```

返回服务进程是否存活。

响应示例：

```json
{
  "ok": true,
  "status": "ok"
}
```

### 2.4 就绪检查

```http
GET /ready
```

检查数据库、输出目录、日志目录是否可用。

成功时 HTTP 状态码为 `200`，失败时为 `503`。

响应示例：

```json
{
  "ok": true,
  "checks": {
    "database": true,
    "output_dir": true,
    "log_dir": true
  }
}
```

### 2.5 版本与运行信息

```http
GET /version
```

公开响应仅保留客户端兼容所需字段：

- `version`: 对外发布包版本，与 `pyproject.toml` / wheel 元数据一致。
- `package_version`: 与 `version` 相同的显式包版本字段，供客户端避免误读。
- `build_version`: 可选构建标识；未配置时为 `null`，不得当作包版本。

Git revision、启动时间、绑定地址、队列/并发、上传限制、文件保留策略和代理密钥配置等运行时信息不通过公开 `/version` 返回；这些信息只在已受管理员鉴权保护的运行时/监控入口使用。
- `queued`: 当前排队任务数。
- `processing`: 当前处理中任务数。

### 2.6 网页访问记录

```http
POST /page-visit
POST /api/page-visit
Content-Type: application/json
```

公开页面异步发送 `{ "path": "/format" }`，每次打开或刷新发送一次。`path` 必须是首页、在线排版、下载中心、更新日志或使用帮助的现有公开页面路径（clean URL 或 `.html`）；不接受查询字符串、管理员页面、API、静态资源或设置 iframe 路径。不需要注册、用户 session 或 CSRF Token。

请求必须通过现有 `FRONTEND_ORIGIN` / 本地来源校验；生产仍要求统一网关 `X-Proxy-Secret`。`/api/page-visit` 经 Pages Worker 映射到 `/page-visit`，仅允许 POST，继续执行 §1.2.1 普通 JSON 请求体上限。后端 GET / HEAD 返回 405，不计数。

成功提交每日访问计数后返回 `200 { "ok": true }`。日期只使用服务端本地时间，客户端提供的日期或次数不会用于计数。此接口不返回统计数字或设置身份 Cookie。错误为：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 400 | `JSON_INVALID` | 请求体不是有效 JSON 对象 |
| 400 | `BODY_READ_FAILED` | 请求体读取失败 |
| 400 | `PAGE_PATH_INVALID` | 缺少或提供了非公开页面路径 |
| 403 | `ORIGIN_INVALID` | 来源不被允许 |
| 415 | `CONTENT_TYPE_INVALID` | 请求未使用 application/json |
| 503 | `VISIT_STATS_UNAVAILABLE` | 每日计数写入失败，未返回成功 |

统计仅保存在 Web 库的每日聚合中，不保存 IP、UA、账号或访客标识，不查询历史账号表。后台 `/admin/growth` 通过现有管理员鉴权展示累计、今日、近 7 日、近 30 日匿名访问及每日折线图/明细，继续支持 7 / 30 / 90 天与自定义日期筛选；WPS 设备增长独立展示。固定窗口都包含今天；图表筛选不改变固定窗口卡片。统计从采集功能上线开始，不回填历史访问；拦截上报、关闭 JavaScript 或网络失败的访问可能未记录，PV 不代表去重访客数。前端上报失败不阻塞页面、不自动重试。

## 3. 文件排版接口

### 3.1 上传 docx 并创建任务

```http
PUT /upload
PUT /api/upload
```

请求体是 `.docx` 文件的原始二进制内容，不是 `multipart/form-data`。

请求头：

- `Content-Type: application/octet-stream`
- `Content-Length: 文件字节数`
- `X-Filename: URL 编码后的原始文件名`
- `X-Proxy-Secret: 必填，必须等于服务端环境变量 PROXY_SECRET`
- `X-Preset-Id: 可选，当前模板 ID`
- `X-Preset-Name: 可选，URL 编码后的当前模板名称`
- `X-Template-Type: 可选，`builtin` 或 `custom`
- `X-Processing-Mode: 可选，处理模式：`smart`、`structural`、`strict` 或 `normalize`。若同时提供配置中的处理模式，二者必须一致。
- `X-Format-Config-Encoding: 可选；传入前端设置时必须为 `base64url-json`
- `X-Format-Config: 可选，base64url 编码后的 JSON 配置`

#### 排版场景与论文模板

统一 `/upload` 接口通过 `X-Format-Mode` 区分排版场景，缺省为 `official`：

- `official`：沿用公文排版参数和 `X-Format-Config` / preset 链路。
- `paper`：使用论文模板和 `PaperService` 链路，不接受公文配置或公文 preset 参数。

论文模板目录：

```http
GET /paper/templates
GET /api/paper/templates
```

`/api/paper/templates` 是 Pages Worker 对 `/paper/templates` 的同源代理路径。每个模板包含浏览器所需的
`id`、`name`、`description` 和只读 `details`；顶层同时返回 `default_template_id`。`details` 直接来自
`apps.paper.templates.template_details()`，包含已校验的页面、标题、正文和目录等规则，不暴露服务端路径、
规则文件位置或内部数据库字段。Web 论文设置器从这些 canonical 字段动态生成控件，不维护另一份论文格式字段清单。

论文上传必须继续使用现有的原始 `.docx` 文件上传安全链路，并额外携带：

- `X-Format-Mode: paper`
- `X-Paper-Template-Id: 模板目录返回的 id`
- `X-Paper-Format-Config: 可选，base64url 编码的稀疏用户覆盖项`
- `X-Paper-Format-Config-Encoding: 存在覆盖项时固定为 base64url-json`

论文覆盖项只允许包含 `template_id`，以及 `details` 已公开的 `global_settings`、`style_rules.*.properties`
和 `style_rules.*.extra` 标量字段。服务端将覆盖项合并到每次重新加载的 canonical template；不会保存或复制完整模板。

论文请求不应携带 `X-Format-Config`、`X-Format-Config-Encoding`、`X-Preset-Id`、`X-Preset-Name`、
`X-Template-Type` 或 `X-Processing-Mode`。公文请求也不应携带任何 `X-Paper-*` 参数。跨场景参数会在文件落盘和入队前返回明确错误码，常见错误为：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 400 | `PAPER_TEMPLATE_REQUIRED` | 论文模式未选择模板 |
| 400 | `PAPER_TEMPLATE_NOT_FOUND` / `PAPER_TEMPLATE_INVALID` | 模板 ID 不可用 |
| 400 | `PAPER_FORMAT_CONFIG_FORBIDDEN` | 论文模式携带公文 `X-Format-Config` |
| 400 | `PAPER_FORMAT_CONFIG_INVALID` | 论文覆盖项无效、包含未知字段或模板 ID 不一致 |
| 413 | `PAPER_FORMAT_CONFIG_TOO_LARGE` | 论文覆盖项超过请求限制 |
| 400 | `PAPER_OFFICIAL_OPTIONS_FORBIDDEN` | 论文模式携带公文 preset/处理参数 |
| 400 | `PAPER_OPTIONS_FORBIDDEN` | 公文模式携带论文模板参数 |

论文任务复用统一任务状态和下载接口：`GET /status/{task_id}`、`GET /download/{task_id}`。任务执行时由 Web
adapter 调用 `apps.paper.service.PaperService.format()`，由 Paper service 完成识别、应用模板和生成合法 DOCX；
Web 层只负责参数校验、任务编排和安全错误映射。

`X-Format-Config` 用于把前端“排版设置”随本次上传传入后端，不新增接口、不改变请求体格式。后端只把它作为当前任务的临时配置使用，不会覆盖随包安装的 `src/docxtool/resources/config/default-format.json`。

### 配置对象顶层键

canonical 功能开关（缺省时使用随包 `default-format.json` 的默认值）：

- `styles`：段落样式规则数组（字体、字号、加粗、编号样式、缩进、对齐）；每条样式可用 `line_spacing_pt` 独立设置固定行距，主标题、标题 1—4、正文等样式互不覆盖。
- `page`：页面版式（纸张、边距、网格行距、字符网格）。`page.line_spacing_pt` 控制全局网格行距；`styles[].line_spacing_pt` 非空时覆盖对应样式，缺省或 null 时继承全局网格行距。全局和样式行距统一限制为 1—200 磅、最多两位小数，且必须以 0.05 磅为步进，以保证能精确写入 DOCX Twips。
- `punctuation`：标点规范化（`enabled`、`mode`：`safe`/`standard`/`off`、`scope`）
- `classification`：段落分类开关（`enabled`、`minimum_auto_format_confidence`）
- `numbering`：标题编号（`enabled`、`mode`）
- `page_number`：页码（`enabled`、`style`、`position`、字体与字号）
- `signature_block`：落款签章（`mode`：`preserve`/`without_seal`/`with_seal`）。随包公文默认模板使用 `with_seal`（加盖印章版式，但不生成印章）；旧请求未提供该字段时仍按 `preserve` 兼容处理。
- `table_format`：表格格式化（当前版本仅支持 `enabled: false`，显式 `true` 会在配置校验阶段失败）
- `cleanup`：样式清理（`enabled`、`mode`）
- `letterhead`：版头（`schema_version: 1`）
- `processing`：处理模式（`strategy`：`smart`/`structural`/`strict`/`normalize`）
- `output_suffix`：下载文件名 stem 后缀，控制最终下载文件名

### punctuation 优先级规则

`punctuation.enabled` 是 canonical 标点开关，拥有最终优先级；`features.punctuation_enabled` 仅为兼容旧客户端而保留：

- `punctuation.enabled` 显式出现时（无论 `true` 或 `false`），以它为准，`features.punctuation_enabled` 不再参与判定。
- `punctuation.enabled` 完全没有出现时，才回退读取 `features.punctuation_enabled`（旧客户端仍可开关）。
- 两者不是两个可同时生效的独立“标点功能开关”；启用 canonical 标点后走 `punctuation.mode` 指定的新标点引擎，仅 legacy 路径走旧引擎。

### table_format 支持状态

当前版本不支持表格格式化：`table_format.enabled` 只接受 `false`（缺省），显式传 `true` 时配置校验返回 `FORMAT_CONFIG_INVALID`，错误字段指向 `table_format.enabled`，原因说明“当前版本暂不支持表格格式化”。表格始终按原样复制。

### output_suffix

`output_suffix` 控制最终下载文件名的 stem 后缀（不包含扩展名）：

- 原文件 `工作报告.docx` + `output_suffix: "_最终版"` → 下载文件名 `工作报告_最终版.docx`。
- `output_suffix` 缺失、`null`、空字符串或纯空白时使用历史默认后缀 `_排版文件`（`工作报告_排版文件.docx`）。
- 已保存模板中的显式 `output_suffix`（例如 `_排版`）会被原样尊重，不会被改写成默认值。
- 后缀会经过与上传文件名相同的安全清洗：不允许目录穿越，Windows 非法字符被替换，最终固定为 `.docx`。

### letterhead

可选顶层 `letterhead` 使用 `schema_version: 1`。`enabled` 默认为 `false`；启用且机关、文号均为空时自动读取源文档的机关标志、发文字号、签发人和分割线并重建，部分填写时按完整手工配置校验。当前 Web 界面固定提交单机关；Core 为历史配置保留联合发文结构，但自动识别到联合源版头时明确停止。机关标志使用初号 42 pt、单倍行距，超过版心宽度时仅允许受限横向压缩（字号仍为 42 pt），`separator_style` 支持 `straight` 和 `star`，红线至首个标题为正文行距 × 2。

WPS 任务窗格的 `/v1/letterhead/inspect`、`/v1/letterhead/prepare` 是本机回环 Control 路由，不属于公网 HTTP API。它们只用于“添加版头”的检查和事务准备，不改变公网请求、Token 或数据库协议。

配置 JSON 结构示例：

```json
{
  "styles": [
    {
      "name": "正文",
      "font": "仿宋_GB2312",
      "size": "三号",
      "bold": false,
      "pattern": "",
      "lang": "",
      "indent": 2,
      "align": "左对齐"
    }
  ],
  "page": {
    "width_cm": 21,
    "height_cm": 29.7,
    "margin_top_cm": 3.7,
    "margin_bottom_cm": 3.5,
    "margin_left_cm": 2.8,
    "margin_right_cm": 2.6,
    "lines_per_page": 22,
    "chars_per_line": 28,
    "line_spacing_pt": 28,
    "space_before_line": 0,
    "space_after_line": 0,
    "grid_alignment": "文字对齐字符网络"
  },
  "features": {
    "numbered_bold_enabled": true,
    "punctuation_enabled": true,
    "page_number_enabled": true
  },
  "punctuation": {
    "enabled": true,
    "mode": "safe",
    "scope": {"body": true, "tables": false, "headers": false, "footers": false}
  },
  "numbering": {"enabled": false, "mode": "safe"},
  "page_number": {
    "enabled": true,
    "style": "dash",
    "position": "outside",
    "font_name": "宋体",
    "font_size_pt": 14,
    "bold": false,
    "first_page": true,
    "section_numbering": "continue",
    "offset_from_text_mm": 7
  },
  "table_format": {"enabled": false, "smart_alignment": false},
  "cleanup": {"enabled": false, "mode": "safe"},
  "signature_block": {"mode": "with_seal"},
  "output_suffix": "_最终版"
}
```

> 说明：示例中 `features.punctuation_enabled` 与 `punctuation.enabled` 同时出现时，`punctuation.enabled` 优先；旧客户端可只传 `features.punctuation_enabled`。`grid_alignment` 的 canonical 值是字符串（例如 `"文字对齐字符网络"`），不是布尔值。

限制：

- 文件必须是 `.docx` 格式，内容需要以 ZIP 文件头 `PK` 开始。
- 单文件大小默认不超过 10 MB。
- 同一 IP 默认 2 秒内只能发起一次上传。
- 队列满时会拒绝新任务。
- 被封禁 IP 不能上传。
- 如果启用了上传限额，同一 IP 在指定时间窗口内超过次数会被拒绝。

本机调用示例：

```bash
curl -X PUT "http://127.0.0.1:9527/upload" \
  -H "Content-Type: application/octet-stream" \
  -H "X-Filename: %E6%B5%8B%E8%AF%95.docx" \
  -H "X-Proxy-Secret: $PROXY_SECRET" \
  --data-binary "@/path/to/测试.docx"
```

远程/代理调用示例：

```bash
curl -X PUT "https://你的域名/api/upload" \
  -H "Content-Type: application/octet-stream" \
  -H "X-Filename: %E6%B5%8B%E8%AF%95.docx" \
  --data-binary "@/path/to/测试.docx"
```

成功响应示例：

```json
{
  "task_id": "b3e4d8a8-0f3a-4f1b-b8c3-5f8b35d02c11",
  "status": "queued",
  "queue_position": 1,
  "queue_ahead": 0,
  "message": "排队中，前方还有 0 个任务"
}
```

常见错误：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 400 | `INVALID_DOCX` | 文件不是有效 docx |
| 400 | `INCOMPLETE_UPLOAD` | 上传内容读取不完整 |
| 400 | `FORMAT_CONFIG_INVALID` | `X-Format-Config` 不是合法的 base64url JSON 配置 |
| 403 | `PROXY_REQUIRED` | 缺少或错误的 `X-Proxy-Secret` |
| 403 | `IP_BANNED` | 当前 IP 已被封禁 |
| 408 | `UPLOAD_TIMEOUT` | 文件读取超时 |
| 413 | `FILE_TOO_LARGE` | 文件为空或超过大小限制 |
| 413 | `FORMAT_CONFIG_TOO_LARGE` | `X-Format-Config` 请求头或解码后的配置过大 |
| 429 | `RATE_LIMITED` | 请求过于频繁 |
| 429 | `UPLOAD_LIMIT_EXCEEDED` | 当前 IP 在限额窗口内已达上限 |
| 503 | `QUEUE_FULL` | 任务队列已满 |
| 507 | `STORAGE_CAPACITY_EXCEEDED` | 永久存储达到全局上限或磁盘低于保留水位 |

### 3.2 查询任务状态

```http
GET /status/{task_id}
GET /api/status/{task_id}
GET /v2/status/{task_id}
GET /api/v2/status/{task_id}
```

`/status`、`/api/status` 保留 v1 兼容；Web 新版使用 `/api/v2/status/{task_id}`（Pages Worker 转发至 `/v2/status/`），二者经过 `web/task_state.py` 的**显式字段白名单**，不得将 SQLite 未审查列、原始异常、客户端 IP/UA、文件路径、文件名、`owner_id`、`processing_options`、内部日志名暴露到 HTTP。既有任务及存量数据永久保存，不因状态接口升级而清理或迁移。`task_id` 必须是上传接口返回的 UUID。状态响应额外提供稳定的 `phase` 字段：`queued`、`processing`、`exporting`、`completed` 或 `failed`，前端应按真实阶段展示进度，不根据轮询次数推算百分比。

状态接口支持可选的有界 long-poll 参数：`wait_ms`（后端最大等待 5000 ms）、`known_status`、`known_phase`。当当前状态仍与客户端已知状态相同时，后端可短暂等待；状态或阶段变化后立即返回，超时则返回当前状态。未提供这些参数时保持普通即时查询兼容行为。

请求示例：

```bash
curl "http://127.0.0.1:9527/status/b3e4d8a8-0f3a-4f1b-b8c3-5f8b35d02c11" \
  -H "X-Proxy-Secret: $PROXY_SECRET"
```

排队中响应示例：

```json
{
  "status": "queued",
  "phase": "queued",
  "time": 1781880000.123,
  "queued_at": 1781880000.123,
  "queue_position": 1,
  "queue_ahead": 0,
  "message": "排队中，前方还有 0 个任务"
}
```

处理中响应示例：

```json
{
  "status": "processing",
  "phase": "processing",
  "time": 1781880000.123,
  "queued_at": 1781880000.123,
  "started_at": 1781880001.456,
  "queue_position": 0,
  "queue_ahead": 0,
  "message": "正在排版"
}
```

完成响应示例：

```json
{
  "status": "done",
  "phase": "completed",
  "time": 1781880005.789,
  "queued_at": 1781880000.123,
  "started_at": 1781880001.456,
  "duration": 4.33,
  "paragraphs": 86,
  "queue_position": 0,
  "queue_ahead": 0,
  "message": "排版完成"
}
```

失败响应示例：

```json
{
  "status": "error",
  "phase": "failed",
  "error_code": "OUTPUT_DOCX_INVALID",
  "queue_position": 0,
  "queue_ahead": 0,
  "message": "排版失败"
}
```

当后端已生成输出文件但生成结果未通过 OOXML 完整性检查时，任务状态为 `error`，`error_code` 固定为 `OUTPUT_DOCX_INVALID`，输出文件会被清理，下载接口继续返回 `FILE_NOT_READY`。

常见错误：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 400 | `INVALID_TASK_ID` | 任务 ID 格式错误 |
| 403 | `PROXY_REQUIRED` | 缺少或错误的 `X-Proxy-Secret` |
| 404 | `TASK_NOT_FOUND` | 任务不存在或已过期 |

### 3.3 下载排版结果

```http
GET /download/{task_id}
GET /api/download/{task_id}
```

任务状态为 `done` 后才能下载。

响应头：

- `Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document`
- `Content-Disposition: attachment; filename=formatted.docx`

请求示例：

```bash
curl "http://127.0.0.1:9527/download/b3e4d8a8-0f3a-4f1b-b8c3-5f8b35d02c11" \
  -H "X-Proxy-Secret: $PROXY_SECRET" \
  -o "排版结果.docx"
```

常见错误：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 400 | `INVALID_TASK_ID` | 任务 ID 格式错误 |
| 400 | `FILE_NOT_READY` | 文件尚未生成 |
| 403 | `PROXY_REQUIRED` | 缺少或错误的 `X-Proxy-Secret` |
| 410 | `FILE_EXPIRED` | 文件路径不可用或被服务器管理员手动移除 |

上传原件、输出文件、任务日志和任务记录永久保留；后台不会按时间自动清理。下载不会删除文件。
`MAX_MANAGED_STORAGE_GB` 默认为 20，`MIN_FREE_DISK_GB` 默认为 5；达到任一限制后，新上传
在读取请求体前以 `STORAGE_CAPACITY_EXCEEDED` 拒绝，历史文件不受影响。

## 4. 管理与监控接口

以下接口都需要管理员鉴权。

封禁、解封、限额和清理四个动作只接受 POST；使用 GET 访问这些动作路径会返回 `405`，不会执行管理操作。

### 4.1 监控面板

```http
GET /monitor?token={ADMIN_TOKEN}
```

返回 HTML 监控页面，包含总任务数、成功率、独立 IP、最近任务、活跃 IP、封禁列表和上传限额配置。

可选查询参数：

- `recent_page`: 最近任务页码，默认 1。
- `recent_size`: 最近任务每页数量，默认 50，最大 100。
- `ip_page`: 活跃 IP 页码，默认 1。
- `ip_size`: 活跃 IP 每页数量，默认 50，最大 100。

示例：

```text
http://127.0.0.1:9527/monitor?token=你的_ADMIN_TOKEN
```

### 4.2 统计 JSON

```http
GET /stats?token={ADMIN_TOKEN}
```

也支持请求头：

```bash
curl "http://127.0.0.1:9527/stats" \
  -H "X-Admin-Token: $ADMIN_TOKEN"
```

响应字段：

- `total`: 总任务数。
- `done`: 成功任务数。
- `error`: 失败任务数。
- `unique_ips`: 独立 IP 数。
- `total_mb`: 上传总数据量，单位 MB。
- `avg_s`: 成功任务平均耗时，单位秒。
- `avg_paragraphs`: 成功任务平均段落数。
- `rate`: 成功率百分比。
- `query`: 当前分页参数。
- `recent`: 最近任务列表。
- `recent_total`: 最近任务总数。
- `recent_page`, `recent_size`, `recent_pages`: 最近任务分页信息。
- `trend`: 按日期聚合的任务趋势。
- `top_ips`: 活跃 IP 列表。
- `ip_total`, `ip_page`, `ip_size`, `ip_pages`: IP 分页信息。
- `banned_ips`: 已封禁 IP 列表。

`recent` 中的任务对象主要字段：

- `id`: 任务 ID。
- `ip`: 客户端 IP。
- `ua`: User-Agent。
- `filename`: 上传文件名。
- `file_size`: 文件大小，单位字节。
- `doc_type`: 文档类型。
- `paragraphs`: 段落数。
- `headings`: 标题数。
- `body`: 正文段落数。
- `duration_ms`: 排版耗时，单位毫秒。
- `status`: `queued`、`processing`、`done` 或 `error`。
- `error`: 错误摘要。
- `log_filename`: 日志文件名。
- `created_at`: 创建时间。
- `done_at`: 完成时间。

### 4.3 IP 明细

```http
GET /ip?addr={ip}&token={ADMIN_TOKEN}
GET /ip?ip={ip}&token={ADMIN_TOKEN}
```

返回指定 IP 的上传明细 HTML。

### 4.4 封禁 IP

```http
POST /ban
```

请求参数使用 `application/x-www-form-urlencoded` 表单传递；路由解析器也接受查询参数或 JSON 请求体，
同名请求体字段会覆盖查询参数。参数如下：

- `ip`：必填，待封禁的 IP；`addr` 作为兼容别名也可使用。
- `reason`：可选，默认值为 `monitor`，服务端最多保留 120 个字符。
- `csrf_token`：可选的表单 CSRF 字段；也可以改用 `X-CSRF-Token` 请求头。

封禁指定 IP。成功后 `303` 重定向回 `/admin/web/security?ip={ip}`。

示例：

```bash
curl -i -X POST "http://127.0.0.1:9527/ban" \
  -H "Cookie: docxtool_admin_session=$ADMIN_SESSION" \
  -H "X-CSRF-Token: $ADMIN_CSRF_TOKEN" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "ip=203.0.113.10" \
  --data-urlencode "reason=too_many_uploads"
```

### 4.5 解封 IP

```http
POST /unban
```

请求参数同样由查询字符串与请求体合并，但只需要 `ip`（或兼容别名 `addr`）和 CSRF 参数/请求头。
解除指定 IP 的封禁。成功后 `303` 重定向回 `/admin/web/security?ip={ip}`。

示例：

```bash
curl -i -X POST "http://127.0.0.1:9527/unban" \
  -H "Cookie: docxtool_admin_session=$ADMIN_SESSION" \
  -H "X-CSRF-Token: $ADMIN_CSRF_TOKEN" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "ip=203.0.113.10"
```

### 4.6 设置上传限额

```http
POST /limit
```

请求参数使用 `application/x-www-form-urlencoded` 表单传递；也接受查询参数和 JSON 对象。
参数如下：

- `enabled`: `1` 表示启用，不传或非 `1` 表示关闭。
- `window_seconds`: 时间窗口，单位秒，最小值 1。
- `count`: 时间窗口内允许上传次数，最小值 1。
- `csrf_token`: 可选的表单 CSRF 字段；也可以改用 `X-CSRF-Token` 请求头。

缺失或不能转换为整数的 `window_seconds`、`count` 使用服务默认值，最终保存值至少为 1。
示例含义：同一 IP 在 3600 秒内最多上传 10 个文件。

成功后 `303` 重定向回 `/admin/web/runtime`。

示例：

```bash
curl -i -X POST "http://127.0.0.1:9527/limit" \
  -H "Cookie: docxtool_admin_session=$ADMIN_SESSION" \
  -H "X-CSRF-Token: $ADMIN_CSRF_TOKEN" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "enabled=1" \
  --data-urlencode "window_seconds=3600" \
  --data-urlencode "count=10"
```

### 4.7 历史清理入口

```http
POST /cleanup
```

该 POST-only 入口不接受业务参数，但仍要求管理员 session 和 CSRF 参数/请求头。
为兼容已有管理员书签保留该入口；永久保留策略下不会删除任何用户文件。成功后
`303` 重定向回 `/admin/web/runtime`。

示例：

```bash
curl -i -X POST "http://127.0.0.1:9527/cleanup" \
  -H "Cookie: docxtool_admin_session=$ADMIN_SESSION" \
  -H "X-CSRF-Token: $ADMIN_CSRF_TOKEN"
```

### 4.8 查看任务日志

```http
GET /log/{task_id}?token={ADMIN_TOKEN}
```

返回指定任务的纯文本日志。

常见错误：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 400 | `INVALID_TASK_ID` | 任务 ID 格式错误 |
| 403 | `UNAUTHORIZED` | 缺少管理员权限 |
| 404 | `LOG_NOT_FOUND` | 日志不存在或已过期 |

## 5. 前端接入流程

浏览器端推荐流程：

1. 用户选择 `.docx` 文件。
2. 前端检查扩展名和大小，小于 10 MB 才上传。
3. 从当前模板和排版设置生成后端兼容配置，结构为 `styles`、`page`、`features`。
4. 对配置执行 `base64url(JSON.stringify(config))`，写入 `X-Format-Config`，同时写入 `X-Format-Config-Encoding: base64url-json`。
5. `PUT /api/upload` 上传原始二进制，请求体仍然只是 `.docx` 文件。
6. 后端在当前任务内把配置转换为 `StyleRule`、`PageSettings` 和功能开关，传入 engine 排版。
7. 读取响应中的 `task_id`。
8. 通过 `GET /api/status/{task_id}` 查询状态；推荐携带 `wait_ms=5000&known_status=...&known_phase=...` 使用有界 long-poll，避免固定每秒空轮询。
9. 状态为 `queued` 时显示排队位置，`phase=queued`。
10. 状态为 `processing` 时按真实 `phase` 展示处理中或导出中；不得根据查询次数伪造百分比。
11. 状态为 `done`、`phase=completed` 时请求 `GET /api/download/{task_id}` 并触发浏览器下载。
12. 状态为错误终态、`phase=failed` 时显示错误摘要。

前端默认使用同源 `/api/*` 路径。Cloudflare Pages 的 `src/frontend/site/_worker.js` 负责把公开 API 请求转发到后端不带 `/api` 的直连路径：

- `/api/upload` → `/upload`
- `/api/status/{task_id}` → `/status/{task_id}`
- `/api/download/{task_id}` → `/download/{task_id}`
- `/api/presets`、`/api/presets/sync`、`/api/presets/{preset_id}` → `/presets`、`/presets/sync`、`/presets/{preset_id}`
- `/api/admin/*` → `/admin/*`
- `/api/health`、`/api/ready`、`/api/version` → `/health`、`/ready`、`/version`

Worker 还会代理管理页面直接使用的后端路径：

- `/admin/login`、`/admin/logout`、`/admin/session`
- `/admin`、`/admin/growth`、`/admin/web/*`、`/admin/wps`、`/admin/wps/users`、`/admin/wps/devices`、`/admin/wps/tasks` 和单个 WPS 用户详情
- 已精确允许的 WPS 管理 POST：用户状态、设备状态、密码重置、通知发送和账号删除
- `/monitor`、`/stats`、`/ip`
- `/ban`、`/unban`、`/limit`、`/cleanup`
- `/log/{task_id}`
- `/presets`

相似但不匹配的路径不会代理，例如 `/apiary`、`/monitor-evil`、`/unknown` 会按静态资源处理。

`/admin/growth` 仅允许 `GET` 回源，查询参数原样保留；继续使用现有管理员会话 Cookie 转发与后端管理员鉴权。其他业务方法在 Worker 返回 `405`；`OPTIONS` 沿用统一预检行为返回 `204`，不回源。该路由的公网生效需要部署包含修复的 Pages Worker，单独更新后端程序文件不会更新公网代理。

### 匿名用户模板

- 首次访问 `GET /api/presets` 时，后端通过 `Set-Cookie` 下发签名的
  `docxtool_anon_user` 匿名用户 Cookie。
- Cookie 使用 `HttpOnly`、`SameSite=Lax` 和长期 `Max-Age`；HTTPS 部署时同时使用
  `Secure`。客户端不需要、也不能读取匿名用户 ID。
- `GET /api/presets` 返回系统模板、公共模板和当前匿名用户的个人模板。
- 网页公文编辑器使用 `GET /api/presets/sync?scope=personal&cursor=...`，全量和增量响应的 `changes` 只包含系统模板与当前使用者的个人模板；`cursor` 仍跟随服务器同步进度。省略 `scope` 时，同步响应也包含公共模板。
- 普通用户通过 `POST /api/presets` 创建个人模板，只能修改或删除自己的模板。
- 网页的模板 `POST`、`PUT`、`DELETE` 附带 `?scope=personal`，按当前账号或匿名会话的个人模板权限执行，登录用户仍须通过 CSRF 校验。同时持有管理员会话时也按个人模板处理。
- 匿名模板的 `POST`、`PUT`、`DELETE` 必须来自 `FRONTEND_ORIGIN`；本地开发允许同源
  `localhost`、`127.0.0.1` 或 `::1`。
- 管理员会话继续创建和维护公共模板。旧数据库模板迁移后保持公共可见。
- Cloudflare Worker 只转发 `docxtool_admin_session` 和 `docxtool_anon_user` 两种 Cookie，
  其他 Cookie 和敏感认证请求头会被过滤。

## 6. 统一错误格式

接口错误统一返回 JSON：

```json
{
  "error": "给用户看的中文错误信息",
  "code": "MACHINE_READABLE_CODE"
}
```

客户端建议优先展示 `error`，同时在日志中记录 `code` 和 HTTP 状态码，便于排查。

## 7. 部署注意事项

1. 生产环境必须设置不同的随机 `ADMIN_TOKEN` 和 `PROXY_SECRET`；缺失、弱密钥或示例值会拒绝启动。
2. Python 只监听 `127.0.0.1:9527`。网页、管理后台和 WPS 公网 API 的唯一入口是 `https://docx.toolpp.cn`；终端用户可使用 IPv4 或 IPv6。不要对公网开放本地后端 `8080` 或 `9527`，也不要保留服务器 IP 或 HTTP 管理入口。
3. Cloudflare Pages 前端访问同源 /api/*、/admin/* 和 /wps-api/v1/*。Worker 通过设置的 HTTPS BACKEND_BASE_URL 转发，并注入 X-Proxy-Secret。回源地址须使用不含路径或凭据的 HTTPS 主机名。
4. Pages 只配置 `BACKEND_BASE_URL` 与 `PROXY_SECRET` 两个 Secret；后者必须与后端环境变量 `PROXY_SECRET` 完全一致。浏览器、WPS 客户端和仓库源码都不能持有这些服务间凭据，也不启用 Cloudflare Access Service Token。
5. 本地配置方式见仓库 README 和 src/.env.example。
6. `var/logs/` 和 `var/outputs/` 是运行时目录，仓库中只保留 `.gitkeep`，实际日志和生成文件不应提交。
7. `var/data/stats.db` 是源码树运行时 SQLite 数据库位置，不应提交到仓库。若根目录已有旧版 `stats.db` 且未设置 `DATABASE_PATH`，后端会继续使用旧库，迁移需人工停服务后执行。仅解析默认路径不会创建数据库目录，首次实际连接时才会创建父目录；wheel 安装后默认运行数据根不在 `site-packages`。

## 8. WPS 插件公网接口（机器码登记，账号协议已停用）

**现行权威合同（2026-10-25 起）**：WPS 默认仅登记机器码，不存在注册、密码登录、设备秘密生成或 Bearer 认证流程。Python 3.8/Windows 7 兼容目标不变。机器码是客户端可伪造的**设备标签**，绝不是身份持有证明：不得用它领取历史账号 session、通知、已授权排版任务、管理员权限或下载私人文件。WPS 本机一键排版采用本地安全事务、`wps_builtin` 配置和公文 Engine，不再调用受账号保护的公网排版授权，也不向旧账号队列补报；历史数据完全保留，不自动合并、归属改写或清理。

### 当前公开接口

| 方法 | 路径 | 行为 |
| --- | --- | --- |
| `GET` | `/wps-api/v1/client/version` | 匿名读取客户端版本及下载地址 |
| `POST` | `/wps-api/v1/device/identify` | 匿名登记或刷新机器码元数据；返回 `machine_code`、`recorded=true` 及兼容的公开中转能力 `recognition_relay_schema` |
| `POST` | `/wps-api/v1/recognition/relay` | WPS 识别中转兼容 V1 与 V2 轻量回执；返回的数据与请求相同 |
| `POST` | `/wps-api/v1/machine/format-result` | 接收机器模式排版终态元数据，供管理员查看 |
| `POST` | `/wps-api/v1/machine/format-diagnostic` | 独立接收正式排版失败及结果待确认的白名单摘要 |

新服务器在机器登记响应中声明 `recognition_relay_schema="wps-recognition-relay-v2"`。新客户端仅在本次成功登记且机器码匹配、能力明确时采用 V2，字段为 `schema_version`、`kind`（`official` 或 `paper`）、`nonce`（32 位小写十六进制随机值）及 `paragraph_count`（0–1000000 的整数）。服务器严格校验并回显该摘要；客户端必须核对全部字段，不发送正文、识别对象树、文档路径、原生对象或内容哈希。WPS 原位计划可在等待 V2 回执时并行进行本地临时渲染，但只有确认回执后才生成并放行写入计划。远端失败或回执变化仍阻止此次排版，不自动向旧协议降级。

旧服务器未声明能力时，新客户端保持原 V1 协议；旧客户端仍可向新服务器发送 V1。V1 中转请求 JSON 字段为 `schema_version`（固定 `wps-recognition-relay-v1`）、`kind`（`official` 或 `paper`）、`result`（`encoding` 为 `gzip-base64`，`content` 为 gzip 压缩 JSON 的 Base64 字符串）。返回标准信封，`data` 与请求对象相同；客户端严格检查后恢复本地模型。正文可能包含在压缩结果中，压缩不是加密；服务器不保存或记录内容。DOCX 文件与原生对象不上传。请求体上限为 8 MiB 与配置上传上限中较小者，限流每 IP 1800 次/600 秒；非法字段返回 `400 WPS_RELAY_INVALID`。连接、限流、响应或完整性失败都阻止此次一键排版并保留原稿，不影响预览和设置。中转不构成认证，也不启用旧账号接口。先部署服务器和网关，再分发新客户端；本次变更不授权部署。

排版终态接口仅接受 `request_id`、`machine_code`、`command`（`apply`/`paper_apply`）、`status`（`success`/`failed`）、`finished_at`（Unix 秒）、`duration_ms`、可空 `paragraph_count`、`document_name`（仅文件名）、`app_version`、`error_code`；不接收文档正文、完整路径或识别 JSON。成功返回 `data={"request_id":...,"recorded":true}`；同请求和相同内容重复提交幂等，内容冲突返回 `409 WPS_TASK_CONFLICT`。接口经网关且每 IP 600 秒限 1800 次，机器码只是可伪造标签，记录是客户端自报而非可信认证。客户端先将终态写入本地 SQLite 队列，后台持久化尝试次数、下次重试时间及稳定错误元数据；网络/429/5xx 采用 30 秒起步、上限 30 分钟的指数退避，客户端/协议永久错误采用 15 分钟起步、上限 24 小时的指数退避。队列无重试次数上限、无记录容量上限、无 TTL；只有服务器返回匹配的成功确认后才删除本地记录。终态上报独立于排版事务。本机队列写入失败时，客户端记录后台错误，并按实际排版结果显示提示。暂存失败的终态无法保证自动补报。管理员 `/admin/wps/tasks` 同时展示新记录和标记为历史的旧记录。

独立诊断接口经同一网关接受 `application/json` 对象，体积最多 4 KiB，每 IP 600 秒限 180 次。必传 `schema_version`（`wps-format-diagnostic-v1`）、`diagnostic_id`（32 位小写十六进制）、`request_id`、`machine_code`、`command`（`apply` 或 `paper_apply`）、`outcome`（`failed` 或 `unknown`）、`stage`、`app_version`、`platform`（`win32` 或 `linux`）、`duration_ms` 和 `finished_at`（Unix 秒）。可选 `error_code`、`error_type`、`source_format`（`doc`、`docx`、`wps`）、`transaction_state`、`recovery` 和 `wps_version`（宿主提供的数字版本）。阶段、已有错误码、异常类型及事务观测值采用 [诊断契约白名单](../src/docxtool/wps_server/diagnostic_contract.py)。`unknown` 仅表示宿主会话切换后已送达命令的结果未能确认，阶段固定 `host_replaced`。

客户端由 `Application.Version` 读取宿主版本。读取失败或值不符合数字版本格式时省略 `wps_version`。 [WPS Application 接口](https://open.wps.cn/documents/app-integration-dev/wps365/client/wpsoffice/jsapi/wps/Application/obj)

成功写入后返回标准信封 `data={"diagnostic_id":...,"recorded":true}`；相同编号及内容重报返回同一回执。字段无效返回 `400 WPS_TASK_INVALID`，同编号内容冲突返回 `409 WPS_TASK_CONFLICT`，存储空间不足返回 `503 STORAGE_CAPACITY_EXCEEDED`。诊断和排版终态使用各自的队列、接口和回执。客户端遇网络、限流、临时存储错误、旧网关或无法确认回执时，按 30 秒至 30 分钟退避持续补传。永久协议拒绝的摘要暂停重试并保留在本机。机器码仍只是客户端自报标签。管理员可经 `/admin/wps/tasks?view=diagnostics` 筛选并导出单条 JSON。独立存储和留存见 [日志规范](LOGGING.md#8-文件轮转存放与异常降级)。

服务器 SQLite v10→v11 只新增 `wps_machine_format_requests`，不改写历史行；旧服务不支持 v11。升级前应按既有生产授权流程备份，先更新服务器和网关、验证后再分发客户端。回滚不得删除新表或覆盖新旧记录，需先准备兼容 v11 的服务版本；不能直接用只支持 v10 的旧程序回退。

`POST /wps-api/v1/device/identify` 提交示例：

```json
{
  "machine_code": "DCT-8F31-72A9-4C22-91BC",
  "device_name": "DESKTOP-ABC",
  "platform": "windows",
  "app_version": "6.0.46"
}
```

成功的标准 `wps-api-v1` JSON envelope 中，`data` **严格为**：

```json
{"machine_code":"DCT-8F31-72A9-4C22-91BC","recorded":true}
```

不返回 `user_id`、`device_id`、`user`、`device`、Bearer、设备秘密、历史通知、排版记录、地址或权限。不得传 `device_secret`、IP、location 或多余字段；字段缺失返回 `400 WPS_FIELD_REQUIRED`，多余字段返回 `400 WPS_UNKNOWN_FIELD`；机器码或字段不合法时使用 `MACHINE_CODE_INVALID` / `DEVICE_FIELD_INVALID` / `APP_VERSION_INVALID`，携带 `device_secret` 返回 `400 MACHINE_IDENTIFY_METADATA_ONLY`。限流为每 IP **1800 次/600 秒**以及同一 IP+机器码 **12 次/600 秒**，超额 `429 RATE_LIMITED`；新标签总数达到 **100000** 时拒绝新写入，返回 `503 MACHINE_REGISTRY_CAPACITY`，已有标签仍可更新。重复登记只刷新 `app_version`、`last_seen_at` 和 `seen_count`；匿名请求**不能改写已有** `device_name` / `platform` / `first_seen_at`。机器码是可被冒用的不可信标签，不保证首次上报者就是该设备。服务端 `wps_server/database.py` 的 Schema v10 仅新建独立 `wps_machine_registry`（machine_code 为主键），不引用或修改旧的 `wps_users`、`wps_devices`、`wps_sessions`、`wps_device_credentials`、`wps_device_credential_audit`、通知或任务。

旧 `/wps-api/v1/auth/*`、`/device/session`、`/device/credential/*`、`/heartbeat`、`/notifications/read`、`/format/authorize`、`/format/result` **不再提供账号能力**，一律返回 `410 WPS_ACCOUNT_MODE_RETIRED`，包括携带历史有效 Bearer 的请求，避免旧协议旁路。已有历史账号及排版记录只读保留，管理后台原账号写入口始终 fail-closed `403 WPS_ADMIN_MUTATIONS_DISABLED`，不触发删除或账号数据迁移。旧 `WPS_ADMIN_MUTATIONS_ENABLED` 环境开关已退役，即使设置为 `true` 也无法重新开启旧账号写入。机器码登记遇临时网络故障、429 或服务端/网关 5xx 时客户端仍可启动并有限次后台重试，包括非 WPS 格式的网关错误；一键排版必须另行通过识别中转。其他 4xx 及成功响应的契约错误仍阻止启动。管理后台机器登记目录：`GET /admin/wps/machines`（管理员鉴权）。

`GET /wps-api/v1/client/version` 仍无需 Bearer；标准响应只含公开版本信息、下载页和发布说明，不含设备/账号信息。Cloudflare Worker 只转发 allowlist 路由，不自动将旧账号路由映射到 `/device/identify`。本机模板 `format_profiles.db` 以局部 `machine:DCT-...` 命名空间隔离，不等同公网用户身份，也不迁移旧模板归属。

### 历史参考（停用的 WPS 账号/设备凭据协议，不是现行行为）

以下注册、登录、Bearer、旧通知和凭据语义仅说明保留的历史表、兼容模块和原有数据约束；其描述中的“当前”“默认”均应按**停用前**解读，不能用它们替代本节现行接口。请勿恢复机码认证旧 Bearer、删除历史数据或在新客户端启用以下端点。

### 8.1 Account Bootstrap Snapshot 与重新认证

#### 8.1.1 Device Session Bootstrap

`POST /wps-api/v1/device/session` 不使用 Bearer 令牌，客户端提交：

```json
{
  "machine_code": "DCT-8F31-72A9-4C22-91BC",
  "device_secret": "<此处填写 OS 安全随机数生成的 32 字节 base64url>",
  "device_name": "DESKTOP-ABC",
  "platform": "windows",
  "app_version": "5.9"
}
```

成功响应沿用 Account Bootstrap Snapshot，并额外返回一次性 `session_token`；`device` 至少包含
`id`、`machine_code`、`device_name`、`platform` 和 `status`。服务端从 Worker/Origin 受信请求头和
`client_ip()` 得到公网 IP，Cloudflare `country`、`region`、`city` 只作为可信归属地来源。客户端
提交的同名伪造 Header 会在 Worker 侧先删除并由 Worker 重建。常见设备启动错误为：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 400 | `MACHINE_CODE_INVALID` / `DEVICE_FIELD_INVALID` | machine_code 或设备元数据不符合协议 |
| 403 | `DEVICE_DISABLED` | 该 machine_code 对应设备已被管理员停用 |
| 403 | `DEVICE_CREDENTIAL_REVOKED` | 当前安全设备凭据已经撤销，禁止静默建立历史身份 |
| 426 | `DEVICE_CLIENT_UPGRADE_REQUIRED` | 旧 machine_code-only 客户端必须升级 |
| 400（客户端本地） | `WPS_DEVICE_CREDENTIAL_HTTPS_REQUIRED` | 凭据不能通过 HTTP 传输（含本机回环） |
| 400（客户端本地） | `WPS_DEVICE_CREDENTIAL_REDIRECT_DENIED` | 不允许携带敏感凭据跟随任何 HTTP 3xx 重定向 |
| 500 | `WPS_DATABASE_FAILED` | 服务端无法完成设备 session 事务 |

设备模式重新认证仍重复调用此接口，不打开账号登录窗口；`machine_code` 本身不是密码或强认证凭据。设备凭据通道严格要求 `https://`，不允许 3xx 跳转：仓库历史的本地测试配置 `src/apps/wps/client-config.json` 当前为 `http://127.0.0.1:9527`，**不可用于新的安全设备登录**；本地人工验收必须先由管理员单独配置可信 HTTPS 测试代理，不允许通过开放 HTTP 例外或改用真实生产账户来绕过。用于并发首次初始化的 Windows NTFS 无覆盖 hardlink 原子发布不覆盖旧凭据；旧身份文件不完整或 ACL 不安全时稳定失败。SQLite 7→8 仅增加 `wps_device_credential_audit` 只追加事件表，仅记录 `event_id/user_id/device_id/event/created_at`，事件 `registered/authenticated/bound/rotated/revoked` 与凭据事务一起提交，不含 Bearer、机器 GUID、设备秘密、IP 或机码；所有历史记录继续保留。

`POST /wps-api/v1/auth/register`、`POST /wps-api/v1/auth/login` 和 `GET /wps-api/v1/auth/me` 共用 Account Bootstrap Snapshot。其公共字段为：

- `user.id`、`user.username`、`user.status`；
- `device.id`、`device.device_name`、`device.platform`、`device.status`；
- `session_created_at`、`session_expires_at`；
- `features`、`config_version`、`heartbeat_interval_seconds`。

注册和登录在此 Snapshot 基础上额外返回一次性 `session_token`；`GET /wps-api/v1/auth/me` 不返回 Token，只用于将当前 bearer 对应的公共 Snapshot 合并到本机账号。新客户端必须校验上述必需字段和类型；缺少字段以 `WPS_PUBLIC_RESPONSE_INVALID` 失败，不能猜测本地默认值。旧客户端可以忽略新增字段。

`POST /wps-api/v1/heartbeat` 同样返回 `account_status`、`device_status`、`session_expires_at`、`features`、`config_version` 和 `heartbeat_interval_seconds`。心跳间隔由服务端给出，客户端不应在字段缺失或非法时自行猜测节拍。

当公网请求返回 `SESSION_INVALID`、`SESSION_EXPIRED`、`INVALID_CREDENTIALS`、`ACCOUNT_DISABLED` 或 `DEVICE_DISABLED` 时，桌面客户端必须只清除本地会话并进入重新认证状态，不得清除持久 outbox。设备模式重新调用 `/device/session`；Compatibility 账号模式才打开账号登录窗口，运行期不得自动提交旧密码。重新认证成功后按正常流程继续补报；本地数据清理只能由用户明确确认触发。

### 8.2 账号通知与展示确认

成功的注册、登录和 heartbeat 响应可以追加可选 `notifications` 字段；`GET /wps-api/v1/auth/me` 只返回 Bootstrap Snapshot，不返回待确认通知。新客户端遇到字段缺失时按空列表处理，以兼容尚未提供通知的旧服务端。通知列表最多 20 条，每项包含：

- `notification_id`：以 `wnot_` 开头的稳定通知编号；
- `title`、`body`：管理员编写的纯文本标题与正文，分别最多 120 和 2000 个字符；
- `level`：`info`、`warning` 或 `error`；
- `created_at`：通知创建时间。

客户端按 `notification_id` 去重，展示时按纯文本处理，不能将标题或正文作为 HTML 注入。通知不写入本地账号库；任务窗格已经展示后，通过本机 Control 转发以下公网确认请求：

```json
POST /wps-api/v1/notifications/read
Authorization: Bearer <session_token>

{
  "notification_ids": ["wnot_..."]
}
```

响应只返回本次实际从待确认状态更新成功的编号：

```json
{
  "acknowledged_notification_ids": ["wnot_..."]
}
```

`notification_ids` 必须是 1–20 个合法编号；服务端会去重，并且只确认当前账号尚未确认的通知。未知、其他账号、已确认或重复编号不产生副作用，因此重复确认安全幂等。`acknowledged` 仅表示客户端已确认展示，不声称用户本人已阅读。展示确认失败时客户端保留待确认摘要，后续状态更新可再次尝试。

常见错误：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 400 | `WPS_NOTIFICATION_IDS_INVALID` | 通知确认编号为空、超出上限或格式无效 |
| 401 / 403 | 现有会话错误 | 确认请求仍遵循现有 Bearer 会话校验 |

### 8.3 WPS 管理写操作

以下路径是历史管理员工作台的兼容路由，不属于 WPS 公网客户端协议。**6.0.46 起 WPS 机器码模式取消账号管理，所有这些旧账号管理 POST 实际上固定返回 `403 WPS_ADMIN_MUTATIONS_DISABLED`**（要求先通过管理员 session 与 CSRF）；即使内部错误地传入 `mutations_enabled=True`，账号硬删除也固定拒绝 `403 WPS_ADMIN_DELETE_RETIRED`。旧数据、凭据和审计记录保持只读。下表仅描述停用前的历史接口含义，不是当前可用功能。

当前默认设备身份工作台以 machine_code 为主身份：用户列表、Overview 和任务页不展示内部 username，列表展示 machine_code 与 IP 归属地且不展示完整公网 IP；详情页才展示完整 IP 和国家/地区/城市。当前主 UI 只提供设备启停和通知操作，下面保留的账号状态、密码重置和删除接口仅用于 Compatibility/历史管理，不因页面隐藏而删除。

| 方法 | 路径 | 必填表单字段 | 结果 |
| --- | --- | --- | --- |
| `POST` | `/admin/wps/users/{user_id}/status` | `status=active/disabled` | 更新账号状态；停用时撤销该账号会话 |
| `POST` | `/admin/wps/devices/{device_id}/status` | `status=active/disabled` | 更新设备状态；停用时撤销该设备会话 |
| `POST` | `/admin/wps/users/{user_id}/password` | `password`、`password_confirmation` | 校验并重置密码，撤销该账号会话 |
| `POST` | `/admin/wps/users/{user_id}/notifications` | `title`、`body`、`level=info/warning/error` | 发送纯文本账号通知并记录成功审计 |
| `POST` | `/admin/wps/users/{user_id}/delete` | `confirmation_username` | **永久停用**：不再执行任何账号硬删除（包括旧账号） |

历史版本成功操作以 `303` 跳转到对应 WPS 管理页；历史业务写入和管理员审计在同一 SQLite 事务中提交。**当前禁用状态不产生账号写入，也不生成新的删除审计记录**；旧日志、凭据及历史记录不会被删除或改写。

常见错误：

| HTTP 状态码 | code | 含义 |
| --- | --- | --- |
| 403 | `WPS_ADMIN_MUTATIONS_DISABLED` | 服务端管理写操作门禁未启用 |
| 400 | `WPS_ADMIN_STATUS_INVALID` | 账号或设备状态不是 `active` / `disabled` |
| 400 | `WPS_ADMIN_PASSWORD_CONFIRMATION_INVALID` | 两次输入的新密码不一致 |
| 403 | `WPS_ADMIN_DELETE_RETIRED` | 即使内部管理写门禁被开启，历史账号硬删除也永久拒绝 |
| 400 | `WPS_NOTIFICATION_TITLE_INVALID` / `WPS_NOTIFICATION_BODY_INVALID` / `WPS_NOTIFICATION_LEVEL_INVALID` | 通知标题、正文或级别无效 |
| 403 | `CSRF_INVALID` | 管理员 CSRF 校验失败 |
| 404 | `WPS_USER_NOT_FOUND` / `WPS_DEVICE_NOT_FOUND` | 目标账号或设备不存在 |

`DATABASE_PATH` 与 `WPS_DATABASE_PATH` 必须解析到两个不同的 SQLite 文件；配置为同一文件时，服务在初始化任一数据库前以 `WPS_DATABASE_PATH_CONFLICT` 停止启动。

历史停用的 `POST /wps-api/v1/format/result` 接口不再接收排版结果。现行识别中转的数据边界见本节“当前公开接口”。本文是 WPS 外部字段、状态码和错误码的唯一契约；实现边界见根目录 `WPS_SERVER_TECHNICAL_DESIGN.md`。
