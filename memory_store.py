import json
import os
import time
from pathlib import Path
from typing import Literal, Optional

import httpx
import psycopg
from pgvector.psycopg import register_vector
from pydantic import BaseModel, Field

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")
DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5432/agent_memory"
SCHEMA_PATH = str(Path(__file__).parent / "schema.sql")


# 1. 定义强约束数据结构（拒绝自由散文污染 L1）
class PortBinding(BaseModel):
    port: int = Field(ge=1, le=65535)
    transport: Literal["tcp", "udp"]
    is_http_compatible: bool
    note: str = ""


class ProtocolMemory(BaseModel):
    spec_key: str = Field(min_length=1)
    vendor: str = Field(min_length=1)
    device_type: Literal["camera", "nvr", "lidar"]
    protocol: str = Field(min_length=1)
    firmware_range: str = "all"
    port_bindings: list[PortBinding]
    auth_flow_ref: Optional[str] = None
    summary_text: str = Field(min_length=1)
    status: Literal["provisional", "verified", "deprecated"] = "verified"


# 2. 调用本地 Ollama 生成 Embedding
def embed_text(text: str, model: str = EMBED_MODEL) -> list[float]:
    resp = httpx.post(
        f"{OLLAMA_BASE_URL}/api/embeddings",
        json={"model": model, "prompt": text},
        timeout=60.0,
    )
    resp.raise_for_status()
    return resp.json()["embedding"]


# 演示用初始数据（CLI 与 Web 共享）
DEMO_SEEDS: list[ProtocolMemory] = [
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
            PortBinding(port=37777, transport="tcp", is_http_compatible=False, note="binary DHIP, DO NOT send HTTP"),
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
        port_bindings=[PortBinding(port=7501, transport="tcp", is_http_compatible=False, note="legacy plaintext")],
        auth_flow_ref=None,
        summary_text="Ouster lidar v2.x uses legacy TCP 7501 plaintext command interface for sensor config.",
    ),
]

OUSTER_V4_MEMORY = ProtocolMemory(
    spec_key="ouster:lidar:config",
    vendor="ouster",
    device_type="lidar",
    protocol="http_rest",
    firmware_range=">=4.0",
    port_bindings=[PortBinding(port=80, transport="tcp", is_http_compatible=True, note="/api/v1/sensor/config")],
    auth_flow_ref="flows/ouster_v4_secure_mode.yaml",
    summary_text="Ouster lidar v4.0 deprecates TCP 7501. Use HTTP POST /api/v1/sensor/config (case-sensitive) with Secure Mode login.",
)

EXTRA_PRESETS: dict[str, ProtocolMemory] = {
    "axis_vapix": ProtocolMemory(
        spec_key="axis:camera:vapix",
        vendor="axis",
        device_type="camera",
        protocol="vapix",
        firmware_range=">=9.0",
        port_bindings=[
            PortBinding(port=80, transport="tcp", is_http_compatible=True, note="/axis-cgi/"),
            PortBinding(port=554, transport="tcp", is_http_compatible=False, note="RTSP stream, do not send HTTP"),
        ],
        auth_flow_ref=None,
        summary_text="Axis VAPIX uses HTTP Digest auth on /axis-cgi/param.cgi. ErrorCode 401 on first request is normal digest challenge. RTSP 554 is not HTTP.",
    ),
    "uniview_nvr": ProtocolMemory(
        spec_key="uniview:nvr:lapi",
        vendor="uniview",
        device_type="nvr",
        protocol="lapi",
        firmware_range=">=2.0",
        port_bindings=[
            PortBinding(port=80, transport="tcp", is_http_compatible=True, note="/LAPI/V1.0/"),
            PortBinding(port=8000, transport="tcp", is_http_compatible=False, note="private SDK binary"),
        ],
        auth_flow_ref=None,
        summary_text="Uniview NVR LAPI over HTTP /LAPI/V1.0/System/DeviceInfo uses digest auth. Port 8000 is private binary SDK, never send HTTP.",
        status="provisional",
    ),
}


def _to_jsonable(rows: list[dict]) -> list[dict]:
    for r in rows:
        for k, v in list(r.items()):
            if hasattr(v, "isoformat"):
                r[k] = v.isoformat()
    return rows


