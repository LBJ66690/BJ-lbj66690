# M13B 本地服务与持久库验收

技术验收 PASS，人工验收待用户确认，M13C 保持 NOT_RUN。

| 要求 | 实际结果 |
| --- | --- |
| 13-01 与 IF-001 的本地 HTTP 基础部分 | Starlette 和 Uvicorn 单 worker 绑定回环，live 与 ready 均成功，拒绝异常 Host。ready 检查本地 SQLite 与迁移版本。正式旅行聊天和浏览器交互尚待后续关卡。 |
| 13-02 与 IF-002、IF-004 的账号隔离 | 两个账号真实注册、登录、创建、读取和退出。异常 Origin、缺 CSRF、超限请求和错误确认均被拒。跨账号会话、游标、行程均不可访问，退出后旧 Cookie 失效。同键取回原行程，换键重复保存被拒。 |
| 13-03 与 IF-003 的重启恢复 | 真实进程重启后取回相同会话和行程，SQLite 完整性通过，实测 1 份行程、1 个版本、3 个会话。 |
| 增量与兼容 | 一期真实账户和行程 SQLite 增量迁移到版本 1，旧行程版本行逐值一致。仓储独立实测拒绝未知版本。M13C 备份恢复未运行。 |
| 秘密与依赖 | 响应与日志均无测试秘密。未升级依赖，未写入实际用户行程。HTTP 测试覆盖本地基础设施，没有执行 Radeon、Skill 或 MCP 业务调用。 |

码道真实调用模型为 huaweicloud-maas/kimi-k3.1-pro。每轮命令均使用 codearts run --pure --auto --model huaweicloud-maas/kimi-k3.1-pro --format json。两次大任务停滞，后拆分数据库和 HTTP 子任务，实际产出 backend/repository.py、backend/config.py、backend/app.py。独立审计将未安装的 FastAPI、现有 Starlette 中间件注册方式、重复提交和列表分页问题交原模型实修三轮。逐轮退出和用量见 [证据](../evidence/M13B/worker-usage.json)，初次失败及原因见 [问题记录](../issues/M13B.md)，完整范围见 [任务](../tasks/M13B.md)。CLI cost 数值与账单分开，实际计费未核对。

本轮最终 Windows 执行命令位于项目根目录。

    $env:PYTHONPATH = (Get-Location).Path
    $env:PYTHONUTF8 = '1'
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M13B\verify-m13b.py --legacy

命令退出 0，见 [真实 HTTP 证据](../evidence/M13B/http-c0528822f298.json)。M01、M03、M11 共 23 项离线回归通过，报告及 trace 位于 evidence/M13B/regression。

项目 .env 已在 Git 之外配置本地 Key 和数据目录，doctor 退出 0。此前独立 Radeon 请求分别发生 ReadTimeout 与 ConnectError。无凭据探针返回 SEC_E_UNTRUSTED_ROOT，未能验证 Radeon 凭据有效性。无第三方 MCP 业务请求。[配置状态](../evidence/M13B/local-configuration.json)

人工复验可以执行上面的真实 HTTP 测试。也可用现有解释器运行 -B -m backend.app --port 8000，然后访问回环 /api/v2/health/ready。手工启动用实际配置，独立验收脚本只用隔离数据库。回滚先停止服务，保留 SQLite 数据目录，然后切回 phase2/m13a。
