# PostgreSQL 混合栈 AI Agent Memory Demo — WSL 交接与执行文档

> **用途**：本文档固化了截至 2026-12-26 的完整讨论上下文，便于直接切换到 WSL 环境中按步骤搭建并跑通 **PostgreSQL 单库混合检索（流派 A）** Demo。

---

## 1. 上下文背景与目标

- **参考文章**：<https://gemini.google.com/share/e9004eb71b88c15df0dce0ac79670080>（标题：《嵌入式设备安全测试 PoC 验证 Agent 的 Memory 系统成熟方案与架构设计》）
- **核心结论**：面对摄像头、NVR、安防与激光雷达等**零容错、强固件版本时态性、需离线与凭据零入库**的嵌入式 PoC 验证场景，不应直接套用通用对话记忆中间件（如单独部署 Mem0 或 Letta），而应构建四层混合架构：
  - **L0 运行态与凭据隔离层**：任务级 SQLite/Redis + 本地加密 Vault 与出口认证代理（Egress Auth Proxy），真实口令/Token 永不进入 LLM 上下文及 L1–L3 持久化库。
  - **L1 权威设备与协议正本层**：PostgreSQL 16+（`JSONB`/`GIN` + `tsvector` + `pgvector` HNSW，单 SQL RRF 混合召回）+ Pydantic 强 Schema；按需叠加 Graphiti 1.0。
  - **L2 可执行鉴权与访问流层**：Git 版本化托管的 OpenAPI Arazzo 1.1 / Nuclei v3 `flow` YAML / Agent Skills（`SKILL.md` 三级渐进披露）。
  - **L3 受控经验与失败守卫层**：物理拆分的 `positive_strategies` 与 `failure_guards` 隔离表（可接入 LangMem Background Manager 或 Hindsight），写入前经脱敏拦截器与校验评分。
- **当前任务目标**：在 **WSL** 中从零实现并跑通最小可运行的 **流派 A（PostgreSQL 混合栈，L1 核心底座）** Demo，验证以下 4 项核心能力：
  1. 精确符号召回（词法加权 RRF）；
  2. 纯语义泛化召回（向量兜底）；
  3. 结构化元数据与 JSONB 精确反查（如筛选非 HTTP 端口）；
  4. 事务内非破坏性版本取代（ACID `superseded_by`）。

---

## 2. 主流 AI Agent Memory 方案与流派 A vs. 流派 B 核心原理速查

### 2.1 三大底层矛盾（为什么纯向量 RAG 不够用）

1. **模糊语义 vs. 精确符号**：向量 Embedding 擅长找“意思相近”的内容，但不擅长 `TCP 37777`、`ErrorCode 216`、“禁止发 HTTP”等精确标识符与否定规则。
2. **只增不改 vs. 时态失效**：设备固件升级后旧接口废除、新鉴权生效，纯追加存储会同时捞出冲突的旧规则与新规则。
3. **陈述性知识 vs. 程序性知识**：自然语言描述多步密码学鉴权（如挑战值 + 多轮 SHA-256 + Cookie）让 LLM 现场写代码极易出错，需固化为可执行契约（YAML/脚本）。

### 2.2 四大流派 / 8 种主流方案总览

