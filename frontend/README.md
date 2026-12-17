# 行迹 AI · 智能旅行规划助手（前端）

一个多视图的智能旅行规划 Web 前端：左侧导航栏切换「对话 / 行程 / 预算 / 地图 / 知识库 / 设置」六个视图，
对话视图实时流式渲染 LLM 的 Markdown 输出，其余视图把后端返回的结构化数据（行程、预算、点位路线、知识库）展开成完整页面。

技术栈：**React 19 + TypeScript + Vite 7 + TailwindCSS 4 + react-markdown**。
没有引入 Redux、路由库、组件库运行时、图表库等额外依赖；`shadcn/ui` 风格的 Button / Input / Dialog / Toast / Combobox 均为轻量自研，环形图是纯 SVG。

> 设计原则：**UI 只是外壳**。所有行程、预算、地图点位、知识库列表、模型回复都来自后端；前端不写死示例行程、不伪造地图点位、不伪造 LLM 返回、不伪造“测试成功/导出成功”。

---

## 快速开始

```bash
cd frontend
npm install
cp .env.example .env   # 配置 VITE_API_BASE_URL（后端地址）
npm run dev            # http://localhost:5173
```

其他命令：

```bash
npm run typecheck   # tsc --noEmit
npm run build       # 类型检查 + 生产构建
npm run preview     # 预览 dist
```

### 环境变量

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `VITE_API_BASE_URL` | 是（真正对话时） | 自有后端地址，例如 `http://127.0.0.1:8000` |
| `VITE_AMAP_SECURITY_CODE` | 否 | 高德 JS API 安全密钥（新版 Key 通常需要） |

未配置 `VITE_API_BASE_URL` 时页面可以正常浏览、编辑并保存本地配置；点击发送会明确提示“尚未配置后端服务地址”，不会用假数据填充对话。

---

## 页面结构与路由

哈希路由（零依赖，支持刷新与前进/后退）：

| 路由 | 视图 | 内容 |
| --- | --- | --- |
| `#/chat` | 对话 | 会话侧边栏 + 流式 Markdown 对话 + 可收起的行程辅助面板 |
| `#/itinerary` | 行程 | 按天时间轴展示景点；增删 / 排序 / 修改通过回调提交后端 |
| `#/budget` | 预算 | 环形占比 + 分类条形 + 完整明细表 + 导出 |
| `#/map` | 地图 | 高德 JS API 大图 + 按天分组的点位列表（点击联动信息窗体） |
| `#/knowledge` | 知识库 | 拖拽上传攻略 + 集合搜索 / 删除 |
| `#/settings` | 设置 | 模型供应商、第三方服务、外观、本地数据、关于 |

```
┌──────┬──────────────┬──────────────────────────────┬──────────────────┐
│ 导航  │ Sidebar      │ 视图区                         │ 行程辅助面板      │
│ 74px │ 300px        │ 对话 / 行程 / 预算 / 地图 …      │ 360px（仅对话）   │
│      │              │                              │                  │
│ 对话  │ 新建行程      │ PageHeader                   │ 地图预览          │
│ 行程  │ 历史行程      │ 页面主体（滚动）               │ 预算明细          │
│ 预算  │ 删除会话      │                              │ 导出 PDF / 图片   │
│ 地图  │ 系统配置 ▸    │                              │ 编辑行程入口      │
│ 知识库│              │                              │                  │
│ 设置  │              │                              │                  │
└──────┴──────────────┴──────────────────────────────┴──────────────────┘
```

- **桌面端**（`≥ 1280px`）：导航栏 + 对话视图的侧边栏与行程面板常驻；其他视图为整页布局。
- **平板 / 手机**：`< 1280px` 行程面板变右侧抽屉；`< 768px` 侧边栏变左侧抽屉，并出现底部标签栏。
- **主题**：深色 / 浅色 / 跟随系统，可在导航栏或设置页切换。
- 欢迎页的 3 条 prompt 只是输入模板，点击仅填入输入框；「配置状态」胶囊读取的是本地真实配置。

---

## 回调 / 接口约定（重点）

核心编排在 `src/hooks/useTravelWorkspace.ts`，后端适配器接口在 `src/types/index.ts` 的 `TravelAgentApi`，默认实现是 `src/lib/agent/httpAgentApi.ts`（真实 `fetch` + SSE，**没有 mock**）。

