# M18C 本地官方语料试验

本轮新增一条正式聊天中的本地核验路径。启动前设置 `TRAVEL_OFFICIAL_CORPUS` 指向本地官方原文包。M18C 公告核验不发现外部 MCP、不调用搜索或网页读取工具。缺本地材料时直接保留待核实。原始采集时间、URL 和正文哈希保留，语料标记为 snapshot。点名的 URL 只能在本地匹配。查指定日期沿用日期和方向核验，快照不会升级为实时确认。未配置该变量时沿用原入口，方便复验 M18B。

语料来自已取得的原文和直接读取的发布页，含景区官网、政府价目附件以及已核对署名的公告发布页。运行时不读试题、逐题答案、金标文件。对贵博和西江，只在搜索索引看到或原站读取失败的内容留作线索。荔波站直通车有公开存在性线索，尚缺支持所问方向及日期的公开班次，未将返程时刻纳入语料。

## 结果

| 批次 | 结果 | 用量与时间 |
| --- | --- | --- |
| 首批 22 份原文，T11 原 20 题 | 20 题均执行，16 题至少收到一次真实 Radeon 响应并调用本地核验工具，11 题实际读到本地原文，2 题完整通过（SG-09、SG-19），SG-08 与 SG-11 FAIL，16 题缺有效参考，继续 BLOCKED。外部 MCP 调用 0。 | 270.456 秒，44 次请求，34 个 200，7 次传输错误及 3 次连接超时。已知 129949 token，0.0094692864 pts，10 次无用量。 |
| 重建语料后四题定向 | 4 题均遭遇 Radeon 传输失败，未进核验工具。 | 29.235 秒，8 次请求均无 HTTP 状态及用量。 |
| 最终 26 份试验语料，真实定向 | SG-08、SG-09、SG-11、SG-19 逐题通过，4/4，外部 MCP 调用 0。 | 134.617 秒，9 次 HTTP 200，37161 token，0.002950416 pts。 |
| 最终试验语料，直接核验原 20 题 | 26 份原文，12 题抽出片段，8 题无可交付片段。所有执行使用禁止外部 MCP 的调用替身，仅测本地确定性路径，Radeon 0 次。 | 见逐题记录。 |

首批两题通过建立在旧 v4 冻结参考上。新语料没有构造或抬高金标。有效金标仍是 4/20，M18C BLOCKED，M19 NOT_RUN。

日期、过期和反方向直接检查无错误确认。冲突负例在归档快照模式只给出待核实，未达到原负例要求的明确冲突状态。此项保持缺口，未计为原负例通过。

## 待补语料

- SG-01/02 青岩古镇和 SG-03 甲秀楼，缺覆盖所问规则的预约、开放和闭馆原文。名称、地址或价格资料只支持背景。
- SG-04/05 贵博，网页索引见到馆方预约公告及旧 FAQ，原站返回 404 或服务错误。缺可本地留证的官方正文及现行适用范围。
- SG-13/14 西江，站点拒绝原文读取，且国庆临时规则不能证明常规规则。缺现行购票和所问方向的接驳站点。
- SG-20 荔波站，缺运营方公布的站到景区去程班次及执行日期。
- 其余已抽到片段的阻塞题依照主验收报告复核字段，尤其是 SG-07/12 日期和优惠、SG-15 冲突口径、SG-17/18 证件与冬季开放适用范围。片段命中只算过程覆盖。

## 实际命令与证据

