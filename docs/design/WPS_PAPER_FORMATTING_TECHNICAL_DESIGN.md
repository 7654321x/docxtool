# DocxTool WPS 论文排版技术设计

## 1. 文档信息

- 适用范围：DocxTool WPS 插件中的论文排版页签、论文识别、论文预览批注和论文格式应用。
- 设计状态：目录方案已确认；论文业务骨架和 WPS 首期接入已落地，完整验收仍按本文阶段推进。
- 相关入口：`排版｜论文｜阅读`。
- 参考工程：`D:\PycharmProjects\textmatrix\paper_service`。
- 参考工程中的 `paper_service\matrix` 与主目录代码逐文件一致，本项目不同时接入两套副本。
- 运行基线：DocxTool 声明的 Python 3.8–3.10、`python-docx 1.1.2`、Windows/WPS。

本文是论文功能实现阶段的设计依据。功能完成后，再根据实际实现结果更新
`docs/ARCHITECTURE.md`，不在本文之外维护第二套论文架构说明。

## 2. 设计结论

论文排版建立独立的识别、规范化和渲染链路，不直接调用公文的语义识别规则。

两类文档只共享领域无关的 DOCX 事实读取和安全基础设施：

```text
DOCX
  ↓
公共文档事实层
  ├── 公文识别 → 公文规范化 → 公文排版
  └── 论文识别 → 论文规范化 → 论文排版
```

论文页签复用现有 WPS TaskPane、HostBridge、CommandMonitor、审阅批注和文档事务，
但不启动 textmatrix 的独立 HTTP 服务，不复制任务队列、上传下载和历史记录。

第一期固定为：

- 只处理当前活动 DOCX 文档；
- 内置 JSON 论文模板；
- 预览自动添加论文审阅批注并展示结构摘要；
- 应用时使用现有原子替换事务；
- `.doc`、`.wps` 一期提示用户先另存为 DOCX；
- 不新增短周期轮询，状态复用现有 Bridge 长请求。

### 2.1 当前落地状态（2026-08-24）

本文同时作为首期实现的边界记录。当前代码已经完成“论文业务独立、WPS 适配复用”
这条主链，但不代表论文格式覆盖和真实 WPS 验收已经全部完成。

已落地的首期能力：

| 能力 | 当前 owner | 状态 |
| --- | --- | --- |
| 论文读取、识别、结构节点、模板加载、规范化和 DOCX 输出 | `apps/paper/` | 已建立首期骨架 |
| 论文模板 | `apps/paper/resources/templates/*.json` | 已提供西政和理工类通用模板资源及 Schema |
| 论文业务入口 | `apps/paper/service.py` | 已提供 `PaperService.analyze()` 和 `PaperService.format()` |
| 本地 Control 路由 | `apps/wps/control/paper_routes.py` 与 `apps/wps/control/server.py` | 已接入模板查询、分析和准备排版请求 |
| 论文授权命令 | `apps/wps/account_runtime.py` | 已将 `paper_apply` 与公文 `apply` 区分记录，并复用账号、设备和会话校验 |
| 文档事务 | `apps/wps/control/document_transaction.py` | 已复用临时文件、原子替换、commit、finalize、rollback 和 journal |
| WPS 宿主命令 | `apps/wps/host-runtime.js` | 已接入 `paper_preview`、`paper_apply`、`paper_clear_preview` |
| WPS 页面 | `apps/wps/paper/`、`apps/wps/taskpane.js` | 已加入“论文”页签、模板选择、预览、应用和清理入口 |
| 论文预览批注 | WPS Host Runtime | 使用独立 DCP/DPR 标识和存储前缀，不清理用户或公文批注 |

当前仍属于后续阶段的事项：

- 公共 `load_document_facts()` 尚未作为独立稳定接口抽出；首期论文读取能力仍由
  `apps/paper/engine/docx_reader.py` 自己消费 DOCX 事实。只有事实契约稳定后，才考虑
  抽回 `src/docxtool/`，不在本轮为抽象而抽象。
