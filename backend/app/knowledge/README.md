# 知识库（RAG）· `app/knowledge/`

本地旅游知识库检索：把 `knowledge/` 下的**攻略**与**心得**切分、向量化后写入 Qdrant，
对话时每轮**固定**检索一次，把真实素材注入系统提示词，让模型基于资料回答并标注来源。

```
用户问题 ──► 向量化(JinaCLIP) ──► Qdrant 两集合并行召回 ──► 阈值/配额/MMR ──► 提示词「知识库参考」──► 大模型
                    ▲                                                                    │
                    └────────────── 入库：knowledge/*.md 切分 → 向量 → payload ───────────┘
```

## 一、两个集合（按资料类型分）

| 集合 | 语料目录 | 内容 | 用途 |
| --- | --- | --- | --- |
| `travel_guide` | `knowledge/Travel_Guide/<city>/docs/` | 攻略：行程、票价、路线、美食清单 | 可执行的事实性信息 |
| `travel_insights` | `knowledge/Travel_Insights/<city>/docs/` | 心得：游记、体验、氛围描写 | 主观体验参考 |

城市放在 payload 的 `city` / `city_slug` 里，用过滤条件查询 —— 加城市只加数据，不改结构。
两个集合共用同一套嵌入模型与维度，分数可比，可以融合后统一排序。

集合名可用 `QDRANT_COLLECTION_GUIDE/INSIGHTS` 改；前端设置页的 `qdrant.collection` 是**前缀**
（填 `mykb` → `mykb_guide` / `mykb_insights`）。

## 二、嵌入模型（`embedding_model/`）

`embedding_model/` 是 **jina-clip-v2**：文本塔 = jina-embeddings-v3 的 Jina-XLM-RoBERTa
（多语言、8194 token、1024 维、Matryoshka），视觉塔是 EVA02-L14。本项目只用文本塔。

两个关键工程处理（见 `embedder.py`）：

1. **LoRA 一次性合并**：checkpoint 的文本塔用 `torch.nn.utils.parametrize` 包装了
   `retrieval.query` 适配器（rank=4、alpha=4 → scaling=1，只有一个适配器）。官方实现每次
   forward 都会现场物化整张权重矩阵（embedding 250k×1024 + 24 层线性层），实测单条 query
   要 **1.5s**。加载后把适配器加进基权重并清零适配器，再关掉默认适配器、释放视觉塔：
   - 单条 query **0.23s**（float32），输出与原实现逐位一致（delta = 0.0）；
   - 内存从 ~4GB 降到 ~3.8GB（float32）/ 1.7GB（float16）。
2. **非对称编码**：资料侧 `encode_text(texts)` 不加指令；查询侧
   `encode_text(query, task="retrieval.query")` 加官方指令前缀（与模型卡 README 一致）。

首次运行会通过 `trust_remote_code` 从 hf 镜像拉取模型代码（几份 .py + config，几百 KB）。
本机直连 `huggingface.co` 证书失败，默认走 `HF_ENDPOINT=https://hf-mirror.com`；拉过一次后走
transformers 模块缓存，设 `EMBEDDING_OFFLINE=true` 即可完全离线。

| 精度 | 单条 query | 整库入库（11 片段） | 内存 | 说明 |
| --- | --- | --- | --- | --- |
| `float32`（默认） | 0.23s | ~30s | ~3.8GB | 推荐 |
| `float16` | 0.68s | ~3 分钟 | ~1.7GB | 和 Ollama 抢内存时用；CPU fp16 批量编码很慢 |

两种精度输出向量余弦 0.9995+、检索分数差 ≤0.0002；**换精度后建议 `--recreate` 重建索引**。

## 三、切分规则（`chunking.py`）

1. **链接清洗**：攻略里三条携程跟踪链接共占全文 39% 的字符，入库前把
   `[携程](https://...)` 压成 `携程`，URL 收进 payload 的 `source_urls` 用于溯源（图片 URL 不收）。
2. **按标题切节**：`## Day1…` / `### 方案 A` 天然是检索单元，小节标题拼成
   `Day1｜泉水核心线` 这类引用标签；游记没有小标题就按段落合并。
