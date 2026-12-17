# 高德地图（Traffic）第三方服务模块

Agent 的「交通」能力来源：**地理编码（地址 ↔ 经纬度）+ 路线规划（驾车 / 步行 / 公交 / 骑行）**。
模块把高德 Web 服务封装成 LangChain async 工具，模型在「查地点坐标」「算两点怎么走」时自动调用。

## 模块职责

- 解析高德 API Key（请求配置 > `backend/.env`，都为空就不注册工具）；
- 调用高德 Web 服务并做**容错解析**（大量数字其实是字符串，字段可能缺失）；
- 把上游错误翻译成可展示的中文（脱敏、不泄露 Key），工具永远不向 LangGraph 抛异常；
- 输出**紧凑 JSON**：距离、耗时、路况、分步导航，公交额外给换乘方案。

## 目录结构

~~~text
backend/app/Traffic/
├─ __init__.py      # 对外导出：AmapClient / 异常 / build_traffic_tools / resolve_api_key
├─ exceptions.py    # TrafficError / TrafficNotConfiguredError / TrafficUpstreamError
├─ schemas.py       # GeocodeResult / RegeoResult / RoutePlan / TransitPlan …（pydantic 模型）
├─ client.py        # AmapClient：HTTP 调用、错误映射、响应解析、Key 解析
├─ tools.py         # amap_geocode / amap_route 两个 @tool + build_traffic_tools 工厂
└─ README.md        # 本文档
~~~

调用链：`agents/graph.py`（bind_tools）→ `tools.py` → `client.py` → 高德 Web API。
工具事件由 `ToolEventReporter` 转成前端 SSE 的 `tool` 事件，前端显示「正在查询高德…」。

## 高德接口

所有接口都是 **GET**，Key 作为 query 参数 `key` 传入，返回 JSON。

### 1. 地理编码（地址 → 经纬度）

`GET {AMAP_BASE_URL}/v3/geocode/geo`

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| key | 是 | 高德「Web 服务」Key |
| address | 是 | 结构化地址 / POI 名称 |
| city | 否 | 城市名 / adcode / citycode，用于消歧同名地点 |

真实响应片段（数字字段是**字符串**）：

~~~json
{ "status": "1", "info": "OK", "infocode": "10000", "count": "1",
  "geocodes": [ { "formatted_address": "浙江省杭州市西湖区西湖风景名胜区",
    "province": "浙江省", "city": "杭州市", "district": "西湖区",
    "adcode": "330106", "citycode": "0571", "level": "兴趣点",
    "location": "120.146061,30.253233" } ] }
~~~

### 2. 逆地理编码（经纬度 → 城市 / citycode）

`GET {AMAP_BASE_URL}/v3/geocode/regeo`，参数 `key`、`location=120.15,30.26`、`extensions=base`。
公交规划必须带城市，而起点常常是坐标（用户在地图上点的），所以用本接口推导 `citycode`：

~~~json
{ "status": "1",
  "regeocode": { "formatted_address": "浙江省杭州市西湖区北山街道",
    "addressComponent": { "province": "浙江省", "city": "杭州市",
      "district": "西湖区", "adcode": "330106", "citycode": "0571" } } }
~~~

### 3. 路径规划

| 出行方式 | 接口 | 关键参数 |
| --- | --- | --- |
| 驾车 | `/v3/direction/driving` | `extensions=all`（才返回 `tmcs` 路况）、`strategy=0` |
| 步行 | `/v3/direction/walking` | — |
| 公交 | `/v3/direction/transit/integrated` | `city`、`cityd`、`strategy=0` |
| 骑行 | `/v4/direction/bicycling` | v4 返回 `errcode / data.paths` |

驾车 / 步行响应（v3 协议）里，`paths[0]` 给总距离（米）/ 总耗时（秒），
`steps[]` 是分步导航（`instruction / road / distance / duration / polyline`），
驾车步骤还带 `tmcs[]`（分段路况）。例如：

~~~json
{ "status": "1", "info": "OK", "infocode": "10000",
  "route": { "paths": [ {
    "distance": "8387", "duration": "353", "tolls": "0",
    "traffic_lights": [ { "lng": "120.16", "lat": "30.26" } ],
    "steps": [ { "instruction": "沿北山街向西行驶", "road": "北山街",
      "distance": "500", "duration": "60",
      "tmcs": [ { "status": "畅通", "distance": "500", "speed": "40" } ] } ]
  } ] } }
~~~

骑行走 **v4 协议**：`{errcode, errmsg, data: {paths: [...]}}`，路径字段与上面一致（没有 `tmcs`）。

公交「transits」里是若干条换乘方案，每条由 `segments` 组成，segment 可能是
`walking / bus / railway / taxi`：步行有 `distance/duration`，公交在
`bus.buslines[]` 里给线路名、上下车站、`via_num`（经过站数）、`cost` 票价。

## 配置

两种方式，优先级：**前端设置页（请求体 config.services.amapKey）> backend/.env > 空**。

~~~dotenv
# backend/.env
AMAP_API_KEY=你的高德Web服务Key
AMAP_BASE_URL=https://restapi.amap.com
THIRD_PARTY_TIMEOUT_SECONDS=15
~~~

前端：设置 → 第三方服务 → 高德地图 Key。没配 Key 时 `build_traffic_tools` 返回空列表，
Agent 照常对话（系统提示词会要求它不要假装查过实时数据），不会报错。

## Agent 工具

两个工具都是 async，返回「紧凑 JSON 字符串」；失败时返回 `{"ok": false, "error": "中文原因"}`。

### amap_geocode(address, city="")