- 论文识别目前是可运行骨架，章节、摘要、目录、参考文献、图表公式等规则仍需以真实
  论文样本逐项补齐；未知节点必须保留并进入诊断，不得用公文规则补判。
- `tests/paper/` 已建立首期服务回归；`apps/wps/tests/paper/` 的论文专用 WPS 测试、
  Windows/WPS 真实操作和 EXE 打包门禁仍需补齐或执行。
- 模板字段更新、目录刷新和真实 WPS 页面显示仍属于宿主兼容性验证，当前通过
  `PAPER_FIELDS_DEFERRED_TO_WPS` 明确标记，不把字段更新伪装成 Python Engine 已完成。

首期实现的依赖方向固定为：

```text
apps/wps/paper/ ───────┐
apps/wps/control/ ────┼──> apps/paper/ ───> DOCX 事实读取
apps/wps/host-runtime  ┘

src/docxtool/  ───────> 公共、已确认无业务语义的 DOCX 能力
```

`apps/paper/` 不导入 WPS Host、TaskPane、Control 或账号实现；WPS 适配层不复制
论文识别和渲染规则；`src/docxtool/` 不反向依赖 `apps/paper/`。这三条边界是后续
扩展论文模板和论文识别规则时的强制约束。

## 3. 目标与非目标

### 3.1 目标

1. 在 WPS TaskPane 中提供独立的“论文”功能页签。
2. 建立不依赖公文语义规则的论文识别链路。
3. 复用稳定的 DOCX 事实读取、来源定位、守恒校验和 WPS 事务能力。
4. 预览时使用 WPS 审阅批注标识论文识别结果，不修改正文格式。
5. 应用时生成临时 DOCX，经完整性校验后原子替换当前文档。
6. 保持现有公文排版和阅读模式行为不变。
7. 论文测试统一归档在独立测试目录，避免继续增加根目录测试文件。

### 3.2 非目标

- 不把论文识别规则加入公文 Candidate Provider、Decoder 或 Normalization。
- 不直接复用公文标题生命周期、版头、主送、落款和附件语义。
- 不启动 textmatrix 的 `8888` 服务。
- 不迁移 textmatrix 的上传队列、SQLite 任务中心、历史下载和独立网页。
- 不在 WPS JavaScript 中实现论文识别或排版算法。
- 不在第一期支持在线模板编辑、用户上传模板、旧格式自动转换或远程论文任务。
- 不删除或替换当前工作树中的其他未提交修改。

## 4. 总体架构

### 4.1 公共文档事实层

从现有 DocxTool 导入能力中抽取领域无关的接口：

```python
load_document_facts(path) -> ImportedDocument
```

该层只描述 DOCX 实际存在的事实，不判断业务语义。

事实范围包括：

- 段落、run、可见文字和物理顺序；
- Word 样式、字体、字号、粗体、段落间距和缩进；
- `numPr`、`numId`、`abstractNum`、编号层级和原生编号事实；
- 表格、图片、公式、题注和脚注；
- 页眉页脚、分节、页码字段和页面设置；
- 原始 XML 关系和 source locator；
- UTF-16 宿主范围所需的原始偏移；
- 输入元素覆盖和文档守恒信息。

事实层不得返回 `main_title`、`recipient`、`paper_heading1`、`references` 等领域语义类型。
原始正文仅在内存中使用；日志不记录正文、完整路径或原始 OOXML。

现有公文入口先保持行为不变。公共事实层稳定后，公文和论文分别消费该层。

### 4.2 论文独立链路

论文作为与 Reader 并列的独立业务模块，归属 `apps/paper/`。WPS 页面和 WPS
Control 适配仍归属 `apps/wps/`，论文业务代码不放入 WPS 宿主目录：

```text
apps/
├── paper/
│   ├── __init__.py
│   ├── AGENTS.md
│   ├── README.md
│   ├── models.py
│   ├── facts.py
│   ├── recognition/
│   ├── normalization/
│   ├── rendering/
│   ├── templates/
│   ├── service.py
│   ├── errors.py
│   └── resources/
│       ├── templates/
│       └── schemas/
│
└── wps/
    ├── paper/
    │   ├── paper-client.js
    │   ├── paper-ui.js
    │   └── paper.css
    └── control/
        └── paper_routes.py
```

