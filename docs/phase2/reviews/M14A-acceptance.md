# M14A Radeon 基础对话独立验收

技术验收 PASS。华为码道用 Kimi-K3.1-Pro 在隔离副本新增 backend/providers/radeon.py。原一期行程意图适配器保留。Codex 独立注入超时、读取真实模型目录、执行真实对话。模型仍为用户既有 Radeon DeepSeek-V4-Flash，实际回复的 model 字段为 self-dploy/DeepSeek-V4-Flash。

| 断言 | 实测 |
| --- | --- |
| 模型身份与上下文 | GET /models 匹配请求模型，返回 context_length=1048576。该数字来自当前账号的服务目录，未执行百万 token 压测。 |
| 14-01 中文长答 | 新适配器真实返回 2865 字符，结束标记存在，finish_reason=stop，完成 token 高于旧 384 上限。 |
| 截断检测 | 相同长文输入将 max_tokens 调为 24，真实返回 finish_reason=length，适配器标记截断。 |
| 14-02 八轮上下文 | 同一消息历史连续八次真实请求，最后中文 JSON 正确回顾随机代号、出发城市、预算、返程与偏好。 |
| 元数据和超时 | 真实记录 request_id、actual_model、finish_reason 和 usage。独立故障注入六项通过，覆盖连接、响应头、首段 body、后续读、总期限和缺失字段 unknown。 |
| 历史回归 | M12 离线运行器 18/18，退出 0。 |

首次直接探针长答经历读超时和未满足独立长度断言。调整测试窗口与提示词后，直接探针得到完整长答和真实截断，八轮第 1 次遇到读超时。后续通过新适配器完整复测成功。保留全部直接探针失败记录，不能据此推断稳定性百分比。

最终适配器 11 次请求，服务返回 2,935 token，共约 59.74 秒。另有 3 批直接能力探针，11 次 HTTP 请求（其中 3 次为目录、8 次为模型请求），已知 2,541 token。失败而无 usage 的请求费用未知，账单未确认。码道研发调用另存 worker-initial.json。IF-007 仅完成基础能力部分，工具和流式留 M14B，IF-008/IF-009 的正式限流与取消链留 M14C。

官方参考。

- https://amd-aim.github.io/radeon-cloud-docs/api/chat-completions/
- https://amd-aim.github.io/radeon-cloud-docs/models/deepseek-v4-flash/

从桌面项目根目录复跑。

    $env:PYTHONPATH = (Get-Location).Path
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M14A\verify-radeon.py --adapter
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M14A\verify-timeouts.py

回滚可以移除新建的 M14A 适配器或切回 phase2/m13c，不影响一期入口及现有数据库。生产模式未冻结，M14B/C 保持 NOT_RUN。
