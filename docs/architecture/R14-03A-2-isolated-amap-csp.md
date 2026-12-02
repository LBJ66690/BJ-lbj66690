# R14-03A-2 高德 JS API 2.0 隔离试验

试验日期 2026-12-02。工作目录沿用桌面正式仓库，提交基线 `a902ae2f07d8d261bed4ec1d44befe5fb59e227c`。上一阶段核验见 [R14-03A-1 报告](R14-03A-amap-base-map.md)。本阶段只有独立试验程序和本报告，正式聊天 CSP、工作台、服务路由和数据库结构未修改。

## 隔离架构

```mermaid
flowchart LR
    Chat[正式聊天服务 127.0.0.1 动态端口]
    Parent[实验父页 127.0.0.1 独立端口]
    Frame[地图 iframe localhost 同一实验端口]
    Proxy[地图源白名单 GET 代理]
    AMap[高德 Loader SDK 插件和地图服务]
    Parent -->|精确 origin 与 WindowProxy 校验| Frame
    Frame -->|握手与有界地点载荷契约| Parent
    Frame --> Proxy
    Proxy -->|服务器端添加安全密钥| AMap
    Frame -->|仅 CSP 所列资源| AMap
    Frame -.->|浏览器 CSP 和服务端拒绝| Chat
```

