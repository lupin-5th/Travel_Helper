# 行迹 AI · 智能旅行规划助手

> 让旅行规划不止于一段回答——把自然语言需求变成看得见、改得了、带得走的旅行方案。

**行迹 AI（Travel Helper）** 是一个面向智能旅行规划场景的全栈项目。用户只需用自然语言描述目的地、日期、偏好和预算，系统便会结合大模型的推理能力、实时旅行工具与本地旅游知识库，生成一份可以继续编辑的**行程、预算和地图**。

项目采用「**对话是入口，行程 / 预算 / 地图 / 知识库是展开面**」的产品形态：前端用流式对话承载交互，后端用 LangGraph Agent 编排模型、工具和知识检索，再通过结构化数据把 AI 的回答落到真实可用的旅行工作台中。

## 功能亮点

| 能力 | 说明 |
| --- | --- |
| **流式智能规划** | 支持自然语言多轮对话，Markdown 内容通过 SSE 实时输出；模型可选择本地 **Ollama** 或云端 **硅基流动 SiliconFlow**。 |
| **真实旅行工具** | 通过 **高德地图**查询地点与路线，通过 **心知天气**获取实况、预报和生活指数，通过 **Tavily** 联网搜索票价、开放时间与旅行攻略。 |
| **本地知识库 RAG** | 将旅游**攻略**与**旅行心得**分别建立 Qdrant 向量集合，结合城市过滤、阈值、配额和 MMR 去冗余，在回答前注入检索到的参考资料。 |
| **结构化旅行方案** | 模型可通过工具保存行程与预算，也支持回答结束后的兜底提取；行程点位可自动经高德地理编码并生成路线，用于地图展示。 |
| **行程管理与自动同步** | 行程按城市分组保存，支持修改日期、景点、顺序与花费；保存后由后端自动重算预算、重建预算明细，并在有高德 Key 时重建地图。 |
| **多格式导出** | 已保存的行程和预算可由后端生成 A4 PDF 或 PNG 长图，前端只负责下载，不伪造导出结果。 |
| **完整的多端界面** | 对话、行程、预算、地图、知识库、设置六个视图；支持深色 / 浅色主题，以及桌面、平板和手机布局。 |
| **面向真实环境的工程化** | 长对话上下文自动压缩；SQLite 持久化会话与结构化数据；未配置的服务自动降级；日志和错误信息对密钥脱敏；337 项后端离线测试。 |

## 系统架构

```mermaid
flowchart LR
    subgraph Browser["前端 · React + TypeScript"]
        UI["对话 / 行程 / 预算 / 地图 / 知识库 / 设置"]
    end

    subgraph Server["后端 · FastAPI + LangGraph"]
        API["REST + SSE 接口"]
        AGENT["LangGraph Agent"]
        CTX["会话与上下文管理"]
        STRUCT["行程 / 预算 / 地图管线"]
        EXPORT["PDF / PNG 导出"]
    end

    LLM["Ollama / SiliconFlow"]
    TOOLS["高德地图 / 心知天气 / Tavily"]
    RAG["Qdrant + 本地 JinaCLIP"]
    DB[("SQLite")]

    UI -->|"HTTP + SSE"| API
    API --> CTX
    API --> AGENT
    AGENT --> LLM
    AGENT --> TOOLS
    AGENT -.->|"RAG 开启时固定前置检索"| RAG
    AGENT --> STRUCT
    API --> EXPORT
    CTX --> DB
    STRUCT --> DB
```

一次规划的典型链路：

1. 用户在前端输入旅行需求，前端附带当前模型、供应商与第三方服务配置调用 `POST /api/chat/stream`。
2. 若启用 RAG，后端先执行一次固定前置的知识库检索，再由 LangGraph Agent 决定直接回答或调用高德、心知天气、Tavily 等工具。
3. 回答以 SSE 事件持续推送：`status` → `tool` / `chunk` → `itinerary` / `budget` / `map` → `done`。
4. 前端将文本片段实时渲染为 Markdown，并在行程、预算和地图视图中同步呈现结构化结果；后端同时保存会话、行程、预算和地图。
5. 用户可以继续修改行程，也可以导出 PDF 或图片。

## 技术栈

| 层次 | 技术选型 |
| --- | --- |
| **前端** | React 19、TypeScript 5.9、Vite 7、Tailwind CSS 4、react-markdown + remark-gfm |
| **前端交互** | 自研轻量组件、原生哈希路由、纯 SVG 预算环形图、高德 JS API 2.0 按需加载 |
| **后端** | Python 3.11.9、FastAPI、Uvicorn、Pydantic 2、pydantic-settings、httpx |
| **Agent / LLM** | LangGraph、LangChain、langchain-ollama、langchain-openai |
| **知识库与向量模型** | Qdrant、PyTorch、Transformers、timm、safetensors、jina-clip-v2 文本塔（1024 维） |
| **数据与导出** | SQLite、reportlab（PDF）、Pillow（PNG） |
| **测试** | pytest、pytest-asyncio、`httpx.MockTransport` |

