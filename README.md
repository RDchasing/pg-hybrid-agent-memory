# PostgreSQL 混合栈 · AI Agent Memory Demo

基于 **PostgreSQL（JSONB/GIN + tsvector + pgvector HNSW）** 单库混合检索的 Agent 记忆 Demo（流派 A，L1 权威底座），带完整 Web 界面，可体验"添加数据 → 检索 → 版本取代"的全流程。

> 设计背景与原理见 [pg-hybrid-memory-demo-handoff.md](pg-hybrid-memory-demo-handoff.md)。

## 核心特性

| # | 能力 | 实现 |
|---|------|------|
| 1 | 精确符号召回 | `tsvector('simple')` 词法排名，RRF 权重 0.7，保留 `ErrorCode 216`、`RPC2_Login` 等符号 |
| 2 | 纯语义泛化召回 | `pgvector` HNSW 余弦距离，RRF 权重 0.3 |
| 3 | JSONB 精确反查 | `port_bindings @> '[{"is_http_compatible": false}]'`，GIN 索引 |
| 4 | ACID 非破坏性版本取代 | 事务内 `FOR UPDATE` → 旧行 `deprecated` → 插新行 → 回填 `superseded_by`；部分唯一索引保证同一 `spec_key` 仅一条生效记录 |

**凭据零入库**：`flows/` 下的 L2 工作流只含 `{{vault:xxx.pass}}` 占位符，真实凭据由 L0 出口代理在发包时注入；L1 表通过 `auth_flow_ref` 字段指向这些工作流文件。

## 目录结构

```
.
├── app.py                 # FastAPI 后端（REST API + 静态页面）
├── memory_store.py        # 核心：写入 / 混合检索(RRF) / JSONB 反查 / 版本取代
├── demo.py                # 命令行版 4 个实验
├── schema.sql             # 建表与 5 个索引
├── flows/                 # L2 示例工作流 YAML（仅含 {{vault:...}} 占位符）
├── static/                # Web 前端（index.html / app.js / styles.css，无外部 CDN）
├── docker-compose.yml     # 一键启动 PostgreSQL + pgvector
├── pyproject.toml / uv.lock
└── pg-hybrid-memory-demo-handoff.md   # 架构与原理交接文档
```

## 环境要求

