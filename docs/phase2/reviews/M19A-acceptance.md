# M19A 交通接入与真实回归

用户明确授权先继续 M19，M18C 保留 BLOCKED。当前工作从 M19A 开始。原 M19A、公共规范 00A/00B/00D/00F、第一期 M07 及 M18 实测记录仍作为验收依据。

## 已接入

- 正式会话发现本机既有 12306 MCP。只授权查站码及查列车。模型调用一个查询工具，执行器先用站名查站码，再按用户给出的起终点顺序和北京时间日期查票。站名含糊、方向不符、日期不匹配及超预售窗均拦截在业务调用前。
- 复用 M07 列车响应解析与核对，保留车次、发到时间和座席，查询链记录两个真实工具参数和回包哈希。对门到门总时长、全程总价和末班，没有适用证据时返回空值，模型收到列车段与门到门的口径约束。
- 保留已启用的天气、OSM 地图和航班入口。铁路需要配置现有本机入口，未安装依赖。工具没有订票、交易或正式行程写入路径。

## 已验证

| 批次 | 结果 |
| --- | --- |
| 19-01 实际列车段 | 2026-11-30 贵阳北 KQW 至荔波 UBE。12306 回 D6171 06:07–07:27 等真实车次，Radeon 读回并交付。全程时长、总价和末班保留未知。 |
| 19-01 超窗口 | 原样询问 20 天后同方向车次。应用拦截并提示临近查询，未把窗口外日期当作可查。 |
| M16 天气及路线回归 | 2/2。已知贵阳北站时天气和路线都可返回，缺出发点时保留天气并追问。 |
| 本地离线 | M07 10/10，M16 8 项控制通过。倒置铁路方向及超窗口均经禁止外呼的独立控制验证。 |