| 流派 | 方案 | 核心机制与定位 | 2026 关键演进与避坑点 |
| :--- | :--- | :--- | :--- |
| **流派 A：确定性权威底座** | **PostgreSQL 混合栈 + LangGraph `PostgresStore` / LangMem** | 单库 ACID：`JSONB`/`GIN` + `tsvector` + `pgvector` HNSW，单 SQL RRF 融合；LangMem 提供 Pydantic 强制提取与多级 `namespace`。 | 首选 L1 底座。热路径零 LLM 直查关系表，LLM 更新放后台异步。 |
| **流派 A：确定性权威底座** | **SQLite Canonical `MemoryKernel`（PentestGPT 2026 模式）** | 去掉常驻 RAG，单文件 SQLite 存强类型状态与证据账本，代码管理修订号与租约。 | 适合 L0 单次任务工作态与证据正本；缺跨会话泛化。 |
| **流派 B：时态知识图谱** | **Graphiti 1.0（Zep 开源内核）** | 双时态图谱（有效时间 `t_valid`/`t_invalid` + 录入时间 `t_created`/`t_expired`），支持 4 层 Pydantic 类型继承与嵌入式图驱动。 | 适合型号超百款、OEM 贴牌与跨固件多跳演化；开源版类型继承需在 Python 声明；本地小模型配 `json_object` 兜底。 |
| **流派 B：时态知识图谱** | **Cognee** | ECL（Extract → Cognify → Load）流水线，30+ 连接器离线把 PDF/代码抽成 `DataPoint` 图谱 + 向量。 | 适合冷启动批量读手册；生产并发写**禁用**默认文件型后端，需切 Postgres+pgvector。 |
| **流派 C：程序性记忆** | **OpenAPI Arazzo 1.1 / Nuclei v3 `flow` YAML / `SKILL.md`** | Git 版本化的可执行工作流与三级渐进披露技能包（~100 Token 元数据常驻 → 正文按需 → 脚本按需）。 | 不可或缺的 L2 层；Nuclei v3 默认跳过未签名 JS 模板，内网需配本地签名。 |
| **流派 D：学习型服务 / 运行时** | **Hindsight（Vectorize）** | 四类记忆（事实/经验/观察/心智模型）+ 四路检索 + `retain`/`reflect` + 内置 Memory Defense（45 类密钥/PII 拦截）。 | 可选 L3 经验层；强依赖 LLM、异步整合不保证立即可读、存在“流行度固化”风险，不宜作 L1 权威库。 |
| **流派 D：学习型服务 / 运行时** | **Mem0 OSS v3** | 对话自由文本抽取 + 向量为主 + BM25/spaCy 重排。 | **不推荐做协议主库**：OSS v3 改为 ADD-only、开源版移除图记忆、BM25 仅重排不召回。 |
| **流派 D：学习型服务 / 运行时** | **Letta（原 MemGPT）** | OS 虚拟内存式运行时（Core Memory + `MemFS` 归档），模型自主编辑记忆。 | **不推荐植入现有 Agent**：侵入式运行时锁定、Python V1 API 服务端已于 2026-08 归档；仅可借鉴 `MemFS` Git Markdown 思路。 |

### 2.3 串联高可靠系统的 3 个核心机制

1. **类型隔离 + 双路经验防污染（MEMGUARD + ReasoningBank）**：物理拆分 `positive_strategies` 与 `failure_guards`，每条压缩为 `title` + `description` + `content` 并附校验生命周期状态（`provisional` → `active` → `deprecated`），执行前双路并行召回。
2. **写入前只读校验门控（Propose–Probe–Commit + GovMem）**：新发现先存 `provisional`，后台 Curator 仅用**无副作用的只读探测工具**（严禁发修改配置型 POST）复核稳定性，冲突或高影响变更走 Git PR 人工审批，以 `superseded_by` 建新版本分支。
3. **凭据零入库与出口代理（L0 Vault Proxy）**：Prompt、模板和日志中只放占位符（如 `{{vault:cam_01.pass}}`），由沙箱外出口代理在发包时注入真实凭据、回包前剥离敏感字段，并叠加网络白名单与写入前正则脱敏拦截器。

### 2.4 流派 A vs. 流派 B 核心区别与运行流程对比

| 对比维度 | 流派 A：关系型混合底座（Postgres / SQLite） | 流派 B：时态知识图谱（Graphiti 1.0 / Cognee） |
| :--- | :--- | :--- |
| **数据形态** | 行记录（档案卡）：关系列 + `JSONB` + `tsvector` + 向量 | 点 + 边（关系网）：三元组 `(实体A) -[关系]-> (实体B)` |
| **写入主导** | 代码与人工 Schema 主导，可**零 LLM 写入** | LLM 抽取管线主导（实体抽取、消歧、冲突检测） |
| **时态失效** | 显式字段（`firmware_range`、`status`、`superseded_by`）+ 事务更新 | 原生双时态引擎（Graphiti）自动给冲突旧边标 `t_invalid`，保留 `Episode` 溯源 |
| **检索边界** | **单跳精准极强**：`WHERE` 硬过滤 + 词法/向量单 SQL RRF 融合 | **多跳关联极强**：锚点命中 → 图遍历 1~N 跳（如 `OEM_OF` 穿透贴牌关系） |
| **工程代价** | 极低（单库搞定），第 1 天即该落地 | 较高（图存储 + 写入侧 LLM），规模扩大后叠加 |

