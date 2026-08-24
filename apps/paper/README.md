# DocxTool 论文排版模块

`apps/paper` 是与 `apps/reader` 并列的论文业务模块，负责论文 DOCX 的识别、结构、
模板、规范化和渲染。WPS 页面资源位于 `apps/wps/paper`，Control 适配位于
`apps/wps/control/paper_routes.py`。

本模块不调用公文语义识别规则，不启动独立 HTTP 服务，不读写用户原文日志。

运行时模板使用 `resources/templates/*.json`，不依赖 `openpyxl`。
