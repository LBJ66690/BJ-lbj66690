# M13C 本地启停、备份与恢复说明

本关只复用现有 `.venv-flight`，不会安装或升级依赖，不会调用 Radeon、供应商或 MCP。所有路径参数均按单个 PowerShell 参数传递，支持中文和空格。

## 启动与运行健康

在项目根目录执行一条命令即可前台启动：

```powershell
.\scripts\start-local.ps1 -DataDir '.\隔离 数据\中文 空格' -Port 8000
```

不传 `-DataDir` 时，后端按 `TRAVEL_DATA_DIR` 环境变量、项目 `.env` 的顺序读取数据目录；`-Port` 默认 8000。服务只绑定 `127.0.0.1`，使用一个 Uvicorn worker，不启用 reload。

启动脚本先尝试绑定再释放回环端口，已占用时以非零退出且不会触碰现有服务。Python 入口在数据目录的 `run` 子目录持有独占锁，同一数据库即使换端口也拒绝并发启动。不可用或不可写目录、端口冲突和同库冲突都有非零退出及中文原因。

启动后可另开窗口检查运行健康：

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v2/health/ready'
```

真实 Chrome 中打开 `http://127.0.0.1:8000/` 可检查回环首页。HTTP ready 仅表示本地服务和 SQLite 就绪，不表示模型、供应商或工具已验收。

## 从另一窗口停止

在与启动相同的项目根目录，传入相同数据目录和端口：

```powershell
.\scripts\stop-local.ps1 -DataDir '.\隔离 数据\中文 空格' -Port 8000
```

Python 在 `run\local-service.json` 记录 PID、进程创建时间和随机实例 ID。停止脚本同时核对数据目录、端口、PID、创建时间和实例 ID，然后写入仅对当前实例有效的 `local-service.stop`。Python  watcher 请求 Uvicorn 正常退出；脚本不使用进程名或单一 PID 杀进程，超时也返回非零而不强制终止其他进程。

异常退出可能留下状态文件，但独占锁会随进程句柄关闭而释放；下次启动会安全重写状态。不要手工把其他进程的 PID 写入状态文件。

## 静态 doctor

```powershell
.\scripts\doctor.ps1
```

可选 `-Config PATH` 会原样传给现有 `scripts.phase2.doctor`。标准输出仍为原 doctor JSON，退出码原样返回。该命令只检查静态配置、声明和已安装依赖，与上述 HTTP 运行健康、浏览器检查和业务验收分开。

## 自动一致性备份

`backend.app` 在 `TravelApplication` 执行旧库初始化及 `repository.migrate` 之前调用 `scripts.phase2.database.prepare_database`。已有非空数据库版本低于当前版本时，先用 Python `sqlite3.Connection.backup` 在独立 `backups` 子目录生成备份，再允许迁移；不使用源文件 raw copy，WAL 中已提交数据由 SQLite backup API 一并纳入。

备份先写同目录临时文件并通过 `integrity_check`，再原子发布为 `<数据目录>\backups\travel-时间-随机值.sqlite3`。备份失败时不会进入旧库初始化或迁移。后续迁移失败也不会删除备份；原迁移仍由现有事务保护。

也可手工备份一个未删除的非空 SQLite 文件：

```powershell
& .\.venv-flight\Scripts\python.exe -B -m scripts.phase2.database backup --database '.\隔离 数据\中文 空格\travel.sqlite3'
```

可用 `--backup-dir PATH` 指定独立备份目录。命令不会读取或输出项目凭据。

## 恢复到全新位置

先停止所有可能接触相关数据库的本地服务。选择尚不存在的输出文件；要作为后续服务数据目录时，文件名应为 `travel.sqlite3`。

```powershell
& .\.venv-flight\Scripts\python.exe -B -m scripts.phase2.database restore --backup '.\隔离 数据\中文 空格\backups\travel-示例.sqlite3' --output '.\恢复 新位置\travel.sqlite3'
```

恢复同时校验源备份与新数据库的 `integrity_check`，通过 SQLite backup API 写入临时文件后，以不可覆盖现有文件的硬链接发布。输出已存在、备份损坏或发布失败都会非零退出，不覆盖原库、备份或任何在线数据库。临时文件与最终输出位于同一目录，避免跨卷发布。

恢复后应由 Codex 用真实隔离库核对账户、消息/会话数、行程版本及锁字段哈希，并通过正式 HTTP 入口读取旧行程。不要把恢复命令指向正在使用的 `travel.sqlite3`。

## 本轮状态

| 项目 | 状态 |
| --- | --- |
| 文件实现 | 已提交工作区文件 |
| Shell、Python 编译、PowerShell 语法检查 | NOT_RUN（用户明确禁止本轮运行 Shell） |
| 13-04 真实旧库升级、失败备份与字段守恒 | NOT_RUN，待 Codex |
| 13-05 中文空格重启、同端口/同库拒绝、不可用目录 | NOT_RUN，待 Codex |
| 13-06 新位置恢复、数据摘要及真实 Chrome 首页 | NOT_RUN，待 Codex |
| 模型、供应商、MCP 调用 | 0；未执行 |

回滚时先用上述受控入口停止服务，保留原数据库和 `backups`，再切回上一可读代码版本。不得删除新数据库来伪造回滚成功。
