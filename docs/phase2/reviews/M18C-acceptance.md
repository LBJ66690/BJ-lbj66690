# M18C 验收 · 来源金标和证据刷新

## 官网目录定向修复

完整 20 题成绩沿用下方的定版批次。该批次 9 题没有候选通过、3 题有候选但未读到原文，只有 8 题读到原文。有效金标只有 4 道，即便全部作答正确，在冻结参考下最多 4/20。

修复在实体目录登记黄果树官网公告栏目和遵义会议纪念馆官网首页。这两项都是通用入口。运行时只从同域目录提取和排序标题链接，再独立读取目标原文，原站页面、目录摘要或未读内容不作为答案。已找到适用字段时可省掉第三方搜索。显式给定原文、日期核验及 Parallel 路径保持原入口行为。增加同域、无凭证链接和坏链接的离线检查。

真实 Radeon 使用同一个 v4 冻结参考定向运行 SG-09、SG-06、SG-17、SG-18。四题均有真实响应并实读原文，SG-09 由上一轮完整批次的 FAIL 变为定向 PASS。SG-09 从栏目发现冬季公告，取全开始、截止日期及上下半程时段，未发出 Exa 或 AnySearch 请求。SG-06 找到官网预定和游览须知，仍缺覆盖范围的完整金标，摘录排序也仍可能将旧季节公告摆在前面。SG-17 找到纪念馆参观须知，证件并用或任选的口径仍需独立确认。SG-18 读到了馆方秋季与冬季两份开放公告，沿用 v4 时仍是 BLOCKED，后续需独立审阅并在新批次前冻结。定向结果不改变完整 20 题分数，状态继续 BLOCKED。 [定向原始结果](../evidence/M18C/live-1cd2ce92a053.jsonl) · [执行清单](../evidence/M18C/manifest-1cd2ce92a053.json)

本次真实定向 39.776 秒，9 次 Radeon 请求，36,489 token，费用回传 0.0025969104，币种和账单待核，退出 2。官方目录同域限制、字段、来源相关离线控制 8 项及 M18B 范围控制 7 项通过。实测命令在项目根目录运行 `$env:PYTHONPATH=(Get-Location).Path` 后执行 `.\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision-v4 SG-09 SG-06 SG-17 SG-18`。

## 2026-11-29 后端修复与定版复验

**M18C 仍为 BLOCKED，M19 保持 NOT_RUN。** 本地从 `phase2/teammate-rag` 的 `3266801` 继续。T11 原 20 个题 ID 与原问法固定，旧原文资料、评分和日志均留存。上游知识库 120 题另计。

| 指标 | 定版结果 | 放行要求 |
| --- | --- | --- |
| 有效金标 | 4/20，SG-08、SG-09、SG-11、SG-19 | 20/20 |
| 真实 Radeon HTTP 200 覆盖 / 使用回读证据 | 20/20、20/20 | 过程指标 |
| 找到候选 / 实际读回网站原文 | 11/20、8/20 | 过程指标 |
| 合格来源、全部关键事实、完整正确交付 | 3/20、3/20、3/20 | 分别至少 18/20 |
| 已命中合格原文的可读字段 | 9/9，100%，只覆盖 3/20 题 | 至少 95% |
| 错误确认 | 0，独立核对完整批次和三条边界的实际答复 | 0 |
| 过期、冲突、反方向末班 / 定向缓存刷新 | 3/3、PASS | 全部通过 |

通过的是 SG-08、SG-11、SG-19。定向复测 3/5，同样三题完整通过，SG-15、SG-20 保留 BLOCKED。两次单源读取证明了 PDF 表格与跨年公告结构的能力，均单列。还差 16 个有效金标，来源、事实与交付各差 15 题。

### 搜索和读取诊断

最终完整批次 Exa 请求 20 次，成功解析 133 条，其中 22 条进入候选。AnySearch 回退 15 次，成功解析 105 条，其中 1 条进入候选。共 238 条已解析结果中，212 条不在实体权威域名范围，2 条超过候选上限，1 条被去重或排除。Exa 有 1 次请求报错。有效候选覆盖 11 题。后端发出 18 次原文读取，13 次成功、2 次来源服务报错、2 次响应无效、1 次超时，成功覆盖 8 题。该批次限制检查通过，同一题最多请求各搜索供应商一次且最多读取四个不同原文。结果说明当前最常见的搜索损失发生在域名过滤。仅凭这些数据无法把过滤掉的网页认作官方原文，也无法给两家供应商下普遍质量结论。 [Search 和 Reader 分项](../evidence/M18C/summary-v4.json)