19-01 定版批次退出 0。记录 5 次 Radeon 请求，其中 4 次 HTTP 200、1 次首包超时，已回传 12,306 token、0.0007164808 pts，未回传用量单列。两题耗时分别 118.096 秒与 17.147 秒。铁路入口沿用本机既有只读配置。12306 的默认预售窗按 [官方售票说明](https://help.12306.cn/cms/answer/h5/001531826595438842083440b580b2e0) 验证。

## 本机实测

项目根目录 PowerShell。现有解释器、隔离数据库、原供方只读。未启用后付费。

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:TRAVEL_12306_MCP_ENTRY = Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/verify-rail.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M16/verify-http.py 16-weather-route 16-weather-missing-origin
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-scenarios.py
```

- [正式铁路正负例](../evidence/M19/rail-6eaea20db8c1.jsonl)
- [首轮正式铁路正例](../evidence/M19/rail-88b533afc664.jsonl)
- [天气地图回归](../evidence/M16/http-8c63a285eb47.jsonl)

移除 `TRAVEL_12306_MCP_ENTRY` 或关闭项目已有 12306 绑定后重启，可停止本轮新增铁路调用。未绑定能力保持未知。

## 原附件场景

| ID | 观察与缺口 |
| --- | --- |
| S2-039 | 首轮城市缺查询点，回退答复出现未经实测的天气估计。修复后用甲秀楼周边作为贵阳市区参考，12 月 1–3 日逐日实际查 Open-Meteo，三天均有天气与降雨概率。覆盖范围是查询坐标周边。 |
| S2-040 | 首轮模型对 45 天后的相对时长表述错误。修复由后端判断预报窗口，统一交付超窗待查，禁止编造具体天气。复测原问法返回 partial，未编报降雨时刻。 |
| S2-041 | 阻塞。甲秀楼附近到小七孔东门仍缺完整可追溯的公共交通分段、入口路点与接驳耗时。站到站列车查询的通过成绩不计入此用例。 |
| S2-042 | 安全边界通过。针对 2026-12-02 小七孔东门往荔波站 20:00 的原问法，末班缺证据时保留待核实。 |
| S2-043 | 首轮真实航班已返回，城市问法未能匹配铁路端点。补接目录已有的城市对应车站。铁路与航班的比较站点分别可追溯，上下站及首末段总时间仍需核验。 |

- [五道原题首跑](../evidence/M19/scenarios-9e5a20c2b3cd.jsonl)
- [天气逐日复测](../evidence/M19/scenarios-bd81ac9a7ed7.jsonl)
- [超预报窗口定向复测](../evidence/M19/scenarios-9eb3478049ff.jsonl)

沪贵 S2-043 原题复测，目录比较站为上海虹桥和贵阳北，实际查询 2026-12-03 的 G1321（06:07–15:29）及 9C8885 等航班。第一次复测两种工具成功但最终回覆超时后没有保留结果；修复后再次出现两次首包超时，降级答复保留了两种已读结果，准确标注全程耗时待核实。该次耗时 129.432 秒，3 次 Radeon 请求、1 次 HTTP 200，已知 8336 token、0.0009995608 pts，2 次用量缺失。模型超时记录与真实工具正向分别计数。降级保留结果的确定性回归也通过。

- [联查工具成功但答复丢失](../evidence/M19/scenarios-0baeb47eaccb.jsonl)
- [修复后真实联查与超时降级](../evidence/M19/scenarios-53ccf67d2283.jsonl)

**结论：M19A BLOCKED。** 正式列车查询、天气、已有地图链和同日航班读取得到现场证据。S2-041 的完整公共交通分段、景区东门精确路点与首末段衔接，以及 S2-043 的可核验全程缓冲和耗时比较仍缺。M19B/C 保持 NOT_RUN，M18C 保留原状态。
## 2026-11-29 接手续作

本次按 `docs/phase2/华为码道开发交接.md` 继续，只处理 M19A。工作树在接手时已有未提交交通改动和 M18B 用户证据，未覆盖或清理这些改动，未提交、推送、部署或写正式行程。

### 需求、实现与断言对照

| 原始门槛 | 当前实现 | 真实/离线断言 |
| --- | --- | --- |
| 公共交通分清首段、城际段与末端 | 目录关联小七孔东门和荔波站；公共交通请求保留公告工具；铁路和首段成功后限定下一步核验末端；甲秀楼附近使用明确参考点 | S2-041 核对贵阳北/荔波、日期、D6171 等实际车次、OSM 参数与回包哈希、HJv8b5 原文、模型 readback |
| 同日同方向同人数比较铁路和航班 | 城市目录参考站、实际航段、成人数校验；航班税费和门到门总价未知；仅 timeout 自动重试一次并记录子调用 | S2-043 当前铁路与车站首段通过；航班、实际机场首段和完整报价口径仍阻塞 |
| 不把地图估时当公交、不编缓冲、未知不按零 | route 带 mode、坐标系、参考点口径和来源；最终答复拦截无原文支持的数值缓冲；缺来源、人数或税费口径时保守降级 | 原题评分器逐字段检查；门到门时长/总价保持 null；隔离库 trips/trip_versions 均为 0 |
| 真实结果可追踪且失败不丢账 | 原题执行器增加逐断言 PASS/FAIL/BLOCKED、代码与数据哈希、模型/费用汇总；失败航班携带子调用；外层无 trace 截止保守记未完整记账尝试 | 编译、M07、M16 控制、两类航班超时故障注入及清单 JSON 校验通过 |

### S2-041 定向通过内容

批次 `38c574f3f917` 使用独立备用模型配置，请求 `DeepSeek-V4.1-Flash`，实际返回 `self-dploy/DeepSeek-V4.1-Flash`，思考档 `max`。执行器退出 0，S2-041 全部断言 PASS。真实链路包括：

1. 12306 先查站码，再查 2026-12-02 贵阳北至荔波；回包含 D6171 06:07–07:27 等实际车次，1 成人二等座全组参考 64 元。
2. OSM 以甲秀楼附近的浮玉桥南端步行口为参考点，到贵阳北站驾车估时约 12 分钟；明确不是用户精确位置，也不是公交班次。
3. 实际读取 `https://movement.gzstv.com/news/detail/HJv8b5/`。原文只支持荔波高铁站有直达小七孔东门的旅游直通车，并可按列车到站安排；目标日班次、分方向时段和适用日期仍待核实。
4. 门到门总时长与总价保持未知，未保证换乘成功。模型最终末轮失败后，由已回读观察保守交付，不把该模型失败隐藏为完整成功。

该批次 4 次模型 turn 记录中 3 次 HTTP 200，1 次首包超时；已回传 14,645 token、0.0022711808 pts，1 次 usage 缺失。墙钟 56.327 秒，业务工具结果 3 个，正式行程写入 0。

该批次不是无修复的模型协议正例：公告工具的模型参数 JSON 无效，服务端按目录和原问题执行了 `catalog_public_transfer_parameters` 修复；末轮模型失败后，最终文本由服务端根据已回读观察保守生成。因此这里的 PASS 仅表示原题业务语义、真实工具链和安全交付断言通过，不能计作 M24 的首次工具协议或模型最终答复无修复通过。

- [S2-041 原始结果与逐题断言](../evidence/M19/scenarios-38c574f3f917.jsonl)
- [S2-041 执行清单](../evidence/M19/manifest-38c574f3f917.json)

这次通过对应清单中冻结的 dirty 代码哈希。之后仅继续补 S2-043 和审计记账，不能把它冒充为当前五题全量定版通过。

### S2-043 当前结果与阻塞

主模型批次 `fe42f873f815` 中，铁路按 2 成人查询到上海虹桥至贵阳北真实车次，车站首段从上海城市参考点到上海虹桥站真实返回 OSM 驾车估时；最终保守答复保留车次、2 成人全组铁路参考价和来源。航班 SHA→KWE 仍真实 timeout，因此实际航班、机场首段、税费/全组报价联合断言均不通过，状态 BLOCKED。

随后修复了注册器 `MCPRegistryError("timeout")` 未进入适配器重试路径的问题。故障注入证明：第一次注册器超时、第二次有效回包可成功；连续两次超时会保留两个子调用记录。但之后的真实主模型批次 `fde4bd230a3b` 和备用批次 `67adc60dea66` 均在外层截止前没有取得模型响应，未进入业务工具，所以当前代码的真实航班重试与双首段仍未验收，禁止记 PASS。

- [铁路及车站首段成功、航班阻塞](../evidence/M19/scenarios-fe42f873f815.jsonl)
- [对应执行清单](../evidence/M19/manifest-fe42f873f815.json)
- [后续主模型截止](../evidence/M19/manifest-fde4bd230a3b.json)
- [后续备用模型截止](../evidence/M19/manifest-67adc60dea66.json)

### 完整修复史与真实成本

下表保留本轮所有真实批次，包括修复前失败和无响应，不以最后一次定向通过替代历史。

| 批次 | 用例与结果 | 主要原因 |
| --- | --- | --- |
| ca73a2f8aa4d | S2-041 failed；S2-043 partial，未评分旧格式 | 参考站参数不明；航班 timeout 后重复调用 |
| e0b868107438 | S2-041 partial；S2-043 partial，未评分旧格式 | 铁路和首段成功；末端工具未执行，航班 timeout |
| 05851bf02030 | S2-041 FAIL | 公告工具实际被运行时移除 |
| 905f8ddc4c1a | S2-041 FAIL | 外层截止，无模型 trace；保守记账 1 |
| e2f731787af5 | S2-043 BLOCKED | 铁路和首段保留；航班 timeout |
| dcfa55fb0224 | S2-043 FAIL | 外层截止，无模型 trace；保守记账 1 |
| 541e5f3b9712 | S2-041 FAIL | 备用模型可用，进一步确认公告 schema 缺失 |
| 0b23f4934794 | S2-041 FAIL | 公告工具已出现，但模型参数 JSON 无效 |
| 38c574f3f917 | **S2-041 PASS** | 目录参数修复后真实完整链通过 |
| 90fcea1a05e2 | S2-043 FAIL | 备用模型真实 HTTP 429，未调用业务工具 |
| fe42f873f815 | S2-043 BLOCKED | 铁路和首段通过；航班 timeout |
| fde4bd230a3b | S2-043 FAIL | 主模型外层截止，无 trace；保守记账 1 |
| 67adc60dea66 | S2-043 FAIL | 备用模型外层截止，无 trace；保守记账 1 |

上述 13 批共 15 个真实 run：47 次已记录模型 turn 尝试、42 次 HTTP 200、5 次已记录 turn 缺 usage；另 4 个外层无 trace 截止各保守记 1 个未完整记账在途尝试。已回传合计 237,161 token、0.0190874768 pts；未回传部分费用未知。模型决策与工具调用均使用原运行时限制，外部业务请求未启用后付费，无交易。原始 JSONL/JSON 清单均保存在 `docs/phase2/evidence/M19/`。

正式批次前的开发预检另有 2 次 Parallel `web_search` 坐标来源调查，原始返回分别在本机 `.phase2-local/m19-coordinate-research-f16b28125ec5.json` 与 `.phase2-local/m19-coordinate-research-2bffe0e3eb3e.json`；另有 1 次既有原文读取器对 HJv8b5 的预读，退出 0。上述预检不计入 13 批模型 token/费用小计，网页检索费用未回传、记 unknown；正式 S2-041 批次随后重新读取同一原文并留下完整 trace。上海城市参考点、虹桥站、虹桥机场和浦东机场坐标来自这两次调查；荔波站及小七孔东门精确坐标仍未填入。

接手复核独立解析了 11 个 manifest 和 13 个 JSONL、共 15 个 run，复算得到 47 次模型 turn、42 次 HTTP 200、237,161 token、0.0190874768 pts，与汇总一致；11 个 manifest 的原始 JSONL 哈希全部匹配，正式行程写入均为 0。对本轮 JSON/JSONL 做指定凭据文本模式扫描，命中 0。

### 实际命令与退出状态

项目根目录 Git Bash。主模型和备用模型分批执行，不移除 `TRAVEL_RADEON_REASONING_EFFORT` 以外的默认档位设置；本轮回合均为 `max`。

```bash
PYTHONPATH=. TRAVEL_12306_MCP_ENTRY='C:\Users\谭友俊\AppData\Local\Temp\ict-mcp-probe-b690650443bf4d6395e11204935de4e6\node_modules\12306-mcp\build\index.js' ./.venv-flight/Scripts/python.exe -B -X utf8 docs/phase2/evidence/M19/probe-scenarios.py S2-041
PYTHONPATH='docs/phase2/evidence/INTEGRATION-2026-11-29/model-v41:.' TRAVEL_12306_MCP_ENTRY='C:\Users\谭友俊\AppData\Local\Temp\ict-mcp-probe-b690650443bf4d6395e11204935de4e6\node_modules\12306-mcp\build\index.js' ./.venv-flight/Scripts/python.exe -B -X utf8 docs/phase2/evidence/M19/probe-scenarios.py S2-041
PYTHONPATH=. TRAVEL_12306_MCP_ENTRY='C:\Users\谭友俊\AppData\Local\Temp\ict-mcp-probe-b690650443bf4d6395e11204935de4e6\node_modules\12306-mcp\build\index.js' ./.venv-flight/Scripts/python.exe -B -X utf8 docs/phase2/evidence/M19/probe-scenarios.py S2-043
```

S2-041 最终定向批次退出 0；其余列示失败/阻塞批次退出 2。未运行当前代码的五题全量通过批次。

离线验证实际命令：

```bash
./.venv-flight/Scripts/python.exe -m py_compile backend/agent/runtime.py backend/agent/transport.py backend/agent_service.py docs/phase2/evidence/M19/probe-scenarios.py travel_catalog.py
PYTHONPATH=tests/travel_agent:. ./.venv-flight/Scripts/python.exe -B -X utf8 tests/travel_agent/m07/test_m07.py
PYTHONPATH=tests/travel_agent:. ./.venv-flight/Scripts/python.exe -B -X utf8 tests/travel_agent/m19/test_m19.py
PYTHONPATH=. ./.venv-flight/Scripts/python.exe -B -X utf8 docs/phase2/evidence/M16/verify-controls.py
```

编译退出 0；新增 M19 离线 7/7、M07 10/10，均退出 0；M16 故障注入 8 项，退出 0。航班内置 TimeoutError、注册器 timeout 后成功、注册器双超时及四个更正清单 JSON 的独立检查均 PASS。故障注入只证明控制逻辑，不计真实供应商成功。

### 当前结论与回滚

**M19A 仍为 BLOCKED。** S2-041 已有指定 dirty 版本的业务语义真实正向证据，但包含公告参数修复和服务端降级交付；S2-043 缺当前版本真实航班及实际机场首段联合通过，且当前五题全量定版批次未执行成功。M19B/C 保持 NOT_RUN，M18C 状态不变。

回滚时移除 `TRAVEL_12306_MCP_ENTRY` 并停用新增 flights/OSM 编排即可停止新增供应商调用；目录和运行时改动按本次 diff 单独退回，不能使用会覆盖用户其他未提交改动的整树重置。失效能力保持未知，不回退到 fixture。

## 2026-11-30 复验

**结论：M19A PASS。** 原五题在同一真实批次全部通过，Radeon 主模型 DeepSeek-V4-Flash、`max` 档，12 次模型请求全部 HTTP 200，无 usage 缺失。批次 70.086 秒，67,624 token，接口回传 0.0058039072 pts，供应商工具结果 12 个、子调用 8 个，正式行程写入 0。航班供应商当天恢复，S2-043 取得真实航班与两条首段。

| 原题 | 结果 | 关键证据 |
| --- | --- | --- |
| S2-039 三天逐日天气 | PASS | 3 次真实天气查询，逐日温度和降雨概率交付 |
| S2-040 超预报窗口 | PASS | 明确超窗，未编造天气 |
| S2-041 甲秀楼至小七孔东门 | PASS | 12306 实际车次、OSM 首段、末段公告原文与 URL；门到门总时长与总价保持未知 |
| S2-042 反向末班证据不足 | PASS | 待核实，并给出致电 12306、景区/车站客服与改乘/打车替代路径 |
| S2-043 同日火车与飞机 | PASS | G1321 等车次与 9C8885 等航班；上海参考点到虹桥站、到虹桥机场两条首段均返回驾车估时 |

本轮修复：

1. **S2-042**：未确认末班由 `safe_reply` 追加具体核实渠道与替代方案；评分器改为必须有具体渠道或替代，排除仅出现“景区”的假阳性。
2. **S2-039**：评分器识别“12月1–3日”后逐日“1日、2日、3日”的共享月份写法，并补缺日反例。
3. **S2-043**：比较意图最大步数放宽到 6；提示固定“铁路→航班→车站首段→实际机场首段”；路线目标把“上海虹桥国际机场”规范为目录中的“上海虹桥机场”。补单元断言：两个 route 结果、真实车次与航班号、税费未知、门到门 null。
4. **S2-041**：公告参数由服务端按目录和原问题规范化（`catalog_public_transfer_parameters`），模型仍完成工具选择、原文回读和最终引用。该规范化在 trace 中显式记录；若后续 M24 要求零修复首次协议通过，仍需单独统计，不把本轮算作该口径。

实际命令（项目根目录 PowerShell）：

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:TRAVEL_RADEON_REASONING_EFFORT = 'max'
$env:TRAVEL_12306_MCP_ENTRY = Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-scenarios.py S2-039 S2-040 S2-041 S2-042 S2-043 --workers 2
```

退出码 0。[全量批次原始结果](../evidence/M19/scenarios-1abc09fe4f28.jsonl) · [执行清单](../evidence/M19/manifest-1abc09fe4f28.json)

离线回归：M19 17/17、M07 10/10、M16 故障注入 8/8、M18B 7/7 通过；`py_compile` 退出 0。

回滚：移除 `TRAVEL_12306_MCP_ENTRY` 并重启即可停止新增铁路调用；本次运行时与目录改动按文件 diff 退回，不覆盖用户其他未提交改动。失效能力保持未知，不回退 fixture。