HYBRID_SQL = """
WITH filtered AS (
    SELECT id, spec_key, vendor, device_type, protocol, firmware_range, port_bindings,
           auth_flow_ref, summary_text, status, superseded_by, created_at, fts, embedding
    FROM device_protocol_memory
    WHERE (%(include_deprecated)s::bool OR (status = 'verified' AND superseded_by IS NULL))
      AND (%(vendor)s::text IS NULL OR vendor = %(vendor)s)
      AND (%(device_type)s::text IS NULL OR device_type = %(device_type)s)
      AND (%(protocol)s::text IS NULL OR protocol = %(protocol)s)
),
text_candidates AS (
    SELECT id,
           ts_rank_cd(fts, websearch_to_tsquery('simple', %(or_query)s)) AS text_rank,
           ROW_NUMBER() OVER (
               ORDER BY ts_rank_cd(fts, websearch_to_tsquery('simple', %(or_query)s)) DESC
           ) AS r_text
    FROM filtered
    WHERE fts @@ websearch_to_tsquery('simple', %(or_query)s)
    LIMIT 20
),
vec_candidates AS (
    SELECT id,
           1.0 - (embedding <=> %(query_vec)s::vector) AS vec_similarity,
           ROW_NUMBER() OVER (ORDER BY embedding <=> %(query_vec)s::vector ASC) AS r_vec
    FROM filtered
    ORDER BY embedding <=> %(query_vec)s::vector ASC
    LIMIT 20
)
SELECT f.id, f.spec_key, f.vendor, f.device_type, f.protocol, f.firmware_range,
       f.port_bindings, f.auth_flow_ref, f.summary_text, f.status, f.superseded_by, f.created_at,
       t.r_text, v.r_vec, t.text_rank, v.vec_similarity,
       COALESCE(%(w_text)s / (%(rrf_k)s + t.r_text), 0.0) AS text_rrf,
       COALESCE(%(w_vec)s / (%(rrf_k)s + v.r_vec), 0.0) AS vec_rrf,
       COALESCE(%(w_text)s / (%(rrf_k)s + t.r_text), 0.0)
         + COALESCE(%(w_vec)s / (%(rrf_k)s + v.r_vec), 0.0) AS rrf_score
FROM filtered f
LEFT JOIN text_candidates t ON f.id = t.id
LEFT JOIN vec_candidates v ON f.id = v.id
WHERE t.id IS NOT NULL OR v.id IS NOT NULL
ORDER BY rrf_score DESC
LIMIT %(limit)s;
"""

LIST_COLS = (
    "id, spec_key, vendor, device_type, protocol, firmware_range, port_bindings, "
    "auth_flow_ref, summary_text, status, superseded_by, created_at"
)


def build_or_query(query: str) -> str:
    """把查询拆成词项并用 OR 连接（过滤掉会被误当作操作符的词）。"""
    terms = []
    for tok in query.replace('"', " ").split():
        tok = tok.strip()
        if not tok or tok.lower() == "or" or tok.startswith("-"):
            continue
        terms.append(tok)
    return " OR ".join(terms)