Python 依赖已在 [requirements.txt](requirements.txt) 中精确锁定到当前虚拟环境的全部 100 个发行包；前端依赖由 [frontend/package-lock.json](frontend/package-lock.json) 锁定。

## 项目结构

```text
Travel_helper/
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI 入口、CORS、异常处理、RAG 预热
│   │   ├── config.py           # backend/.env 配置与 SecretStr
│   │   ├── security.py         # 密钥脱敏
│   │   ├── api/                # chat / providers / health / artifacts / trips / knowledge
│   │   ├── agents/             # LangGraph 图、提示词、流式转译
│   │   ├── conversation/       # SQLite 多轮会话存储
│   │   ├── context/            # token 估算、窗口管理、增量摘要压缩
│   │   ├── Traffic/            # 高德地理编码与路线规划
│   │   ├── Weather/            # 心知天气实况、预报、生活指数
│   │   ├── Web_Search/         # Tavily 联网搜索
│   │   ├── knowledge/          # 切分、嵌入、Qdrant 存取、检索与 RAG API
│   │   ├── artifacts/          # 行程 / 预算 / 地图的提取、存储与编辑
│   │   ├── exporting/          # PDF / PNG 渲染
│   │   ├── trips/              # 按城市管理行程索引
│   │   └── services/           # 模型供应商与工具注册表
│   ├── tests/                  # 离线测试
│   ├── .env.example            # 后端配置模板
│   ├── run.py                  # 本地启动入口
│   └── README.md               # 后端详细说明
├── frontend/
│   ├── src/
│   │   ├── components/         # chat / itinerary / budget / map / knowledge / settings 等
│   │   ├── hooks/              # 对话、会话、知识库、主题等业务编排
│   │   ├── lib/                # HTTP/SSE 适配器、高德加载、校验、本地存储
│   │   ├── router/             # 哈希路由
│   │   ├── types/              # 领域类型与 TravelAgentApi 契约
│   │   └── App.tsx
│   ├── .env.example            # 前端环境变量模板
│   ├── package.json
│   └── README.md               # 前端详细说明
├── requirements.txt            # Python 完整依赖锁定
├── .gitignore
└── README.md
```

以下目录仅用于本地开发，**不纳入公开仓库**：

- `knowledge/`：私有旅游知识库语料；
- `embedding_model/`：本地 jina-clip-v2 模型，体积较大；
- `docs/`、`.venv/`、`backend/data/`、`frontend/dist/` 等本地文档、环境与运行产物。

## 快速开始

### 环境要求

- **推荐基线：Windows x64 + CPython 3.11.9**。当前 [requirements.txt](requirements.txt) 按原 `.venv` 的 Windows x64 环境精确锁定；其他平台请重新生成依赖锁定。
- **Node.js**：需要 `^20.19.0 || >=22.12.0`（Vite 7 的要求），使用 npm 安装前端依赖。
- **模型供应商（二选一）**：本机 Ollama 服务，或可用的硅基流动 API Key。
- **可选能力**：高德、心知天气、Tavily 的 Key 均可不填；启用本地知识库还需要私有语料、本地向量模型和 Qdrant。

### 1. 安装 Python 依赖

在项目根目录执行：

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 2. 配置并启动后端

```powershell
Copy-Item backend\.env.example backend\.env
```

按实际环境编辑 `backend/.env`。如果使用本地 Ollama，至少确认供应商与模型配置，例如：

```dotenv
DEFAULT_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=qwen2.5:7b

# 公开仓库未包含私有 knowledge/ 和 embedding_model/，首次体验建议先关闭 RAG
RAG_ENABLED=false
RAG_WARMUP=false
```

`OLLAMA_MODEL` 的值请替换为本机已拉取的模型。若使用硅基流动，将 `DEFAULT_PROVIDER` 改为 `siliconflow`，并填写 `SILICONFLOW_API_KEY` 与 `SILICONFLOW_MODEL`。也可以稍后在前端「设置」中填写，页面配置优先于 `backend/.env` 的默认值。

```powershell
Set-Location backend
..\.venv\Scripts\python.exe run.py
```

后端默认运行在 `http://127.0.0.1:8000`，FastAPI 交互式接口文档位于 `http://127.0.0.1:8000/docs`。

### 3. 启动前端

另开一个终端，在项目根目录执行：

```powershell
Set-Location frontend
npm ci
Copy-Item .env.example .env
```

编辑 `frontend/.env`：

```dotenv
VITE_API_BASE_URL=http://127.0.0.1:8000
# 可选：高德 JS API 安全密钥
# VITE_AMAP_SECURITY_CODE=
```

然后启动开发服务器：

```powershell
npm run dev
```