#### 4.2.1 目录决策

本项目明确采用 `apps/paper/`，与 `apps/reader/` 同层并列维护，而不是把论文排版
核心放进 `apps/wps/paper/`。这不是因为 `apps/paper/` 不适合论文功能；恰恰相反，
论文和阅读都属于独立的产品业务域，放在 `apps/` 根目录下由各自 owner 维护，职责最清楚：

| 目录 | 业务职责 | 是否持有论文识别/排版规则 |
| --- | --- | --- |
| `apps/paper/` | 论文事实消费、识别、结构模型、模板、规范化和 DOCX 渲染 | 是，唯一业务 owner |
| `apps/reader/` | 阅读器导入、书籍、章节、进度和阅读状态 | 否，不依赖论文排版 |
| `apps/wps/paper/` | WPS TaskPane 论文页的 HTML、CSS、JavaScript 和交互状态 | 否，只做界面适配 |
| `apps/wps/control/paper_routes.py` | 本地 Control 路由、命令转发、授权和事务适配 | 否，不复制论文规则 |
| `src/docxtool/` | 公共 DOCX 事实、OOXML 校验、来源定位及通用 Engine 能力 | 否，不加入论文语义 |

选择 `apps/paper/` 的原因：

1. 论文排版不是 WPS 宿主能力，而是可被 WPS 页面调用的独立文档业务；将核心代码放在
   `apps/wps/` 会让宿主适配层反向承担识别、模板和排版职责，违反 WPS“不是第二套文档
   引擎”的边界。
2. 论文和 Reader 都是面向具体文档场景的应用模块，均需要自己的模型、服务、测试和
   生命周期；与 `apps/reader/` 并列是同一种应用层组织方式，可以让新增论文模板或
   识别规则不触碰 Reader，也不迫使公文 Core 接收论文语义。
3. `src/docxtool/` 只承载可证明与业务无关的公共能力。只有在论文和公文都真实需要、且
   接口语义已经稳定后，才把 DOCX 事实读取、来源定位或守恒校验抽回该层；论文标题、
   摘要、参考文献、目录等判断继续留在 `apps/paper/`。
4. `D:\PycharmProjects\textmatrix\paper_service` 仅作为论文 Engine 的参考来源和迁移
   对照，不作为运行时服务、网络依赖或第二套业务入口。迁移到 `apps/paper/` 的代码
   必须经过 DocxTool 的 Python 版本、DOCX 守恒、事务和 WPS 兼容验证。

因此，`apps/paper/` 与 `apps/reader/` 的“并列”是业务归属关系；`apps/wps/paper/`
与 `apps/wps/control/paper_routes.py` 的“嵌套”是宿主适配关系。前者承载业务 owner，
后者只承载 WPS 适配，不能互换，也不通过跨目录复制规则来实现复用。

`apps/paper/` 是论文识别、结构、规范化、模板和渲染的业务 owner；
`apps/wps/paper/` 只负责 TaskPane 页面交互；`apps/wps/control/paper_routes.py`
只负责本地路由、WPS 宿主绑定、审阅批注和事务适配。WPS 适配层不得复制论文识别规则。

论文模块可以消费 `src/docxtool` 中已经确认领域无关的 DOCX 事实、OOXML 校验和
来源定位能力，但 `src/docxtool` 不反向依赖 `apps/paper` 或 `apps/wps`。

主链固定为：

```text
load_document_facts()
→ PaperRecognizer.recognize()
→ PaperStructure
→ PaperNormalizer.normalize()
→ PaperRenderer.render()
```

论文识别器独立判断：

- 封面和论文题目；
- 中文摘要、关键词、英文摘要和英文关键词；
- 目录；
- 一级至四级章节；
- 普通正文；
- 图、表、公式和题注；
- 参考文献；
- 致谢；
- 附录；
- 未知和非标准内容。