# 3. 核心记忆库操作类
class HybridMemoryStore:
    def __init__(self, dsn: str = DEFAULT_DSN):
        self.conn = psycopg.connect(dsn, autocommit=False)
        register_vector(self.conn)  # 注册 pgvector 类型，可直接传 Python list[float]

    # ---- lifecycle ----
    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def init_schema(self, sql_path: str = SCHEMA_PATH):
        with open(sql_path, "r", encoding="utf-8") as f:
            self.conn.execute(f.read())
        self.conn.commit()

    # ---- write ----
    @staticmethod
    def _ports_json(mem: ProtocolMemory) -> str:
        return json.dumps([p.model_dump() for p in mem.port_bindings], ensure_ascii=False)

    def add_memory(self, mem: ProtocolMemory) -> int:
        """写入一条经 Pydantic 校验的记忆"""
        vec = embed_text(f"{mem.vendor} {mem.protocol} {mem.summary_text}")
        try:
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
                        mem.spec_key, mem.vendor, mem.device_type, mem.protocol,
                        mem.firmware_range, self._ports_json(mem), mem.auth_flow_ref,
                        mem.summary_text, mem.status, vec,
                    ),
                )
                new_id = cur.fetchone()[0]
            self.conn.commit()
            return new_id
        except Exception:
            self.conn.rollback()
            raise

    def supersede_memory(self, old_spec_key: str, new_mem: ProtocolMemory) -> tuple[int, int]:
        """事务内完成非破坏性版本取代：旧记录保留但标记 superseded_by，新记录生效"""
        vec = embed_text(f"{new_mem.vendor} {new_mem.protocol} {new_mem.summary_text}")
        try:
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
                        new_mem.spec_key, new_mem.vendor, new_mem.device_type,
                        new_mem.protocol, new_mem.firmware_range, self._ports_json(new_mem),
                        new_mem.auth_flow_ref, new_mem.summary_text, vec,
                    ),
                )
                new_id = cur.fetchone()[0]
                cur.execute(
                    "UPDATE device_protocol_memory SET superseded_by = %s WHERE id = %s;",
                    (new_id, old_id),
                )
            self.conn.commit()
            return old_id, new_id
        except Exception:
            self.conn.rollback()
            raise

    def update_status(self, memory_id: int, new_status: str) -> dict:
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "SELECT superseded_by FROM device_protocol_memory WHERE id = %s FOR UPDATE;",
                    (memory_id,),
                )
                row = cur.fetchone()
                if not row:
                    raise LookupError(f"memory {memory_id} not found")
                if new_status == "verified" and row[0] is not None:
                    raise ValueError("已被取代的历史版本不能重新设为 verified")
                cur.execute(
                    "UPDATE device_protocol_memory SET status = %s WHERE id = %s;",
                    (new_status, memory_id),
                )
            self.conn.commit()
            return {"id": memory_id, "status": new_status}
        except Exception:
            self.conn.rollback()
            raise

    def delete_memory(self, memory_id: int) -> bool:
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "UPDATE device_protocol_memory SET superseded_by = NULL WHERE superseded_by = %s;",
                    (memory_id,),
                )
                cur.execute("DELETE FROM device_protocol_memory WHERE id = %s;", (memory_id,))
                deleted = cur.rowcount > 0
            self.conn.commit()
            return deleted
        except Exception:
            self.conn.rollback()
            raise

    def seed_demo_data(self, reset: bool = True) -> list[int]:
        if reset:
            self.conn.execute("TRUNCATE device_protocol_memory RESTART IDENTITY;")
            self.conn.commit()
        return [self.add_memory(s) for s in DEMO_SEEDS]

    # ---- read ----
    def hybrid_search_full(
        self,
        query: str,
        vendor: Optional[str] = None,
        device_type: Optional[str] = None,
        protocol: Optional[str] = None,
        text_weight: float = 0.7,
        vec_weight: float = 0.3,
        rrf_k: float = 60.0,
        limit: int = 3,
        include_deprecated: bool = False,
    ) -> dict:
        """核心：单 SQL 元数据硬过滤 + 词法/向量并行打分 + RRF 融合（返回结果与调试信息）"""
        t0 = time.perf_counter()
        query_vec = embed_text(query)
        t_embed = (time.perf_counter() - t0) * 1000
        or_query = build_or_query(query)
        params = {
            "vendor": vendor or None,
            "device_type": device_type or None,
            "protocol": protocol or None,
            "or_query": or_query,
            "query_vec": query_vec,
            "w_text": text_weight,
            "w_vec": vec_weight,
            "rrf_k": rrf_k,
            "limit": limit,
            "include_deprecated": include_deprecated,
        }
        t1 = time.perf_counter()
        with self.conn.cursor() as cur:
            cur.execute(HYBRID_SQL, params)
            cols = [d.name for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        self.conn.rollback()  # 只读，结束事务
        t_sql = (time.perf_counter() - t1) * 1000
        for r in rows:
            for k in ("r_text", "r_vec"):
                if r[k] is not None:
                    r[k] = int(r[k])
            for k in ("text_rank", "vec_similarity", "text_rrf", "vec_rrf", "rrf_score"):
                if r[k] is not None:
                    r[k] = float(r[k])
        shown_params = {k: v for k, v in params.items() if k != "query_vec"}
        shown_params["query_vec"] = f"<{len(query_vec)}-dim vector from {EMBED_MODEL}>"
        return {
            "results": _to_jsonable(rows),
            "embed_ms": round(t_embed, 1),
            "sql_ms": round(t_sql, 1),
            "elapsed_ms": round(t_embed + t_sql, 1),
            "or_query": or_query,
            "sql_preview": HYBRID_SQL.strip(),
            "params": shown_params,
        }

    def hybrid_search(self, query: str, vendor: Optional[str] = None, device_type: Optional[str] = None,
                      text_weight: float = 0.7, vec_weight: float = 0.3, limit: int = 3,
                      protocol: Optional[str] = None, rrf_k: float = 60.0,
                      include_deprecated: bool = False) -> list[dict]:
        return self.hybrid_search_full(
            query, vendor=vendor, device_type=device_type, protocol=protocol,
            text_weight=text_weight, vec_weight=vec_weight, rrf_k=rrf_k, limit=limit,
            include_deprecated=include_deprecated,
        )["results"]

    def jsonb_port_search(
        self,
        is_http_compatible: Optional[bool] = None,
        port: Optional[int] = None,
        transport: Optional[str] = None,
        only_active: bool = True,
    ) -> dict:
        crit: dict = {}
        if is_http_compatible is not None:
            crit["is_http_compatible"] = is_http_compatible
        if port is not None:
            crit["port"] = port
        if transport:
            crit["transport"] = transport
        jsonb_filter = [crit]  # 空对象 {} 被任何元素包含 -> 返回所有有端口记录
        active_clause = "AND status = 'verified' AND superseded_by IS NULL" if only_active else ""
        sql = (
            f"SELECT {LIST_COLS} FROM device_protocol_memory\n"
            f"WHERE port_bindings @> %s::jsonb\n  {active_clause}\nORDER BY id;"
        )
        t0 = time.perf_counter()
        with self.conn.cursor() as cur:
            cur.execute(sql, (json.dumps(jsonb_filter),))
            cols = [d.name for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        self.conn.rollback()
        elapsed = (time.perf_counter() - t0) * 1000
        preview = sql.replace("%s", f"'{json.dumps(jsonb_filter)}'")
        return {
            "results": _to_jsonable(rows),
            "jsonb_filter": jsonb_filter,
            "sql_preview": preview,
            "elapsed_ms": round(elapsed, 1),
        }

    def list_memories(self, vendor: Optional[str] = None, device_type: Optional[str] = None,
                      status: Optional[str] = None, only_active: bool = False) -> list[dict]:
        sql = f"""
            SELECT {LIST_COLS} FROM device_protocol_memory
            WHERE (%(vendor)s::text IS NULL OR vendor = %(vendor)s)
              AND (%(device_type)s::text IS NULL OR device_type = %(device_type)s)
              AND (%(status)s::text IS NULL OR status = %(status)s)
              AND (NOT %(only_active)s::bool OR (status = 'verified' AND superseded_by IS NULL))
            ORDER BY id DESC;
        """
        with self.conn.cursor() as cur:
            cur.execute(sql, {"vendor": vendor or None, "device_type": device_type or None,
                              "status": status or None, "only_active": only_active})
            cols = [d.name for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        self.conn.rollback()
        return _to_jsonable(rows)

    def get_stats(self) -> dict:
        with self.conn.cursor() as cur:
            cur.execute("SELECT status, count(*) FROM device_protocol_memory GROUP BY status;")
            by_status = {"verified": 0, "provisional": 0, "deprecated": 0}
            by_status.update({s: c for s, c in cur.fetchall()})
            cur.execute("SELECT DISTINCT vendor FROM device_protocol_memory ORDER BY 1;")
            vendors = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT DISTINCT device_type FROM device_protocol_memory ORDER BY 1;")
            device_types = [r[0] for r in cur.fetchall()]
            cur.execute("SELECT DISTINCT protocol FROM device_protocol_memory ORDER BY 1;")
            protocols = [r[0] for r in cur.fetchall()]
            cur.execute(
                "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'device_protocol_memory' ORDER BY indexname;"
            )
            indexes = [{"name": n, "definition": d} for n, d in cur.fetchall()]
            cur.execute("SELECT version();")
            pg_version = cur.fetchone()[0]
            cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector';")
            r = cur.fetchone()
            pgvector = r[0] if r else None
        self.conn.rollback()
        return {
            "by_status": by_status,
            "total": sum(by_status.values()),
            "vendors": vendors,
            "device_types": device_types,
            "protocols": protocols,
            "indexes": indexes,
            "pg_version": pg_version,
            "pgvector_version": pgvector,
        }
