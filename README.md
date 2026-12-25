# 一键排版工具 8.0.75

公开源码快照，包含 Web 公文排版、WPS一键排版工具、论文排版和本地 Reader。

## 本地开发

使用 Python 3.8–3.10。在虚拟环境中安装 requirements.lock 中的依赖，开发测试使用 requirements-dev.lock。

- Web 服务入口为 python src/server.py。按 src/.env.example 配置本地开发环境。
- WPS 客户端入口为 python src/wps.py。在 Windows 中使用 src/apps/wps/scripts/verify.ps1 执行客户端源码检查。
- Python 源码验证使用 python scripts/run_test_suites.py --suite full。WPS JavaScript 测试使用 node --test tests/wps/run-node-tests.mjs。
- [HTTP API](docs/API.md)、[Python SDK](docs/SDK.md)和[宿主集成契约](docs/INTEGRATION_CONTRACT_V1.md)。

公开快照保留运行源码、依赖锁和可公开的回归测试。生产环境配置、测试原稿和内部任务记录留在本地。