编号样式、Word Heading 样式、目录证据和前后文结构可以作为论文识别证据，
但不直接套用公文标题判定结论。

### 4.3 论文结构模型

论文使用独立模型：

```python
PaperDocument
PaperNode
PaperNodeKind
PaperStructureIssue
```

每个节点至少保留：

- 节点类型；
- 来源段落索引；
- 文档元素索引；
- 标题级别；
- 识别置信度；
- 证据码；
- 父子关系；
- 是否可生成预览批注。

模型要求：

- 每个输入元素只能进入一个叶节点；
- 节点遍历顺序与源文档顺序一致；
- 标题层级跳跃记录问题，不虚构父标题；
- 无法归类的内容进入 `unknown`；
- 识别结果不修改源文本和源 DOCX。

## 5. 模板和论文排版

### 5.1 模板资源

运行时模板采用 JSON：

```text
apps/paper/resources/templates/
├── xizheng.json
├── science_general.json
└── paper-template.schema.json
```

论文模板由 `apps/paper/` 自己发现、校验和加载；WPS 页面只读取模板元数据，不直接
读取模板文件。若未来公文和论文共享某个真正通用的模板校验工具，再将该工具抽到
`src/docxtool/`，不把论文模板资源移动到公共 Core。

首期模板：

- 西政格式规范；
- 理工类通用格式。

模板 JSON 包含：

- 模板名称和版本；
- 页面设置；
- 文档流程；
- 段落样式；
- 标题识别规则；
- 章节、图、表、公式和参考文献编号规则；
- 目录规则；
- 页眉页脚和页码规则；
- 分页和分节规则。

WPS 运行时不加载 Excel，不增加 `openpyxl` 运行依赖。Excel 只作为模板初始转换来源。

### 5.2 论文规范化与渲染

论文规范化独立处理：

- 章节编号；
- 图、表、公式编号；
- 参考文献编号；
- 目录节点；
- 摘要和关键词格式；
- 字体、字号、间距和缩进；
- 页面、分节、页眉页脚和页码。

论文 Renderer 只消费 `PaperDocument`、`PaperTemplate` 和明确的渲染选项，不消费公文类型枚举。

输出必须写入临时 DOCX，并校验：

- 可见文字和段落顺序；
- 表格、图片、公式和脚注；
- 页眉页脚关系；
- 分节和页面设置；
- OOXML 包和关系文件。

textmatrix 的 Word COM 字段更新逻辑不直接移植。论文输出设置字段更新标记；
目标文档重新打开后由 WPS Host 尝试更新目录和字段。宿主不支持时返回中文兼容提示，
不启动第二个 Word 进程。

## 6. WPS 预览批注

### 6.1 批注复用边界

论文复用现有 WPS 预览批注的安全机制：

- 宿主段落绑定；
- UTF-16 范围转换；
- 原文段落哈希；
- 批注范围哈希；
- 写入前重新验证；
- `Comments.Add`；
- 批注清理；
- 预览数量和完成状态发布。

论文不复用公文识别结果，而是输出自己的 `PaperPreviewItem`：

```python
PaperPreviewItem(
    paragraph_index=12,
    type_id="heading1",
    role_name="一级标题",
    confidence=0.96,
    host_paragraph_index=12,
    host_raw_start_utf16=0,
    host_raw_end_utf16=18,
    host_paragraph_raw_sha256="...",
    raw_fragment_sha256="...",
    preview_eligible=True,
)
```

### 6.2 批注生命周期

论文预览流程：

```text
当前 DOCX
→ 论文识别
→ 生成 PaperPreviewPlan
→ 绑定 WPS 宿主范围
→ 清理旧论文批注
→ 写入新的论文批注
→ 发布结构摘要
```

论文批注使用独立作者标识，例如：

```text
作者：DocxTool论文·xxxx
缩写：DCP
```

清理规则：

- 只删除 DocxTool 论文批注；
- 不删除用户批注；
- 不删除公文预览批注；
- 论文应用前自动清理论文批注；
- 部分写入失败时清理本次已创建批注；
- 清理失败时停止正式排版。

