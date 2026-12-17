# Tavily 联网搜索模块（Web_Search）

让 Agent 通过 [Tavily Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search)
联网检索**实时信息**：景点门票价格、开放时间、最新攻略、交通政策等会随时间变化的内容。

> 本模块只负责「发请求 + 解析 + 错误翻译 + 封装成 LangChain 工具」；
> 对话流程、工具循环、SSE 推送由 `app/agents/` 与 `app/services/tools/` 负责。

## 目录结构

```text
backend/app/Web_Search/
├─ __init__.py      # 对外公开契约（主程序只从这里导入）
├─ exceptions.py    # WebSearchError / WebSearchNotConfiguredError / WebSearchUpstreamError
├─ schemas.py       # SearchItem / SearchResult（响应数据结构）
├─ client.py        # TavilyClient、resolve_api_key（HTTP 调用 + 错误映射）
├─ tools.py         # build_web_search_tools（LangChain async 工具工厂）
└─ README.md        # 本文档
```

## 模块职责

| 文件 | 职责 |
| --- | --- |
| `client.py` | 用 `httpx.AsyncClient` 调 `POST /search`；夹取参数；截断正文；把网络 / HTTP / 返回体异常翻译成可读中文 |
| `exceptions.py` | 三个领域异常，消息都可直接展示给用户；上游报错文本先脱敏、再截断，绝不含 Key |
| `schemas.py` | 解析后的结果结构，`SearchResult.to_payload()` 生成工具返回的 JSON 字典 |
| `tools.py` | 未配置 Key 返回 `[]`；配置了返回 1 个 `tavily_search` async 工具；工具内部兜底，绝不向 LangGraph 抛异常 |

## Tavily Search 接口

- **地址**：`POST https://api.tavily.com/search`（可被 `TAVILY_BASE_URL` 覆盖）
- **鉴权**：请求头 `Authorization: Bearer <API Key>`，Key **不放进**请求体
- **请求头**：`Content-Type: application/json`（客户端还会带 `Accept: application/json`）

请求字段（本模块实际发送）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `query` | string | 检索词，不能为空 |
| `search_depth` | `"basic"` / `"advanced"` | basic 更快更便宜；advanced 抓取更深入 |
| `topic` | `"general"` / `"news"` | news 适合近期动态 |
| `max_results` | int | 官方 0~20；本工具夹取到 1~10 控制 token |
| `include_answer` | bool | 是否附带 Tavily 生成的归纳答案，默认 false |
| `include_raw_content` | bool | 固定 false（正文已截断，原始页面内容太大） |
| `days` | int | **仅 topic=news** 时发送，夹取到 1~365 |

成功响应片段（HTTP 200）：

```json
{
  "query": "杭州西湖 门票",
  "answer": null,
  "results": [
    {
      "title": "西湖门票与开放时间",
      "url": "https://example.com/xihu",
      "content": "西湖景区大部分免费，部分景点单独收费……",
      "score": 0.81,
      "raw_content": null,
      "published_date": null
    }
  ],
  "response_time": 1.2,
  "request_id": "req-1"
}
```

注意：`results` 可能为空数组，这是**成功**结果（模型可换 query 再搜），不报错。

## 配置方式

Key 优先级：**请求体配置 > `backend/.env` > 空**，与高德 / 心知天气等模块一致。

1. 前端「设置」页：服务设置里填 Tavily API Key（随 `POST /api/chat/stream` 的
   `config.services.tavilyKey` 传到后端，对应 `ServiceKeys.tavily_key`）；
2. 或编辑 `backend/.env`（已被 git 忽略）：

   ```dotenv
   TAVILY_API_KEY=tvly-xxxxxxxx
   # 一般不用改；换成代理 / 测试地址时才填
   TAVILY_BASE_URL=https://api.tavily.com
   THIRD_PARTY_TIMEOUT_SECONDS=15
   ```

Key 为空时 `build_web_search_tools()` 返回 `[]`：Agent 不注册工具，只靠模型自身知识回答，
也不会在对话开始时报错。解析失败（未配置）抛 `WebSearchNotConfiguredError`，文案提示去设置页或改 `.env`。

## Agent 工具

`build_web_search_tools(config: TravelConfig | None = None, *, transport=None) -> list[BaseTool]`

