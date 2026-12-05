# V3 开发进度

## V3-00 独立目录和基线

基准 HEAD 为 `7595df8409723cfe7f1ce194d84d4ad9c2a2c428`。在 `C:/Users/谭友俊/Desktop/ict/BJ-lbj66690-v3` 使用 `v3`。初始化内容为 `docs/v3/`，此阶段无业务函数改动。

进入 V3 前，用 `git ls-remote origin refs/heads/v2 refs/heads/v3` 核对远端，用 `git diff --no-ext-diff HEAD -- backend/agent/runtime.py tests/travel_agent/test_v2_memory_chat.py` 的字节流计算已归档补丁的 SHA-256，并用 `Get-FileHash -Algorithm SHA256` 验证本地运行时与真实浏览器报告一致。核对退出码均为 0。详见 [基线](BASELINE.md)。

离线产品测试 NOT_RUN，真实浏览器四组 NOT_RUN。ModelArts、真实供应商与正式行程写入增量均为 0。首个提交只包含 V3 文档与空模型账本。V3-01 将在独立目录应用补丁并复验。
