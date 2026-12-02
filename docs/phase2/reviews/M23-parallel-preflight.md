# M23 并行预检

2026-11-30 在当前本地应用的实际注册表执行 `tools/list`。8 个服务均有可发现工具，合计 13 个。仅执行发现，模型和供应商业务调用均为 0。预检用时 9.266 秒。

| 服务 | 可发现工具数 |
| --- | ---: |
| 12306 | 2 |
| 高德打车 | 1 |
| 飞常准适配 | 2 |
| Open-Meteo | 1 |
| OSM | 2 |
| Parallel Search | 2 |
| RollingGo | 2 |
| Travel Search | 1 |

静态 doctor 退出码 0，16 个 Skill 目录声明全部可读。清单中 16 个 Skill 的 `binding_status` 都是 `unbound`，因此正式 Skill 注册、加载与真实执行证据仍需补齐。现有后端直接执行的业务能力有独立验收记录。预检用当前启用配置，未冻结交付候选。

M23A 保留 BLOCKED，M23B/M23C 与 M24 等前置验收后执行。业务问法覆盖、返回结果被模型消费、提示词版本冻结均待验收。

```powershell
$env:PYTHONPATH=(Get-Location).Path
$env:TRAVEL_M19_QUOTES='1'
$env:TRAVEL_12306_MCP_ENTRY=Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
.\.venv-flight\Scripts\python.exe -B -X utf8 -m scripts.phase2.doctor > .phase2-local/m23/static-preflight.json
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m23/probe-runtime-inventory.py
```

原始数据位于 `.phase2-local/m23/static-preflight.json`、`.phase2-local/m23/runtime-inventory.json`。