| 约定回调 | 代码位置 | 说明 |
| --- | --- | --- |
| `onSendMessage(userPrompt, config, context)` | `TravelAgentApi.onSendMessage` | 发送消息；`context.handlers` 用于流式回推；`config` 包含 provider、API Key、Qdrant 配置 |
| `onStreamChunk(chunk)` | `ChatStreamHandlers.onStreamChunk` | 流式 Markdown 片段，实时追加到当前助手消息 |
| `onStatusChange(phase)` | `ChatStreamHandlers.onStatusChange` | `thinking / streaming / tool` 状态 |
| `onToolCall(event)` | `ChatStreamHandlers.onToolCall` | 工具调用状态，UI 显示：Tavily 搜索 / 心知天气 / 本地旅游知识库检索 / 高德路线 |
| `onItinerary(itinerary)` | `ChatStreamHandlers.onItinerary` | 结构化行程（按天 + 景点），渲染行程页 |
| `onBudget(budget)` | `ChatStreamHandlers.onBudget` | 结构化预算 JSON，渲染预算页与侧栏卡片 |
| `onMapRender(geoPoints, routeData)` | `ChatStreamHandlers.onMapRender` | 点位 + 路线 GeoJSON，交给高德 JS API 渲染 |
| `onEditItinerary(action, spotId, context?)` | `TravelAgentApi.onEditItinerary` | 行程编辑入口：`add / remove / move / modify`；`context` 含 `sessionId`、`day`、`direction`；前端不做本地改写 |
| `onExport(type, context?)` | `TravelAgentApi.onExport` | `type: "pdf" \| "image"`；文件由后端生成，前端只触发回调 |
| `onSaveConfig(config)` | `TravelAgentApi.onSaveConfig` | 保存全部 Provider / API Key / Qdrant 配置 |
| `onKnowledgeUpload(file, cityName, kind?)` | `TravelAgentApi.onKnowledgeUpload` | 上传资料（Markdown / TXT）到 Qdrant；`kind: "guide" \| "insights"`（缺省 guide）；知识库 UI 的 prop 名为 `onUploadDoc` |
| `onDeleteCollection(collectionId)` | `TravelAgentApi.onDeleteCollection` | 删除知识库条目 |
| `onListModels(provider, config)` | `TravelAgentApi.onListModels` | 由后端代理拉取 Ollama / SiliconFlow 模型列表 |
| `onListKnowledgeCollections()` | `TravelAgentApi.onListKnowledgeCollections` | 读取知识库列表（接入后自动渲染） |
| `onGetItinerary(sessionId)` | `TravelAgentApi.onGetItinerary` | 行程页「刷新」时重新读取结构化行程 |

`TravelAgentApi` 通过 `App` 的 `api` 属性注入：

```tsx
<App api={myApi} /> // 默认使用 createTravelAgentApi()
```

页面与组件不直接调用 `fetch`，因此可以方便地替换成 WebSocket、gRPC-gateway 或其他流式传输。

---

## 默认后端接口（HTTP 适配器）

配置 `VITE_API_BASE_URL` 后，默认适配器会请求以下接口（可按实际后端调整 `src/lib/agent/httpAgentApi.ts`）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/chat/stream` | 发送消息，返回 `text/event-stream` |
| `POST` | `/api/providers/models` | body: `{ provider, config }`；返回 `{ models: string[] }` |
| `POST` | `/api/knowledge/documents` | multipart：`file`、`city` |
| `GET` | `/api/knowledge/collections` | 返回 `{ collections: [...] }` |
| `DELETE` | `/api/knowledge/collections/:id` | 删除集合 |
| `GET` | `/api/itinerary?sessionId=...` | 返回结构化行程（行程页刷新） |
| `POST` | `/api/itinerary/edit` | body: `{ action, sessionId, spotId, day, direction }` |
| `POST` | `/api/export` | body: `{ type, sessionId }`；返回 PDF/PNG 二进制 |

### 对话请求体

```json
{
  "message": "帮我规划杭州 3 天行程",
  "config": {
    "providers": {
      "active": "ollama",
      "ollama": { "baseUrl": "http://localhost:11434", "model": "qwen2.5:7b" },
      "siliconflow": { "apiKey": "sk-***", "model": "" }
    },
    "services": {
      "amapKey": "***",
      "xinzhiKey": "***",
      "tavilyKey": "***"
    },
    "qdrant": { "url": "http://localhost:6333", "collection": "travel_guides" }
  },
  "sessionId": "session_xxx",
  "history": [{ "role": "user", "content": "..." }]
}
```

> 安全提示：API Key 会随请求发给 `VITE_API_BASE_URL` 指向的自有后端，请勿把该地址配置为不可信第三方服务。
> 若前后端不同源，后端需要允许前端 Origin 的 CORS（开发环境通常是 `http://localhost:5173`）。