- 无 Key → `[]`
- 有 Key → `[tavily_search]`（async 工具，返回紧凑 JSON 字符串）

工具签名：

```text
tavily_search(query: str,
              max_results: int = 5,
              search_depth: Literal["basic", "advanced"] = "basic",
              topic: Literal["general", "news"] = "general",
              days: int | None = None) -> str
```

参数夹取：`max_results` 1~10；`days` 仅在 `topic="news"` 时生效，且夹取到 1~365。

返回示例（成功）：

```json
{"ok": true, "query": "杭州西湖 门票", "answer": null,
 "results": [{"title": "西湖门票与开放时间", "url": "https://example.com/xihu",
              "content": "西湖景区大部分免费……", "score": 0.81}],
 "result_count": 1, "response_time": 1.2}
```

失败示例（不会抛异常，模型能读到 `error` 后自行决定是否换关键词）：

```json
{"ok": false, "error": "Tavily API Key 无效或未授权，请检查设置页的 Tavily Key。"}
```

### 模型什么时候该用搜索

- 门票价格、优惠政策、预约方式；
- 开放时间、闭馆日、节假日安排；
- 最新攻略、季节限定活动、交通 / 签证政策等时效性信息。

指南：`query` 写具体（含城市与对象，如「杭州西湖 2025 门票价格 预约」）；
引用搜索结果回答时**注明来源 URL 与查询时间**，搜不到就如实说明，不要编造。

## 错误处理

上游报错文本先经 `redact_secrets()` 脱敏并截断到约 200 字，再按状态码映射为中文文案；
网络类异常统一包成 `WebSearchUpstreamError`，工具层转成 `{"ok": false, "error": ...}`。

| 情况 | 返回文案（节选） |
| --- | --- |
| 网络不通 / ConnectTimeout | 无法连接 Tavily 服务（网络异常），请检查网络后重试。 |
| 读超时 | Tavily 搜索请求超时，请稍后重试。 |
| HTTP 401 | Tavily API Key 无效或未授权，请检查设置页的 Tavily Key。 |
| HTTP 403 | Tavily 拒绝访问（HTTP 403），请检查 Key 权限。 |
| HTTP 429 | Tavily 请求频率或额度超限，请稍后重试。 |
| HTTP 400 / 422 | Tavily 请求参数不合法：{脱敏后的 detail} |
| HTTP 5xx | Tavily 服务暂时不可用（HTTP {code}），请稍后重试。 |
| 其它非 200 | Tavily 返回 HTTP {code}：{脱敏 body 前 200 字} |
| 非合法 JSON | Tavily 返回的不是合法 JSON。 |
| 返回结构不合法 | Tavily 返回的搜索数据格式不合法。 |
| results 为空 | 不报错：`ok=true`、`result_count=0` |

## 成本与 token 提示

- 计费单位是 **credit**：`search_depth="basic"` **1 credit / 次**，`advanced` **2 credits / 次**；
  具体额度以 Tavily 账户页为准，额度耗尽会返回 429。
- 本工具默认 `max_results=5` 且硬性夹取到 1~10，避免一次塞给模型过多网页正文；
  需要更深入内容时再用 `advanced`，不要对简单问题反复调用。
- 每条 `content` 去空白后最多 **1200 字符**，超出追加「…（已截断）」，防止单条结果挤爆上下文。
- 标题去首尾空白；`url` 原样返回，便于在回答里给出可点击来源。

## 测试

全部离线（`httpx.MockTransport` 伪造响应，不访问真实网络，也不读真实 `.env`）：

```powershell
cd D:\Test_Project\Travel_helper\backend
..\.venv\Scripts\python.exe -m pytest tests\test_web_search.py -q
```

覆盖：成功解析与请求字段、max_results / days 夹取、content 截断、401/429/400/5xx、
网络异常、超时、非 JSON、空结果、Key 优先级、工具工厂与 `ainvoke` 成功 / 失败、
错误文案不含 Key 等。

## 后续可扩展

- **Tavily Extract**（`POST /extract`）：对已选中的 URL 抓取正文，适合「深入读某一篇攻略」；
- **Tavily Crawl**（`POST /crawl`）：从一个站点批量抓取页面，适合构建攻略知识库；
- 把搜索结果写入 Qdrant 后做 RAG，减少重复搜索与 token 消耗。