- **流派 A 主流程**：
  - *建表与冷启动*：Schema First，Pydantic 校验后直接 `INSERT`（可零 LLM）。
  - *读路径（热路径，毫秒级）*：目标指纹 → 本地 Embedding → 单条 SQL CTE（`WHERE` 硬过滤 → `tsvector` 与 `pgvector` 并行排名 → `0.7/(60+r_text) + 0.3/(60+r_vec)` RRF 融合）→ 返回结构化 JSON。
  - *写路径（后台异步）*：脱敏日志 → 后台 Worker 抽取 `provisional` → 只读探测验证 → 人工审批 → 事务内 `UPDATE` 旧行并 `INSERT` 新行回填 `superseded_by`。
- **流派 B 主流程（以 Graphiti `add_episode` 为例）**：
  - *本体与冷启动*：Python 声明 Pydantic 层级模型；批量 PDF 走 Cognee ECL 流水线。
  - *写路径（写入即推理）*：创建 `Episode` 打 `t_created` → LLM 抽取实体与边 → 向量+BM25 实体消歧合并 → 双时态冲突检测（旧边不删、标 `t_invalid`，新边标 `t_valid`）→ 同步刷新图/向量/BM25 索引。
  - *读路径*：向量+BM25 命中种子节点 → 图多跳扩展（如 `BrandX-L1 -[OEM_OF]-> Ouster OS1 -[EXPOSES]-> ...`）→ 时态过滤掉 `t_invalid` 边 → 重排返回推理链。

---

## 3. WSL 执行手册：PostgreSQL 混合栈 Demo

> **WSL 路径提示**：Windows 下的 `w:\Gemini` 在 WSL 中对应 `/mnt/w/Gemini`。建议直接在 Linux 原生文件系统（如 `~/pg-memory-demo`）创建 Demo 目录以获得最佳 I/O 性能，也可以放在 `/mnt/w/Gemini/pg-memory-demo`。
>
> **本机原状态备忘**：Windows 侧检查到已安装 `uv` 与 `ollama`（未发现 `docker` / `psql`）。切换到 WSL 后请按下面 bash 步骤检查并准备依赖。

### Step 0：WSL 环境准备

#### 1) 启动 PostgreSQL 16+（含 `pgvector`）— 二选一

**方式 A：Docker（推荐）**

```bash
docker run -d --name pg-memory \
  -e POSTGRES_PASSWORD=postgres \
  -e POSTGRES_DB=agent_memory \
  -p 5432:5432 \
  pgvector/pgvector:pg16
```

**方式 B：WSL Ubuntu 原生安装（不用 Docker）**

```bash
sudo apt update
sudo apt install -y postgresql-16 postgresql-16-pgvector
sudo service postgresql start
sudo -u postgres psql -c "ALTER USER postgres WITH PASSWORD 'postgres';"
sudo -u postgres psql -c "CREATE DATABASE agent_memory;"
```

*(如果默认源没有 `postgresql-16-pgvector`，可根据 Ubuntu/PostgreSQL 版本启用 PGDG 官方源或按 pgvector 官方指引安装；若不想本地装数据库，也可以先用 Neon/Supabase 的免费托管 PostgreSQL，把连接串填入 `DATABASE_URL` 环境变量即可。)*

#### 2) 准备 Ollama 本地 Embedding 服务

`nomic-embed-text` 输出 **768 维**向量（体积约 274MB）；如果主要查中文，也可改用 `bge-m3`（**1024 维**，需同步把 `schema.sql` 里的 `vector(768)` 改为 `vector(1024)`）。

