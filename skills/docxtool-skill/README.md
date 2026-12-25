# 一键排版工具公文排版规则

中文公文排版规则 Skill。只包含 Markdown 规则与界面元数据，不分发一键排版工具引擎源码、执行脚本、程序或依赖包。

## 安装与使用

将本仓库克隆到 AI 工具的 skills 目录，或下载 Release ZIP，将其中的 `docxtool-skill` 文件夹放到该目录。具体路径按所用工具配置确定。

```text
git clone https://github.com/7654321x/docxtool-skill.git
```

无需 Python 环境或 requirements。加载后可以请求：

> 使用 $docxtool-skill 整理这份公文，保留原稿和正文，按默认规则排版，另存为新 DOCX，并列出复核项。

也可以只请求方案。编辑 DOCX 和渲染页面依赖 AI 环境已有的工具，本规则包自身不提供这些能力。

## 内容

- [SKILL.md](SKILL.md)：任务入口、工具选择与流程。
- [公文排版规则](references/official-format.md)：页面、字体、标题、落款、附件、版头、页码和验收。
- [结构识别与内容保真](references/recognition-and-preservation.md)：全文判断、分段边界、编号及受保护内容。
- `agents/openai.yaml`：展示信息。

规则包版本 rules-v1.0.0，整理自一键排版工具公文规范及已核实默认行为，项目基线 6.0.25。规则包版本与产品版本独立。真实分页须在目标 Word/WPS 及字体环境中验收。

未附字体、真实用户文档、第三方标准原文或新的开源许可证。