### SSE 流式协议

```text
event: status
data: {"phase":"thinking"}

event: chunk
data: {"content":"## 杭州 3 天行程\n\n"}

event: tool
data: {"id":"t1","tool":"tavily_search","status":"running","label":"正在调用 Tavily 搜索"}

event: tool
data: {"id":"t1","tool":"tavily_search","status":"completed"}

event: chunk
data: {"content":"| 日期 | 行程 |\n| --- | --- |\n..."}

event: itinerary
data: {"destination":"杭州","startDate":"2026-12-20","endDate":"2026-12-22","days":[{"day":1,"title":"西湖环线","date":"2026-12-20","spots":[{"id":"s1","name":"西湖断桥","startTime":"09:30","endTime":"11:00","category":"sight","address":"杭州市西湖区","cost":0,"notes":"建议早到避开人流"}]}]}

event: budget
data: {"currency":"CNY","items":[{"category":"tickets","amount":320,"note":"西湖游船"}],"total":3220}

event: map
data: {"points":[{"id":"p1","name":"西湖","lng":120.1504,"lat":30.2462}],"route":{"type":"LineString","coordinates":[[120.1504,30.2462],[120.16,30.25]]}}

event: done
data: {}
```

兼容性说明：

- `event` 字段也兼容写在 JSON 内的 `type`；
- `chunk` 兼容 `content` / `delta` / `text` 字段；
- `itinerary` 兼容 `days[].spots` 与扁平 `spots[]`（按 `day` 自动分组），字段兼容 `start_time` / `end_time` / `price` 等写法；
- `route` 兼容 `LineString` / `MultiLineString` / `Feature` / `FeatureCollection`，也兼容 `polyline: [[lng, lat], ...]`；
- `map` 事件兼容 `points` / `geoPoints`；
- 流结束未发送 `done` 时按完成处理；解析失败会显示错误状态，不会伪造内容。

支持的工具名与状态文案映射（`src/lib/constants.ts`）：

| tool | running | completed |
| --- | --- | --- |
| `tavily_search` | 正在调用 Tavily 搜索 | Tavily 搜索完成 |
| `xinzhi_weather` | 正在查询心知天气 | 心知天气查询完成 |
| `qdrant_knowledge` | 正在检索本地旅游知识库 | 本地旅游知识库检索完成 |
| `amap_route` | 请求高德地图路线 | 高德地图路线获取完成 |

未识别的 tool 会回退显示 `正在调用 {tool}`，后端可自由扩展。

---

## 配置与持久化

配置入口有两处，字段完全一致、共用同一套表单组件：

- 侧边栏「系统配置」：紧凑面板，适合边对话边调整；
- 「设置」页面：完整布局，额外提供外观、本地数据与接口约定说明。

| 分组 | 字段 |
| --- | --- |
| 模型供应商 | Ollama（本地地址 + 模型下拉/手输，无需 Key）/ 硅基流动（API Key + 模型）；“新增供应商”只弹出骨架 |
| 第三方服务 | 高德地图、心知天气、Tavily 搜索、Qdrant 地址与集合名；Key 使用密码框掩码 + 显示切换；仅做非空/基础长度校验，**不做连通性测试** |
| 知识库 | 上传城市攻略文档、查看/删除集合；列表只来自后端 |

所有配置通过 `onSaveConfig` 保存至：

```text
travel-planner:config:v1    # Provider / 密钥 / Qdrant
travel-planner:theme        # light | dark（system 时移除）
travel-planner:sessions:v1  # 会话本地缓存（后续可替换为后端会话 API）
```

「设置 → 本地数据」可一键清除会话缓存与全部密钥。

> 当前会话列表使用 localStorage 保存用户真实产生的会话，这是临时的客户端缓存方案；接入后端会话接口后，把 `src/lib/storage.ts` 中的 `loadSessionState` / `saveSessionState` 替换为 API 即可。

