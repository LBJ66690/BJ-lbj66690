# M22C HTML 与 PDF 路书验收

日期：2026-11-30（Asia/Shanghai）
关卡：M22C HTML 与 PDF 路书
结论：**PASS**
证据批次：`docs/phase2/evidence/M22/m22bc-live-e89ccbf2c8.json`
PDF 报告：`docs/phase2/evidence/M22/m22c-e89ccbf2c8-pdf-pages/pdf-report.json`
代码：`backend/exports.py`、`backend/app.py`、`travel_guidebook.py`、`frontend/chat/chat.js`

## 1 范围

本关对**已保存的固定 revision** 生成 HTML 和 PDF 路书：两者使用同一个 `render_book(version)` 数据模型；PDF 走目标 Windows 的 Chrome `--headless=new --print-to-pdf` 路径；下载受登录和 owner 约束，服务重启后仍可下载；A/B 越权返回 404；PDF 失败时只提供同版本 HTML 并明确标记失败。

来源行程是真实 M20 草稿：真实 Radeon、3 天、`partial`、4 项待核实、真实 OSM/高德证据；确认保存后为 `r1`。

## 2 实现

| 需求 | 实现 |
| --- | --- |
| 固定 revision | `POST /api/v2/trips/{trip_id}/exports` 必须传 `revision` 与 `format`；`repository.version(db, owner, trip_id, revision)` 校验归属与版本 |
| HTML/PDF 同一模型 | [exports.py](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/backend/exports.py) 先 `render_book(version)` 生成 HTML；PDF 仅把同一 HTML 交给 Chrome 打印 |
| Windows 浏览器打印 | `ChromePdf`；`TRAVEL_M11_PDF_BROWSER` 优先，未配置时回退 `C:\Program Files\Google\Chrome\Application\chrome.exe` |
| 受控下载 | `GET /api/v2/exports/{artifact_id}`：登录 + owner + 30 分钟过期 + 32 位十六进制 ID；`inline`/`attachment` |
| 重启后下载 | 导出文件与元数据持久化在 `data_dir/exports/<id>.bin|json`，按过期时间清理 |
| 过期清理 | 创建/下载时清理过期文件；不存在的 ID、他人 ID、过期 ID 均 404 |
| 页面可读 | `render_book` 转义全部文本；来源链接只保留 https、拒绝 IP/localhost/.local/密码/敏感 query；`@page A4`、每天分页、来源页分页 |
| PDF 失败 | 捕获 `ExportError`，生成 `status=fallback_available`、`pdf_status=failed`、`reason`，HTML 仍可下载 |

对 `travel_guidebook.py` 的两处显示修正：`known_lower_fen=0` 且总价未知时显示“已知至少 待查”，`unverified-*` 入口显示“入口待核实”。M11 回归 6/6 通过。

## 3 真实验收结果

| 用例 | 结果 | 观察 |
| --- | --- | --- |
| C-01 HTML 下载 | PASS | 200，`text/html; charset=utf-8`，3,337 字节 |
| C-02 HTML 页面 | PASS | 标题/日期/3 天/费用待查/待核实/来源齐全；0 个脚本；2 个安全链接 |
| C-03 PDF 下载 | PASS | 200，`application/pdf`，101,670 字节，`%PDF-` 头 |
| C-04 PDF 逐页检查 | PASS | 4 页；无缺字、无替换字符；内容边界在页边距内；2 个 https 超链接 |
| C-05 版本固定 | PASS | `revision+5` 返回 404，`r1` 返回 200 |
| C-06 重启后下载 | PASS | 重启服务后 HTML/PDF 均 200，SHA-256 与重启前一致 |
| C-07 A/B 越权 | PASS | B 下载 A 的 artifact 404、读 A 的行程 404、为 A 导出 404 |
| C-08 PDF 失败回退 | PASS | 浏览器路径不可用时 `fallback_available`/`failed`/`browser_unavailable`，同版本 HTML 200 |