- Python ≥ 3.13，[uv](https://docs.astral.sh/uv/)
- PostgreSQL 16/17 + pgvector（≥ 0.5，HNSW）
- [Ollama](https://ollama.com) + `nomic-embed-text`（768 维）

> 想用 `bge-m3`（1024 维，中文更好）：`ollama pull bge-m3`，把 `schema.sql` 中 `vector(768)` 改为 `vector(1024)`，设置 `EMBED_MODEL=bge-m3`，并删除旧表（`DROP TABLE device_protocol_memory;`）后重启。

## 部署

### 1. 启动 PostgreSQL + pgvector（三选一）

**A. Docker Compose（推荐）**
```bash
docker compose up -d
```

**B. Docker 单命令**
```bash
docker run -d --name pg-memory -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=agent_memory \
  -p 5432:5432 pgvector/pgvector:pg16
```

**C. Debian 13 / Ubuntu 原生安装**
```bash
sudo apt update
sudo apt install -y postgresql-17 postgresql-17-pgvector   # 旧系统可用 postgresql-16 / postgresql-16-pgvector
sudo service postgresql start
sudo -u postgres psql -c "ALTER USER postgres WITH PASSWORD 'postgres';"
sudo -u postgres psql -c "CREATE DATABASE agent_memory;"
```
若默认源没有 pgvector 包，请启用 PGDG 官方源，或使用 Neon/Supabase 托管库（把连接串填入 `DATABASE_URL`）。

### 2. 启动 Ollama 并拉取 Embedding 模型

```bash
ollama serve &                 # 若已作为服务运行可跳过
ollama pull nomic-embed-text
```
WSL 复用 Windows 宿主机 Ollama：在 Windows 设置 `OLLAMA_HOST=0.0.0.0` 后重启 Ollama，然后在 WSL 中：
```bash
export OLLAMA_BASE_URL="http://$(ip route | awk '/default/ {print $3}'):11434"
```

### 3. 安装依赖

```bash
uv sync
```

### 4. 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/agent_memory` | PostgreSQL 连接串 |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama 地址 |
| `EMBED_MODEL` | `nomic-embed-text` | Embedding 模型名 |

### 5. 运行

```bash
uv run python demo.py                                        # 命令行 4 个实验（会清空表）
uv run uvicorn app:app --host 0.0.0.0 --port 8000            # Web 服务
```
启动时会自动建表；表为空时自动灌入 3 条示例数据。浏览器访问 <http://localhost:8000>。

> 生产/公网使用前请修改默认数据库密码，并在反向代理处加认证；本 Demo 的 Web 接口没有鉴权。

## 使用指南

### 顶部状态栏
显示 PostgreSQL/pgvector 与 Ollama 的实时健康状态，以及 `verified / provisional / deprecated` 数量；"重置并灌入初始 Demo 数据"可随时恢复到 3 条初始记录（会清空整张表）。

### 一键引导实验（顶部 4 张卡片）
1. **精确符号召回**：搜 `ErrorCode 216`，词法排名 `r_text=1` 命中 `hikvision:camera:isapi`。
2. **纯语义泛化召回**：搜 `how to login with password hash and get cookie`（限定 camera）。普通英文词（login、cookie）仍可能产生少量词法命中；想看完全 `r_text=None`、仅靠向量命中，用检索页的"纯语义（无词重叠）"示例。
3. **JSONB 非 HTTP 端口反查**：查出 `dahua:camera:dhip`（37777）与 `ouster:lidar:config`（7501），命中端口黄框高亮。
4. **ACID 版本取代**：预填 Ouster v4.0，提交后检索 `sensor config` 只返回 v4.0；旧 TCP 7501 记录以 `deprecated` 保留并指向新版本。实验 4 只能在 Ouster 仍为 v2.x 时演示，之后需先重置数据。

### 五个标签页
- **① 混合检索**：厂商/类型/协议硬过滤、词法与向量权重滑块、Top-K、"包含已废弃/临时记录"开关（对比时态过滤效果）；每条结果显示 `r_text`/`r_vec`、余弦相似度、RRF 构成条与端口标签；底部可展开查看实际执行的单条 CTE SQL 及参数。
- **② JSONB 端口反查**：按 HTTP 兼容性、端口号、传输层过滤，展示执行的 `@>` SQL。
- **③ 添加记忆**：表单加动态端口编辑器，写入时调用 Ollama 生成 768 维向量。提供 Axis、宇视 NVR 示例；"测试唯一索引拦截"会触发 `idx_active_spec_key` 冲突（HTTP 409）。
- **④ 记忆库**：查看全部版本及谱系（`#3 ──superseded_by──▶ #4`）；对生效记录"版本取代"，对 `provisional` 记录"审批生效"，也可标记废弃或删除；点击 `auth_flow_ref` 查看 L2 YAML。
- **⑤ 索引与架构**：实时列出表上的索引及各自作用。

## REST API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | PG / pgvector / Ollama / 模型就绪状态 |
| GET | `/api/stats` | 状态计数、可选过滤项、索引列表 |
| GET | `/api/memories` | 列表，参数 `vendor` `device_type` `status` `only_active` |
| POST | `/api/memories` | 新增记忆；同 `spec_key` 已有生效记录时 `409`；Ollama 不可用 `503` |
| POST | `/api/memories/supersede` | `{old_spec_key, new_memory}` 事务内版本取代；未找到生效记录 `404` |
| PATCH | `/api/memories/{id}/status` | 改状态；冲突 `409`，已被取代的版本不可设为 verified `400` |
| DELETE | `/api/memories/{id}` | 删除 |
| POST | `/api/search/hybrid` | 混合检索（RRF），返回结果、耗时、SQL 与参数 |
| POST | `/api/search/jsonb` | JSONB 端口反查 |
| POST | `/api/demo/reset-seed` | 清空并灌入 3 条初始数据 |
| GET | `/api/demo/presets` | 前端使用的预设数据 |
| GET | `/api/flows/{path}` | 读取 `flows/` 下的 L2 工作流（已防路径穿越） |

交互式文档：<http://localhost:8000/docs>

## 常见问题

- **页面顶部 PostgreSQL 红色**：确认数据库已启动（`pg_isready -h localhost -p 5432`）且 `DATABASE_URL` 正确；`CREATE EXTENSION vector` 需要超级用户权限。
- **Ollama 红色或写入/检索返回 503**：确认 `ollama serve` 在运行、已执行 `ollama pull nomic-embed-text`，必要时设置 `OLLAMA_BASE_URL`。首次调用需加载模型，会稍慢。
- **新增返回 409**：同一 `spec_key` 只能有一条 `verified` 且未被取代的记录；请用"版本取代"，或先以 `provisional` 写入。
- **更换 Embedding 维度后报错**：需同步修改 `schema.sql` 的 `vector(N)` 并重建表。
- **依赖问题**：执行 `uv sync`；Python 版本要求见 `pyproject.toml`。
- **服务器重启后**：依次恢复 PostgreSQL、Ollama，再启动 Web 服务。

## 后续扩展

见 [handoff 文档](pg-hybrid-memory-demo-handoff.md) 第 4 节：L3 经验隔离表、L2 工作流接入、写入治理门控（Propose–Probe–Commit）、MCP Server 封装、Graphiti 叠加、回归评测集。

## 许可证

本项目采用 **MIT + No Capture License (MITNC-1.1)**，SPDX 标识 `LicenseRef-MITNC-1.1`，全文见 [LICENSE](LICENSE)，参考 <https://mitnc.info/>。

注意：MITNC 属于 Source-Available 许可证，包含对"被排除方（Excluded Party）"的限制，不是 OSI 定义的开源许可证。再分发时需保留版权声明和完整许可证文本。
