# R14-03C 地图点击选点与逆地理编码

2026-12-02（Asia/Shanghai），正式分支 `codex/guizhou-travel-r13-natural-conversation`，基线 `e0c1ab3e327a9215483bffb3ae08fb4a52176203`。两位子代理分别只读核验了高德插件与返回字段、iframe 协议与已有保存链路。

## 实现

- `frame.js` 的 initialize 注册真实地图 click 事件。pickCoordinate 读取 event.lnglat，将 GCJ02 经纬度保留六位小数，绘制待确认 Marker，加载 `AMap.Geocoder`，用 `{radius:500, extensions:"base"}` 调用 `getAddress([longitude, latitude], callback)`。地址取 result.regeocode.formattedAddress，行政区取 addressComponent 的 province、city、district、township。可选行政区缺失时传空串。超时或失败保留临时坐标。clearClick 释放 Marker 和定时器，新的点击或取消会使旧回调失效。[高德官方说明](https://lbs.amap.com/api/javascript-api-v2/guide/services/geocoder)
- `frame-client.js` 的 mapFrame、handleClick、cancelClick 沿用固定 origin 和窗口对象校验，匹配 click-start、click-address、click-clear 的序号和字段。`map-panel.js` 的 buildMapPanel、displayClick、setPlace 及 `map.css` 提供状态、确认与取消。正式状态仅在用户设置端点后经原有 PATCH 写入。
- `map_workspace.py` 和 `map_sdk.py` 在隔离地图源放行一个精确的 `restapi.amap.com/v3/geocode/regeo` 路径。forward、reverse_coordinates、remember_click 校验单坐标范围、参数、grant、频率与响应大小，记录同次上游返回的坐标与地址。
- `structured_tasks.py` 的 validate_map_selection 检查真实点击点、新坐标 ID、地址、GCJ02，以及同次上游记录或同会话此前确认的完整点位。此前 `app.py` 的 patch_map_selection 仅为 POI 读取上次快照，本次扩展该条件，使点击点也能在进程重启或缓存到期后再次保存。原有 CSRF、If-Match 与 SQLite 事务继续负责确认时间和版本冲突。
- 已确认点保存为 `amap_click`，ID 为 `amap:click:<经度微度>_<纬度微度>`，省略 provider_id。搜索 POI 继续保存真实高德 ID。

## 真实 Chrome 结果

Chrome 158.0.8127.37 使用随机端口及临时 SQLite。测试设置真实地图视野后通过鼠标点击画布；证据中的坐标来自 SDK 点击事件。正式批次耗时 20.06 秒，3 次逆地理编码和 1 次 POI 搜索均返回 HTTP 200。故障分支单独拦截逆编码传输。模型调用 0，供应商实际费用未知。

| 端点 | GCJ02 经度、纬度 | 高德返回的完整地址 |
| --- | --- | --- |
| 上车 | 106.672709, 26.617013 | 贵州省贵阳市观山湖区观山街道创新东路贵阳北站 |
| 下车 | 106.719910, 26.571268 | 贵州省贵阳市南明区新华路街道浮玉桥甲秀楼 |

确认前会话版本和地点均未改变。两个 PATCH 均成功，SQLite 记录与回执一致，刷新后两处地点和 Marker 均恢复。把起点替换为贵阳北站 POI 后，甲秀楼点击终点保留。取消新选点和模拟传输失败均保留服务器状态；失败面板仍显示坐标。篡改已选地址返回 422。新会话无上个会话的端点或临时选点。主页面 CSP 和跨源父页面 DOM 隔离检查通过。

## 测试与证据

- PASS，退出 0。运行 `python -X utf8 tests/travel_agent/repair/r14_03c_acceptance.py`，覆盖任务所列 14 步。证据 `.phase2-local/r14-03c/click-evidence.json` 和同目录 origin.png、destination.png、restored.png、failure.png。
- PASS，20 项，退出 0，7.361 秒。`PYTHONPATH=.;tests/travel_agent/repair`，运行 `.venv-flight/Scripts/python -X utf8 -m unittest test_r14_03c_click test_r13_map_bootstrap test_r14_03a_3_map_origin test_r14_02b_map_selection test_r14_03b_poi`。包含缓存到期后的既有点核验、禁止冒充 POI、代理路径范围、地图状态保存。
- PASS，三个变更 JS 模块分别执行 node --check。既有消息协议测试 `node --test tests/travel_agent/repair/r14_03b_protocol.mjs` 通过，退出 0。
- PASS，13 组，退出 0，44.26 秒。测试断言完成后，Playwright 在关闭浏览器时报告一个已取消的网络拦截回调。真实 POI 回归使用既有 r14_03b_acceptance.py，证据改写到本关 poi-regression 子目录，保留上一关原始文件。
- 首轮真实回归定位到搜索重置时错误读取消息对象，已修正并复跑协议与浏览器测试。取消测试在已保存混合端点的刷新视图上执行，避开地图移动中的覆盖物。正式北站落点按截图校准至创新东路。

资料索引为本关用户任务、AGENTS.md、DEV_PROGRESS.md、R14-03B-amap-poi-search.md、Word 合集 01_公共规范 的 00C 和 00F，以及 datasets/README_测试资产说明.txt。