3. **节内打包**：目标 420 字符、重叠 60，超长段落按句末标点递归切；过短碎片尽量并入相邻片段
   （不越过上限）。当前语料切出 **8（攻略）+ 3（心得）= 11 个片段**。

## 四、入库（`ingest.py`）

```powershell
cd backend
# 全量重建（改切分 / 换模型 / 换精度后必用）
..\.venv\Scripts\python.exe -m app.knowledge.ingest --all --recreate
# 只入库某类 / 某城市
..\.venv\Scripts\python.exe -m app.knowledge.ingest --kind guide --city jinan
# 只看切分结果，不加载模型、不写库
..\.venv\Scripts\python.exe -m app.knowledge.ingest --all --dry-run
```

- **可重复执行**：点 id = `uuid5(kind + city_slug + 文档相对路径 + 片段序号)`，重复入库是覆盖；
  每篇文档入库前先按 `doc_path` 删旧片段，文档变短不会留下孤儿片段。
- payload 字段：`kind / city / city_slug / doc / doc_path / section / chunk_index / text /
  char_len / source_urls / embedding_model / ingested_at`。
- 城市别名表在 `knowledge/cities.json`（`slug ↔ 中文名 ↔ 别名`）；目录名兜底，
  新城市可以不登记也能按目录名检索，但建议补中文名。

**Qdrant 两种模式**：`QDRANT_URL`（默认 `http://127.0.0.1:6333`，推荐）或 `QDRANT_PATH`
本地嵌入式（无需部署，但同一路径同一时间只能被一个进程打开 —— 入库脚本与后端服务不能同时用）。

## 五、检索（`retriever.py`）

1. 解析城市：问题里出现已收录城市名/别名 → 作为 payload 过滤条件；
   问题点名的**未收录**常见城市（如杭州）→ 城市守卫直接返回「未收录」提示，不硬塞其他城市片段。
2. 两集合并行召回（每类 pool 8 条，带向量）。
3. **绝对阈值** `RAG_MIN_SCORE`（默认 0.30）+ **相对阈值** `top1 × RAG_RELATIVE_CUTOFF`
   （默认 0.75）—— 小语料上比调绝对阈值稳。
4. **每类配额** `RAG_PER_KIND_MAX`（默认 3）：防止「心得」把信息密度更高的「攻略」挤掉。
5. **MMR 去冗余** `RAG_MMR_LAMBDA`（默认 0.7）：相邻片段常高度相似，避免上下文被同一段话占满；
   MMR 只决定选哪几条，最终仍按相关度降序喂给模型。
6. 截断到 `RAG_MAX_CONTEXT_CHARS`（默认 1600 字符），格式化成「## 知识库参考」文本块。

**reranker 只留了接口**：本项目只有十几个 chunk，cross-encoder 收益很小，本轮用
「阈值 + 配额 + MMR」代替；后续接 rerank 只需替换 `KnowledgeRetriever._select`。

## 六、Agent 接入（`agents/graph.py`）

```
START ──► retrieve ──► agent ──(有 tool_calls)──► tools ──► agent
```

- `retrieve` 是**固定前置**节点（不交给模型决定要不要查），保证涉及攻略信息时一定有素材，
  也少一次模型决策往返。
- 检索过程通过 LangGraph `custom` 流发 `tool` 事件（工具名 `qdrant_knowledge`），前端复用现有
  工具胶囊文案「正在检索本地旅游知识库」，**前端零改动**。
- 降级：RAG 关闭 / Qdrant 不可达 / 嵌入模型失败 / 检索超时（`RAG_TIMEOUT_SECONDS`）→ 注入
  「知识库不可用」或「未检索到」提示，**对话主流程照常**。
- 知识库未启用时图里不会挂 `retrieve` 节点，行为与接入前完全一致。