浏览器访问 `http://localhost:5173`。首次打开后可在「设置」中选择模型、填写服务密钥并清除不需要的本地缓存；这些配置保存在浏览器 `localStorage` 中。

## 配置说明

| 配置位置 | 用途 | 是否上传 |
| --- | --- | --- |
| `backend/.env` | 服务监听、模型默认值、第三方服务密钥、SQLite / Qdrant / RAG 参数 | 否，已被忽略 |
| `backend/.env.example` | 后端完整配置模板，不含真实密钥 | 是 |
| `frontend/.env` | 后端地址 `VITE_API_BASE_URL`、可选高德安全密钥 | 否，已被忽略 |
| `frontend/.env.example` | 前端配置模板 | 是 |

常用后端配置：

- **模型**：`DEFAULT_PROVIDER`、`OLLAMA_BASE_URL`、`OLLAMA_MODEL`、`SILICONFLOW_API_KEY`、`SILICONFLOW_MODEL`
- **外部工具**：`AMAP_API_KEY`、`XINZHI_API_KEY`、`TAVILY_API_KEY`
- **会话与上下文**：`CONVERSATION_DB_PATH`、`CONTEXT_WINDOW_TOKENS`、`CONTEXT_TRIGGER_FRACTION`、`CONTEXT_KEEP_FRACTION`
- **RAG**：`RAG_ENABLED`、`RAG_WARMUP`、`KNOWLEDGE_ROOT`、`EMBEDDING_MODEL_PATH`、`QDRANT_URL` / `QDRANT_PATH`

完整配置项与默认值见 [backend/.env.example](backend/.env.example)；前端变量见 [frontend/.env.example](frontend/.env.example)。

## 可选能力：启用本地知识库（RAG）

私有知识库和本地嵌入模型不会随仓库分发。需要启用时，请自行准备：

1. **私有语料**：放在根目录 `knowledge/`，按 `Travel_Guide/<city>/docs/`（攻略）和 `Travel_Insights/<city>/docs/`（心得）组织，并用 `knowledge/cities.json` 维护城市别名。
2. **本地模型**：将 jina-clip-v2 放入根目录 `embedding_model/`，或通过 `EMBEDDING_MODEL_PATH` 指向其他位置。
3. **向量数据库**：启动 Qdrant 服务并配置 `QDRANT_URL`（默认 `http://127.0.0.1:6333`），或清空 `QDRANT_URL` 并设置 `QDRANT_PATH` 使用本地嵌入式模式。

在 `backend/.env` 中开启 `RAG_ENABLED=true` 后，可在 `backend/` 下重建索引：

```powershell
..\.venv\Scripts\python.exe -m app.knowledge.ingest --all --recreate
```

RAG 检索会在每轮对话前固定执行一次，结果作为「知识库参考」注入提示词；若模型、语料或 Qdrant 不可用，系统会降级为无知识库回答，不阻断主对话。实现细节与调参方法见 [知识库说明](backend/app/knowledge/README.md)。

## 测试与检查

后端测试完全离线运行：第三方 HTTP 使用 `httpx.MockTransport`，模型使用脚本化假实现，嵌入使用确定性假实现，Qdrant 使用临时嵌入式实例，不访问真实网络，也不需要 API Key。

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m pytest -q
```

当前基线的验证结果：**337 项测试全部通过**。前端提供以下检查与构建命令：

```powershell
Set-Location frontend
npm run typecheck
npm run build
```

## 设计原则与安全说明

- **结果可信**：前端不内置示例行程、预算、地图点位或知识库条目；后端也不伪造工具结果。缺少配置或调用失败时，界面展示真实空状态或可读错误。
- **按需启用工具**：未配置 Key 的第三方服务不会注册对应工具；RAG 故障或超时不会阻断对话。
- **密钥不硬编码**：仓库中只提交空模板。后端使用 `SecretStr` 保存密钥，并在日志、异常和响应中对密钥脱敏。
- **谨慎保护隐私**：请勿提交 `backend/.env`、前端本地环境文件、`backend/data/` 中的会话数据库，以及私有 `knowledge/` 语料和带定位元数据的照片。
- **前端密钥提示**：用户在设置页填写的 API Key 保存在当前浏览器的 `localStorage`，并随请求发送给 `VITE_API_BASE_URL` 指向的后端。请只将其指向可信的自有后端，生产部署应使用 HTTPS；在公共设备上可通过「设置 → 本地数据」清除缓存与密钥。

## 更多文档

- [后端详细说明](backend/README.md)：Agent、多轮对话、上下文窗口、外部工具、行程管理与接口列表。
- [前端详细说明](frontend/README.md)：页面结构、流式协议、交互与配置说明。
- [知识库实现说明](backend/app/knowledge/README.md)：切分、嵌入、检索、降级与调参。

---

如果这个项目让你更接近下一段旅程，欢迎从一次对话开始，规划属于你的「行迹」。
