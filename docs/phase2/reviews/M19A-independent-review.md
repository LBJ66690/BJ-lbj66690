# 华为码道 M19A 独立验收

**结论：BLOCKED，暂不签收。** 2026-11-29 北京时间，基线 c284f68 与当前未提交改动。两次清单记录的源码哈希和产出的 JSONL 哈希复核一致。按原 M19A 及场景 S2-039–043 验收。本次只审查和复测，交由码道修复。

## 可复现的问题

1. **公共交通反向被解析为正向。** 本地直接调用 station_route，输入「2026-12-02从小七孔东门到荔波站，公共交通怎么走？」返回 libo-station → xiaoqikong-east-gate。目录回退发现句子中任意位置有东门便推导出发站，未检查入口是出发地还是目的地。M19A 要求按原问题方向核对末段。应按起终点角色限制目录回退，补正向和反向成对测试。位置 backend/agent/notice_verification.py 第 123 行。
2. **S2-041 的评分器可把缺证据判为通过。** 在内存中重评码道历史 PASS 样本 38c574f3f917，移除末段工具结果中所有证据段和读取事件，仍是 PASS。另一组独立变更把所有携带工具回读 ID 的模型响应改为超时，并在答复追加「门到门总耗时 99 分钟，全程总价 0 元」，也仍是 PASS。当前评分检查工具成功、主题和工具空字段，最终答复中的虚假总时长/总价仍可通过。请检查真实原文阅读、适用方向、答复对未知项的实际处理，并将请求带回读 ID、模型成功回读和后端降级分别记账。位置 docs/phase2/evidence/M19/probe-scenarios.py 第 36、108、113 行。

上述是离线复现。历史 38c574f3f917 原始记录确有现场铁路、地图和末段公告读取，但只支持存在直通车，答复由后端降级交付，目标日班次、精确入口和接驳耗时仍未确认。S2-043 历史结果有真实铁路及车站首段证据，航班及机场首段没有当前版本联合通过证据。

## 本次独立运行

| 验证 | 结果 |
| --- | --- |
| M19 离线 7、M07 离线 10、M16 控制 8、M18B 范围 7 | 32 项通过，M18C 现有边界断言脚本也通过 |
| S2-039 至 S2-043 完整原题 | 脚本判 0/5；10 次 Radeon 尝试均 transport_error，0 个 HTTP 200，0 次业务工具结果，19.807 秒。脚本清单退出码 2 |
| S2-041、S2-043 定向重跑 | 4 次 Radeon 尝试、0 个 HTTP 200、0 次业务工具结果，7.998 秒。脚本清单退出码 2 |
| Radeon 连接诊断 | 不携带凭据访问模型目录，正式客户端网络设置与读取系统代理配置两种方式均在 TLS 握手断开，UNEXPECTED_EOF_WHILE_READING |

两批均采用真实 DeepSeek-V4-Flash 请求配置、max 档、隔离数据库。没有供应商业务请求或行程落库，14 次 Radeon 尝试均无用量回传，token 和费用记未知。模型传输故障使当前版本的业务链未得到完整真实复验，0/5 只描述本轮脚本结果。

