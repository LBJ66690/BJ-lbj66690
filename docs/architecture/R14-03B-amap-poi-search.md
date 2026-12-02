# R14-03B 高德真实 POI 搜索与地点选择

2026-12-02（Asia/Shanghai）完成。开发与验收基线为 `69822526d3db1b448581c5848b5f75fc1a9f0b26`。本关覆盖贵阳市内搜索、地图定位、上下车地点确认和恢复。

## 接口与实现

三位只读子代理分别审查真实高德插件、跨源消息、后端代理与保存。主代理独立核对官方教程、正式源码与真实 Chrome 网络流量。首次搜索调用 `AMap.plugin("AMap.PlaceSearch", callback)`，使用现有 JS API 凭据。构造参数为 `city: "贵阳", citylimit: true, pageIndex: 1, pageSize: 10, extensions: "base"`，调用 `search(keyword, callback)`。界面提供第一页，省略类型筛选。SDK 经地图源的 grant 代理访问固定的 `restapi.amap.com/v3/place/text`。实测查询含 keywords、city、citylimit、page、offset、extensions、type_，以及 SDK 发出的鉴权、JSONP 和客户端元数据。接口资料见[官方教程](https://lbs.amap.com/api/javascript-api-v2/tutorails/search-poi)、[参考手册](https://lbs.amap.com/api/javascript-api-v2/documentation#placeSearch)与[安全代理说明](https://lbs.amap.com/api/javascript-api-v2/guide/abc/jscode)。

回调读取 `result.poiList.pois`。实测 poiList 还含 count、pageIndex、pageSize。四个首项的 SDK POI 有 id、name、address、location、type、tel、distance、shopinfo。经纬度取 location.getLng()/getLat()，全程 GCJ02。SDK 在这四个首项省略行政区字段，界面保留空值。服务端保存 point_id、原始 provider_id、label、address、经纬度、坐标系、来源和事务生成的 confirmed_at。

| 修改位置 | 职责 |
| --- | --- |
| frontend/chat/tasks/map/frame.js、frame.css | searchPlaces、normalizePlace、showSearchMarkers、focusPlace 负责搜索与独立 Marker 图层。9 秒超时，旧回调失效。 |
| frontend/chat/tasks/map/frame-client.js | mapFrame 内的 sendSearchRequest、handlePlaceResults、selectPlace 校验消息并在重载或关闭时清除请求。 |
| frontend/chat/tasks/map/map-panel.js、map.css | buildMapPanel 管理输入、防抖 550 ms、结果、确认、草稿和失败重试，复用原 saveSelection。 |
| frontend/chat/tasks/map-picker.js | validate 对目录限定的旧路线入口显示提示。 |
| backend/map_workspace.py、map_sdk.py | MapOrigin.serve、forward、admit_search 和 remember_places 限制代理并记录可信上游点位。 |
| backend/structured_tasks.py、app.py | validate_map_selection 和 patch_map_selection 复核来源、同会话保存值和版本，复用原事务。 |
| tests/travel_agent/repair | r14_03b_acceptance.py、r14_03b_protocol.mjs、test_r14_03b_poi.py。 |

父页向 iframe 发送 place-search（请求 ID、关键词、城市）、place-focus（请求 ID、点 ID）和 place-clear（请求 ID）。iframe 返回 place-search-results（请求 ID、状态、地点列表）和 place-selected（请求 ID、点 ID）。两端验证固定 origin 与窗口对象。列表限定 10 项，校验类型、字段、唯一 ID、长度和坐标范围，总长上限 64 KiB。只有当前结果可激活，点击卡片或 Marker 仅定位，用户明确设置端点才触发 PATCH。

只有地图源有效 grant 的同源 GET 可以调用搜索代理。查询最多 64 字符，进程最多 40 次/分钟，搜索响应上限 256 KiB。服务端缓存最近 1024 个公开高德 POI，核验窗口 30 分钟。保存时逐字段核对上游记录或当前用户该会话已确认记录；缓存过期且尚未保存的地点需要重新搜索。事务继续检查归属与 If-Match，工作台继续提交 CSRF。授权和写入沿用主工作台，数据库仍为 v4。

## 真实结果

| 关键词 | 返回数 | 首项 ID | 地址 | GCJ02 经度、纬度 |
| --- | ---: | --- | --- | --- |
| 贵阳北站 | 10 | B0FFFR0KU5 | 观山街道创新东路与西二环交叉口东北侧 | 106.674554, 26.619478 |
| 甲秀楼 | 10 | B035301NFU | 翠微巷8号 | 106.719721, 26.571358 |
| 青岩古镇 | 10 | B035300ESE | 青岩镇 | 106.686834, 26.331095 |
| 贵阳龙洞堡国际机场 | 10 | B035302E3I | 机场路1号 | 106.805223, 26.537812 |

每处都检查了 SDK 地图中心、选中 Marker、设为起点和终点、保留另一端以及刷新恢复。最终 Chrome 批次记录 11 条搜索代理响应，全部 HTTP 200，包含无结果查询。服务端确认的快照与实际 SQLite 内容一致。网络中断使用 Chrome offline，超时由测试暂挂传输触发，两者单独计为故障测试。没有调用模型。供应商账单金额未知。

## 验收命令与证据

下表项目有交叉覆盖，均为最终 PASS，失败 0、退出码 0。运行目录为正式仓库，Python 单元命令使用环境变量 `PYTHONPATH=.;tests/travel_agent/repair`。

| 组 | 命令或证据 | 通过数 |
| --- | --- | ---: |
| A Python 地图与 API | `.venv-flight/Scripts/python -X utf8 -m unittest test_r13_map_bootstrap test_r14_03a_3_map_origin test_r14_02b_map_selection test_r13_structured_messages test_r13_task_handoff test_r13_routing test_r14_03b_poi` | 45（53.679 秒） |
| B JavaScript | 对 frame.js、frame-client.js、map-panel.js、map-picker.js 分别执行 node --check，再执行 `node --test tests/travel_agent/repair/r14_03b_protocol.mjs` | 4 项语法、1 组协议 |
| C 本地 HTTP 与 SQLite | POI Chrome 脚本的 sqlite、篡改拒绝、失败保存后重试、跨会话隔离四组 | 4 |
| D 真实 Chrome | `python -X utf8 tests/travel_agent/repair/r14_03b_acceptance.py`，Chrome 158.0.8127.37，42.09 秒 | 13 组 |
| E 真实高德搜索 | D 的 network 记录，四个指定关键词均有业务数据 | 11 次 HTTP 200 |
| F R14-02B | `python -X utf8 tests/travel_agent/repair/r14_02b_acceptance.py`，17.578 秒 | 28 |
| G CSP 与 iframe 隔离 | `python -X utf8 .phase2-local/r14-03b/isolation.py` 调用原 R14-03A exercise，在新证据目录输出 | 13 组 |

本地证据均在 `.phase2-local/r14-03b/`。poi-evidence.json 含请求 ID、脱敏 POI 列表、网络状态、保存快照和检查清单。0-poi.png 至 3-poi.png 对应上表顺序。其他证据含 python-final.log、protocol.log、browser-final.log、restore.log 和 isolation.json。当前阶段执行受影响回归；全量 424 项的历史基线对照见 R14-03A 报告。

修复与复测记录：原代理拒绝新路径，Chrome 实测确定精确路径与参数后开放。首次参数白名单遗漏 SDK 的空 children 字段而收到 429，补入后复测。新增状态元素最初与地图状态共用 class，已改为独立选择器。一次中间并行实测遇到机场搜索 502 和重开目录 Marker 超时，正式批次及单独隔离复测通过。测试工具首次使用系统 Python 运行后端回归时缺项目模块，已切回现有项目解释器；SQLite 检查显式关闭连接，临时服务正常退出。

源文件索引：本关用户附件《R14-03B：高德真实 POI 搜索与地点选择》、AGENTS.md、DEV_PROGRESS.md、docs/architecture/R14-03A-amap-base-map.md、R14-02B-map-selection-persistence.md、Word 合集 01_公共规范下的 00C、00F、datasets/README_测试资产说明.txt 及 contracts/requirements_traceability.json。