批注正文只包含论文角色、模板样式和置信度，不记录完整正文。

## 7. WPS Control、授权和事务

### 7.1 本地接口

新增：

```text
GET  /v1/paper/templates
POST /v1/paper/analyze
POST /v1/paper/prepare
```

模板接口只返回模板元数据。分析接口返回结构摘要、节点统计、问题码和模板版本，
不返回或记录完整正文。

### 7.2 HostBridge 命令

新增：

```text
paper_preview
paper_apply
paper_clear_preview
```

`paper_preview`：

- 仅支持 DOCX；
- 执行论文识别和批注预览；
- 不生成替换文件；
- 不修改正文格式。

`paper_apply`：

- 必须携带 `template_id`；
- 必须经过现有账号授权；
- 生成临时论文 DOCX；
- 复用现有提交、重新打开、完成和回滚流程。

`paper_clear_preview`：

- 只清理论文自己的 DCP/DPR 预览批注；
- 不修改正文格式；
- 不删除用户批注或公文预览批注。

### 7.3 授权

现有公文命令保持：

```text
apply
```

新增论文命令：

```text
paper_apply
```

二者共享账号、设备、会话和停用校验，但在服务端请求记录中区分命令，便于审计和后续权限扩展。

### 7.4 文档事务

增加明确的论文准备入口：

```python
DocumentTransactionManager.prepare_paper(
    source_path,
    template_id,
    request_id,
) -> FormatOperation
```

事务复用：

- 源文件哈希；
- 临时输出；
- 输出哈希；
- 源文件变化检查；
- 原子替换；
- commit/finalize/rollback；
- 临时文件清理；
- 日志关联 ID。

论文不复制第二套事务实现。

## 8. TaskPane 页面

TaskPane 论文页面资源放在 `apps/wps/paper/`；论文业务服务不放在该目录。这个分层与
Reader 的“应用逻辑在 `apps/reader/`、界面适配在宿主目录”的组织方式一致。

论文页签包含：

- 模板选择；
- `识别论文结构`；
- `应用论文格式`；
- 结构摘要；
- 样式摘要；
- 识别问题和执行状态。

论文页面只负责显示和请求提交。论文识别、规范化和渲染全部在 Python 侧执行。

状态复用现有 `/v1/bridge/state/wait`，不增加 `setInterval`、短周期轮询或独立论文队列。

## 9. 测试组织

论文测试统一放置在：

```text
tests/paper/
├── fixtures/
│   ├── docx/
│   ├── templates/
│   └── expected/
├── test_facts.py
├── test_template_loader.py
├── test_recognition.py
├── test_structure.py
├── test_preview_plan.py
├── test_review_comments.py
├── test_normalization.py
├── test_rendering.py
├── test_document_conservation.py
├── test_control_routes.py
└── test_transaction.py
```

WPS 端测试放置在：

```text
apps/wps/tests/paper/
├── paper-ui.test.mjs
├── paper-preview-comments.test.mjs
└── paper-host-runtime.test.mjs
```

测试覆盖：

- 公共 DOCX 事实读取；
- 论文独立识别；
- 摘要、目录、章节、参考文献、致谢和附录；
- 标题层级跳跃和未知节点；
- 模板 JSON Schema；
- 论文审阅批注写入和清理；
- 用户批注和公文批注保护；
- 文本、表格、图片、脚注、页眉页脚和分节守恒；
- `paper_preview` 和 `paper_apply`；
- 原子替换、失败清理和回滚；
- 三个 TaskPane 页签切换；
- 不存在论文专用短轮询；
- 现有公文测试不回归。

当前测试落地状态：

- 已建立 `tests/paper/test_paper_service.py`，覆盖首期论文服务的模板、识别和输出主链；
- 论文 WPS 测试目标目录固定为 `apps/wps/tests/paper/`，其路由、宿主批注、事务和
  TaskPane 用例应在正式开放论文功能前补齐；
