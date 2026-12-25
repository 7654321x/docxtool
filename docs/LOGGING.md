# 一键排版工具统一日志框架规范

> **状态（2026-11-21，本轮全仓治理）**：已将中文优先输出和可验证的现场诊断扩展到公文 Core/Web 上传/WPS 公网通信与数据库/Paper 主要流程/Reader 主要流程及存储事务，形成统一异常证据工具和只读全仓审计脚本。**“已覆盖主要业务边界”不等于 100% 的异常路径均有独立诊断**；剩余候选清单和验证范围详见第 11 节，真实 WPS GUI/生产仍 NOT_RUN。
>
> 本文是一键排版工具日志**行为、字段、分级、脱敏、输出与回归验收**的唯一项目级规范（canonical owner）。适用于 Web、WPS、Official Document、Paper、Reader 与 SDK。项目执行触发条件由根 `AGENTS.md` 引用；既有 WPS 专项执行门禁见 [WPS_REGRESSION_CHECKLIST.md](WPS_REGRESSION_CHECKLIST.md#日志六层和控制台分流)。本文不授权删除历史记录或改动生产部署；本轮已实施的 Formatter 修改与尚未实施的跨域改造明确分开。

## 1. 目标、边界和现状

**目标（用户于 2026-11-21 明确修正）**：不减少正常日志与 DEBUG 的逐步骤记录。让开发者按“时间与级别 → 中文模块 → 中文动作/结果 → 经证据支持的具体错误原因与排查方向 → 英文事件标识和原有结构化字段”的顺序快速读懂每一步，并能凭 `request_id` / `task_id` / `operation_id_short` 追踪全流程。默认保留现有完整文件日志与阶段事实；控制台过滤和文件路由维持既有兼容，不把隐私安全脱敏误解为删减诊断步骤。

**当前已有实现（必须保留）**：

- Core 统一格式及文档关联入口：`src/docxtool/document/diagnostics/logging.py`；当前 Web 主日志为 `一键排版工具.log`，使用 5 MiB、5 份备份轮转，文件级 DEBUG。历史 `公文排版工具.log` 仅作为旧日志保留，不再作为新日志写入目标。
- WPS 日志路由：`src/apps/wps/control/logging_adapter.py`；控制台、`operations.log`、`runtime.log` 三通道；现有 WPS 文件为 10 MiB、5 份轮转，按真实执行事实使用 L01–L06 和 TASK；相关测试 `tests/wps/test_wps_log_routing.py`。
- Paper 已有 `src/apps/paper/infra/logging_utils.py` 的字段脱敏/上下文能力。Web 状态监控与管理任务详情的日志查询也已有现行契约。
- WPS 的旧 `document*.log`、调用方 `log_file` 字段、历史诊断链接及任务恢复能力**不得因本规范被清理或静默失效**。
- 原位排版文档绑定失败额外记录检查点、宿主代数/连接/活动文档或快照失配原因，快照失配只记录首个差异处的白名单部件类别、长度和 UTF-16 偏移，不记录差异内容。写后保护核验分别记录段落及实际输出序号、异常的共享样式祖先或页脚/表格固定检查点，不输出任何原文、用户样式名或关系目标。后台撤销回执分别记录内容与格式、Undo 返回时及取证后 Saved，不写入 Saved。独立语料回执保留严格状态、四时点绘图网格与页面数值、耗时、警告及安全关闭结论，告警边界见 WPS 回归清单，不改变产品恢复规则。
- WPS bootstrap 主脚本和子脚本加载成功记录实际 `page_version`；未被 Host 领取的 Ribbon 入口失败单独关联本次 request_id，保留上一次终态但不重新作为本次回执处理。
- `taskpane.apply.ribbon_only` 记录侧栏未启用旧公文提交入口；功能区提交仍沿用原请求号和 HostBridge 日志。
- WPS 原位排版以同一 request_id 关联 Ribbon、计划、宿主写入、结构校验及撤销；建立事务后记录 operation_id_short。成功的内存应用记录 live_readback_passed 和 save_called=false，不能写成保存成功。上传前快照重新采集记录 format.native.snapshot.capture_retry（同一请求、仅一次、不记录 XML）；已有事务回执确认后的零写入重制计划记录 format.native.snapshot.retry；不记录原始 XML、正文、文件路径或 COM 异常文本。 公文预览使用本机实时快照时以 preview.snapshot.start 和 preview.snapshot.completed 记录请求号、分片数及耗时。失败在 preview.snapshot.failed 保留阶段、异常类型与已有错误码，禁止输出原始快照、临时文件路径或正文。公文及论文预览在等待期间切换文档时记录 preview.document_binding.changed（请求号和阶段）；不写入其他文档，也不跨文档登记批注会话。 论文和独立版头在创建桥接文档前发现切换或未保存修改时，记录 format.bridge.source_changed，回收尚未运行的计划。
- 所有主送对象共用的明确零缩进，在既有 `live_readback_passed`（未保存）或测试写入器 `saved_readback_passed` 中附上最后一条核验成功的 `type_id=recipient`、`host_paragraph_index`、`property_action=verify_recipient_indent`、`actual_value`（首行字符数）与 `observed_indent_pt`（首行磅数）。任一属性不符仍按原错误码与属性名报告，不以回读代替真实版面验收。
- Web 上传成功响应若无有效任务回执，在浏览器记录 web.upload.receipt.invalid（HTTP 状态和原因；不记录回执内容、文件名或任务号），并结束上传状态，不自动重发。
- 前台全文批量排版复用 `format.native.checkpoint`。按阶段记录实际耗时和写入次数，`paragraph_batch_yielded` 只记录实际调度边界。没有逐段刷新时不产生刷新轨迹。`format.native.final_refresh` 只说明最终刷新接口结果。旧版逐段记录的解释保留在下文。

**从历史样本发现的治理需求**：旧文件 `公文排版工具.log` 样本 13,930 行，其中 DEBUG 6,591 行、INFO 7,109 行、WARNING 7 行、ERROR 20 行；`paper.template.loaded` 出现 351 次、WPS 数据库初始化和配置加载各 331 次；自由文本与 `event | message | fields` 混合，测试堆栈可能写进普通记录。**这些逐步事件保留，不以次数多为错误，也不对其压缩或自动聚合**。主要缺陷在中文含义被英文事件前缀挤到后面、错误信息难以第一眼定位。样本混有测试痕迹，不代表生产错误率或真实调用频次。

## 2. 不可突破的原则

1. **日志是事实，不是剧情**：只记录实际发生的事件；未运行阶段用 `not_run` / `not_observed`，不补造“成功”。分段/预览不经过 L05/L06 时不得声称全链通过。
2. **逐步过程完整保真**：每一步实际发生的动作、打分、决策、阶段起止、重试、回滚、校验和异常都继续记录；同一事件因多次真实执行而重复属于有效日志，不使用事件去重、聚合或采样掩盖。多个模块真实产生不同边界事实（包括异常传播）都应可查，允许一个明确的根错误及完整传播链。
3. **保留现有 INFO/DEBUG 细节**：任务开始、各步骤输入检查、逐段打分与决策、编号与字体参数、每个 run、阶段起止、导出与失败链路均按其原有等级、原有出现次数保留。INFO 并非“只准摘要”；DEBUG 不为降低数量而禁用、降级或截断。当前已存在的控制台/业务/运行三通道路由不擅自改变。
4. **中文显示先于英文机器标识**：开发者可读文本以中文动作/结果为视觉主体，机器字段与英文 event 保留在右侧供 grep/Agent/后台精确检索；展示层不改变内部字段值、事件名或机器判定规则。错误/警告必须在中文首部说明**发生了什么、在哪一步、为何失败（有证据时）、如何排查**；不能新造错误码，不能用任何错误码充当原因，也不要在中文首部显示 `（错误码：XXX）`。已有 `error_code` 仅作为兼容机器字段留在尾部供旧接口和诊断检索，不能静默删除。原因暂未定位时必须**在抛出异常的 owner 现场新增一条或多条脱敏诊断事件**（异常类型/原因链、实际状态、配置字段存在性、服务器响应/超时、WPS 宿主回读结果等能够直接判断的证据），不能仅写“具体原因尚未确认”或泛泛建议；绝不从笼统的“请求失败”猜“网络未连接”，或从“配置加载失败”猜“设置值错误”。
5. **默认脱敏且日志不影响业务**：失败日志不得改变业务结果；日志写入失败可降级输出最小安全告警，但不得打断保存、删除恢复副本、上传、重试或回滚等既有事务。
6. **避免大迁移**：可新增标准化输出适配器，但不能复制第二套业务状态机、改变 Python 3.8/Win7 兼容要求、引入不可控远端采集或默认上传业务原文。

## 3. 统一事件契约（目标态）

**当前优先交付格式是中文优先的人类可读文本日志**；任何 JSON Lines 只适用于未来明确需要机器采集的并行独立输出，不作为替换中文主日志的目标，也不增加一份未经授权的重复日志。现有英文事件与字段保留供检索。若未来另行采用 JSONL，其字段契约如下（本轮不实施）：

| 字段 | 约束 |
| --- | --- |
| `schema_version` | 固定整数 `1`，新增兼容字段不改变既有含义 |
| `timestamp` | RFC 3339 ISO 8601，带时区；跨机器对齐优先 UTC，显示时可转换本地时间 |
| `level` | 仅 `DEBUG/INFO/WARNING/ERROR/CRITICAL`；输入 `WARN` 标准化为 `WARNING` |
| `domain` | `official/paper/reader/web/wps/sdk/infra` 之一 |
| `component` | 所有者的稳定代码组件名，如 `recognition.pipeline` |
| `event` | 稳定英文 `domain.entity.action.result` 或既有已稳定事件名，详情见第 4 节 |
| `message` | 可读简短中文描述；不得包含正文或异常原文 |
| `status` | `started/succeeded/failed/skipped/partial/retrying` 之一；与真实事件一致 |

按场景附加 `request_id`、`task_id`、`operation_id_short`、`document_id`（不可还原的短标识）、`stage`、`duration_ms`、`error_code`、`error_type`、`reason_code`、`retry_count`、`http_status` 以及 `*_count` 等非敏感聚合量；缺失时省略，**不造空字符串、不随机生成伪关联、不过度记载用户身份**。耗时非负、单位统一 ms；字段值使用安全白名单、类型和长度边界。若关联 ID 不存在，记录安全的 `correlation_missing=true`，不能拿正文/文件名当备用关联键。

**示例（虚构 ID 和计数）**：

```json
{"schema_version":1,"timestamp":"2026-11-21T05:58:11.703Z","level":"INFO","domain":"official","component":"export.pipeline","event":"export.complete","message":"DOCX 导出完成","status":"succeeded","request_id":"req-demo-1","task_id":"task-demo-1","stage":"L06","duration_ms":31,"paragraph_count":5,"warning_count":0}
```

**中文优先文本输出例子（只改显示顺序，示例数值非真实运行）**：

```text
2026-11-21 13:58:11,200 [INFO ] 【文档导入】DOCX 物理结构导入完成 | [IMPORT][pipeline] document.import.complete | duration_ms=94 paragraph_count=4
2026-11-21 13:58:11,202 [DEBUG] 【核心处理】[决策] para=1 → role_name meta={} | [CORE]
2026-11-21 13:58:11,249 [DEBUG] 【WPS 宿主】命令接收受阻现场：记录监控线程、队列和异常状态供定位 | [WPS][monitor] monitor.command.blocked.diagnostic | monitor_running=False thread_alive=False fatal_error_present=False queue_depth_observed=0
2026-11-21 13:58:11,250 [ERROR] 【错误】【WPS 宿主】命令监控服务未启动，当前请求无法进入执行线程；请检查服务启动过程 | [WPS][monitor] monitor.command.unavailable | error_code=WPS_MONITOR_NOT_RUNNING
2026-11-21 13:58:11,251 [DEBUG] 【WPS 宿主】失败现场补充诊断：记录实际状态、异常类型链及可确认的响应信息 | [WPS][format] import.failed.diagnostic | exception_chain=RuntimeError>FileNotFoundError config_provided=True source_file_present=True request_id=req-demo
2026-11-21 13:58:11,252 [ERROR] 【错误】【WPS 宿主】DOCX 导入与识别中断；当前步骤访问的文件不存在；请核对输入、配置或临时文件 | [WPS][format] import.failed | error_code=WPS_FORMAT_IMPORT_FAILED request_id=req-demo
```

以上是**完整日志中的单独示例**，不是要求将 N 条合并为 3 条。已有 `[IMPORT]`、`[WPS][format]`、英文事件和 `error_code=...` 仍应作为原样可搜索片段。将来如增加 JSONL，请写入另一文件且以原事件 ID 关联，不能吞掉已有中文日志。

## 4. 事件命名、优先级与详细程度

### 4.1 事件分类

- **生命周期**：`task.started`、`task.succeeded`、`task.failed`；既有 `document.import.complete`、`recognition.complete` 等稳定名称保留，经字段适配逐步收敛。正式事件注册表应记录：owner、字段白名单、level、失败原因、测试。
- **阶段**：`pipeline.stage.started/completed/failed`，严格包含真实的 `stage`、`status` 和 `duration_ms`；同一任务同一尝试的相同阶段终态不可重复。允许不同尝试由 `attempt` 区分。
- **安全/审计**：鉴权拒绝、权限修改、严重数据完整性风险、用户明确触发的删除/回滚结果要有稳定错误码和事件归属；不得降为随机采样。
- **诊断**：`recognition.candidate.scored`、`render.paragraph.completed`、`wps.host.bridge.snapshot` 等逐步事件保留当前触发时机和次数，不为减量而采样、关闭或合并；继续遵守正文、敏感路径、密钥的脱敏边界。
- `render.paragraph.profile` 的“加粗”表示段落模板的基础字重。若另有“原稿首句加粗=已识别”，表示识别结果中存在首句强调。该记录不包含句子内容，也不证明 WPS 已完成实际写入。

### 中文故障原因与证据约束

一次失败日志应能依次回答：**错误位置 / 实际现象 / 原因证据 / 影响 / 下一步**。可从已有结构化字段、明确的失败分支和经核实的静态描述中取得证据，不得直接记录可能含正文、凭据的原始异常消息。示例：

- **已知**：控制线程已检测为未运行 → 写“本地监控线程未运行，当前无法接收该命令；请检查 WPS 控制服务启动状态”，而不是只写一串代码。
- **已知**：监控线程正在执行另一命令或队列已满 → 写“当前命令暂无法排队，另一个命令尚未完成/队列已满”，不得误写为“网络断开”。
- **尚未定位·配置加载**：首先在失败现场记录异常类型与原因链、配置是否提供、所处阶段与耗时；检查安全的校验字段/回读结果。能判定不存在、无权限或解析失败时直接中文说明；否则保留现场诊断事件，不把“配置加载失败”直接说成“用户设置错误”。
- **尚未定位·HTTP**：失败现场补充连接异常类型/原因链、实际 HTTP 状态（存在时）、超时/拒绝连接等可确认信号和请求关联 ID，区分 DNS/连接拒绝/HTTP 4xx 或 5xx /超时；没有网络状态检测不能断言“网络断开”，也不得通过新请求探测改变业务执行。
- **可区分**：只有明确的 `network_available=false` 等实时检测证据时才能写“检测到网络不可用”；没有检测证据则不得下结论。错误码的语义只是一种机器分类，不是故障根因证据。

**强制失败现场诊断门禁**：只要现有字段不足以确定原因，发生失败的 owner 必须同时产生可追踪的额外诊断日志，至少包含阶段、已知失败条件、异常类和安全的原因链类型（有异常时）、相关环境状态（能实时读到的安全值）、下一个可验证的检查点；必要时补充只读检查和结果，禁止新增网络探测、打印未脱敏输入或捕获原始异常文本。通用格式化器仅负责中文显示，不根据英文码编故事。最终原因尚待证实时，说明“当前证据不足”并附具体诊断结果，不能止步于一句未知。所有逐步 INFO/DEBUG、阶段记录及原字段保持不变；新增诊断事件不计作对原日志的删减。所有逐步 INFO/DEBUG、阶段记录及原字段都保持不变。

### 4.2 级别硬性规则

| 级别 | 何时使用 | 正常输出策略 |
| --- | --- | --- |
| DEBUG | 逐段评分、XML 属性、细粒度变量/实验性分支、重试内部计数 | **保留当前详细文件记录**，不为降噪关闭/采样；是否展示在控制台沿用现行通道过滤 |
| INFO | 每一步操作、阶段起止、实际成功结果与原业务详细信息 | **保持当前事件数量与等级**，中文描述放前、英文事件放后 |
| WARNING | 已安全处理的异常、可恢复重试、降级/回退、接近资源限制 | **全部保留**，优先写中文环节、真实现象、原因与下一步；不把码当解释，不聚合 |
| ERROR | 本次操作失败、数据校验失败、回滚失败、不可恢复异常 | **全部保留**；首部突出中文失败步骤、已核实原因及排查建议，未知须如实标注；英文事件/旧码等兼容字段置后 |
| CRITICAL | 影响整个系统继续可靠运行、安全隔离或数据安全的不可用状态 | 必须记录并触发已有适当的运维告警；不可误用于普通格式校验 |

**高频事件保真规则（取代此前减噪提案）**：

- `paper.template.loaded`、`wps.database.initialize.completed`、`wps.format_config.loaded` 每次真实发生都完整记录；重复的事件本身是诊断线索，不能直接推断为错误，更不能未经根因分析先做去重。
- 同一任务的每次开始、完成、重试、错误传播、回滚均保留，原有 INFO/DEBUG 级别和数量不因 UI 可读性需求而变化。确有同一 handler 被重复注册导致一条事件意外写入两次时，应**修复 handler 重复初始化**，而不是内容去重、丢弃真实操作。
- 中文日志提供稳定【模块】和【错误/警告】视觉标签，必要时按任务聚合**查看界面**而不是聚合**存储事件**。检索/导出始终能还原所有原始步骤和时间顺序。
- 磁盘与性能优化另行评估，不能用“降低日志量”作为本轮修改验收要求。

## 5. 输出通道与已有契约

**三种阅读视角**：

| 视角 | 正常内容 | 现状/迁移原则 |
| --- | --- | --- |
| 控制台 | 关键 WPS 操作、任务里程碑、全部 WARNING/ERROR；Web 服务可维持偏 WARNING/ERROR 的运维控制台 | 不显示逐段 DEBUG、巨大堆栈或重复数据库初始化 |
| 业务执行 `operations.log`（或等价 Web 任务事件流） | 任务起止、实际发生的六层阶段、真实结果、耗时、warning/error、任务关联 ID | **WPS 已实现**，增量扩展 Web/Official/Paper 时必须使用同一事件语义；不可假称全域已经实现 |
| 技术诊断 `runtime.log`（或等价 Web 运行日志） | 启动、Host、HTTP 连接、队列、数据库与配置的安全诊断及系统错误；DEBUG 在受控条件下进入该通道 | **WPS 已实现**；Web 当前主日志为 `一键排版工具.log`，历史 `公文排版工具.log` 保持可查，不再作为新写入目标 |

**Web 浏览器运行日志（客户端边界）**：

- 浏览器侧真实发生的后台同步、配置读取和资源刷新失败，使用 `console.warn` / `console.error` 输出中文动作说明在前、稳定英文事件名在后；结构化字段仅保留 `event`、受限 `error_type` 和实际可确认的 `http_status`。
- 不输出异常原文、URL、请求/文档内容、文件路径、账号、Token 或其他用户数据；不新增远程遥测、不把浏览器日志回传服务端。Worker 和后端仍由各自 owner 记录服务端请求与处理失败。
- 本地缓存仍可用时，目录刷新或覆盖项同步失败也必须留下浏览器 WARNING，不能因“继续使用缓存”而静默；真正预期的可选浏览器 API、观察者隔离、能力探测和无数据解析回退可保持静默，不机械记录 ERROR。

**WPS 六层必须保留原编号与意义**：

| 业务层 | 事件阶段 | 必要事实 |
| --- | --- | --- |
| L01 格式统一 | `convert` | 来源格式统一/转换结果（真实执行才记录） |
| L02 导入与分段 | `import` / segmentation | 物理导入、分段统计和终态 |
| L03 语义识别 | `recognize` | 类型识别成功/失败、计数 |
| L04 规范化 | `normalize` | 规范化结果和受控变更计数 |
| L05 排版渲染 | `plan` / `render` | 布局规划/渲染完成或失败 |
| L06 输出校验 | `verify` / `deliver` | 最终产物校验/交付的真实终态 |

**WPS 独立页面与 COM 部分读取诊断**：

- TaskPane/Ribbon 独立 HTML 入口在首次运行配置请求前加载 `bootstrap-log.js`。启动/提交失败分别使用 `bootstrap.taskpane.failed`、`ribbon.action.submit.failed` 等稳定事件，保留阶段、受限 `error_code` 和 `error_type`；取得运行配置后刷新 EarlyLog。运行配置本身不可用时只保留早期安全控制台诊断，不得绕过 Control 认证或输出 URL、文档内容、路径、Token。
- Ribbon 版头检查参数损坏使用 `ribbon.letterhead.inspection.failed`，必须 fail-closed；合法的“无版头”状态（`exists=false, fields=null`）不是错误。
- 端口旧服务身份探测异常使用 `launcher.web.previous_service.probe.failed`；只报告身份探测失败，身份未确认时不得终止进程。
- 可选版本检查只对已由 Public API owner 记录的 `PublicApiError` 降级返回；意外异常必须输出 `launcher.version_check.failed`、`WPS_VERSION_CHECK_FAILED`、阶段和异常类型，不得宽泛吞掉。版本检查失败仍不阻断当前 WPS 启动。
- 论文目录收尾汇总 `collection_read_failure_count` 和 `range_read_failure_count`。只要任一计数非零，允许继续处理可读范围，但 `complete` 必须为 false，并输出 PARTIAL/UNRESOLVED；两项计数必须同时出现在 JS `SAFE_DETAIL_FIELDS` 与 Python `SAFE_WPS_LOG_FIELDS` 中，防止跨层过滤掉诊断证据。

启动/登录/Host 控件、任务路由等并非正式业务阶段的行为统一标 `TASK` 或独立 `component`，**不能强行填入 L01–L06**。现有 WPS 业务预览只跑到 L03 时，不得输出不存在的 L05/L06 成功阶段。警告/错误不能因三通道筛选而在所有通道消失。

**兼容性**：当前 Web 新日志写入 `一键排版工具.log`；保留历史 `公文排版工具.log`、`document*.log` 及 WPS `log_file` 返回字段，不删除旧日志或改变历史任务诊断接口的路径含义；外部接口版本和审计记录不以日志命名调整为理由重建或删除。

## 6. 请求关联与失败处理

- HTTP 收到请求时创建/接受符合当前安全约束的 `request_id`；Web 任务使用原 `task_id`，WPS 使用原 `operation_id_short` 和 `request_id`；跨队列/异步工作器显式传递关联上下文，并在任务结束清理，禁止把上个任务的上下文泄漏到下个任务。
- 同一个根错误可以由权威 owner 给出详细原因，但**异常沿调用链的传播、失败阶段、重试、回滚、恢复等每个真实动作都应保留日志**；不同步骤即便使用同一 `error_code` 也不能删减。每条 ERROR/CRITICAL 行开头优先显示中文故障环节和可被证据确认的原因；有明确下一步的补充排查建议，未知原因时明确写“原因尚未确认”。只在行尾保留已有的英文事件、错误码、任务 ID 等兼容字段，不创建新错误码。
- 真实异常类仅记固定类型 `error_type`，不直接把 `str(exception)`、`repr`、`exc_info` 堆栈输出到普通日志。统一使用 `log_event(..., error=exc)`：它额外产生同一 owner 的 `.diagnostic` DEBUG 事件，记录脱敏异常类型链与有证据支持的中文原因；原主事件保留既有等级和安全字段。为兼容旧调用，`exc_info` 参数仍可传入但会被忽略；普通 `OneClickFormatFormatter` 不渲染 `exc_info` 或 `stack_info`。如确需堆栈，必须另走明确启用、访问受控且脱敏筛查通过的本地诊断通道，不得经普通日志 handler 输出；仍需删去路径、正文和凭据。禁止把可含用户输入的消息拼接成机器字段。
- 任务输出关键汇总应能回答：`谁发起（非身份原文）/何时/类型/哪个阶段/耗时/成功失败/错误码/是否回滚/如何定位`。客户端 UI 显示人能理解的提示，稳定机器码保留后台和诊断。

## 7. 敏感信息与运行隔离

**禁止写入任何普通日志**：公文正文/标题与原文片段、完整上传文档、原始本机路径/文件名、XML、完整哈希、账号密码、Cookie、JWT/Token、API Key、Proxy Secret、数据库连接串、真实机器标识、用户身份信息、可反推原始文本的详细 trace。短哈希/短 ID 也必须先确认无法还原业务原文；`log_file` 可以用于受控返回路径，但不应在公开日志中直接展示绝对路径。

**默认白名单**：各事件仅输出其被审核过的字段名、类型、有限长度、编码和枚举；统一脱敏顺序为“字段白名单 → 类型/长度检查 → 脱敏/截断 → 格式化 → 路由”。不能靠事后正则替代源头不写入；本地 WPS JS 与 Python、Web 和 Paper 使用同样的隐私政策，但其原有 owner 的字段/身份处理不被本规范直接覆盖。

**测试隔离**：

1. pytest/Node/WPS 模拟及本地探针应使用独立临时目录，例如 `local_recycle/test-runs/<task>/logs/` 或 pytest `tmp_path`，不写入 `var/logs/`、历史生产日志或用户共享目录。
2. 测试进程的日志处理器必须可配置、幂等、可恢复；测试结束释放 handler、恢复 logger 级别与 contextvars，禁止“全套测试结束后生产日志突然变 DEBUG”。
3. 拒绝默认把 `tests/` 的模拟故障和堆栈混入日常运行日志；测试中确需验证日志输出，必须使用隔离 fixture 和专属临时文件。
4. 测试场景以模拟任务 ID 和安全示例文字验证，不采集真实用户文档；检查敏感泄露、终态唯一性、关联 ID 和空阶段不可伪造。

## 8. 文件轮转、存放与异常降级

WPS 正式公文和论文排版的明确失败及结果待确认可自动发送第一方诊断摘要。新版客户端默认在后台发送，按字段白名单在失败现场构建摘要。原始日志、文档、文件名、路径、识别结果、凭据和异常原文均不属于该协议。机器码是既有的关联标签。旧终态及统计语义保持独立。

摘要持久暂存在 WPS 用户数据目录的 `format_result_outbox.db`，由独立的 `pending_diagnostics` 表和发送线程处理，断网无过期时间。Windows 用户数据目录为 `%LOCALAPPDATA%\DocxTool\wps`，Linux 为 `$XDG_STATE_HOME/docxtool/wps`，默认 `$HOME/.local/state/docxtool/wps`。服务端只在持久化后确认诊断编号。诊断数据独立存放于 `LOG_DIR/wps-errors/diagnostics.sqlite3`，使用管理员会话查询及导出。经独立生产授权启用定时维护后，仅该新增库按服务器接收时间滚动清理 90 天前的摘要。既有日志与业务数据继续执行原留存规则。

- **不得擅自变更既有文件策略**：Core/Web 当前 **5 MiB + 5 个备份**，WPS `operations.log` / `runtime.log` 当前 **10 MiB + 5 个备份**；新方案应先验证文件锁、并发、多进程的安全性，再决定是否统一。不能因提出本规范删除、清空、归档或覆盖历史日志。
- 运行日志保存在当前配置的 `LOG_DIR` / WPS 专属 `logs`，测试日志进入隔离 `test-runs`。禁止在仓库根目录新增临时日志、明文敏感包或自动上传外部采集服务。
- 轮转和归档需要明确所有权、磁盘上限、并发行为以及归档恢复机制；若需要调整长期保留策略，应另行评估数据合规和既有部署规则并取得授权，不能把自动轮转当成任意删除历史文件的许可。
- 写日志失败时，不得破坏排版任务、清理恢复副本或回写生产文档；对非敏感故障单次安全告警并保留尽可能多的任务状态。对**必须留存的安全审计**若存储不可用，应按既有安全策略失败关闭相应敏感动作或触发明确故障策略，不能假称审计成功。

## 9. 实施状态与后续可验收项目

| 阶段 | 交付物 | 通过条件 |
| --- | --- | --- |
| A. 契约/基线 | 本规范、现有测试对应关系、旧 logger 路由清单 | 规则/文档校验 PASS，工作树其他改动保留 |
| B. 中文优先格式与失败现场证据（已部分实施） | 共享 Formatter 不再在中文摘要突出码；WPS 配置/导入/导出、监控、识别中转失败增加脱敏现场诊断，已知失败直接中文说明 | 现有原日志仍保留；典型异常链、状态快照、HTTP 状态/超时等已具备专项测试；旧英文码仅技术字段兼容；其它 owner 的同类诊断需分批覆盖，真实 WPS GUI/线上 NOT_RUN |
| C. 查询/视觉层 | 共享结构化字段检索，Web/Official/Paper 原记录逐模块适配中文可读显示 | 用户可按中文模块/错误码/英文 event 查询；全部步骤完整；不强制 JSONL |
| D. 关联/六层 | `request_id`、`task_id` 和 WPS `operation_id_short` 传播；业务阶段真实终态 | 对任一任务能定位完整实际阶段，不伪造未执行层；根错误与每一次真实传播/回滚事件均保留且可关联 |
| E. 路由/留存 | Web/WPS 文档诊断入口兼容；轮转/并发验证；可选管理检索 | 旧 `log_file` 可查，旧日志不丢；控制台简洁，operation/runtime 不相互污染；轮转不引入丢日志/故障扩大 |

**必须新增/保留的回归**：`tests/wps/test_wps_log_routing.py` 的六层、预览部分执行、错误保留、幂等 handler、10 MiB/5 轮转；Core/Web 的 5 MiB/5 轮转和旧日志路径兼容；Paper 字段脱敏；测试与业务目录隔离；DEBUG 详细记录保持原有级别与数量；同一任务的重复真实执行均可查；异步跨线程/任务 context reset；JSONL schema、非法字段拒绝；敏感字段、异常堆栈和 CRLF 注入；普通用户不可通过新日志接口读到他人记录。验证需要按影响运行 Web/Document/Paper/WPS 领域专项及真实宿主或部署门禁，不能用单个单元测试声称整体迁移完成。


## 10. 验收中的明确未实现项

截至 2026-11-21 用户修订后：**中文优先的人类阅读格式已在共享 Formatter 与 WPS adapter 的首批输出链路实现；详细 INFO/DEBUG 与重复真实步骤不得减少。JSONL 不再是强制迁移目标；此前提出的默认 DEBUG 减噪、INFO 重复折叠或限流方案已撤回。跨 Web/WPS/Paper 更全面的关联检索、隔离、原生中文事件词典和展示层仍需分步验收。**现有 WPS 三通道与六层属于已经存在的实现，不应由日志规范重写为“计划中才支持”。

**现场路由规则**：处于 WPS 文档操作上下文时，新补充的 DEBUG 诊断应随请求路由到该文档专属 `document*.log`，可通过旧 `log_file` 查阅；控制台或全局 `runtime.log` 没有同一条记录不代表诊断丢失。上下文外的监控、连接错误记录仍依原三通道规则输出。未来添加失败诊断必须同时检查运行目录和 per-document 上下文路径。

本文规定未来变更必须遵守的行为标准；已覆盖主要失败 owner，但尚未逐个确认所有异常处理都完成诊断归属。


## 11. 2026-11-21 全仓日志治理的落地范围与审计入口

**已落地（本轮，源码行为）**：

- **共用诊断**：`src/docxtool/logging_evidence.py` 作为跨域异常类型链/安全数字 errno、HTTP 状态与中文原因解释的同一工具；不拼接 `str(exc)`、请求正文、SQL、原始路径或凭据。共享 `OneClickFormatFormatter` 为 Paper 事件提供中文步骤、固定的可信原因摘要，英文事件及允许的诊断字段仍可搜索。
- **公文 Core / Web**：公文配置、物理识别、Engine 导出与完整性校验失败记录现场链；上传请求从限流、配置、正文读取、超时、校验、任务入队至响应/清理增加中文阶段与异常证据；旧 HTTP 返回和任务行为不变。原始 IP、完整内容 MD5、上传文件名和自由输入模板名称不再出现在新增的 Web 上传日志里。
- **WPS**：已有 L01–L06、operations/runtime/document 日志通道和轮转不变；公网请求拆分连接失败、收到 HTTP 非 2xx、网关明确拦截、JSON 非法、协议不一致；WPS 服务端未预期异常保留安全类型链而不是将用户路径写入原始 traceback；本地格式模板 SQLite 事务补现场日志。
- **Paper / Reader**：论文配置/模板载入、导入、绑定、渲染、影子诊断、Profile 数据库异常记录真实阶段；Reader TXT 导入/编码/章节、托管正文写入、删除回滚/清理、进度、设置及 13 个 SQLite 错误边界记录明确事实。不会记录书名、原始文档文字或 SQL。
- **WPS JS / 启动**：Host、TaskPane、格式设置、启动阶段的 console 文本统一中文在前、英文事件在后；Web 上复用的设置适配器同步更新。**早期启动队列超过 150 条时丢日志**的问题已修，成功得到 HTTP 确认后才逐条移除，发送失败的剩余日志保留供重试；保留原有日志 POST 协议及错误标识，不额外采集凭据。
- **验证**：Fast、WPS Python 全套、WPS Node 270 项、Reader/Paper 领域、Web 上传安全、跨域负面隐私测试通过；真实 WPS GUI/生产安装包、远程服务运行均未执行。

**可重跑的覆盖盘点**（只读，不修改业务）：

```powershell
.\.venv\Scripts\python.exe scripts/audit_logging_coverage.py
.\.venv\Scripts\python.exe scripts/audit_logging_coverage.py --json
```

该脚本遍历 `src/` 内 Python `except` 块与源 JS/TS/Vue/HTML 的 console、catch 和 Promise `.catch()`，排除已知生成 bundle、构建目录及第三方依赖目录；按领域区分本层日志调用（包括已核实包装器）、直接向上抛出、委托日志 owner 和本层处理但无直接日志调用，给出文件和行号。**这些数字是人工复核队列，不是故障率，也不是精确覆盖率**；JS 使用文本匹配，仅提供复核入口。2026-12-02 Iteration 2 历史快照（过时源码清理及审计规则调整前）：403 个 Python 源文件、498 个异常处理分支；JS catch 252 处、Promise `.catch()` 78 处。后续以当前脚本实际运行结果为准。

| 领域 | Python except 数 | 本地日志调用 | 抛到上层 | 本层处理且无直接日志 | 委托 owner |
| --- | ---: | ---: | ---: | ---: | ---: |
| Document | 81 | 24 | 25 | 32 | 0 |
| Web | 140 | 61 | 24 | 54 | 1 |
| WPS | 150 | 105 | 31 | 14 | 0 |
| Paper | 38 | 15 | 14 | 9 | 0 |
| Reader | 36 | 31 | 5 | 0 | 0 |
| SDK | 7 | 0 | 3 | 4 | 0 |
| 其他 | 46 | 12 | 21 | 13 | 0 |
| 合计 | 498 | 248 | 123 | 126 | 1 |

**后续人工复核优先级**：先审 Web 请求处理/任务回收/账号安全与 WPS Host 实际失败，再审 Document 输入校验、模板兼容与 Engine 恢复，随后 SDK、Paper/Reader 的纯校验 helper。每个候选先检查是否已有外层主日志和可复现证据，确定缺口后在发生失败的 owner 补现场事件及测试；正常控制流（预期可选配置、忽略式解析、上抛给已有 owner）**不机械插入 ERROR**。单靠 AST 报告或本轮测试不能承诺“全仓每一条错误已自动定位”。

**日志完整性不变式**：不得压缩真实逐步 INFO/DEBUG，不通过重复事件抽样减量，不靠英文码猜根因，不删除原异常机检字段，不向日志输出正文/原始文件名/URL/Token。WPS 真实文档操作的补充日志进入原 `document*.log` 上下文，不强制重复写到全局 runtime；测试期输出与用户运行日志继续保持隔离要求。

## 12. 2026-12-01 异常事件脱敏与诊断补充

**本轮实施范围**：

- 共享 `log_event` 增加 `error=exc` 入口：主事件继续保留原有日志等级、事件名和安全字段；同一 logger 额外记录 `.diagnostic` DEBUG 现场事件，内容来自脱敏异常类型链和已核实的中文原因。旧 `exc_info` 参数保留兼容但不再写入异常对象；共享 Formatter 不再渲染 `exc_info` 或 `stack_info`。
- 已接入 Document 导入/分段/识别/规范化、Application 处理、Render/Export、Web WPS 初始化、任务统计、页面访问、热更新监视、Paper 任务适配、WPS 数据库迁移及管理员监控失败路径；Reader 保留本地专属诊断 owner，并为导入回滚和临时文件清理失败补充恢复状态。
- WPS 数据库迁移错误码仅接受完整匹配既有 `WPS_DATABASE_*` 形式的可信码；其它异常统一归为既有迁移失败码，不把异常原文写入日志。

**本轮验证**：Python Full 3192 PASS、7 SKIP、10 deselected；Node 371 PASS；Reader 34 PASS；版本/资源/文档/日志专项 123 PASS；Ruff、compileall、版本回执、SBOM、架构树及 `git diff --check` PASS。真实 WPS GUI、生产联调、发布和部署均 `NOT_RUN`。

**覆盖边界**：本轮迁移的是上述明确失败 owner，不代表所有 Python `except` 或 JS 错误处理均已完成诊断归属；其余候选仍按本规范的审计入口逐项复核，不机械增加重复 ERROR。

## 13. 2026-12-02 日志治理续办（部分完成）

- Web HTTP 分派及请求线程、WPS Control 请求线程补齐脱敏异常诊断；已记录诊断的异常因果链不重复记录同类失败现场。WPS 请求读取及响应写入的客户端断开与业务层连接异常分开处理，业务层连接重置保留原错误响应。
- WPS 事务临时文件清理、哈希读取失败、版头渲染、未绑定事务清理、排版结果入队、启动与设备登记、格式模板配置回读，以及 Paper 模板记录校验/迁移、脚注异常回退和离线 IP 库查询失败增加安全诊断；缺少可选脚注部分或未配置离线 IP 库的正常行为不告警。
- 已通过相关 Web/WPS/Paper/IP 与日志审计聚焦测试、Ruff、compileall；继续完成剩余 owner、JS 候选逐项复核和最终全量验证前，不得标记全仓治理完成。版本回执范围冲突仍待核实，真实 WPS、生产、发布与部署未执行。

- Iteration 3：共享轮转及文档上下文文件日志写入失败时，直接向可用 stderr 输出中文安全告警和异常类型链，不调用失败日志器、不输出原记录参数、异常原文或 traceback；保持正常通道、轮转与业务结果不变。故障注入测试已通过。
- 审计报告新增 `scan_errors`；扫描失败不再静默跳过，CLI 返回非零。有条件或嵌套 raise 的混合异常处理保守列为待审候选；测试、审计及 Ruff 已通过。WPS 论文设置控制台日志中文优先调整已实施，Iteration 4 Node 回归已通过；剩余人工复核及全量门禁仍未关闭。

- Iteration 4：公文/论文设置日志 POST 失败时直接控制台输出中文安全警告，区分实际 HTTP 失败状态与未取得可用响应的安全异常类型；不递归上报，不改变业务返回。WPS Node 284、Web/Worker Node 88 PASS。
- 审计覆盖单列 WPS Server，Web 源前端归 Web，排除 builder 已退役的两份网页 WPS adapter。新候选门禁使用 `python scripts/audit_logging_coverage.py --baseline tests/fixtures/logging_candidate_baseline.json`，由 `tests/test_logging_evidence_and_coverage.py` 执行仓库回归；基线以代码词法锚点、路径及重复次数区分候选，无额外哈希，不以行号漂移触发误报。已有未审阅候选只在 `pending` 保留，不视为已审核；真正核实后才移入 `reviewed` 并填写具体理由。新增候选必须审阅或修复，不得自动刷新基线消除失败。JS 仍是词法扫描，不能代替真实调用 owner 或运行验证。
- 2026-12-02 Iteration 4 快照：401 Python 文件/498 except；245 JS catch/68 Promise catch；基线共 561 个静态候选，其中 105 已分类、456 待复核，当前新增 0；未审阅数量不等于实际缺陷。专项 66 PASS、Infra/Reader 138 PASS；Python Full 尚未通过（上轮超时，已定位并修复缓存一致性失败），任务专属版本范围冲突仍存在，真实 WPS 与生产 NOT_RUN。

## 14. 2026-12-05 Web 浏览器后台失败诊断补齐

- `src/frontend/site/assets/format.js` 增加 `logBrowserFailure`，浏览器 WARNING 使用「一键排版工具」中文动作说明和稳定事件名；字段限制为 `event`、受限 `error_type`、实际可确认的 `http_status`，不记录异常原文、URL、请求/文档内容、路径或凭据。
- 客户端配置读取、论文模板目录刷新、论文覆盖项同步及后台同步协调器的失败现在均有诊断；配置读取仍保留默认限制，模板目录失败仍保留本地缓存，覆盖项同步仍返回失败并等待原有在线/聚焦/定时重试，不改变业务结果。
- 自动化验证：前端后台同步故障注入 3 PASS；Web 相关 Node 66 PASS；WPS Node 288 PASS；Python 定向 46 PASS；前端资源缓存版本 `20eda0ccbe99e512`；日志审计 401 Python 文件/512 except、JS 246 catch/68 Promise catch、561 候选，111 已分类/450 待复核、0 新增、0 扫描错误；`git diff --check` exit 0（仅既有 CRLF/LF 转换提示）。
- Python Full 使用项目 `.venv` Python 3.8.10 **3269 PASS、8 SKIP、10 DESELECTED、0 FAIL**（3 warnings：两条来自重复 ZIP 成员拒绝测试的故意输入，一条为 python-docx `style_id` 弃用提示）。架构目录树 1076 entries PASS；SBOM `DEPENDENCY_INVENTORY_PASS`；改动测试 Ruff PASS；`git diff --check` exit 0（仅既有 CRLF/LF 转换提示）。剩余 450 个历史候选仍待逐项复核，历史版本回执范围冲突仍待对账；真实 WPS GUI、生产、发布和部署 NOT_RUN。

WPS Windows 桌面排版提示仅记录本机事件。`launcher.format_toast.shown` 记录请求号和 `running`、`refreshing`、`done` 阶段，与 `launcher.format_toast.unbound`、`format.toast.window.unavailable` 同为 DEBUG。`bridge.format_feedback.failed`、`launcher.format_toast.failed` 为 WARNING。仅记录请求号、阶段、耗时及异常类型，不记录窗口句柄、坐标、系统路径或文档内容。窗口仅用于本机定位，不进入 Host 状态或远端报告。

`format.native.final_refresh` 记录 WPS 最终刷新调用和耗时。`launcher.format_toast.repaint` 分别记录发起检查、离开前台、目标不可用、前次调用繁忙、绘制消息已处理、未确认、超时与迟到返回。未确认与超时为 WARNING，其余阶段为 DEBUG。超时耗时从收到刷新通知起计，正常与迟到返回报告原生调用耗时。提示失败不改变原位结果。`screen_refresh_returned`、`paint_messages_processed` 和 `shown` 都无法证明用户已看到文档的最终画面。控制台同时显示旧格式清理汇总、`format.native.completed` 或 `format.native.cancelled`，文件保留各步骤明细。`pipeline.completed` 仅说明引擎已生成排版结果，当前文档是否已应用以原位回执为准。
WPS 已存在且不由公文配置驱动的西文词内断行、字符间距和行内对齐等属性，使用同一原位事务的源/应用后快照核验。成功记 `native.verify.source_layout_preserved` 和段落数；语义改变记 `WPS_NATIVE_PLAN_SOURCE_LAYOUT_CHANGED`、`source_index`、`property_name` 与 `property_action=verify_source_layout`。不记录内容或真实文件名。受保护的手动分页段落记 `preserve_manual_break`，不使用字体/段落写入器处理其中的原生控制字符。

全文计划中缺少内置标题时，写入器在 `format.native.checkpoint` 的 `preflight_passed` 上附 `property_action=defer_builtin_headings` 和延后解析的 `style_count`；该记录不是已写入证明。保留页面布局时，仅在目标页脚和样式依赖核验通过且确实发生内置样式编号重排时，`native.verify.completed` 附 `property_action=verified_footer_style_alias`、`style_count`（核验通过的页脚引用数）。不记录样式原名、文本或文档路径；不据此断言像素一致。

WPS 原生旧式页码只在纯 PAGE 文本框核验后记录 `native.prepare.wps_page_migration` 和来源/目标页脚数量。无法识别时 `native.prepare.existing_footer_preserved` 记录 `failure_reason` 原因分类。宿主二次核验错误使用 `check_wps_page_field` 或 `normalize_page_number_style`；真实页脚和正文回读后 `native.verify.completed` 才附 `property_action=verified_wps_page_migration`，不记录域内容或原文。

保留原页脚/正文对象的回读如发现 WPS 新建了无引用、只含标准空分隔符的一对脚注/尾注部件，经关系、类型、设置及其他结构检查通过后记 `native.verify.empty_note_separators`，仅记录部件数量。真正的脚注/尾注、格式设置差异和现有原位事务核验不跳过。

源段尾字符属性 `pPr/rPr` 与直接校对语言复用上述布局快照。预检异常记录 `validate_paragraph_mark`、宿主段落范围 `property_range_start/end` 和数量；首个异常子元素仅写入受控的 `observed_part`，未知名称固定为 `unmapped`。直接校对语言预检异常记 `validate_proofing` 与对应 Run 的 UTF-16 起点。写后差异记 `verify_paragraph_mark` 或 `verify_proofing`。不记录 XML、字体名、语言值或内容。


正文短标题若借用内置 Heading2 且模板明确要求首行双零，先完成字符缩进、其他段落格式及字体，再应用计划内的点首行值。仍用原写后回读记录比较字符与点值；异常记录 `WPS_NATIVE_READBACK_MISMATCH`、段落位置及 `FirstLineIndent`，不得忽略仍有继承点值的情况。

WPS 原位计划对可保留对象记录 `native.prepare.body_objects_preserved`（对象总数及首项类别、位置、保留动作），参考稿结构不一致记录 `native.prepare.body_structure_changed`；写后差异进入 `native.verify.failed`。正文拓扑仅记录 `block_index`（从 0 起）、原/参考或原/回读数量、`expected_part`、`observed_part` 及原文相邻 `previous_part`、`next_part`。标签来自固定类别，未知为 other；不输出 XML、书签名、编号、正文、表格数据、路径或图片内容。计划声明保留并不证明回读已通过。

公文原位设置不一致（`WPS_NATIVE_PLAN_DOCUMENT_SETTINGS_UNSUPPORTED`）记录 `property_group=document_settings`、首个差异位置和两侧数量。准备阶段 `property_action=compare_source_settings` 比较源快照与参考稿，写后 `native.verify.failed` 的 `property_action=verify_preservation` 比较源快照与实际回读。WPS 原位参考稿沿用无关系的源设置，只保留明确由排版页码操作生成的奇偶页切换；非 WPS 导出设置不受影响。根属性差异记 `root_attributes_changed`；已知设置节点可记录固定名称，未知扩展一律 `other`。仅比较有效的现有核验口径，不输出设置值、文档保护元数据、外部关联目标或 XML；差异定位不代表可放行或回滚成功。

WPS 自动编号转换快照失败按前置绑定/转换后区分 `binding_status`，附 `verify_list_suffix`、固定节点组/失败类别及首个受影响原段/宿主索引，不包含原文、编号文本或段落标识。Control `verify_native_list_receipt` 区分原段状态、序号结构和前后缀差异；`verify_definition_compaction` 区分部件归属、保留引用、抽象关联和格式差异。仅确认关联证明后记录 `native.verify.numbering_compaction` 及已裁剪的实例数。

导入临时副本确实移除零高空图片占位或外部附加模板元数据时，分别记录 `document.import.preflight.empty_placeholder`、`document.import.preflight.external_template` 及节点数；本类日志不显示关系 ID、链接目标或路径。修复后必须重新完整验证，日志不能代替验收。

WPS native prepare `native.prepare.host_snapshot_unbound` records the expected and observed paragraph counts, or the first mismatched WPS paragraph index, `expected_in_table` / `observed_in_table`, table flag agreement, and range lengths. For `failure_reason=host_text_mismatch` it records the first zero-based `offset_utf16`, fixed `expected_part` / `observed_part` categories, the XML `source_line_break_count` and, for equal code point lengths only, positional `mismatch_count`. It never records document text or arbitrary code points. An authored soft line break retained by the plan is included in `native.prepare.body_objects_preserved` (`preserve_manual_break`, `line_break` when first); this is not proof of live readback. The additional binding status describes only whether row identity is independently corroborated, not that a write is authorized. No native ID is logged. A retained inline mark yields `native.prepare.inline_anchors` (first source index and retained count); `native.verify.inline_anchors` is emitted only after rechecking the retained XML and style ancestry. Neither event is a successful whole-operation receipt. Protected paragraph failures report the source/output and WPS paragraph indexes with `property_action=verify_protected_paragraph`, `expected_part` and `observed_part` from fixed object categories. Each preserved bookmark paragraph records `native.prepare.bookmark_preserved` with the request ID, prepare stage, source and host indices and `property_action=preserve_bookmark_paragraph`; this is a plan decision, not a verification receipt. Live verification checks user bookmark identity and UTF-16 position without recording bookmark names or document text. WPS-owned collapsed navigation is not a user content change. A live rollback logs Saved as diagnostic only; equal restored snapshot and property readback determine success.

- `format.native.formatter.selected`：顶部一键排版在首次写入前记录写入器版本（该事件的 `page_version`）、请求关联和选择状态；版本检查或装载失败时以稳定错误码记录并继续使用此前版本。日志不含 URL、文档文本或文件路径。

- 准备时 `native.prepare.cleanup` 分段落、文字两类记录决策原因和对应段数。仅有选字提示或校对语言不算显式字体。计划统计在结构调整前，`format.native.checkpoint` 的 `direct_format_cleanup` 统计在删空、编号重绑后，即使零次重置也记录。执行日志中 `block_count` 为本次计划段数，`eligible_count` 为获准清理的段数，`applied_count` 为实际重置过的段数，`skipped_count` 为跳过段数，`unresolved_count` 为中断后未确定的段数。`unchanged_count`、`protected_count` 和 `unavailable_count` 分别统计无需变更、范围保护及重置能力不足的操作数。`paragraph_count`、`font_range_count` 为已执行的段落与文字重置次数，`change_count` 为两者之和，`duration_ms` 为清理耗时。`state` 区分完成、未执行重置或中断。异常沿用原生属性、位置、失败阶段和验证恢复记录。首段只读保留使用 `preserve_leading_empty`，段落标记的未知名称仅记 `unmapped`，不记录正文、XML、名称或值。
- 排版回执已确认时，仅在同一前台目标显示写入后的刷新状态。桌面 `launcher.format_toast.repaint` 使用请求号、阶段、原因和耗时区分未在前台、原绘制仍忙、已发起、绘制返回及超时。切窗后不追随前台，不跨请求采信迟到的回调。超时不推断保存、回滚或用户已看到结果。
- 本机 WPS 控制台补充原位排版的清理汇总和已应用、取消终态，让主链出稿、实际写入和画面状态可分别判断。逐项原因与其他 DEBUG 明细保留在原文件日志。
- `native.prepare.plan` 记录参考稿转换为原位写入计划的耗时与计划段落数。`native.prepare.completed` 的耗时从本机准备开始计至事务快照就绪，包含导入、识别、导出及计划转换。准备阶段拒绝时保留原事件和已用时间。各子项与总耗时不能相加，`document.import.complete` 单独记录物理导入耗时。
- `native.prepare.template_format` 按段落、文字、段尾分组记录方向核对、装饰清理或原样保留的段数与固定原因。`native.verify.decoration_cleared` 和 `native.verify.decoration_retained` 依据写后快照分别记录实际清除与保留，关联请求、事务、段落索引和属性组。`observed_count` 为该组清除或保留的装饰属性种数。仅用白名单分类，未知字段统一为 `unmapped`。原生 Reset 调用成功不能代替写后核验。
- 旧版逐段接口沿用 **format.native.checkpoint / paragraph_refresh_completed**。`paragraph_refresh_trace` 记录阶段、宿主段落索引、变更数、写入与原生刷新耗时。刷新轨迹在写入循环结束时发送。新 Control 由 prepare 响应中的 `native_log_batch_limit` 协商上限，当前每次向本机 `/v1/log` 发送至多 32 条，按每条原有序号、等级和白名单处理。旧 Control 保留单条传输。不得记录正文、字体值、文档路径或原始快照。
- `paragraph_summary` 按物理段汇总跨阶段的 paragraph_duration_ms、property_op_count、change_count、font_write_count、paragraph_batch_count 和刷新次数。paragraph_refresh_summary 汇总全程，含全局刷新。字体赋值按成功的属性 setter 计数，font_range_count 为实际字体范围数，font_property_op_count 为规划的字体属性操作数。历史字素统计保留读取兼容。
- `paragraph_batch_yielded` 的 `yield_method` 为 `scheduler`、`message_channel` 或 `timeout`。`event_loop_yield_ms` 只计调度至恢复，`snapshot_before_ms` 和 `snapshot_after_ms` 计边界快照耗时，使用变更事件时均为 0。`host_check_ms` 计宿主核验，`safety_check_ms` 计撤销记录、路径及编辑检查。`total_yield_ms` 是该边界总开销，不能再与这些分项相加。`host_check_policy=every_yield`、`host_check_interval=0` 表示每次恢复都核对活动文档与本地宿主，另用一条长请求监听 Host 代次更新。屏幕真实呈现需单独验收。
- 前台 `format.native.apply.start` 的 `stage=prepare`、`duration_ms` 记录本次请求到调用写入器前的准备耗时。`format.native.snapshot.summary` 在前台统计本次尝试的 `total_duration_ms`、`snapshot_mode`（events 或 xml）、`snapshot_read_count` 和 `snapshot_duration_ms`，覆盖本次 Host 和协商后的写入器实际读取的 WordOpenXML，包括异常恢复。旧写入器未上报时不声称有完整总数。正式批量模式的 `write_completed` 仅代表写入循环结束，`structure_passed` 的 `total_duration_ms` 仅为结构验证及绑定复核，`live_readback_passed` 的 `readback_duration_ms`、`property_op_count` 表示结束撤销记录后的属性核验耗时和属性数。失败不补完成事件。
- 独立后台回执的 `timings_ms` 按实际执行记录准备、预检、五阶段、结构、属性回读、快照和撤销核验，`duration_ms` 包括宿主准备及收尾。快照和阶段计时有重叠，不得相加推算总耗时。`bridge_calls` 是测试桥接 get/set/call 次数，不代表屏幕绘制次数。前台和后台分别比较，单因素探针及额外原点取证耗时不得作为无探针性能基准。未进入写入器时仅记录候选版本，不报告已加载版本。
- `rollback_passed` / `rollback_unconfirmed` 的 `total_duration_ms` 为本次恢复总时间，`snapshot_duration_ms` 仅计写入器恢复路径内的快照读取，`write_duration_ms` 计原生 Undo 调用，`safety_check_ms` 计原值及受保护对象复核。`planned_property_count` 和 `property_op_count` 分别指全部属性数与选中复核的属性数，未完成时不能当成实际通过数。
- 原位排版预检 `preflight_step` 依次记录范围定位、版式绑定、原值复核、宿主代次和源快照（`range_binding/layout_binding/original_readback/host_generation/source_snapshot`）的开始和结束。结束时的 `duration_ms` 包含调度时间。`preflight_progress` 计数限当前步骤。Control 收到预检进度后 15 秒无更新以 `native.preflight.stalled` 告警，不解锁。即时代次请求 10 秒超时以 `format.native.generation.timeout` 记录并停止后续写入。同步调用可能推迟定时器。`transaction.native.review.pending` 和 `transaction.native.review.completed` 记录已确认回滚的原位事务归档，`transaction.native.review.blocked` 记录写入保护或归档失败。以 request_id、operation_id_short 关联状态、阶段、耗时及原有 `transaction.native.prepare.completed`、恢复与回执日志。未确认的结果不能记录为恢复成功，禁止记录正文、路径或完整摘要。已知测试副本隔离使用 transaction.native.test.isolated，记录原状态和操作短标识。隔离失败保留原保护并报告错误。已知待核实状态重启时仅记录保护状态，实际拒绝写入时记录受阻阶段、原因和旧操作短标识。前台任务结束、退出和旧记录迁移使用 transaction.native.session.archived，保留原操作短标识、原状态及结束原因。归档不代表撤销成功，不触发历史确认。
- `write_started.write_mode` 正式前台为 document_batch，旧前台为 paragraph_batch，后台静默为 document_sync，历史逐字为 unicode_grapheme。`native_stage_started` 和 `native_stage_completed` 成对标记正常阶段起止，后者的 `duration_ms` 为阶段耗时。失败或取消不补造完成事件。`live_readback_passed.duration_ms` 覆盖原位写入器全程，`host.command.completed` 或 `host.command.failed` 的 `duration_ms` 覆盖整条命令，含计划准备和回执。
- stage=paragraph_refresh_js_turn 从第一次刷新提交一个不等待的事件循环探针；state=after_write_loop 表示下一个 JS 定时任务在写入循环之后执行，不表示 WPS 已绘制或未绘制任一屏幕帧。失败使用 paragraph_refresh_unavailable 和稳定错误码，后台静默不输出刷新记录。


原位准备的宿主绑定失败同时记录 OOXML 文本长度、WPS 原始文本长度、范围长度、源段是否结束分节以及宿主是否出现尾部换页控制符。字段不保存原文、具体日期或源文件路径。

### WPS Ribbon 段落动画
重排使用 format.native.restart.requested、submitted、blocked 记录请求、提交或阻断。request_id 为新请求，previous_request_id 关联旧请求，记录阶段、耗时及实际失败原因。提交不代表写入成功，不记录文档路径和内容。
前台以同一 request_id / operation_id_short 关联 format.native.batch.enabled（旧版 format.native.animation.enabled）、取消请求/结果与原生检查点。paragraph_batch_yielded 记录实际批次末段、变更数、事件循环调度耗时；不把 JS 恢复/ScreenRefresh 返回宣称为显示帧。paragraph_batch_stopped 区分取消、文档切换、来源变化与撤销记录变化，不写正文、路径、快照或临时样式名称。仅在证实未写或恢复后记录取消；不确定的异常保留恢复状态。静默模式不得产出前台动画事件。

分阶段写入时，`native_stage_planned` 记录段落、逻辑批次和字体范围数量。`native_stage_completed` 记录各阶段实际写入数、耗时和范围数。正文基础阶段的 `merged_write_count` 是成功执行的跨段属性赋值次数，`merged_target_count` 是这些赋值覆盖的段落属性项总数。前台按工作预算让出时记录 `paragraph_batch_yielded`，静默路径不刷新或让出界面线程。

正式批量模式的 `live_readback_passed` 包含核验覆盖量。`native_batch_range_count` 和 `native_batch_getter_count` 分别记录合并范围的尝试数与实际属性读取尝试数。`native_batch_proven_property_count` 为通过同一范围的原生单值核实的计划属性项数，`native_readback_property_count` 为其余逐项核实的数量。两者相加等于 `property_op_count`。这些计数不代表 COM 总调用量或屏幕刷新次数。独立 XML 试验仍使用原有分项口径。

### WPS 活动模板排版与版头

- `local.format.prepared` 记录配置来源和已知活动模板修订，不写模板正文或用户填写的版头字段。
- 版头宿主按同一请求记录执行阶段和 `separator_color_verified`。只有可读的实际分隔线格式才算已核验；旧 WPS 转码使颜色不可见时给出告警，仍保留已写入结果且不保存文档。
