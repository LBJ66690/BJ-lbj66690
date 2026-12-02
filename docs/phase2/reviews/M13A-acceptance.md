# M13A 环境与可复现基线验收

唯一授权关卡为 M13A。人工验收待用户确认。M13B 及后续关卡保持 NOT_RUN。

## 实现范围

| M13A 原文要求 | 实现与证据 |
| --- | --- |
| 确认源码、提交和工作树 | 把用户确认的桌面快照保存为本地基线提交 `346660dfac8e48796493121f43ae9ec463d6420a`，创建 `phase2/m13a`。逐项核对 9 处历史清单差异均入基线且字节一致。没有远程仓库配置。历史 Word、原始数据包、运行证据及本地秘密留原位。 |
| 核对 Python、Node、浏览器、SQLite 和已安装包 | `scripts/phase2/doctor.py` 只做本地预检，用一期锁验证环境。实际解释器为项目 `.venv-flight`。无依赖升级。 |
| 核对一期入口和只读参考 | 已核对 M01 的离线边界、M03 的账号/事务/锁定和 M11 的导出入口。samples-1124 保留为只读参考，修订为 `3a612de1c924b67b5ec554b50080c106ab01a3d4`。 |
| 检查 .mcp.json 缺失和本机路径 | 真实文件中 flights、travel-search 指向项目 `.venv-flight/Scripts/python.exe`，后者脚本为 `travel_search_mcp.py`。parallel-search 为远端声明。doctor 只检查声明与静态路径，MCP 安装、发现、握手和业务均保持 NOT_RUN。 |
| M07/M08 OSM 参数映射 | `TRAVEL_M07_OSM_ENTRY` 来自 `travel_transport_live.py`，`TRAVEL_M08_OSM_ENTRY` 来自 `travel_candidates_live.py`。两种路径形状分别校验，缺绑定与原因可见。 |
| 配置模板和秘密分离 | `.env.example` 不含秘密，网络开关默认关闭。原 `.env` 与 `.mcp.json` 留在本机，排除在 Git 和码道工作副本外。 |
| 真实环境探针和缺配置启动 | 独立运行使用 `python -B -m scripts.phase2.doctor`，报告实际环境、具体缺项和退出码。仅有临时配置用例使用确定性哨兵。 |

码道交付五个文件，包括 `scripts/phase2/doctor.py`、`.env.example`、`docs/phase2/baseline.json`、`docs/phase2/path_map.json`、`docs/phase2/evidence/M13A-worker.md`。首轮和重派、三轮修复的模型、命令、状态、耗时和脱敏事件详见 [调用索引](../evidence/M13A-doctor/worker-command-index.md)。完整资料索引和哈希见同目录 `worker-input-index.json`。Codex 审查了五项交付与所有隔离树变更。码道自行生成的工具元数据和 Word 提取副本留在隔离目录。

## 发现及修复

先拒绝执行配置指定的浏览器路径，按 Windows 安装目录只读探查版本。补齐 MCP 非对象 JSON、UNC 路径、Git 分支和只读参考目录检查。Windows PowerShell 5.1 需要用编码命令传入静态脚本，并直接反序列化路径数组。首次失败和后续结果均保留在 [问题记录](../issues/M13A.md) 与证据目录。原离线守卫保持原样。

## 人工验收和回滚

在项目根目录运行以下两个 PowerShell 命令。第一条检查本机基线并列出 `RADEON_API_KEY` 和 `TRAVEL_DATA_DIR` 未就绪，第二条演示明确缺文件。查看 JSON 的 `ready`、`blockers`、`programs` 和 `mcp`。

```powershell
& .\.venv-flight\Scripts\python.exe -B -m scripts.phase2.doctor
& .\.venv-flight\Scripts\python.exe -B -m scripts.phase2.doctor --config .\m13a-missing.env
```

