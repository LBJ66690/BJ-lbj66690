---
id: S9
name: 旅行路书
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M22
allowed_capabilities: [trip.read, guidebook.preview, guidebook.export, evidence.read]
output_kinds: [guidebook_preview, guidebook_file]
---

# S9 旅行路书

## 用途与触发

根据明确的已保存行程版本生成路书预览、HTML 或 PDF，用于“打开路书”“下载 PDF”“打印这次行程”。

## 不适用

不绕过账号和行程归属，不把未确认草案冒充正式版本，不在导出失败后声称已生成文件，不自动对外发布。

## 输入

输入必须符合 `skills/schemas/S9.input.json`。必须提供服务端验证后的 `trip_ref`；格式为 preview、html 或 pdf，标题与是否附来源可选。文件访问权限由服务端另行判断，不能由模型输入声明。

## 执行契约

读取指定版本及其证据，保留每日安排、事实状态和待核实项。HTML 与 PDF 使用同一内容来源；PDF 依赖可用浏览器和可写目录。失败时保留可用的 HTML 或打印入口，不虚构下载引用。

当前无生产 `handler`，状态为 `pending/unbound`。`travel_guidebook.py` 和 `travel_state.py` 可复用；新对话版本绑定、重启下载权限和正式文件结果消费待 M22 接线。

## 输出

输出必须符合 `skills/schemas/S9.output.json`，包括状态、格式、可选 HTML、文件元数据、下载引用、证据和错误。`size_bytes` 只有真实生成后填写，PDF 字节不直接嵌入 JSON。

## 缺项与失败

存在多个行程版本时只问选择哪一个。行程不存在、无权访问和浏览器失败分别报告；导出失败不影响原行程版本。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 导出组件、版本和权限缺口登记 | NOT_RUN |
| S9-M22-positive-1/2/3 | 三种自然表达预览、下载并消费真实文件结果 | NOT_RUN |
| S9-M22-boundary | 无权版本、浏览器失败、重启后下载权限 | NOT_RUN |

本关只登记契约，不把既有导出能力或手册结果写成本 Skill 的实测 PASS。