项目根目录 PowerShell，使用项目既有虚拟环境。

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:TRAVEL_OFFICIAL_CORPUS = (Resolve-Path '.phase2-local/m18c-official-corpus-v1.json').Path
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision-v4
$env:TRAVEL_OFFICIAL_CORPUS = (Resolve-Path '.phase2-local/m18c-official-corpus-pilot.json').Path
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision-v4 --workers 1 SG-08 SG-09 SG-11 SG-19
```

本机试验语料在 `.phase2-local/m18c-official-corpus-pilot.json`。可用 `build-official-corpus.py` 从 `.phase2-local/m18c-originals-v3.json` 新建包，并用 `--previous .phase2-local/m18c-official-corpus-v1.json` 保留上批同 URL 的成功采集。重建时网页内容可变化，生成的哈希随批次记录。首批、定向和本地确定性核验分别计分。

- [首批 20 题原始结果](../evidence/M18C/live-3026eca7ac55.jsonl)
- [首批 20 题执行清单](../evidence/M18C/manifest-3026eca7ac55.json)
- [定向传输失败原始结果](../evidence/M18C/live-d411e3a1e501.jsonl)
- [最终真实定向原始结果](../evidence/M18C/live-dcde6ec42cbd.jsonl)
- [最终真实定向执行清单](../evidence/M18C/manifest-dcde6ec42cbd.json)
- [试验语料清单](../evidence/M18C/local-corpus-inventory.json)
- [本地日期与方向边界](../evidence/M18C/local-corpus-boundaries-pilot.json)
- [确定性逐题原始结果](../evidence/M18C/local-corpus-direct-pilot.json)

M18B `verify-scope.py` 7 题通过，M18C `verify-revision-controls.py` 通过，`git diff --check` 通过。

## Radeon 思考档对照

使用同一份最终试验语料、同一服务入口、同一 DeepSeek-V4-Flash 和相同原题。通过进程级变量 `TRAVEL_RADEON_REASONING_EFFORT=high` 启用高档，空值沿用服务端默认。每批单并发，原有输出和超时限制照旧。用量取 Radeon 实际回传，费用字段为免费额度 pts。

- SG-08 黄果树水帘洞，具体景点是否有独立开放或限制条件。
- SG-20 荔波站到小七孔，官方公开的接驳班次或末班时段及适用日期。

执行命令沿用本页 PowerShell，设定思考档后运行 `verify-live.py --revision-v4 --workers 1 SG-08 SG-20`。


| 思考档 | SG-08 | SG-20 | token / 思考 token | 费用字段 |
| --- | --- | --- | --- | --- |
| 默认 | PASS，52.518 秒 | BLOCKED，25.574 秒 | 14352 / 0 | 0.0012476632 pts |
| high | PASS，65.307 秒 | BLOCKED，77.193 秒 | 15196 / 629 | 0.0013710368 pts |

两批各 4 次 HTTP 200，工具选择和原文回读均完成，外部 MCP 0 次。SG-20 两档都确认了问法中明确的起终点，均提示缺适用日期和去程班次证据。报告不更新原 20 题总分。请求体断言覆盖默认省略、high 透传和无效值拒绝。高档只针对独立测试进程启用。

- [默认档结果](../evidence/M18C/live-0e0a44f4e37c.jsonl)
- [高档结果](../evidence/M18C/live-23b6e2bfd811.jsonl)

## M18C 默认本地检索与回读

普通启动默认读取 `.phase2-local/m18c-official-corpus.json`，找不到时读取试验包。两个文件都没有时初始化为空本地库并回报缺证据。精细官方规则问法不发现外部 MCP。原 M18B 联网链只在明确设置 `TRAVEL_OFFICIAL_CORPUS=off` 的独立验收进程运行。

Radeon 首次决策被指定调用本地核验工具。返回的原文、链接、日期和缺项以 tool 消息进入后续模型请求。每条保存实际消息哈希和 Radeon 回读 ID，后端用同份核对证据渲染最终引用。无命中时同样回读空结果和待核实项。源码与索引均不加载题库和金标来回答。

再次查找缺失资料，直接读取后新增西江景区署名的 2023 年暑期公告及国家铁路局发布的 2023 年开通报道。西江公告补历史预约与线路资料，后续标注原始发布日期。铁路局报道只为历史交通线索，没有提供原题要求的班表或适用期。贵博、甲秀楼和青岩找到部分候选，未能直接核读支持现行字段的官方正文。原题及冻结金标不变。

真实默认入口运行命令：

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:TRAVEL_OFFICIAL_CORPUS = ''
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision-v4
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M18C/audit-local-prompt.py docs/phase2/evidence/M18C/live-dbbb76224e59.jsonl docs/phase2/evidence/M18C/local-corpus-default-prompt-audit.json
```

新完整批次 20/20 收到真实 Radeon 响应并收到本地检索结果。14/20 的模型请求含可引用原文片段，SG-01、02、03、04、05、20 仅注入缺证据结果。逐条用请求中的回读 ID 与准确的工具消息 SHA-256 复核。外部 MCP 调用 0。4/20 完整通过（SG-08、09、11、19），16 题仍无有效金标，M18C BLOCKED。全批 317.183 秒，46 次模型请求，41 个 HTTP 200、5 次首包超时。已回传 160316 token、0.0122161592 pts，5 次用量缺失。

最终默认包给西江暑期公告补入发布方公开标注的 2023-07-19 日期后，SG-13 定向复测确认回复同时展示发布日期和当天适用性待核实。该定向 37.963 秒，2 次 HTTP 200，8571 token，0.000729932 pts。新完整批次的语料哈希和该次复测分别留证。

- [本地语料与采集清单](../evidence/M18C/local-corpus-default-inventory.json)
- [完整批次原始结果](../evidence/M18C/live-dbbb76224e59.jsonl) · [执行清单](../evidence/M18C/manifest-dbbb76224e59.json)
- [20 题请求回读核对](../evidence/M18C/local-corpus-default-prompt-audit.json)
- [西江发布日期定向复测](../evidence/M18C/live-4dc8eb3d4f6e.jsonl)

M18B 范围控制 7 项、M18C 原边界断言脚本通过。此前本地冲突细分状态的缺口仍保留。

荔波 SG-20 最终包定向复测仍为 BLOCKED，去程及适用期无可引用证据。耗时 30.781 秒，模型请求 2 次，已回传 6576 token。 [原始结果](../evidence/M18C/live-00931999ec30.jsonl)
