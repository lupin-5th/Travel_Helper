# 心知天气（Weather）模块

「行迹 AI」的第三方天气服务：给 Agent 提供**实况天气 + 未来 3 天逐日预报 + 生活指数**，
让它在规划行程时能回答「杭州现在多少度」「明天下不下雨」「要不要带外套」这类实时问题。

> 数据来源：[心知天气 Seniverse](https://www.seniverse.com/docs)。本模块只读、只调用 HTTP 接口，
> 不修改任何外部状态。

## 模块职责

- `client.py`：异步 HTTP 客户端 `SeniverseClient`，封装三个接口、统一错误处理、Key 解析与地点归一化；
- `schemas.py`：把心知「全是字符串、字段可能缺失」的返回体解析成 pydantic 模型（缺失 → `None`，不编造 0）；
- `exceptions.py`：领域异常（`WeatherError` 基类 / 未配置 / 上游异常）；
- `tools.py`：两个 LangChain 异步工具 `xinzhi_weather`、`xinzhi_life_index`，返回紧凑 JSON 字符串；
- `__init__.py`：对外公开契约，主 Agent 只从这里导入。

```
backend/app/Weather/
├─ __init__.py     # 公开 SeniverseClient / resolve_api_key / build_weather_tools / 异常
├─ exceptions.py   # WeatherError、WeatherNotConfiguredError、WeatherUpstreamError
├─ schemas.py      # NowWeather / DailyForecast / LifeSuggestion 等解析模型
├─ client.py       # SeniverseClient + normalize_location + clamp_days + resolve_api_key
├─ tools.py        # build_weather_tools() → 两个 @tool
└─ README.md       # 本文档
```

## 配置

Key 优先级：**请求体 `config.services.xinzhiKey` > `backend/.env` > 空**。
两处都为空时 `build_weather_tools()` 返回 `[]`，工具不注册，Agent 只靠模型自身知识回答。

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `XINZHI_API_KEY`（`settings.xinzhi_api_key`） | 空 | 心知天气 API Key（SecretStr，只在内存中使用） |
| `XINZHI_BASE_URL`（`settings.xinzhi_base_url`） | `https://api.seniverse.com` | 接口地址，一般不用改 |
| `THIRD_PARTY_TIMEOUT_SECONDS` | `15` | 第三方 HTTP 超时（秒） |

## 心知天气 API 速查

三个接口都是 `GET`，公共参数：`key`（API Key，query 参数）、`location`（城市）、
`language=zh-Hans`、`unit=c`（摄氏度）。成功响应统一是 `{"results": [ ... ]}` 数组。

### 1. 实况天气 `GET /v3/weather/now.json`

```json
{"results": [{"location": {"id": "WM6N2PTX3NDD", "name": "杭州", "country": "中国",
  "path": "杭州,浙江,中国", "timezone": "Asia/Shanghai", "timezone_offset": "+08:00"},
  "now": {"text": "多云", "code": "4", "temperature": "14", "feels_like": "14",
    "pressure": "1018", "humidity": "76", "visibility": "16.09",
    "wind_direction": "西北", "wind_speed": "8.05", "wind_scale": "2"},
  "last_update": "2026-12-08T21:00:00+08:00"}]}
```

### 2. 逐日预报 `GET /v3/weather/daily.json`

额外参数：`start=0`（从今天起第几天）、`days=3`（天数）。

```json
{"results": [{"location": { ... },
  "daily": [{"date": "2026-12-09", "text_day": "多云", "code_day": "4",
    "text_night": "晴", "code_night": "0", "high": "26", "low": "17",
    "precip": "0", "wind_direction": "", "wind_speed": "9.66",
    "wind_scale": "", "rainfall": "0.0", "humidity": "76"}],
  "last_update": "2026-12-08T18:00:00+08:00"}]}
```

### 3. 生活指数 `GET /v3/life/suggestion.json`

注意 `suggestion` 是 **dict 不是数组**，键是指数类型：

```json
{"results": [{"location": { ... },
  "suggestion": {
    "dressing": {"brief": "较冷", "details": "建议着厚外套加毛衣等服装。"},
    "uv": {"brief": "最弱"},
    "car_washing": {"brief": "不宜"},
    "travel": {"brief": "适宜"}, "flu": {"brief": "较易发"}, "sport": {"brief": "较适宜"}
  },
  "last_update": "2026-12-08T20:00:00+08:00"}]}
```

### 免费版限制

- 实况：只返回 `text` / `code` / `temperature` 三项，其余字段缺失（本模块输出 `null`）；
- 逐日：最多 **3 天**（`days` 会被夹到 1~3），`start` 超出范围会报错；
- 生活指数：通常只有 **6 项基本指数**（如穿衣、紫外线、洗车、感冒、运动、旅游），且只有 `brief`，没有 `details`；
- 旧版文档里实况温度字段叫 `temp`，本模块同时兼容 `temperature` 与 `temp`。

## Agent 工具

```python
from app.Weather import build_weather_tools

tools = build_weather_tools(config)          # 没配 Key → []；配了 → 2 个工具
tools = build_weather_tools(config, transport=mock_transport)  # 测试注入 MockTransport
```

### `xinzhi_weather(location: str, days: int = 3)`

实况 + 逐日预报（内部 `asyncio.gather` 并发请求 now / daily）：

```json
{"ok": true,
 "location": {"name": "杭州", "path": "杭州,浙江,中国", "timezone": "Asia/Shanghai"},
 "now": {"text": "多云", "code": "4", "temperature_c": 14.0, "feels_like_c": null,
   "humidity": 76, "wind_direction": null, "wind_speed_kmh": null, "wind_scale": null,
   "pressure_hpa": null, "visibility_km": null, "updated_at": "2026-12-08T21:00:00+08:00"},
 "daily": [{"date": "2026-12-09", "text_day": "多云", "text_night": "晴", "high_c": 26.0,
   "low_c": 17.0, "precip_pct": 0, "humidity": 76, "wind_direction": "", "wind_scale": "",
   "wind_speed_kmh": 9.66}],
 "days": 3, "updated_at": "2026-12-08T21:00:00+08:00"}
```

### `xinzhi_life_index(location: str)`

```json
{"ok": true,
 "location": {"name": "杭州", "path": "杭州,浙江,中国", "timezone": "Asia/Shanghai"},
 "indices": [{"type": "dressing", "name": "穿衣", "brief": "较冷", "details": null}],
 "updated_at": "2026-12-08T20:00:00+08:00"}
```

`indices` 按固定顺序输出（`LIFE_TYPE_NAMES` 的字典顺序），只包含响应里存在的项；
未识别类型追加在末尾、`name` 原样使用 type。

### 被 Agent 调用的方式

主 Agent 在 `app/services/tools/__init__.py` 的 `load_tools()` 里注册：

```python
tools.extend(build_weather_tools(config))
```

`agents/graph.py` 会通过 `load_tools()` 自动接上「模型 → 工具 → 模型」循环，服务端不需要额外改动。
工具失败时只返回 `{"ok": false, "error": "..."}`，**不抛异常**，LangGraph 的推理不会中断。

## 错误处理与错误码对照表

所有网络 / HTTP / 业务错误都变成 `WeatherUpstreamError`（`WeatherError` 子类），
工具层捕获后返回可操作的中文 `error`。上游报错文本先经 `redact_secrets` 脱敏、截断 200 字。

| status_code | 含义 | 本模块处理 |
| --- | --- | --- |
| `AP010001` | 请求参数错误 | 提示检查城市名 / 经纬度格式 |
| `AP010002` | 没有权限访问该接口 | 提示确认套餐 |
| `AP010003` | API Key 错误 | 提示去「设置」检查 Key |
| `AP010004` | 签名错误 | 提示确认 Key 与签名配置 |
| `AP010005` | API 不存在 | 提示检查 `XINZHI_BASE_URL` |
| `AP010006` | 没有权限访问该地点 | 提示换城市 / 升级套餐 |
| `AP010008` | 域名未绑定 | 提示控制台绑定域名 / IP |
| `AP010010` | 没有这个地点 | 提示换一个城市名 |
| `AP010011` | 无法根据 IP 定位城市 | 提示直接给城市名 / 经纬度 |
| `AP010012` | 服务已过期 | 提示续费或换 Key |
| `AP010013` | 访问量余额不足 | 提示充值或稍后重试 |
| `AP010014` | 请求频率超限 | 提示稍后重试 |
| `AP010015` | 暂不支持该城市限行 | 提示换城市 |
| `AP010017` | 坐标超出支持范围 | 提示检查经纬度 |
| `AP100001` ~ `AP100004` | 心知内部错误 | 提示稍后重试 |
| 未知错误码 | — | 展示上游 `status` 文本 + 错误码 |

网络类：`ConnectError` / `ConnectTimeout` → 「无法连接心知天气服务（网络异常）…」；
其余超时 → 「心知天气接口请求超时，请稍后重试。」；非 200 且无错误码 → 「心知天气返回 HTTP {code}：{脱敏 body}」。
`results` 为空 → 「心知天气没有返回「{location}」的数据，请换一个城市名。」

## location 支持的格式

工具层会先调用 `normalize_location()` 归一化：

| 输入 | 心知要求 | 处理 |
| --- | --- | --- |
| `杭州` / `beijing` / 城市 ID | 原样 | 原样返回 |
| `30.26:120.15`（纬度:经度） | `纬度:经度` | 原样返回 |
| `120.15,30.26`（经度,纬度） | `纬度:经度` | 首个值 > 60（中国经度）→ 转成 `30.26:120.15` |
| `30.26,120.15`（纬度,经度） | `纬度:经度` | 转成 `30.26:120.15` |

中文逗号 `，` 与前后空格也能识别。

## 测试

全部离线（`httpx.MockTransport` 伪造响应），不访问真实网络：

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest tests\test_weather.py -q
```

覆盖：三个接口解析、旧字段 `temp` 兼容、免费版缺字段、3 天预报、`days` 夹取、
生活指数 dict 解析与中文映射、空 results、错误码文案、HTTP 500、网络异常、超时、
location 归一化、Key 优先级、无 Key 不注册工具、工具成功 / 失败 JSON。

## 后续可扩展

- 逐小时预报（`/v3/weather/hourly.json`）：行程时间轴更细的降水 / 温度提示；
- 空气质量（`/v3/air/now.json`）：AQI、PM2.5，配合生活指数给出更完整的出行建议；
- 天气预警（`/v3/weather/alarm.json`）：台风 / 暴雨提醒，规划时主动规避；
- 15 天预报 / 历史天气：需要更高套餐，可在同一 `SeniverseClient` 里加方法复用错误处理。