- **情况 1：Ollama 直接运行在 WSL 内（或已开启 WSL Mirrored Networking）**

  ```bash
  ollama pull nomic-embed-text
  # 默认 OLLAMA_BASE_URL=http://localhost:11434 即可直接连通
  curl -s http://localhost:11434/api/tags | head -c 200
  ```

- **情况 2：复用 Windows 宿主机已安装的 Ollama（默认 NAT 网络模式）**

  1. 在 Windows PowerShell 中拉取模型并确认监听地址允许外部访问（设置 `OLLAMA_HOST=0.0.0.0` 后重启 Ollama）：
     ```powershell
     ollama pull nomic-embed-text
     ```
  2. 在 WSL 中获取 Windows 宿主机 IP 并测试连通性，随后通过环境变量 `OLLAMA_BASE_URL` 传入：
     ```bash
     export WIN_HOST=$(ip route | awk '/default/ {print $3}')
     export OLLAMA_BASE_URL="http://${WIN_HOST}:11434"
     echo "OLLAMA_BASE_URL=$OLLAMA_BASE_URL"
     curl -s "${OLLAMA_BASE_URL}/api/tags" | head -c 200
     ```

#### 3) 使用 `uv` 初始化 Python 工程

```bash
# 如 WSL 内未安装 uv，可执行：curl -LsSf https://astral.sh/uv/install.sh | sh
mkdir -p ~/pg-memory-demo
cd ~/pg-memory-demo
uv init
uv add "psycopg[binary]" pgvector pydantic httpx
```

---

### Step 1：创建 `schema.sql`

```bash
cat <<'EOF' > schema.sql
-- 1. 开启 pgvector 扩展
CREATE EXTENSION IF NOT EXISTS vector;

-- 2. 创建 L1 权威记忆主表
CREATE TABLE IF NOT EXISTS device_protocol_memory (
    id              SERIAL PRIMARY KEY,
    spec_key        TEXT NOT NULL,                  -- 业务唯一键，如 "ouster:lidar:config"
    vendor          TEXT NOT NULL,                  -- 厂商（用于硬过滤）
    device_type     TEXT NOT NULL,                  -- 设备类型: camera / nvr / lidar
    protocol        TEXT NOT NULL,                  -- 协议族: isapi / dhip / rest
    firmware_range  TEXT NOT NULL DEFAULT 'all',    -- 生效固件区间

    -- 精确结构化数据：端口、非 HTTP 禁令、字节序等
    port_bindings   JSONB NOT NULL,
    -- 指向 L2 可执行工作流模板的指针（如 Nuclei/Arazzo YAML 路径）
    auth_flow_ref   TEXT,
    -- 给检索和 LLM 看的紧凑协议摘要（含精确错误码、路径、避坑点）
    summary_text    TEXT NOT NULL,

    -- 生命周期与时态取代控制
    status          TEXT NOT NULL DEFAULT 'verified'
                    CHECK (status IN ('provisional', 'verified', 'deprecated')),
    superseded_by   INT REFERENCES device_protocol_memory(id),

    -- 自动生成的全文检索列（注意：必须用 'simple' 而不是 'english'！）
    fts             tsvector GENERATED ALWAYS AS (
                        to_tsvector('simple',
                            coalesce(vendor, '') || ' ' ||
                            coalesce(protocol, '') || ' ' ||
                            coalesce(summary_text, '')
                        )
                    ) STORED,

    -- 语义向量列（nomic-embed-text 为 768 维；bge-m3 改为 1024）
    embedding       vector(768) NOT NULL,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

-- 索引 1：部分唯一索引 —— 同一个 spec_key 同一时刻只允许有一条未失效的权威记录
CREATE UNIQUE INDEX IF NOT EXISTS idx_active_spec_key
    ON device_protocol_memory (spec_key)
    WHERE superseded_by IS NULL AND status = 'verified';

-- 索引 2：元数据前置硬过滤复合索引
CREATE INDEX IF NOT EXISTS idx_dpm_filter
    ON device_protocol_memory (vendor, device_type, protocol)
    WHERE status = 'verified' AND superseded_by IS NULL;

-- 索引 3：JSONB GIN 索引（支持精确查询“哪些设备占用了 37777 端口 / 非 HTTP 端口”）
CREATE INDEX IF NOT EXISTS idx_dpm_ports_gin
    ON device_protocol_memory USING GIN (port_bindings);

-- 索引 4：全文词法 GIN 索引
CREATE INDEX IF NOT EXISTS idx_dpm_fts_gin
    ON device_protocol_memory USING GIN (fts);

-- 索引 5：向量 HNSW 近似最近邻索引（余弦距离）
CREATE INDEX IF NOT EXISTS idx_dpm_vec_hnsw
    ON device_protocol_memory USING hnsw (embedding vector_cosine_ops);
EOF
```