选择不同主机名和不同 origin 的 iframe。本地用 `localhost` 与 `127.0.0.1` 复现独立地图子域的浏览器边界。只改端口仍会共享同主机名的 Cookie。嵌入只启用 `allow-scripts allow-same-origin`，用于跨源脚本运行、浏览器保留地图自己的 origin，以及地图源代理的同源请求。无表单、顶层导航或弹窗沙箱权限。地图页 `frame-ancestors` 只接受实验父页，父页 `frame-src` 只接受地图源。正式聊天独立启动并实际登录测试账户。 [HTML iframe sandbox](https://html.spec.whatwg.org/multipage/iframe-embed-object.html#attr-iframe-sandbox) [RFC 6265 Cookie 隔离](https://www.rfc-editor.org/rfc/rfc6265#section-8.5)

两端先检查精确 `event.origin` 和 `event.source`，发送指定 `targetOrigin`，校验字段集合、数值范围、坐标系、字符串和总长上限（2048 UTF-8 字节）。父页只传公开浏览器 Key、中心和两个已确认端点。地图回传 `map-ready` 握手，父页另有地点结果校验器。地点结果只接受操作类型、名称、地址、经纬度和坐标系。该试验未接入点击选点。 [HTML Web messaging](https://html.spec.whatwg.org/multipage/web-messaging.html#security-2)

实验 HTTP 服务固定监听回环地址，分支检查完整 `Host`。地图源代理仅处理同源 GET，沿用 `backend.map_sdk.forward` 的固定上游、路径与查询约束，并给响应加 `Cross-Origin-Resource-Policy: same-origin`。安全密钥仅由代理发往高德。地图源服务没有聊天及行程 API，也没有业务数据库连接。

## 三个只读子代理报告

| 子代理 | 结论与证据 |
| --- | --- |
| A · iframe 与消息边界 | 建议独立主机名，端口差异不足以隔离 Cookie。保留地图自身 origin 的 sandbox 只适用于确实跨源的嵌入。两端须同时校验 origin、WindowProxy、数据结构和大小，另起父页可避免改变正式聊天 CSP。 |
| B · 高德执行链 | 真实 Chrome 取到的官方 `/maps` 在 `1:205590` 执行 `eval(clsText)`，核心和插件走同一模块加载路径。`watchSize` 在 `1:541382` 附近赋值 `javascript:void(0)`。其 Chrome 独立控制组验证，CSP 必须哈希完整 `javascript:void(0)`，只哈希 `void(0)` 无效，改变为 `javascript:void(1)` 仍被拦截。 |
| C · 聊天、Cookie 与代理 | 会话 Cookie 无 `Domain`、带 `HttpOnly` 和 `SameSite=Strict`。主站写入还校验精确来源和 CSRF。浏览器与服务端应分别实测。地图代理继续使用固定路径代理，需在独立地图源限定 `Host`、请求方法和 Fetch Metadata。 |

## CSP 对照

A 保持严格脚本策略，按实验架构添加框架约束和必要的高德资源路径。B 在 A 的地图文档 `script-src` 中只加 `unsafe-eval`。C 在 B 上增加 `unsafe-hashes` 和精确的 `sha256-rRMdkshZyJlCmDX27XnL7g3zXaxv7ei6Sg+yt4R3svU=`。各组均禁止 `unsafe-inline`，没有通配域名。证据中的 `inline / script-src-elem` 对应 Chrome 对 JavaScript URL 的分类，与 `inline / style-src-elem` 属于不同规则。C 的哈希按内容授权，无法绑定到 SDK 中的单个调用点。 [CSP3 unsafe-hashes](https://www.w3.org/TR/CSP3/#unsafe-hashes-usage)

| 组 | 相较上一组只变更 | 真实 Chrome 观察 | 成功底图瓦片 |
| --- | --- | --- | ---: |
| A | 严格基线 | 两次 `eval` 与 JavaScript URL 都被拦截。SDK 报告 2.0，Scale、ToolBar 未注册，未触发 `complete`。 | 0 |
| B | 独立地图源放行 `unsafe-eval` | 插件注册、`complete` 触发。JavaScript URL 仍被拦截。底图空白。 | 0 |
| C | 加入 JavaScript URL 精确哈希 | JavaScript URL 违规消失，插件注册并触发 `complete`。矢量底图仍为空，SDK 样式受限。 | 0 |
| D | 放行一段 SDK 样式的 `sha256-1gVIG4aTDLDD8S61E9bq6qJJZSWqYTdMiqmwLw6vCk0=` | 版权、比例尺、缩放控件可见，可拖动。矢量画面仍是空网格。 | 0 |
| E | 在 Loader 之前设置官方栅格开关 `window.forbidenWebGL` | Chrome 发现 `webrd01` 至 `webrd04` 的 `/appmaptile`，被 `img-src` 拦截。 | 0 |
| F | `img-src` 放行上述四个固定 HTTPS 主机及 `/appmaptile` 路径 | 贵阳道路、地名、Marker 可见，首次和重开均触发 `complete`。 | 65（首次 20，重开 20，其余为操作期间） |

栅格模式为高德公开支持的 JS API 2.0 选项。[高德官方栅格图说明](https://lbs.amap.com/faq/js-api/map-js-api/layer/43373)

## 真实 Chrome 与接口证据

Chrome `158.0.8127.37` 自动化使用真实 SDK 和当前本地配置，未使用替身。F 每次打开的文档只加载一个 `/maps` SDK 脚本，使用同一官方 Loader 和 Scale、ToolBar 插件，调用同源 `/v3/log/init` 和 `/v3/assistant/coordinate/convert`。四个 `webrd0N.is.autonavi.com/appmaptile` 返回的瓦片均为 `image/png`，HTTP 200，数量分别为 18、16、15、16。矢量试验里 `/web_map/get_tile` 的状态 `10000` 属于 JSON 响应，未计作瓦片。

F 截图可辨认观山东路、大关隧道、贵阳北站、鹿冲关森林公园。真实鼠标拖动改变了中心，用工具栏 `+` 可缩放，观测到缩放值从 14 增至 14.73，比例尺从 1 公里变为 500 米。同次滚轮输入未改变缩放值。SDK 创建两个 Marker，贵阳北站的蓝色 Marker 可见，青岩古镇北门位于本次截图视野之外。销毁 iframe 后重新创建，重开截图再次显示底图和车站 Marker。

F 未捕获 `eval` 或 JavaScript URL CSP 违规。仍有两条由官方 SDK 发起的 `style-src-elem` 拦截，以及 `https://vdata.amap.com/mapclick` 的 `script-src-elem` 拦截。这些路径仍受限，F 的底图、两个插件和本次操作在这些拦截存在时完成。另有两条刻意触发的主站写入 `connect-src` 拦截。

| 安全项 | Chrome 或服务端结果 |
| --- | --- |
| 登录账户和聊天 CSP | 正式 `/chat` 测试账户实际注册、登出、登录。会话 Cookie 在主站为 HttpOnly。试验前后真实 `/chat` 响应的 CSP 相同。 |
| Cookie、DOM、存储 | 地图源 `document.cookie` 为空，浏览器地图 Cookie 记录中没有主站会话和 JS 哨兵 Cookie。地图的 localStorage 中没有主站哨兵，读取父 DOM、Cookie 和 localStorage 均抛出 `SecurityError`。 |
| 聊天提交与行程保存 | 地图 iframe 实际发出尝试，两次被 `connect-src` 阻止。另携带有效登录和 CSRF 信息对真实服务发送地图 `Origin`，两接口均返回 403。测试会话无新增运行，行程列表为空。 |
| postMessage | 子页拒绝字段多余和超长初始化，接受一份合法载荷。父页拒绝错误坐标系、超长地点和非地图来源消息，接受一份通过浏览器消息通道发出的地点测试载荷。未接入地图选点。 |

## 复现与本地交付

- 浏览器原型 [r14_03a_2_isolation.py](../../tests/travel_agent/repair/r14_03a_2_isolation.py)。命令 `python -B -X utf8 tests/travel_agent/repair/r14_03a_2_isolation.py`，末尾可选组名 `A` 到 `F`。以现存 Python / Playwright、Chrome 和项目现有运行环境执行。正式服务用随机端口与临时 SQLite，两套试验服务完成后退出。退出码 0 表示证据采集完成，各组业务结果见上表。没有模型调用，未查询高德配额或费用账单。
- `.phase2-local/r14-03a-2/` 保存 A 到 F 的脱敏 `*-network.json` 和各轮 `*-initial.png`。F 另有 `F-after-input.png`、`F-reopened.png`。网络记录保留路径、状态、响应类型、CSP 事件和测试结果，剥离 URL 查询参数。证据位于 Git 忽略目录。
- 地图引导、CSP、代理、R14-02B 选点与结构化消息的三份 `unittest` 共 24 项，PASS。`node --check` 检查现有 `map-provider.js` 和 `map-panel.js`，均 PASS。
- `python -B -X utf8 tests/travel_agent/repair/r14_02b_acceptance.py` 复验无凭据选点与恢复，真实 Chrome 和 HTTP 共 28 项，PASS，退出码 0，耗时 12.672 秒，外部调用 0。A–F 证据复核和高德配置值泄露扫描通过。

## 结论

**R14-03A-2 本地栅格隔离原型 PASS，矢量路径 BLOCKED。** F 在独立地图源成功绘制真实底图，并通过给定的浏览器隔离和主站写入边界测试。聊天 CSP 不变。F 当前依赖隔离地图文档的 `unsafe-eval` 和两条内容精确的脚本、样式哈希，无 nonce，无全局执行放行。

当前原型不适合直接上线。本次只覆盖本机回环 HTTP 和一个 Chrome 版本。上线判断需要真实部署源上的 HTTPS、Cookie 作用域、Key 域名配置与消息、代理安全复验。当前哈希依赖 SDK 生成的确切内容，供应商更新后可能失效。滚轮缩放、矢量底图和被拦截的 SDK 扩展路径仍有未验收项。

正式 R14-03A 仍为 BLOCKED。试验代码保留本地，无提交、无推送，R14-03B 未启动。