## 七、HTTP 接口（`api.py`，挂载在 `/api/knowledge`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/knowledge/collections` | 列表：每个 (类型, 城市) 一行，含 `documentCount` / `chunkCount` / `updatedAt` |
| `POST` | `/api/knowledge/documents` | 上传 `.md/.markdown/.txt`（multipart：`file`、`city`、`kind`）→ 落盘 + 增量入库 |
| `DELETE` | `/api/knowledge/collections/{id}` | 删除某城市某类型（`id` 形如 `travel_guide:jinan`） |
| `POST` | `/api/knowledge/search` | 调试/验收：直接返回召回片段与分数（不经过大模型） |
| `POST` | `/api/knowledge/reindex` | 按 `knowledge/` 重建索引（维护/演示用） |

PDF / Word 解析不在本轮范围，上传会返回 400 中文提示。

## 八、配置（`backend/.env`）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `RAG_ENABLED` | `true` | 总开关；关闭后对话完全不检索 |
| `RAG_WARMUP` | `true` | 启动时后台预加载嵌入模型（约 11 秒） |
| `KNOWLEDGE_ROOT` | 空 → 仓库 `knowledge/` | 语料目录 |
| `EMBEDDING_MODEL_PATH` | 空 → 仓库 `embedding_model/` | 本地模型目录 |
| `EMBEDDING_BACKEND` | `local` | `fake` 仅供测试 |
| `EMBEDDING_DIM` / `EMBEDDING_DTYPE` / `EMBEDDING_THREADS` | `1024` / `float32` / `8` | 换模型/维度必须重建索引 |
| `EMBEDDING_OFFLINE` / `HF_ENDPOINT` | `false` / hf 镜像 | 代码已缓存后可离线 |
| `QDRANT_URL` / `QDRANT_PATH` / `QDRANT_API_KEY` | `http://127.0.0.1:6333` / 空 / 空 | URL 优先，回退本地嵌入式 |
| `QDRANT_COLLECTION_GUIDE` / `_INSIGHTS` | `travel_guide` / `travel_insights` | 集合名 |
| `RAG_TOP_K` / `RAG_POOL_SIZE` / `RAG_PER_KIND_MAX` | `4` / `8` / `3` | 召回与配额 |
| `RAG_MIN_SCORE` / `RAG_RELATIVE_CUTOFF` / `RAG_MMR_LAMBDA` | `0.30` / `0.75` / `0.7` | 过滤与去冗余 |
| `RAG_MAX_CONTEXT_CHARS` / `RAG_QUERY_HISTORY_TURNS` | `1600` / `1` | 注入预算 / 多轮补全 |
| `RAG_CITY_GUARD` / `RAG_TIMEOUT_SECONDS` | `true` / `15` | 城市守卫 / 超时降级 |

## 九、测试（`backend/tests/test_knowledge_*.py`、`test_agent_knowledge.py`）

- 全部离线：`EMBEDDING_BACKEND=fake`（确定性假嵌入，不加载 torch）+ Qdrant 本地嵌入式（tmp 目录），
  conftest 里自动隔离 `QDRANT_PATH` / `KNOWLEDGE_ROOT` / `RAG_*`，默认 `RAG_ENABLED=0` 不影响既有测试。
- 覆盖：链接清洗与切分、城市解析/别名/最长匹配、Qdrant 建库·写入·过滤·统计·删除·维度校验、
  阈值/配额/MMR/预算/城市守卫/失败降级、提示词注入与 SSE 事件、知识库 API（上传/列表/检索/删除/重建）。

## 十、调参 / 排障

- **召回不准**：先用 `POST /api/knowledge/search` 看分数和片段；分数整体偏低就降
  `RAG_MIN_SCORE`（0.25）或 `RAG_RELATIVE_CUTOFF`（0.65）；片段太碎就调大 `DEFAULT_CHUNK_CHARS`。
- **上下文太长**：降 `RAG_TOP_K` / `RAG_MAX_CONTEXT_CHARS`。
- **首次请求很慢**：确认 `RAG_WARMUP=true` 且启动日志出现「知识库预热完成」；
  首次加载会拉模型代码，之后可 `EMBEDDING_OFFLINE=true`。
- **换模型 / 改维度 / 改精度**：`python -m app.knowledge.ingest --all --recreate`，否则 Qdrant 会因
  维度不一致报错（代码里有显式 `KnowledgeIndexMismatchError`）。
- **上传很慢**：首次上传会加载嵌入模型（十几秒）；float16 下会明显更慢，建议 float32。