用途：地点名 → 坐标。参数 `address`（必填）、`city`（可选，消歧）。
最多返回 5 条候选：

~~~json
{ "ok": true, "query": "杭州西湖", "count": 1,
  "results": [ { "formatted_address": "浙江省杭州市西湖区西湖风景名胜区",
    "location": "120.146061,30.253233", "lng": 120.146061, "lat": 30.253233,
    "province": "浙江省", "city": "杭州市", "district": "西湖区",
    "adcode": "330106", "citycode": "0571", "level": "兴趣点" } ] }
~~~

### amap_route(origin, destination, mode="driving", city="")

用途：两点路线规划。`origin/destination` 既可以是地址（内部先地理编码），
也可以是 `"lng,lat"` 坐标（跳过地理编码）。`mode` 取
`driving / walking / transit / bicycling`；`city` 用于地址消歧，公交模式直接作为城市参数。

~~~json
{ "ok": true, "mode": "driving",
  "origin": { "input": "杭州西湖", "lng": 120.15, "lat": 30.26 },
  "destination": { "input": "杭州东站", "lng": 120.2, "lat": 30.29 },
  "distance_m": 8387, "duration_s": 353, "duration_text": "5分53秒",
  "taxi_cost_yuan": 12.0, "tolls_yuan": 0.0, "traffic_lights": 8,
  "steps": [ { "instruction": "沿北山街向西行驶", "road": "北山街",
               "distance_m": 500, "duration_s": 60, "traffic_status": "畅通" } ],
  "steps_truncated": false, "transits": [] }
~~~

- 步骤只保留 `instruction / road / distance_m / duration_s / traffic_status`，
  **不返回 polyline**（动辄几百个坐标，会撑爆上下文）；
- 驾车最多 20 步、步行 15 步、骑行 20 步，超出 `steps_truncated: true`；
- 公交模式 `steps` 为空，`transits` 最多 3 条，
  每条形如 `{"duration_s": 3600, "cost_yuan": 2.0, "walking_distance_m": 500,
  "steps": [{"type": "walk", "instruction": "步行 300 米"},
            {"type": "bus", "instruction": "乘坐 3路（西湖站 → 武林门站，5站）"}]}`。

## 被 Agent 调用的方式

~~~python
# app/services/tools/ 里聚合（由主 Agent 接线，本模块不修改共享文件）
from app.Traffic import build_traffic_tools

tools = build_traffic_tools(config)   # 无 Key → []；有 Key → [geocode_tool, route_tool]
~~~

LangGraph 的 `agent → tools → agent` 循环会读取工具 docstring 决定调用哪个；
模型调用时传 JSON 参数，工具返回 JSON 字符串，前端通过 SSE 的 `tool` 事件展示进度。

## 错误码对照表

| infocode | 含义 | 本模块提示 |
| --- | --- | --- |
| 10001 | INVALID_USER_KEY | Key 无效或已过期，请更新 Key |
| 10003 / 10029 | 日调用量超限 | 稍后重试或更换 Key |
| 10004 / 10014 / 10021 | 调用过于频繁 | 稍后重试 |
| 10005 / 10006 | IP / 域名白名单不匹配 | 检查 Key 白名单配置 |
| 10007 | 数字签名校验失败 | 检查 Key 签名配置 |
| 10009 | 平台类型错误 | 使用「Web 服务」类型的 Key |
| 10012 / 10041 | 无该接口权限 | 在高德控制台开通服务 |
| 10002 / 10016 / 10020 | 服务暂不可用 | 稍后重试 |
| 10013 | Key 被限制 | 检查 Key 状态 |
| 10015 | 网关超时 | 稍后重试 |
| 10017 | 请求被拒绝 | 稍后重试 |
| 10018 / 10026 / 20000 | 参数错误 | 检查地址 / 城市参数 |
| 20800 / 20801 / 20802 / 20803 | 未能规划出路线 | 起终点可能过远或无法到达 |

另有本地错误：网络异常、请求超时、HTTP 非 200、返回体不是 JSON、地理编码无结果。
所有文案都不含 Key（上游文本先 `redact_secrets` 再截断 200 字）。

## 测试

~~~powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests/test_traffic.py -q
~~~

测试全部离线（`httpx.MockTransport` 伪造响应），覆盖：地理编码 / 逆地理编码、
四种出行方式的解析、地址先地理编码再规划、坐标跳过地理编码、超范围坐标按地址处理、
步骤截断、路况映射、网络异常 / 超时 / HTTP 500 / 非 JSON、错误码映射、
Key 优先级、无 Key 返回空工具、工具成功 / 失败（报错不含 Key）。

## 为什么没有接「交通态势查询」

高德 `/v3/traffic/status/...` 属于需要**商务申请**的高级服务，个人开发者 Key 通常无权限，
接进来只会稳定报 10012/10041。而本模块的驾车规划已经带 `tmcs` 分段路况（畅通 / 缓行 / 拥堵），
足够回答「堵不堵、大概多久」；真要接，只需在 client 里加一个方法、加一个工具即可。

## 后续可扩展

- **POI 搜索**：`/v3/place/text`（按关键词找景点 / 酒店 / 餐厅），配合地理编码；
- **距离测量**：`/v3/distance`（批量算直线 / 驾车距离，适合行程粗排）；
- **输入提示**：`/v3/assistant/inputtips`（用户输入一半地名时给候选）；
- **结果缓存**：同一会话内重复查询路线可缓存几分钟（高德有 QPS 限制）；
- **v5 路径规划**：高德新版本接口返回更细的路况与红绿灯信息，可按需升级。