**关键设计原理**：
1. **`'simple'` 而非 `'english'`**：`'english'` 会做词干还原和停用词剔除，容易破坏 `RPC2_Login`、`ISAPI`、`0x05`、`ErrorCode 216` 等精确符号；`'simple'` 原样保留标识符。
2. **`GENERATED ALWAYS AS ... STORED`**：PostgreSQL 在写入/更新时自动维护 `fts` 列，免除应用层双写。
3. **部分唯一索引（`WHERE superseded_by IS NULL AND status = 'verified'`）**：保留全部历史版本供审计溯源，同时从数据库层锁死同一 `spec_key` 同一时刻只存在一条生效权威记录。

---

### Step 2：创建 `memory_store.py`

> 代码已通过 `OLLAMA_BASE_URL` 环境变量支持 WSL 与 Windows 宿主机两种 Ollama 部署方式。

```bash
cat <<'EOF' > memory_store.py
import json
import os
from typing import Literal, Optional
import httpx
import psycopg
from pgvector.psycopg import register_vector
from pydantic import BaseModel

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")


# 1. 定义强约束数据结构（拒绝自由散文污染 L1）
class PortBinding(BaseModel):
    port: int
    transport: Literal["tcp", "udp"]
    is_http_compatible: bool
    note: str = ""


class ProtocolMemory(BaseModel):
    spec_key: str
    vendor: str
    device_type: Literal["camera", "nvr", "lidar"]
    protocol: str
    firmware_range: str = "all"
    port_bindings: list[PortBinding]
    auth_flow_ref: Optional[str] = None
    summary_text: str
    status: Literal["provisional", "verified", "deprecated"] = "verified"


# 2. 调用本地 Ollama 生成 Embedding
def embed_text(text: str, model: str = EMBED_MODEL) -> list[float]:
    resp = httpx.post(
        f"{OLLAMA_BASE_URL}/api/embeddings",
        json={"model": model, "prompt": text},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()["embedding"]


# 3. 核心记忆库操作类
class HybridMemoryStore:
    def __init__(self, dsn: str):
        self.conn = psycopg.connect(dsn, autocommit=False)
        register_vector(self.conn)  # 注册 pgvector 类型，可直接传 Python list[float]

    def init_schema(self, sql_path: str = "schema.sql"):
        with open(sql_path, "r", encoding="utf-8") as f:
            self.conn.execute(f.read())
        self.conn.commit()

    def add_memory(self, mem: ProtocolMemory) -> int:
        """写入一条经 Pydantic 校验的记忆"""
        vec = embed_text(f"{mem.vendor} {mem.protocol} {mem.summary_text}")
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO device_protocol_memory
                  (spec_key, vendor, device_type, protocol, firmware_range,
                   port_bindings, auth_flow_ref, summary_text, status, embedding)
                VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
                RETURNING id;
                """,
                (
                    mem.spec_key,
                    mem.vendor,
                    mem.device_type,
                    mem.protocol,
                    mem.firmware_range,
                    json.dumps([p.model_dump() for p in mem.port_bindings], ensure_ascii=False),
                    mem.auth_flow_ref,
                    mem.summary_text,
                    mem.status,
                    vec,
                ),
            )
            new_id = cur.fetchone()[0]
        self.conn.commit()
        return new_id

    def hybrid_search(
        self,
        query: str,
        vendor: Optional[str] = None,
        device_type: Optional[str] = None,
        text_weight: float = 0.7,  # 精确词法权重更高
        vec_weight: float = 0.3,
        limit: int = 3,
    ) -> list[dict]:
        """核心：单 SQL 元数据硬过滤 + 词法/向量并行打分 + RRF 融合"""
        query_vec = embed_text(query)
        # 用 OR 连接词项，让 websearch_to_tsquery 命中部分关键词也能按命中数排序
        or_query = " OR ".join(query.strip().split())

        sql = """
        WITH filtered AS (
            SELECT id, spec_key, vendor, firmware_range, port_bindings,
                   auth_flow_ref, summary_text, fts, embedding
            FROM device_protocol_memory
            WHERE status = 'verified'
              AND superseded_by IS NULL
              AND (%(vendor)s::text IS NULL OR vendor = %(vendor)s)
              AND (%(device_type)s::text IS NULL OR device_type = %(device_type)s)
        ),
        text_candidates AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       ORDER BY ts_rank_cd(fts, websearch_to_tsquery('simple', %(or_query)s)) DESC
                   ) AS r_text
            FROM filtered
            WHERE fts @@ websearch_to_tsquery('simple', %(or_query)s)
            LIMIT 20
        ),
        vec_candidates AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       ORDER BY embedding <=> %(query_vec)s::vector ASC
                   ) AS r_vec
            FROM filtered
            ORDER BY embedding <=> %(query_vec)s::vector ASC
            LIMIT 20
        )
        SELECT f.id, f.spec_key, f.vendor, f.firmware_range,
               f.port_bindings, f.auth_flow_ref, f.summary_text,
               t.r_text, v.r_vec,
               COALESCE(%(w_text)s / (60.0 + t.r_text), 0.0)
                 + COALESCE(%(w_vec)s / (60.0 + v.r_vec), 0.0) AS rrf_score
        FROM filtered f
        LEFT JOIN text_candidates t ON f.id = t.id
        LEFT JOIN vec_candidates v ON f.id = v.id
        WHERE t.id IS NOT NULL OR v.id IS NOT NULL
        ORDER BY rrf_score DESC
        LIMIT %(limit)s;
        """
        with self.conn.cursor() as cur:
            cur.execute(
                sql,
                {
                    "vendor": vendor,
                    "device_type": device_type,
                    "or_query": or_query,
                    "query_vec": query_vec,
                    "w_text": text_weight,
                    "w_vec": vec_weight,
                    "limit": limit,
                },
            )
            cols = [desc.name for desc in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def supersede_memory(self, old_spec_key: str, new_mem: ProtocolMemory) -> tuple[int, int]:
        """事务内完成非破坏性版本取代：旧记录保留但标记 superseded_by，新记录生效"""
        vec = embed_text(f"{new_mem.vendor} {new_mem.protocol} {new_mem.summary_text}")
        with self.conn.cursor() as cur:
            # 1. 找到当前生效的旧记录并加行锁
            cur.execute(
                """
                SELECT id FROM device_protocol_memory
                WHERE spec_key = %s AND superseded_by IS NULL AND status = 'verified'
                FOR UPDATE;
                """,
                (old_spec_key,),
            )
            row = cur.fetchone()
            if not row:
                raise ValueError(f"Active spec_key not found: {old_spec_key}")
            old_id = row[0]

            # 2. 先标记 deprecated 释放部分唯一索引，再插新记录并回填 superseded_by
            cur.execute(
                "UPDATE device_protocol_memory SET status = 'deprecated' WHERE id = %s;",
                (old_id,),
            )
            cur.execute(
                """
                INSERT INTO device_protocol_memory
                  (spec_key, vendor, device_type, protocol, firmware_range,
                   port_bindings, auth_flow_ref, summary_text, status, embedding)
                VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, 'verified', %s)
                RETURNING id;
                """,
                (
                    new_mem.spec_key,
                    new_mem.vendor,
                    new_mem.device_type,
                    new_mem.protocol,
                    new_mem.firmware_range,
                    json.dumps([p.model_dump() for p in new_mem.port_bindings], ensure_ascii=False),
                    new_mem.auth_flow_ref,
                    new_mem.summary_text,
                    vec,
                ),
            )
            new_id = cur.fetchone()[0]
            cur.execute(
                "UPDATE device_protocol_memory SET superseded_by = %s WHERE id = %s;",
                (new_id, old_id),
            )
        self.conn.commit()
        return old_id, new_id
EOF
```