回滚仅需撤回 M13A 交付提交，或在保留当前工作内容的前提下切回 `baseline/phase1-desktop`。不涉及数据库迁移及业务数据变更。IF-001 至 IF-006 的整条正式网页测试待正式服务入口，M13A 仅执行 IF-006 的预检部分。

## Codex 独立复测结果

| 断言 | 预期 | 实测 | 状态 |
| --- | --- | --- | --- |
| A01 已确认基线 | 9 处差异全部保留，Git 工作分支可定位 | 九条哈希均匹配原确认清单和初始提交，当前阶段分支为 phase2/m13a | PASS |
| A02 本机及完整隔离静态配置 | 实际工具版本正确，缺项和完备状态可区分 | 本机报告 Python 3.13.11、SQLite 3.51.0、Node 24.13.0、Chrome 158.0.8127.37、Edge 144.0.3719.115、Git 2.53.0。37 个锁定包均匹配。本机缺两项，退出 1。完整隔离配置 ready=true、退出 0，仅表示静态检查。 | PASS |
| A03 缺文件 | 非零、缺文件原因、ready=false | 退出 1，含 config.file_missing，机器可读 JSON，stderr 为空 | PASS |
| A04 缺字段和脱敏 | 逐项列缺字段，不输出哨兵 | 退出 1，列 RADEON_API_KEY 和 TRAVEL_DATA_DIR。隔离哨兵未进入 stdout 或 stderr | PASS |
| A05 MCP 声明与路径 | 缺文件、非对象和无效 stdio 都有具体错误，远端不连接 | 故障脚本退出 0，验证各失败路径，远端 URL 未回显，实际发现、握手和业务保持 NOT_RUN | PASS |
| A06 OSM 对照 | 两种目录约定和无效路径可区分 | 故障脚本退出 0。普通 dist/index.js 仅匹配 M07，osm-mcp/dist/index.js 匹配两者；缺文件及 UNC 路径按预期拒绝。显式 UNC 配置同样拒绝。 | PASS |
| A07 第一期回归 | 离线守卫生效，原入口用例无退化 | M01 8/8、M03 9/9、M11 6/6，三个执行进程退出 0，真实网络及付费模式关闭 | PASS |
| A08 正式网页与持久化 | 在各自获授权关卡运行完整数据集 | IF-001 至 IF-006 的正式网页链未执行 | NOT_RUN |

独立命令与证据位于 `docs/phase2/evidence/M13A-doctor`。从项目根目录运行：

```powershell
& .\docs\phase2\evidence\M13A-doctor\verify-m13a.ps1 -ProjectRoot (Get-Location).Path
$env:PYTHONPATH = (Get-Location).Path
$env:PYTHONUTF8 = '1'
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M13A-doctor\verify-doctor-bindings.py
& .\.venv-flight\Scripts\python.exe -I -B -m pip check
```

历史回归使用上述解释器，命令为 `python -B -c 'import platform,runpy; platform.uname(); runpy.run_path("scripts/travel_agent/run_module.py",run_name="__main__")' M01 --report <独立报告路径>`，分别替换 M01 为 M03 和 M11。先缓存 Windows 平台信息，保留原执行器和网络守卫。逐用例预期、实际和 trace 位于 `M13A-regression`。

码道开发共 5 次 CLI 运行，包括首次停滞、重派及 3 轮修复。记录到 58 个完整 step_finish 事件。已记录事件的输入 181,201 token、输出 26,549 token、推理 35,445 token、缓存读取 3,232,256 token，累计 CLI 耗时 2,009,255 毫秒。CLI 的 cost 字段合计 0，华为实际账单及请求总数未经核对，手动停止的会话可能有未结事件。旅行 Agent 的 Radeon、外部 Skill 和 MCP 业务请求均为 0，此关仅验本地基础设施。

M13A 技术验收为 PASS，等待用户人工验收。实际本机配置仍缺 Radeon key 和数据目录，doctor 有意返回非就绪。后续关卡必须等用户授权。
