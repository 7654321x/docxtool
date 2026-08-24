# Paper App Rules

本目录是与 `apps/reader` 并列的论文业务域。

1. 论文识别、规范化和渲染必须独立于公文语义识别链。
2. WPS 对象、HostBridge 和 Control HTTP 只允许出现在 `apps/wps` 适配层。
3. 不在日志、错误和测试报告中记录正文、原始文件名、绝对路径、Token 或原始 OOXML。
4. 模板运行时使用 JSON；不把 `openpyxl` 引入 WPS EXE 运行时。
5. 输入元素、文本、表格、图片、脚注、页眉页脚和分节必须保持可追溯。
6. 论文测试统一放在 `tests/paper`；WPS 端测试放在 `apps/wps/tests/paper`。
7. 修改后至少运行论文测试、相关 WPS Control 测试、Ruff、compileall 和 `git diff --check`。
