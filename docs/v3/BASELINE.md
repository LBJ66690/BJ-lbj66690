# V3 基线

| 项目 | 核对结果 |
| --- | --- |
| V2 本地目录 | `C:/Users/谭友俊/Desktop/ict/agent-v2`，分支 `v2` |
| V3 目标目录 | `C:/Users/谭友俊/Desktop/ict/BJ-lbj66690-v3`，分支 `v3` |
| V2 远端与本地 HEAD | `7595df8409723cfe7f1ce194d84d4ad9c2a2c428` |
| V2 真实浏览器测试 HEAD | `f318e311e69f1b0ee38cfb690a9957414a13a2b3` |
| 短消息离线证据 HEAD | `ffc3ceeeb1ebef5b6f5587d7131c970760b2fe7f` |
| V2 真实浏览器运行时的 SHA-256 | `e9a7a0ef18c26c934242a055f3fb6afae7e4be257da93dc29de883626b856dfe`，当前 V2 本地运行时逐字节匹配 |
| 当前 V2 本地定向测试文件 SHA-256 | `5a2052a1abc0339604c5bbb51016be881475fecbd423efa9dbf444939f32026b` |
| 两个文件的 Git 补丁 SHA-256 | `1e03b0f35db84811686d493dfd5ab779e749755e7283310b140b654d809b674d`，与短消息归档一致，三个基准提交生成同一补丁 |

从真实浏览器测试 HEAD 到远端 V2 基线仅增加公开报告和脱敏结果归档。与远端基线相比，本地补丁修改 `backend/agent/runtime.py` 和 `tests/travel_agent/test_v2_memory_chat.py`，共新增 19 行、删除 3 行。运行时让自动工具模式在首轮上下文超限时也进入已有的工具收缩流程，首轮保留草案入口。回归用 24,000 token 窗口和注入模型验证问候只发出一次模型请求。归档记载 19 项离线测试通过。

V3-00 独立检出远端代码，首个提交只含文档。V3-01 移植这两处已核对的补丁并重跑定向测试。V3-02 更换初始工具暴露规则时保留首轮问候的行为断言。额外未跟踪目录和本机私有 Playwright 文件留在现有 V2 工作区。

- [V2 真实浏览器报告](../v2/evidence/playwright-real-experience-20261205/README.md)
- [V2 短消息上下文证据](../v2/evidence/short-message-context/README.md)
