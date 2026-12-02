# M13A 准备及基线审查

状态 BLOCKED。码道未获工作区信任，业务实现和代码审计尚未开始。M13B 和后续关卡均为 NOT_RUN。

| 观察 | 预期 | 实际 |
| --- | --- | --- |
| 本机工具 | 可明确识别版本 | PASS。PowerShell 7.6.9、Node 24.13.0、Chrome 158.0.8127.37、Edge 144.0.3719.115。两套 venv 运行时分别为 3.10.19 和 3.13.11，SQLite 均为 3.51.0 |
| 项目依赖 | 既有运行时与锁对应 | PASS。audit_baseline.py 和 pip check 退出 0 |
| 输入资料 | 32 份 Word、提示词、测试数据均在项目 | PASS。项目包内均可定位，未重复解压 |
| 提交与工作区 | 确认准确的可回滚基线 | BLOCKED。桌面快照无 .git。与 M12 发布清单相比有 9 处差异。现状指纹见 phase1-audit.json |
| MCP 配置 | 确认声明及实际绑定 | 静态读取到 flights、travel-search。业务联通 NOT_RUN。M07 使用 TRAVEL_M07_OSM_ENTRY，M08 使用 TRAVEL_M08_OSM_ENTRY，两条均需保留映射 |
| 码道联通 | 返回 CODEARTS_WORKER_READY | BLOCKED。未受信任目录，退出 1 |
| 正常历史测试入口 | 三组离线测试可收集 | FAIL。M01/M03/M11 均退出 1、收集 0 |
| 独立 unittest | 离线回归 | M01 7 PASS、1 FAIL，退出 1。M03 9 PASS，M11 6 PASS，均退出 0 |
| 缺配置 doctor | 明确显示缺项、非零退出、不泄露值 | NOT_RUN。码道实现尚未开始 |

历史实际入口包括 travel_state_app.py 和一期 SQLite schema，旅行路书使用 travel_guidebook.py，演示使用 scripts/travel_agent/demo_m11.py。samples-1124 当前提交缩写 3a612de，仅作只读参考。原说明中的上游提交不在该参考仓库。

探针命令为 codearts run --pure --manual --format json 加限定仅输出就绪标记的提示词。没有发出模型请求。Radeon/Skill/MCP 业务调用均未执行，0 供应商请求，0 Radeon token，未发生此次探针对应模型费用。安装码道版本 26.11.21，保留沙箱。

原始命令及各用例记录在 evidence 目录。当前改动限协作文件和测试证据，撤回时仅移除本次新增管理资料并保留一期文件。实际验收待码道实现和独立复测后给出。

## 码道复探结果

目录信任已通过。原探针命令再次执行，进程退出 0，但实际输出为认证失败，缺少 CODEARTS_CLI_AK 和 CODEARTS_CLI_SK。未得到 CODEARTS_WORKER_READY，判定 BLOCKED。下次以真实响应标记为准。

## AK/SK 授权复测

Windows 用户变量已配置。隔离目录通过同一命令复测，退出码 0，模型返回 CODEARTS_WORKER_READY，耗时 14,867 ms。只记录脱敏结果，token 与费用未核对。码道联通为 PASS。M13A 仍待确认桌面源码快照作为分支基线。