---

### Step 3：创建 `demo.py`

```bash
cat <<'EOF' > demo.py
import os
from memory_store import HybridMemoryStore, PortBinding, ProtocolMemory

DSN = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/agent_memory")


def print_results(title: str, rows: list[dict]):
    print(f"\n=== {title} ===")
    for r in rows:
        print(
            f"[id={r['id']}] {r['spec_key']} (fw={r['firmware_range']}) | "
            f"r_text={r['r_text']} r_vec={r['r_vec']} rrf={r['rrf_score']:.4f}\n"
            f"   auth_flow={r['auth_flow_ref']} | ports={r['port_bindings']}\n"
            f"   summary={r['summary_text']}"
        )


def main():
    store = HybridMemoryStore(DSN)
    store.init_schema()
    # 演示用：清空旧数据以便反复运行
    store.conn.execute("TRUNCATE device_protocol_memory RESTART IDENTITY;")
    store.conn.commit()

    # 1. 冷启动灌入 3 条初始权威协议记忆
    seeds = [
        ProtocolMemory(
            spec_key="hikvision:camera:isapi",
            vendor="hikvision",
            device_type="camera",
            protocol="isapi",
            firmware_range=">=5.0",
            port_bindings=[PortBinding(port=80, transport="tcp", is_http_compatible=True)],
            auth_flow_ref="flows/hikvision_isapi_session.yaml",
            summary_text="Hikvision ISAPI sessionLogin capabilities challenge salt SHA256 iterations cookie auth. ErrorCode 216 means session required not 404.",
        ),
        ProtocolMemory(
            spec_key="dahua:camera:dhip",
            vendor="dahua",
            device_type="camera",
            protocol="dhip_rpc2",
            firmware_range="all",
            port_bindings=[
                PortBinding(port=80, transport="tcp", is_http_compatible=True, note="RPC2_Login"),
                PortBinding(
                    port=37777,
                    transport="tcp",
                    is_http_compatible=False,
                    note="binary DHIP, DO NOT send HTTP",
                ),
            ],
            auth_flow_ref="flows/dahua_rpc2_login.yaml",
            summary_text="Dahua RPC2_Login JSON-RPC uppercase MD5 challenge realm random. TCP 37777 is binary DHIP protocol, never send HTTP curl.",
        ),
        ProtocolMemory(
            spec_key="ouster:lidar:config",
            vendor="ouster",
            device_type="lidar",
            protocol="tcp_plaintext",
            firmware_range="2.x",
            port_bindings=[
                PortBinding(port=7501, transport="tcp", is_http_compatible=False, note="legacy plaintext")
            ],
            auth_flow_ref=None,
            summary_text="Ouster lidar v2.x uses legacy TCP 7501 plaintext command interface for sensor config.",
        ),
    ]
    for s in seeds:
        store.add_memory(s)
    print("Seeded 3 protocol memories.")

    # 实验 1：精确符号召回（观察 r_text=1 的绝对主导作用）
    print_results(
        "实验1：搜精确错误码 'ErrorCode 216'",
        store.hybrid_search("ErrorCode 216"),
    )

    # 实验 2：纯语义泛化召回（查询里故意不含任何原始标识符，观察 r_vec 兜底）
    print_results(
        "实验2：纯语义查询 'how to login with password hash and get cookie'",
        store.hybrid_search("how to login with password hash and get cookie", device_type="camera"),
    )

    # 实验 3：硬过滤 + JSONB 精确反查（找出所有禁发 HTTP 的二进制端口）
    with store.conn.cursor() as cur:
        cur.execute(
            """
            SELECT spec_key, port_bindings FROM device_protocol_memory
            WHERE port_bindings @> '[{"is_http_compatible": false}]'::jsonb
              AND superseded_by IS NULL;
            """
        )
        print("\n=== 实验3：JSONB 精确反查非 HTTP 端口 ===")
        for row in cur.fetchall():
            print(row)

    # 实验 4：固件升级导致旧协议失效 —— 事务内非破坏性取代 Ouster v2.x -> v4.0
    ouster_v4 = ProtocolMemory(
        spec_key="ouster:lidar:config",
        vendor="ouster",
        device_type="lidar",
        protocol="http_rest",
        firmware_range=">=4.0",
        port_bindings=[
            PortBinding(
                port=80,
                transport="tcp",
                is_http_compatible=True,
                note="/api/v1/sensor/config",
            )
        ],
        auth_flow_ref="flows/ouster_v4_secure_mode.yaml",
        summary_text="Ouster lidar v4.0 deprecates TCP 7501. Use HTTP POST /api/v1/sensor/config (case-sensitive) with Secure Mode login.",
    )
    old_id, new_id = store.supersede_memory("ouster:lidar:config", ouster_v4)
    print(f"\nSuperseded Ouster memory: old_id={old_id} -> new_id={new_id}")

    # 取代后再搜 Ouster：旧的 TCP 7501 彻底消失，只返回 v4.0
    print_results(
        "实验4：版本取代后再搜 Ouster 'sensor config'",
        store.hybrid_search("sensor config", vendor="ouster"),
    )


if __name__ == "__main__":
    main()
EOF
```