- 当前论文接入的 Python 定向测试、JavaScript 语法检查、WPS Host/事务回归以及
  真实 DOCX 的结构/完整性回归需单独报告，不能由“论文页面可加载”推断真实 WPS 排版通过；
- Windows/WPS 实机操作、EXE 构建和真实论文 DOCX 的视觉/分页验收尚未由本文状态
  自动宣告通过，未执行时必须标记 `NOT_RUN`。

## 10. 实施阶段

截至 2026-08-24，各阶段状态如下：

| 阶段 | 状态 | 说明 |
| --- | --- | --- |
| 公共事实层 | 设计中 | 已明确接口和事实范围；尚未为了论文单独抽出公共服务接口 |
| 论文识别链 | 首期骨架已落地 | 已有独立读取、分类、节点构造和来源段落索引；完整论文语义仍需真实样本回归 |
| 论文规范化和 Renderer | 首期骨架已落地 | 已有 JSON 模板、规范化、布局规划和临时 DOCX 输出；真实 WPS 字段刷新仍需宿主验收 |
| WPS 批注和事务 | 首期接入已落地 | 已接入独立批注标识、`paper_preview`、`paper_apply`、`paper_clear_preview`、字段刷新尝试和既有事务 |
| TaskPane 页面 | 首期接入已落地 | 已加入论文页签、模板/预览/应用入口和中文兼容性提示；实机验证待完成 |
| 完整门禁 | 未完成 | WPS 完整脚本、EXE 构建和 REAL_WPS_SMOKE 需在对应 Windows 环境执行 |

### 阶段一：公共事实层

- 明确领域无关的 DOCX 事实接口；
- 抽取段落、run、编号、对象、分节和来源定位；
- 保持公文现有结果不变；
- 增加公共事实层守恒测试。

### 阶段二：论文识别链

- 新增论文模型；
- 建立论文候选和识别规则；
- 建立论文结构树；
- 处理未知内容和诊断问题；
- 增加论文专用测试夹具。

### 阶段三：论文规范化和 Renderer

- 将 textmatrix 必要 engine 能力移植到论文域；
- 转换两个 JSON 模板；
- 适配 Python 3.8 和 `python-docx 1.1.2`；
- 实现临时 DOCX 输出和完整性校验。

### 阶段四：WPS 批注和事务

- 增加论文预览项和宿主范围绑定；
- 复用审阅批注写入和清理；
- 增加 `paper_preview`、`paper_apply`；
- 增加 `prepare_paper()`；
- 接入授权、commit、finalize 和 rollback。

### 阶段五：TaskPane 页面

- 增加“论文”页签；
- 增加模板选择和结构摘要；
- 增加批注预览和正式应用；
- 增加中文错误提示；
- 完成跨端回归和真实 WPS 验收。

## 11. 验收和停止条件

### 必须满足

- 论文识别链不依赖公文语义规则；
- 公文测试和排版行为不变；
- 论文预览自动生成批注且不修改正文；
- 用户批注不会被清理；
- 论文批注不会残留到最终结果；
- 论文应用失败时原文档保持不变；
- 输入元素不丢失、不重复、不乱序；
- 论文模板新增不需要修改公文识别器；
- WPS 页面不新增论文轮询或独立服务。

### 立即停止并报告

- 必须修改公文识别规则才能支持论文；
- 无法区分论文批注、办公用户批注和公文批注；
- 论文输出存在未解释的文本、对象或分节差异；
- WPS 事务无法保证原子替换和回滚；
- 需要新增运行时依赖而影响 Python 3.8、Windows 7 或 EXE 构建；
- 需要扩大为上传服务、在线模板平台或独立任务系统。

## 12. 验证入口

实现阶段优先运行：

```text
pytest tests/paper
pytest 论文测试 + 相关公文回归测试
Node 论文 WPS 测试
Ruff
compileall
git diff --check
apps/wps/scripts/verify.ps1
```

真实 WPS 操作、EXE 构建和真实论文 DOCX 验证必须分别报告；未执行时标记为 `NOT_RUN`。
