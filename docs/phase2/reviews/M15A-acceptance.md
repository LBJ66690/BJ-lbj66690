# M15A Skill 注册独立验收

M15A 技术验收 PASS。码道以 Kimi-K3.1-Pro 新增 16 个 Skill 实体、32 份输入输出 schema、清单和注册器，接入 doctor。调用形式为 codearts run --pure --auto --model huaweicloud-maas/kimi-k3.1-pro --format json。第一次与修复轮均退出 0，分别耗时 1375232 和 256322 毫秒。用量及各工具状态见 evidence/M15A 的 worker 证据，账单未核对。

15-01 实际加载全部 16 个实体、正文及角色对应的 32 份 schema，并用独立 validator 核对 schema 格式。复核 16 项的到期关卡与 00D 对应。当前 16 项均为 pending/unbound，禁止返回假 handler 结果。注册通过只表示可发现，业务调用及 MCP 未开始。

独立隔离测试拒绝重复 ID、缺说明文档、路径逃逸、无入口、测试夹具冒充生产入口及不存在模块。真实从临时清单树删除引用文件后，doctor 给出 skills.referenced_file_missing。首轮仅验证入口语法，审计发现不存在的生产入口可能被误登记，码道补了项目内 AST 检查并复测通过，检查过程不导入业务模块。

运行命令与结果在 evidence/M15A/verify-registry.py、verification.json 和 doctor.json。实际使用 .venv-flight 的 python -B 执行验证脚本，退出 0。python -B -m scripts.phase2.doctor 退出 0，注册数 16、绑定数 0、phase2_complete=false。本关产品模型和供应商调用均为 0。回滚切回 phase2/m14c，原数据库和用户配置不参与本次变更。