---

### Step 4：运行与验收标准

在 WSL 的 `~/pg-memory-demo` 目录下执行（如使用托管库或宿主机 Ollama，先 `export DATABASE_URL=...` / `export OLLAMA_BASE_URL=...`）：

```bash
uv run python demo.py
```

**4 项预期验收现象**：

1. **实验 1（`'ErrorCode 216'`）**：`r_text=1` 稳稳命中 `hikvision:camera:isapi`，因词法权重 `0.7` 占主导，即使向量相似度不高也能锁定第一名。
2. **实验 2（`'how to login with password hash and get cookie'`）**：`r_text=None`（无精确词命中），但 `r_vec=1` 通过语义向量仍召回海康/大华的登录协议。
3. **实验 3（JSONB 反查）**：`port_bindings @> '[{"is_http_compatible": false}]'` 命中 `dahua:camera:dhip` 与 `ouster:lidar:config`，精准筛出禁发 HTTP 的二进制端口。
4. **实验 4（版本取代 `v2.x -> v4.0`）**：`old_id=3` 保留在表中（`status='deprecated'`, `superseded_by=4`），检索结果里仅返回 `v4.0`（`HTTP /api/v1/`），旧的 `TCP 7501` 彻底消失。

---

## 4. 后续可扩展方向（Todo Checklist）