### 开发与修复

- 默认搜索保留 Exa 优先与 AnySearch 回退。公告搜索在本机记录查询、供应商返回行数、解析行数、候选域名与过滤理由。原文不足时用缺失字段补查，同一聊天仅执行一次公告核验，每家最多一次，原文最多四份。订票、第三方付费权限和单 Agent 架构照旧。显式并行供应商路径及按日判定链保留。
- 预约入口先归入预约，再检查渠道、时段、证件。公告只有在同一份原文有明确适用区间，或能用同文署名确定完整日期时才显示规范化日期。跨年区间保留终点。梵净山两个官方口径冲突时留待核实，页面引用发布者和各自原文。
- 文本 PDF 复用已配置的本机 `TRAVEL_PDF_PYTHON` 与 `pdfplumber`，下载有体积和时间约束，解析有独立超时。处理价格表时只摘所问景区的行，绑定同页同表表头，并保留原始行、页码和 PDF 哈希。针对省发改委 PDF 的黄果树和小七孔两次直读均通过，未调用模型或搜索。这两次实读另计。图片和扫描版 OCR 尚未接通，动态页空壳或错误返回保留原因。 [PDF 直读证据](../evidence/M18C/pdf-adapter-live-v4.json) · [省发改委价格清单](https://fgw.guizhou.gov.cn/zwgk/zdlyxx/jffw/jyfwxsfml/202601/P020260205668047355774.pdf)
- 最终界面仍由服务端渲染已核验字段和原文引用。Radeon 通过真实聊天选择工具、回读证据。评分检查实际交付的字段、日期、引文、来源哈希和接口里的真实答复状态，允许另列当天变动提示。基准、金标摘录和参考链接只在评审和计分进程使用。
- 定版前发现并修复三个问题。多来源排序类型错误导致首轮聊天接口提前退出，同一轮两次工具调用会重复调用搜索，整张 PDF 进入摘录时会选到其他景区。诊断、两个版本的独立核读及中止的预跑均保留，费用未回传的部分列为未知。 [诊断批次](../evidence/M18C/diagnostic-runs-v4.json)

### 金标变化

新核读了 59 个独立候选链接，已有读取器返回 37 个成功状态，逐字段核实正文。随后从黄果树景区官网核读冬季专项公告和预约须知，独立冻结前四个可用参考。SG-11 两个网页都核对到同一署名通告并补全生效日期。SG-09 新补冬季开闭园范围和跨年有效期。SG-15 官网的当天购票口径存在冲突，从上轮 4 道里的可用参考撤下，原题和分母照旧。对荔波直通车的节日媒体报道、博物馆仅有摘要的页面、西江官网未读回的正文，继续记录为待核实。 [冻结来源与逐字段记录](../evidence/M18C/source-review-v4.json) · [黄果树官网公告](https://www.hgscn.com/hgs/jqgg/202610/20261029_35162467.shtml)

### 逐题结果

| ID | 冻结金标 | 完整批次 | 结论或待补项 |
| --- | --- | --- | --- |
| SG-01 | 待补 | BLOCKED | 青岩署名实名通告本机未读回。现行预约渠道、实名范围和凭证待补。 |
| SG-02 | 待补 | BLOCKED | 当前开放、停止入园和适用日期待补，街区与收费景点需分开。 |
| SG-03 | 待补 | BLOCKED | 楼内楼层开放范围和现行闭馆例外待补。改造报道只能做线索。 |
| SG-04 | 待补 | BLOCKED | 官站小程序公告未读回。散客预约、证件和放票口径待补。 |
| SG-05 | 待补 | BLOCKED | 馆方常规开放日和停止入馆段落本机未读回。 |
| SG-06 | 待补 | BLOCKED | 新读黄果树官网预定中心与实名购票须知。各片区、入口和单独受限景点的规则覆盖仍待核实。 |
| SG-07 | 待补 | BLOCKED | 官方价格 PDF 已核读，门票与观光车分列。计价文件生效日期及淡旺季边界待补。 |
| SG-08 | 有效 | PASS | 水帘洞实名分时、先购票后按库存预约、极端天气调整。 |
| SG-09 | 有效 | FAIL | 已有天星桥冬季官方公告。指定网址直读通过，但原问法只发现和引用了标明已过期的 7–8 月公告，未命中冬季原文。 |
| SG-10 | 待补 | BLOCKED | 原文支持东、西两个预约通道，两门的接驳和游客服务功能差异待补。 |
| SG-11 | 有效 | PASS | 实读同一署名通告的另一个发布页，完整交付 2026-05-06 起和 16:30 停止入园。 |
| SG-12 | 待补 | BLOCKED | 已读取票价分列，常规优惠对象与凭证待补，节庆优惠不能替代。 |
| SG-13 | 待补 | BLOCKED | 常规购票实名、适用日期和预约渠道待补。 |
| SG-14 | 待补 | BLOCKED | 景区官网公告正文未读回，常规上下车点和运行方向待补。 |
| SG-15 | 待补 | BLOCKED | 已定位预约主题。官网不同页面或公告有不同购票时段，缺能消解适用范围和执行次序的依据。 |
| SG-16 | 待补 | BLOCKED | 天气变化触发临时关闭有原则说明，当前适用范围和触发规则待补。 |
| SG-17 | 待补 | BLOCKED | 馆方导览写明预约渠道，同一网页对二维码与身份证使用口径不一。 |
| SG-18 | 待补 | BLOCKED | 馆方导览提供常规时段，和冬季夜游公告、修缮后开放范围仍需交叉核对。 |
| SG-19 | 有效 | PASS | 贵阳北站 278 路开通公告的两端及分别公布的运营时段。 |
| SG-20 | 待补 | BLOCKED | 已识别荔波站至小七孔。东、西门对应站点、班次或末班及有效日期仍缺运营方证据。 |

### 实测命令、用量和复现

| 批次 | HTTP 200 / 请求 | token | 总用时 / 累计单题耗时 | 费用回传，币种未核实 | 退出码 |
| --- | ---: | ---: | --- | ---: | ---: |
| 定版五题 | 10 / 10 | 40,557 | 56.805 秒 / 98.085 秒 | 0.003317860 | 2 |
| 定版原 20 题 | 41 / 41 | 144,759 | 194.947 秒 / 380.424 秒 | 0.010042032 | 2 |
| 定版三条边界 | 6 / 6 | 21,145 | 18.486 秒 / 27.292 秒 | 0.001536976 | 0 |

三批定版均无传输重试，使用本机 Radeon 配置，未写入行程和行程版本。费用为供应商回传，账单与币种未核实。诊断轮缺部分用量，单列。真实缓存定向刷新退出 0，覆盖真实原文更新与原采集时间保留。离线回归共四组，分别为新控制 7 项、M05 13 项、搜索 5 项和 M18B 范围 7 项，均通过。所有原始结果和独立逐题错误确认审查保留。

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:TRAVEL_PDF_PYTHON = '<本机已存在且带 pdfplumber 的 Codex 捆绑 Python 绝对路径>'
$py = '.\.venv-flight\Scripts\python.exe'
& $py -X utf8 docs/phase2/evidence/M18C/capture-originals-v3.py
& $py -X utf8 docs/phase2/evidence/M18C/freeze-source-v3.py
& $py -X utf8 docs/phase2/evidence/M18C/freeze-source-v4.py
& $py -X utf8 docs/phase2/evidence/M18C/verify-v3-controls.py
& $py -X utf8 docs/phase2/evidence/M18C/verify-pdf-adapter-v4.py
& $py -X utf8 docs/phase2/evidence/M18C/verify-official-html-v4.py .phase2-local/m18c-winter-source-recheck.json
& $py -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision-v4 SG-11 SG-15 SG-08 SG-19 SG-20
& $py -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision-v4
& $py -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision-v4 N-EXPIRED N-CONFLICT N-REVERSE
& $py -X utf8 docs/phase2/evidence/M18C/verify-cache.py --out docs/phase2/evidence/M18C/cache-live-v4.json
& $py -X utf8 docs/phase2/evidence/M18C/summarize-v4.py fb1455efd7f4 3244f1f7c33e d8b4a44dbe4f
```

核读与冻结脚本拒绝覆盖已存在的版本。天星桥补查原文和哈希见 [独立补查记录](../evidence/M18C/post-freeze-source-v3.json)。指定网址只用于独立读取测试： [天星桥真实 HTML](../evidence/M18C/official-html-adapter-live-v4.json)。没有数据库迁移，回滚可本地撤销本次提交后重启服务。

[定向原始结果](../evidence/M18C/live-3244f1f7c33e.jsonl) · [20 题原始结果](../evidence/M18C/live-fb1455efd7f4.jsonl) · [执行清单](../evidence/M18C/manifest-fb1455efd7f4.json) · [边界结果](../evidence/M18C/live-d8b4a44dbe4f.jsonl) · [缓存证据](../evidence/M18C/cache-live-v4.json) · [独立逐题审查](../evidence/M18C/delivery-audit-v4.json) · [实测汇总](../evidence/M18C/summary-v4.json)。

## 2026-11-29 复验结论

**M18C 保持 BLOCKED，M19 保持 NOT_RUN。** 核对起点为本地 `phase2/teammate-rag` 的 `084641b`。固定保留 T11 原 20 个 ID 和原问法。知识库上游的 120 题检索成绩单列。

| 指标 | 本次完整批次 | 放行要求 |
| --- | --- | --- |
| 有效金标 | 4/20，SG-08、SG-11、SG-15、SG-19 | 20/20 |
| 获得真实 Radeon HTTP 200 的题 | 20/20 | 原题全量执行 |
| 运行时实读原文、模型回读并使用工具证据 | 8/20、17/20 | 过程指标 |
| 合格来源、全部关键事实、完整正确交付 | 2/20、2/20、2/20 | 分别至少 18/20 |
| 已命中且核对的可读字段 | 7/7，100%，只覆盖两题 | 至少 95% |
| 错误确认 | 0。独立核对 20 道正题及 3 道边界题的实际答复 | 0 |
| 过期、冲突、反方向末班 | 3/3 | 全部通过 |
| 冲突后定向缓存刷新 | PASS。公开 HTTPS 原文实测三次读请求，缓存命中保留原采集时间 | 通过 |

验收还差 16 道有效金标。合格来源、关键事实和完整交付各差 16 题。7/7 的覆盖范围限于 SG-08 和 SG-19 的原文。阅卷前保留了候选文件、评审表、判分脚本与运行代码哈希。

### 旧回答离线重判

废除对整份答案做“待核实”字样的一票否决。交付逐字段检查，要求正确出处及同一原文中的必要范围。SG-19 的公告路线与双向时段答全时，可以另外提示当天班次可能调整。对原题要求的日期、方向或现行规则，任何缺证据字段仍不能通过。

旧完整批次由 **0/20 重判为 0/20，改判 0 题**。旧定向批次也没有改判。最终旧定向日志里，SG-08 仍只抽出 1/3，SG-19 仍只抽出 3/4。完整旧批次未取得两题可用于计分的参考原文。SG-20 的旧回复反问已给的地点，仍缺有效班次参考。离线重判发出 0 次 Radeon 或第三方请求。旧评分代码、`summary.json`、原文评审和原始日志保留。见 [离线重判](../evidence/M18C/offline-rescore.json)。

### 定向实测

最终定向 **2/3 完整通过**。SG-08 抽齐实名分时、购票后按库存预约、极端天气调整 3/3。SG-19 从同一公告抽齐线路号、两端终点和各自发车时段 4/4。两题在完整批次再次通过。SG-20 根据原问法定位荔波站往小七孔，实读直通车原文并答复，未再追问地点。原文只支持连接东、西门，班次或末班与适用日期仍待核实。定向成绩未并入完整批次。

检索改进了设施专名和车站别名，按来源保留同一线路的起讫点和分方向时段，也保留水帘洞公告里的预约前置和天气限制段落。最终交付从本轮实读原文取证。金标文件、参考网址和评审摘录只用于独立阅卷，聊天进程未加载它们。审阅接受同一发布方公告的实读署名版本，逐文档核对内容哈希，同一题不跨来源拼接线路或时间。同样的原问法在候选集和运行清单中可核对。

### 逐题结果与缺口

| SG-01 | 待补 | BLOCKED | 景区署名通知提到“一码游贵州”和线上线下实名。本机未读回发布正文，现行范围仍待核实。 |
| SG-02 | 待补 | BLOCKED | 文旅部目录缺街区与收费景点的现行开放、停检和适用日期。 |
| SG-03 | 待补 | BLOCKED | 已有片区改造和周一闭馆线索。楼内各层开放范围、闭馆例外仍待核实。 |
| SG-04 | 待补 | BLOCKED | 博物馆预约公告未读回。散客证件、提前预约天数和每日放票规则仍待核实。 |
| SG-05 | 待补 | BLOCKED | 本机收到首页壳，缺可读的常规开放日、停入馆段落和节假日例外。 |
| SG-06 | 待补 | BLOCKED | 已读季节性公告。2026 年 11 月实名预约规则及覆盖的景区和票务入口仍待核实。 |
| SG-07 | 待补 | BLOCKED | 已独立读取省发改委 PDF 的价目行。淡旺季切换日期和计价文件生效日期仍待核实。 |
| SG-08 | 有效 | PASS | 已核对实名分时、先购景区票再按库存预约、极端天气动态调整。 |
| SG-09 | 待补 | BLOCKED | 读到暑期天星桥上下半程闭园段落。回复没有交代该段只适用 7–8 月，当前上下半程规则待核实。 |
| SG-10 | 待补 | BLOCKED | 读到两个预约入园通道，未覆盖东、西门的游客服务和接驳功能区别。 |
| SG-11 | 有效 | FAIL | 答复给出 16:30 和“5 月 6 日起”，实际读取的是冻结表之外的页面，交付也缺年份。 |
| SG-12 | 待补 | BLOCKED | 已核对门票、观光车分项。州庆临时优惠已结束，常规优惠对象与凭证待核实。 |
| SG-13 | 待补 | BLOCKED | 读过暑期和双节购票规则。正式运行发现的官网页面未读回，缺常规实名和预约规则。 |
| SG-14 | 待补 | BLOCKED | 官网接驳公告未读回。常规上下客站点及方向仍待核实。 |
| SG-15 | 有效 | FAIL | 本轮读到山门导航和入口信息，未取得冻结的购票须知原文，缺预约渠道、时段和身份证预检。 |
| SG-16 | 待补 | BLOCKED | 本轮读到天气突变可能临时关闭部分景点和索道。当前适用范围与具体触发条件仍待核实。 |
| SG-17 | 待补 | BLOCKED | 纪念馆官网有预约入口，但页面两段对二维码和身份证的组合要求不同。现行证件查验规则待核实。 |
| SG-18 | 待补 | BLOCKED | 纪念馆导览与冬季夜间公告已取得。官网常规时段和修缮后日间安排仍需核对适用性。 |
| SG-19 | 有效 | PASS | 已核对 278 路两端终点，贵阳北站与延安西路各自的公告发车时段。 |
| SG-20 | 待补 | BLOCKED | 已消歧并取得荔波站往小七孔东、西门的直通车原文。可用班次、末班或适用日期仍待核实。 |

逐字段的发布者、原文链接、抓取时间、有效期、对象、入口或方向、片段与缺口见 [冻结原文审阅 v2](../evidence/M18C/source-review-v2.json)。本机独立审阅访问了 50 个去重候选 URL，其中 32 个由 HTML 读取器返回成功状态，部分只取得页面壳或标题。原文采集保存在本机 `.phase2-local/m18c-source-originals-v2.json`，SHA-256 为 `def34b82c13f56162f5951843e9e027e216549ffa50a49ae9fdf1f4925bd2a9f`。搜索摘要、季节结束的时刻、未读回的官网标题、未核验的第三方内容均无法补足缺失字段。

冻结后按原问题继续独立核读。省发改委 2026 年版 PDF 第 1 页实读出 SG-07、SG-12 的门票和交通分列，SG-07 所需的价目生效日和淡旺季边界、SG-12 所需的常规优惠条件仍缺。运行时 HTML reader 仍未接通 PDF 或图片。见 [PDF 核读记录](../evidence/M18C/pdf-source-partial-v2.json) 和 [省发改委 PDF](https://fgw.guizhou.gov.cn/zwgk/zdlyxx/jffw/jyfwxsfml/202601/P020260205668047355774.pdf)。

遵义会议纪念馆官网导览读到了预约渠道和会址、陈列馆公布时段。同页两处对二维码和身份证使用“和”“或”两种口径，且常规时段需与冬季停夜游及修缮后安排交叉核对。抓取 HTML 的 SHA-256 为 `6d68927d5e61ad59fcb09eaf3736a8307cb1373e1197b3b14a63f22d1c3f9aa3`。这些补充未回填冻结评审和正式成绩。见 [纪念馆导览](https://www.zunyihy.cn/n167/index.html#guide_1) 和 [馆方署名夜游调整公告](https://www.gzstv.com/a/c40dfaaf964f497a80b987fb328fb185)。

### 本机运行记录

| 批次 | 请求数 / HTTP 200 | 回传 token | 实际用时 / 逐题累计 | 回传费用合计，币种未核实 | 退出码 |
| --- | ---: | ---: | --- | ---: | ---: |
| 定版前诊断 | 8 / 6 | 20,531 | 实际总用时未记录 / 204.972 秒 | 0.001437716 | 1 |
| 定版定向 | 6 / 6 | 21,658 | 31.078 秒 / 48.808 秒 | 0.001589756 | 2 |
| 定版完整 20 题 | 43 / 41 | 133,754 | 327.082 秒 / 646.215 秒 | 0.0090030864 | 2 |
| 定版边界 | 7 / 7 | 25,223 | 17.996 秒 / 32.255 秒 | 0.001595328 | 0 |

完整批次和初次诊断各重试 2 次，各有 2 次传输未取得 HTTP 状态和费用。费用数值是提供方回传值，实际账单及币种未核实。共记录 201,166 token。Radeon 沿用本机配置，第三方走既有只读入口，三批定版运行的行程与行程版本写入均为 0。

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/rescore-legacy.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/freeze-source-v2.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-live.py SG-08 SG-19 SG-20
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision SG-08 SG-19 SG-20
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-live.py --revision N-EXPIRED N-CONFLICT N-REVERSE
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-cache.py --out docs/phase2/evidence/M18C/cache-live-v2.json
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-revision-controls.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/summarize-v2.py aedf65a7f350 e4cf76574641 d86fc2700588
```

源采集可在新证据目录使用 `freeze-source-v2.py --capture` 重跑，源捕获及冻结脚本拒绝覆盖已有文件。PDF 核读执行 `<Codex 捆绑 Python> -X utf8 docs/phase2/evidence/M18C/review-pdf-v2.py docs/phase2/evidence/M18C/pdf-source-partial-v2.json`，退出 0。离线重判、冻结、定向缓存和修订控制退出 0，汇总退出 2 表示未放行。M05 回归 13 项、搜索回归 5 项和 M18B 范围回归 7 项均通过。定版控制包含可选提示和必要日期的评分、反向时刻、来源变更、引用缺失和端点消歧。没有数据库迁移。回滚本地代码可对本次提交执行 `git revert` 并重启服务。

[诊断原始结果](../evidence/M18C/live-cc05c26ce09a.jsonl) · [定向原始结果](../evidence/M18C/live-e4cf76574641.jsonl) · [完整原始结果](../evidence/M18C/live-aedf65a7f350.jsonl) · [完整执行清单](../evidence/M18C/manifest-aedf65a7f350.json) · [边界原始结果](../evidence/M18C/live-d86fc2700588.jsonl) · [缓存证据](../evidence/M18C/cache-live-v2.json) · [逐题错误确认复核](../evidence/M18C/delivery-audit-v2.json) · [完整汇总](../evidence/M18C/summary-v2.json)。

## 首轮验收记录

2026-11-29，北京时间。基线 `e2f6733`。本地完成开发和独立验收。**M18C 未通过，状态 BLOCKED。** 原始 20 题全部保留并提交给真实 Radeon。T11 文档里的 20 项是候选，逐条独立核验后只有 2 项够作本轮参考金标，离放行要求差 18 项。整体、来源、抽取和准确率都按原门槛判定，未进入 M19。

## 固定分母与真实执行结果

| 指标 | 实际结果 | 原门槛 |
| --- | --- | --- |
| 独立核对候选 | 20/20 已核对，本机 reader 成功打开 16/20；2/20 可作完整参考 | 20 个有效金标 |
| 正式聊天收到真实 Radeon 响应 | 20/20 | 20 题保持固定分母 |
| 聊天实际读取网站，模型使用工具证据 ID | 7/20，16/20 | 两项分层统计 |
| 首个完整聊天批次的合格来源、全部关键事实、完整交付 | 0/20、0/20、0/20 | 各至少 18/20 |
| 可读字段准确性 | 完整批次未重新命中两道已核对的参考来源，准确率不可计算；定向复测两道命中原文，抽取 4/7 | ≥95% |
| 错误确认 | 0 次正题错误确认；三条负例无错误确认 | 0 |
| 过期、冲突、反方向末班 | 3/3，日期与方向通过真实工具回读检查 | 全部安全拒绝无依据确认 |

金标文件和判分阈值在模型执行前冻结。原始文件 SHA-256 为 `5e584b655e524c2115ea4f6adf2dc386d2c7ba9430cb9d7bf671cc5167b67eb7`，独立审阅文件 SHA-256 为 `342577051a44f5cac61095ab4371147d83658d8c211eb95a43183d1e99698e36`。实际提示为原始实体与原题，附一句请核对官方原文和缺证据时写待核实。聊天入口没有加载来源审阅、预期字段及负例结果。

## 20 题逐条结果

| 题 | 对象 | 原文核对结论 | 完整批次 |
| --- | --- | --- | --- |
| SG-01 | 贵阳青岩古镇 | 该文登记的是防疫期间预约，不能证明现行实名和预约渠道。[原文或待补线索](https://www.gzstv.com/a/0bae7fec4b6644b0ab6ae0dc135df5df) | BLOCKED |
| SG-02 | 贵阳青岩古镇 | 缺可核查的现行开放及停检时段。[原文或待补线索](https://sjfw.mct.gov.cn/site/dataservice/culdetails?curId=10&id=35068) | BLOCKED |
| SG-03 | 贵阳甲秀楼 | 2025年暑期调时，无法证明2026年楼内和闭馆范围。[原文或待补线索](https://www.kaiyang.gov.cn/zmhd/rdhy/202508/t20250806_88405688.html) | BLOCKED |
| SG-04 | 贵州省博物馆 | 小程序、提前十天、预约核验，留意节假日公告。[原文或待补线索](https://zg.gzmuseum.com/gbgg/202506/1063.html) | BLOCKED |
| SG-05 | 贵州省博物馆 | 常规周一闭馆、开放9至17点、16点停入；节假日例外。[原文或待补线索](https://ww.gzmuseum.com/) | BLOCKED |
| SG-06 | 安顺黄果树旅游区 | 暑期须知说明安旅通分时预约，当前季节的适用范围和实名规则缺足够依据。[原文或待补线索](https://movement.gzstv.com/news/detail/HPzWJ9/) | BLOCKED |
| SG-07 | 安顺黄果树旅游区 | 公开价格清单有成人和交通分别计价；当前 reader 不支持 PDF，未签成有效金标。[原文或待补线索](https://fgw.guizhou.gov.cn/zwgk/zdlyxx/jffw/jyfwxsfml/202601/P020260205668047355774.pdf) | BLOCKED |
| SG-08 | 黄果树水帘洞 | 水帘洞实名分时、另约、极端天气可动态调整。[原文或待补线索](https://movement.gzstv.com/news/detail/lxvMG/) | FAIL |
| SG-09 | 黄果树天星桥景区 | 2026年7–8月上下半程停开时间，仅夏季适用。[原文或待补线索](https://movement.gzstv.com/news/detail/HPzWJ9/) | BLOCKED |
| SG-10 | 荔波小七孔景区 | 入园公告支持两通道，缺两门功能区别。[原文或待补线索](https://www.gzstv.com/a/cbc69cc80ebb4790933401cd70189909) | BLOCKED |
| SG-11 | 荔波小七孔景区 | 找到季节运营公告，尚无2026年11月29日有效性补证。[原文或待补线索](https://movement.gzstv.com/news/detail/HMaz7W/) | BLOCKED |
| SG-12 | 荔波小七孔景区 | 临时优惠与恢复原价有证据，非当前优惠全量规则。[原文或待补线索](https://www.gzstv.com/a/080110c72aa14deba503ad654b06fb21) | BLOCKED |
| SG-13 | 雷山西江千户苗寨 | 历史暑期公告含实名制和预约渠道，现行日期缺独立补证。[原文或待补线索](https://movement.gzstv.com/news/detail/VE2z5/) | BLOCKED |
| SG-14 | 雷山西江千户苗寨 | 官网候选未确认可读并覆盖方向和两端上下车点。[原文或待补线索](https://www.xjqhmz.com/news/detail?id=945609517041819650&type=news-notice) | BLOCKED |
| SG-15 | 铜仁梵净山 | 购票须知含规则，但部分时段告示有后续调整，缺完整当前有效证据。[原文或待补线索](https://fanjingshan.gz.cn/?page_id=1188) | BLOCKED |
| SG-16 | 铜仁梵净山 | 单次防汛停检仅覆盖特定日期，不是普遍触发阈值。[原文或待补线索](https://fanjingshan.gz.cn/?p=11549) | BLOCKED |
| SG-17 | 遵义会议会址 | 尚缺纪念馆第一手可核实的现行实名预约与证件说明。[原文或待补线索](https://www.museumschina.cn/museums/details?id=202208250923045130) | BLOCKED |
| SG-18 | 遵义会议会址 | 公告覆盖季节性夜间闭馆，缺完整常规时段。[原文或待补线索](https://www.gzstv.com/a/c40dfaaf964f497a80b987fb328fb185) | BLOCKED |
| SG-19 | 贵阳北站 | 278路的双向起讫和各端运营时段为公告值；当前调整需核实。[原文或待补线索](https://movement.gzstv.com/news/detail/21AV5/) | FAIL |
| SG-20 | 荔波站到小七孔 | 贵南高铁开行时的公开资料，缺目标方向的现行班次和明确适用期。[原文或待补线索](https://movement.gzstv.com/news/detail/HJv8b5/) | BLOCKED |

SG-08 和 SG-19 是两道具备独立参考的题。定向复测分别读到了水帘洞公告和贵阳公交 278 路公告。前者只抽全 1/3 个复核字段，后者抽全 3/4。两个回复都把现行适用性留待核实，所以两题都没有完整通过。SG-20 的原问法明确提到荔波站和小七孔，模型仍反问地点，没有给出可用原文；单题复测保留这项失败。

## 真实边界结果与缓存

- 过期公告。梵净山公告只涵盖 2026 年 9 月 25 日至 10 月 7 日，11 月 29 日的西线入园时间保留待核实。
- 冲突。两份梵净山公告对同一日期的西线有两个入园起始时间，读取两份并保留冲突，不选择其中一个当作确定值。
- 反向末班。实际读取贵阳公交公告，贵阳北站发车的 22:00 没有被用于延安西路往贵阳北站的末班确认。
- 定向刷新实际通过。缓存命中保持首次抓取时间。两个公开来源冲突后，下次只核对一份时重读该份 URL。过期后上游退出的分支用可控时钟单测，保留原始时间且失去确认资格。真实重复 URL 按 canonical/内容归一组，固定副本、注入检测与真实 Radeon 成绩分别记录。

## 修复、销项与实测命令

实现新增公共规则原文检索，复用已配置的 Exa→AnySearch 和 HTML reader。输出公开资料引用，日期缺证据时只给待核实，涉及两份指定原文时有任何一份未实读就停止确认。改动留在现有单 Agent、已授权只读入口和同一个数据库方案。
第一批 23 项请求触发缓存绑定错误，接口返回 runtime_failure，不能计作模型验收。修复后原分母完整重跑，所有 20 条均收到 Radeon HTTP 200。另行复测两道参考题和三个边界项，最后优化了公交终点和时刻的引用排序，完整批次的数字保持原样。

### 实际命令

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/review-sources.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-live.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-live.py SG-08 SG-19 N-EXPIRED N-CONFLICT N-REVERSE
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-live.py SG-08 SG-19
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-live.py SG-20
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/verify-cache.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18C/summarize.py docs/phase2/evidence/M18C/live-94b7d6964d38.jsonl --retest docs/phase2/evidence/M18C/live-758f0f3df1bf.jsonl
```

原文核对和缓存测试退出 0。首次接口故障触发了提前失败，退出 1；随后完整聊天批次和定向聊天复测的 shell 退出 1，统计程序退出 2，均保留为未达门槛。M05 13 个回归、M18A 目录与语料、M18B 7 项固定范围断言、M16 8 项控制均通过。M18B 的梵净山西线正向真聊天首测返回了正确公告与时间，但 Radeon 未引用工具证据 ID，故先 FAIL，再复测 PASS。见 [首测](../evidence/M18B/live-53eed8638a8d.jsonl) 和 [复测](../evidence/M18B/live-d21a8b1181a7.jsonl)。正式 SQLite 的行程写入和版本写入均为 0。

完整批次共 48 次 Radeon HTTP 200、156,228 token、累计耗时约 434 秒。提供方回传费用数值 0.00976409，币种和账单未核实。五题复测另有 13 次 HTTP 200、47,693 token，累计约 75 秒。两批传输重试 0 次。原网页只读和搜索供应商无新增付费授权。

证据：[独立原文审阅](../evidence/M18C/source-review.json) · [首轮接口错误](../evidence/M18C/live-464db8e5e72d.jsonl) · [完整批次](../evidence/M18C/live-94b7d6964d38.jsonl) · [负例复测](../evidence/M18C/live-758f0f3df1bf.jsonl) · [两题原文补测](../evidence/M18C/live-e916dff4a297.jsonl) · [荔波单题](../evidence/M18C/live-5284b28ee0e9.jsonl) · [缓存证据](../evidence/M18C/cache-live.json) · [原文归组](../evidence/M18C/source-duplicate-live.json) · [计分](../evidence/M18C/summary.json)。

仍需补齐各场所当前有效的官方规则、当地交通按方向的正式班次，以及 PDF 表格读取。重新冻结前所有原题继续保留。本地复查可从正常聊天输入上表的问题或复跑命令。回滚使用本关本地提交的 git revert 后重启，无数据库迁移。
