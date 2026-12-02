# M13C 独立验收

M13C PASS。由华为码道 Kimi-K3.1-Pro 编写 Windows 启停、doctor、备份恢复及迁移前保护，Codex 独立测试。实际命令使用 codearts run --pure --auto --model huaweicloud-maas/kimi-k3.1-pro --format json，每次在隔离目录调用。首轮和修复轮退出 0，用量、耗时、原始输出摘要及工具状态见 evidence/M13C 的 worker 日志。实际账单未核对。

- 13-04 PASS。一期 SQLite 的账号、行程和锁哈希迁移前后相符。实际验证 WAL 内容进入一致性备份，并验证备份路径失效时旧数据库字节和 schema 保持一致。
- 13-05 PASS。Windows 在中文空格路径上起停并重启，Chrome 打开回环首页。独立占用端口、非目录路径、同库换端口启动均被拒。首次停机发现 Windows 两种时间戳基准不同，导致合法实例保护性拒绝。码道仅修复时间戳比较和清理竞态，复测通过。
- 13-06 PASS。将真实迁移前备份恢复到新路径，核对行数、版本和锁哈希，重复恢复拒绝覆盖。
- 正式本机 doctor 静态 ready=true，退出 0。M13B 的五项真实 HTTP/迁移/隔离断言回归通过。当前关卡没有外部模型或供应商调用，研发用量与产品用量分开。

实际复测命令从项目根目录执行。

    $env:PYTHONPATH = (Get-Location).Path
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M13C\verify-m13c.py
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M13B\verify-m13b.py --legacy
    & .\scripts\doctor.ps1

本轮变更为 backend/app.py、scripts/start-local.ps1、scripts/stop-local.ps1、scripts/doctor.ps1、scripts/phase2/database.py 及阶段二文档和证据。M13B 回归记录 http-94d7aa1bb393.json。启动、停止、备份与恢复的使用说明见 docs/phase2/M13C-local-service.md。回滚先停止服务，保存数据及备份，再切回 phase2/m13b，保留运行记录。