- [ ] **增加 L3 经验隔离表**：物理拆建 `positive_strategies` 与 `failure_guards`（三段式 `title` / `description` / `content` + 生命周期状态 `provisional` / `active` / `deprecated`），实现双路并行召回。
- [ ] **接入 L2 可执行工作流**：补齐 `flows/` 目录下的 Nuclei v3 `flow` YAML、OpenAPI Arazzo 1.1 或 `SKILL.md` 三级渐进披露模板，由 L1 的 `auth_flow_ref` 精确索引。
- [ ] **补齐写入治理门控**：实现异步 Curator 的 **Propose–Probe–Commit** 只读探测校验流程 + 正则密钥脱敏拦截器 + Git PR 人工审批流。
- [ ] **封装为 MCP Server**：把 `hybrid_search` / `propose_memory` / `lookup_auth_flow` 暴露为轻量 MCP 工具供 Agent 调用。
- [ ] **按需叠加流派 B（Graphiti 1.0）**：当设备型号超过百款、OEM 贴牌与跨固件演化复杂时，叠加 Graphiti 1.0（可用嵌入式驱动或 FalkorDB/Neo4j）做多跳推理与双时态版本管理，再回查 L1 精确协议卡。
- [ ] **建立回归评测集（Memory Eval CI）**：构建 30–50 个真实协议样本，验收首次鉴权成功率、Exact Protocol Recall@3、端到端 RSR 与 Token 成本、固件版本漂移拦截率、凭据零入库合规率。