---

## 地图渲染（高德 JS API）

- Key 来自「第三方服务 → 高德地图 API Key」；
- 只有 `onMapRender` 返回数据后才动态加载 `https://webapi.amap.com/maps?v=2.0&key=...`，不预加载，不构造假点位；
- 支持深色地图样式（`amap://styles/dark`），地图页支持点位列表与信息窗体联动；
- 未配置 Key / 脚本加载失败 / 尚无数据都会显示对应真实状态；
- 若高德 Key 需要安全密钥，在 `.env` 中配置 `VITE_AMAP_SECURITY_CODE`，会写入 `window._AMapSecurityConfig`。

---

## 目录结构

```
frontend/
├─ .env.example
├─ index.html                  # 首屏主题脚本 / SEO
├─ package.json
├─ vite.config.ts
└─ src/
   ├─ main.tsx                 # ToastProvider + App
   ├─ App.tsx                  # 导航栏 + 视图路由 + 抽屉 / 回调接线
   ├─ index.css                # Tailwind v4 tokens / Markdown / 动画
   ├─ router/
   │  └─ useViewRoute.ts       # 哈希路由（#/chat、#/itinerary …）
   ├─ types/
   │  ├─ index.ts              # 领域类型 + TravelAgentApi 契约
   │  └─ amap.d.ts             # 高德最小类型声明
   ├─ lib/
   │  ├─ agent/
   │  │  ├─ httpAgentApi.ts    # 真实 HTTP/SSE 适配器（默认实现）
   │  │  └─ index.ts
   │  ├─ amap.ts               # 高德 JS API 动态加载
   │  ├─ config-validation.ts  # 配置表单校验
   │  ├─ constants.ts          # Provider / Tool / 预算类别 / 默认配置
   │  ├─ storage.ts            # localStorage 持久化 + 会话清洗
   │  └─ utils.ts
   ├─ hooks/
   │  ├─ useTravelWorkspace.ts # 业务编排：流式接收 / 配置 / 知识库 / 导出
   │  ├─ useSessions.ts        # 会话 reducer + 本地缓存
   │  ├─ useKnowledgeUpload.ts # 知识库上传表单共享逻辑
   │  ├─ useTheme.ts
   │  └─ useMediaQuery.ts
   └─ components/
      ├─ ui/                   # Button / Input / Dialog / Toast / Combobox / Icons
      ├─ layout/               # NavRail / MobileTabBar / PageHeader / 通用卡片
      ├─ sidebar/              # 会话列表 / 侧边栏系统配置
      ├─ chat/                 # 消息流 / Markdown / 工具状态 / 输入框 / 欢迎页
      ├─ trip/                 # 行程辅助面板 / 地图预览 / 预算卡片 / 导出
      ├─ itinerary/            # 行程页
      ├─ budget/               # 预算页 + SVG 环形图
      ├─ map/                  # 地图页
      ├─ knowledge/            # 知识库页
      └─ settings/             # 设置页
```

---

## 已知边界 / 待后端接入

| 功能 | 当前状态 | 待接入 |
| --- | --- | --- |
| 对话与流式 Markdown | 完成 | `POST /api/chat/stream` SSE |
| 工具状态（Tavily / 天气 / Qdrant / 高德） | 完成 | 由后端推送 `tool` 事件 |
| 行程页（按天时间轴） | 完成 | 由后端推送 `itinerary` 事件或 `GET /api/itinerary` |
| 预算页（环形图 / 明细表） | 完成 | 由后端推送 `budget` 事件或结构化 JSON |
| 地图页（点位 / 路线） | 完成 | 由后端推送 `map` 事件（GeoJSON） |
| 导出 PDF / 图片 | 回调已绑定 | 后端 `/api/export` 生成文件 |
| 行程编辑（增删 / 排序 / 修改） | 仅占位回调 | 后端 itinerary 接口 / 独立编辑器 |
| 知识库列表与上传 | 完成 | 后端 `/api/knowledge/*`（列表 / 上传 md·txt / 删除）；对话时后端先做一次知识库检索 |
| 模型下拉列表 | 回调与刷新按钮已就绪 | 后端代理 Ollama/SiliconFlow 模型列表 |
| 会话历史 | localStorage 临时缓存 | 后端会话 API |

前端不包含任何硬编码的行程、预算、地图点位、知识库条目或“连通测试成功”提示。