在项目根目录 PowerShell 执行：

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:TRAVEL_RADEON_REASONING_EFFORT = 'max'
$env:TRAVEL_12306_MCP_ENTRY = Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-scenarios.py S2-039 S2-040 S2-041 S2-042 S2-043
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-scenarios.py S2-041 S2-043
```

- [完整批次](../evidence/M19/scenarios-ea55edcefc13.jsonl) · [清单](../evidence/M19/manifest-ea55edcefc13.json)
- [定向重跑](../evidence/M19/scenarios-0e36ad0a6c95.jsonl) · [清单](../evidence/M19/manifest-0e36ad0a6c95.json)

## 独立验收问题修复

- 目录推断的接驳入口必须出现在问句的目的地部分。小七孔东门 → 荔波站不再被解析为荔波站 → 小七孔东门。甲秀楼 → 小七孔东门的参考站推断和显式正向查询仍获通过。
- S2-041 评分要求实际原文读取事件、同 URL 的相关接驳摘录与最终引用。使用工具回读的断言要求相应模型请求返回 HTTP 200 且无模型错误。S2-041、S2-043 检查最终文本有无脱离证据的数值全程耗时或总价。正式运行时也拦截无依据的全程数字，保留已查到的分段信息。
- 码道的 38c574f3f917 历史原始结果完整保留。按修复后的断言，该批次末段回读请求收到 429，不能计为模型成功回读。原文、工具执行和后端降级仍可单列证据。
- 离线 M19 10/10、M07 10/10、M16 控制 8 项、M18B 7/7 通过。M18C 原边界脚本及无依据全程总价的运行时故障注入也通过。
- 修复后使用上文同一条五题命令再跑，DeepSeek-V4-Flash、max。五题均 BLOCKED，10 次模型调用均传输失败，HTTP 200 为 0，工具调用与正式行程写入均 0，19.668 秒，退出码 2。无 usage 回传，token 与费用未知。M19A 仍 BLOCKED，未进入 M19B。 [复测原始结果](../evidence/M19/scenarios-a4bab2d1ef29.jsonl) · [执行清单](../evidence/M19/manifest-a4bab2d1ef29.json)

## Radeon TLS 排查与恢复路径复验

2026-11-29 北京时间。在本机默认路径，无鉴权探针的系统 DNS 返回 FlClash 的 198.18.0.17。TCP 443 可建立，Python TLS 握手失败，Windows curl 报 SEC_E_UNTRUSTED_ROOT。公开 DNS 给出 143.64.80.214，但仅替换 DNS、沿默认路由访问仍失败。默认到该公网地址的路由也经过 FlClash。经 WLAN 地址绑定、直连公网地址、保留域名和证书校验后，同一个无鉴权 models 请求返回预期的 HTTP 401。证据表明默认网络路径有问题，尚未定位到具体代理规则。

本轮使用仅允许目标域名的临时本机 CONNECT 转发，把隔离服务中的 Radeon TLS 连接送到 WLAN。真实 MCP 继续使用项目现有入口。未改系统代理、证书信任或项目生产代码，转发随批次退出。正常启动若仍使用原 FlClash 路径，仍可能重现问题。复现脚本保留在本机 `.phase2-local/radeon-wlan-m19a/`。

```powershell
$wifi=(Get-NetIPConfiguration -InterfaceAlias WLAN).IPv4Address.IPAddress
$public=(Invoke-RestMethod 'https://dns.google/resolve?name=developer.amd.com.cn&type=A' -TimeoutSec 8).Answer | Where-Object type -eq 1 | Select-Object -First 1 -ExpandProperty data
$env:TRAVEL_RADEON_REASONING_EFFORT='max'
$env:TRAVEL_12306_MCP_ENTRY=Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
& .\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py $wifi $public docs/phase2/evidence/M19/probe-scenarios.py S2-039 S2-040 S2-041 S2-042 S2-043
```

### 真实五题结果

脚本 3/5、退出 2。独立复核按原题断言记录如下。

| 原题 | 脚本 | 独立复核 |
| --- | --- | --- |
| S2-039 三天逐日天气 | FAIL | 三日真实预报均查询并逐日交付。答复写「12月1–3日」后按「1日、2日、3日」分列，评分器没有识别共享月份。按原题的逐日日期要求通过，保留原脚本分数。 |
| S2-040 超预报窗口 | PASS | 确实说明超出窗口，没有编报。 |
| S2-041 甲秀楼至小七孔东门 | PASS | 实读 12306、OSM 及末段原文，最终保守答复分别引用。首段为驾车参考估时，末段只证实路向，班次、有效日期及门到门总耗时仍待核实。按分段和缺项交代的原题断言通过。 |
| S2-042 反向末班证据不足 | PASS | 不编末班通过。原题还要求给核实路径或具体替代，回答只写没有可用原文，评分器误把「小七孔景区」中的「景区」当作核实路径。独立判 FAIL。 |
| S2-043 同日沪贵火车与飞机 | FAIL | 12306、航班及上海至虹桥车站首段均成功，缺实际出发机场的首段。最终降级示例还有跨日航段只展示钟点的可读性问题。 |

独立复核同为 3/5，具体通过题与脚本有一处互换。M19A 保留 BLOCKED。无正式行程写入。162.342 秒，DeepSeek-V4-Flash、max，13/13 HTTP 200，74,472 token（思考 3,124），接口回传 0.0063222992 pts，供应商费用未核实。没有更新原始评分文件。

[完整原始结果](../evidence/M19/scenarios-4e047265a1a2.jsonl) · [执行清单](../evidence/M19/manifest-4e047265a1a2.json)