PDF 验证命令（捆绑 Python 带 pdfplumber，poppler 为机器既有）：

```powershell
& 'C:\Users\谭友俊\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -B `
  docs/phase2/evidence/M22/verify_pdf.py `
  docs/phase2/evidence/M22/m22c-e89ccbf2c8-r1.pdf `
  --output docs/phase2/evidence/M22/m22c-e89ccbf2c8-pdf-pages `
  --poppler 'C:\Users\谭友俊\.cache\codex-runtimes\codex-primary-runtime\dependencies\native\poppler\Library\bin\pdftoppm.exe'
```

结果：`{"status":"PASS","pages":4,"missing":[],"problems":[]}`；来源页含 `https://www.amap.com/`、`https://www.openstreetmap.org/` 两个可点击链接。

逐页人工检查：

- 第 1 页：标题、`r1`、2026-12-04 至 12-06、全团预算 ¥2,000、已知至少 待查、全团合计 待查、第 1 天。
- 第 2 页：第 2 天；第 3 页：第 3 天 + 全团费用明细（全部待查/待核实）+ 待核实事项。
- 第 4 页：来源与证据，含采集时间、适用日期和“打开原来源”。

截图/栅格：`m22c-e89ccbf2c8-pdf-pages/page-1.png` 至 `page-4.png`、`m22c-e89ccbf2c8-html-page.png`。

## 4 模型与费用

本批 M22B/M22C 共用两次真实模型请求（行程规划 + 澄清）：4,116 token，Radeon 回传 0.0005259744 pts。导出本身不调用模型；OSM/高德等供应证据来自 M20 规划阶段，导出只读取已保存快照。

## 5 限制与说明

- 多 revision 依赖 M21 的局改/确认；当前只有 `r1`，C-05 通过“不存在的 revision 404 + 当前 revision 200”验证固定版本，不以多版本冒充通过。M21 交付后需补“r1 与 r2 内容不同”的定向用例。
- 导出是已保存快照，不重新查询供应商；页面明确标注“已保存行程快照”。
- PDF 打印时 poppler 在中文用户目录下打印 `nameToUnicode` 警告，但不影响页面文本/栅格检查；该警告保留在证据中。
- 已知费用下界为 0 且总价未知时显示“待查”，不显示 ¥0.00。

## 6 命令与回归

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python docs\phase2\evidence\M22\probe-m22bc.py` | 0 | 19 PASS / 0 FAIL / 2 BLOCKED |
| `python docs\phase2\evidence\M22\probe-m22bc-security.py` | 0 | 导出 HTML 无原始标签、无危险链接 |
| `$env:PYTHONPATH='tests/travel_agent'; .venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m11 -v` | 0 | 6/6 OK |
| `.venv-flight\Scripts\python.exe -B docs\phase2\evidence\M13B\verify-m13b.py --legacy`（`PYTHONPATH='.'`） | 0 | M13B 全部 PASS，含旧 schema 迁移 |

## 7 修复史

1. 首版导出的头部把 `known_lower_fen=0` 显示为 ¥0.00：改为总价未知时“待查”。
2. PDF/HTML 显示内部入口 `unverified-*`：改为“入口待核实”。
3. 首版导出 artifact 仅在内存，重启后丢失：改为 `data_dir/exports` 持久化并做过期清理。
4. 首次 PDF 校验工具缺失：使用机器既有的捆绑 Python（pdfplumber）与 poppler，不新装项目依赖。
5. 验收脚本把 `download=1` 直接 `goto` 触发浏览器下载而非预览：改用 inline URL 检查 HTML 页面。

## 8 回滚

- 关闭 `POST /api/v2/trips/{id}/exports` 与 `GET /api/v2/exports/{id}`，保留已保存行程和 `data_dir/exports` 只读文件。
- 前端移除导出按钮与 `exportBar`；聊天、行程查看不受影响。
- 回退 `travel_guidebook.py` 的两处显示修正；不影响已保存数据。
- 不删除任何行程版本、草稿或账户。
