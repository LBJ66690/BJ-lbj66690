# M15B 真实 MCP 独立验收

M15B 技术验收 PASS。Windows 本机配置的 flights、travel-search、parallel-search 全部真实协商 MCP 2025-11-25。通过已安装 SDK 的分页读取实际 schema，本轮三个服务分别返回一页。码道 Kimi-K3.1-Pro 编写 backend/tools/registry.py。两次真实调用使用 codearts run --pure --auto --model huaweicloud-maas/kimi-k3.1-pro --format json，耗时 302050 和 369488 毫秒，均退出 0。首版误用了 SDK 的线协议字段名和旧 HTTP 客户端，独立审计后交回码道修正，耗时、token 和原始事件摘要随证据记录。

| 服务与工具 | 业务实测 |
| --- | --- |
| flights resolve_airports | PASS，贵阳 KWE 返回正确的单条机场匹配。 |
| flights search_flights | PASS，上海到贵阳返回两个航班。另一出发日复测获得两个航班，cached=false，币种 CNY。 |
| travel-search search_travel_sources | PASS，返回两条含链接与摘要的贵阳参考线索。服务内部 Exa MCP 返回四条候选，命中两条。没有触发 AnySearch HTTP 备选。线索仍需后续原文核验。 |
| parallel-search web_search | PASS，返回 10 条搜索结果。 |
| parallel-search web_fetch | PASS，取得指定公开页面的原文摘录，命中贵阳相关内容。 |
| parallel-search send_feedback | SKIPPED，属于外部写入，运行器在本地拒绝，实际外部写入 0。 |

未配置本地入口的天气、12306、OSM、备用航班和景区卡片，以及配置开关关闭的高德打车、RollingGo 酒店，保持 NOT_RUN。AnySearch 为 HTTP 备选，未在本轮实跑。没有把没测的完整业务能力记为通过，也没有开通付费。外部费用状态未知。用户真实模型没有被调用，模型自然选择和消费留 M15C。

独立注入验证跨服务同名别名、64 字符约束、完整多页、重复游标、未授权拒绝、schema 形状验证、is_error、结构化与 JSON 文本解析。M15A 回归 16 个 Skill 和 32 份 schema 通过。无凭据的 .mcp.example.json 已实际发现同样五个只读工具。原配置不入 Git。

从项目根目录以 .venv-flight 的 Python 执行 discover-baseline.py、verify-mcp-contract.py 与 verify-mcp.py，均退出 0。航班用 verify-mcp.py --flight-only 做独立复测。原始工具声明、脱敏结果和带 hash 的能力清单均在 evidence/M15B。回滚可切回 phase2/m15a，不涉及数据库。
