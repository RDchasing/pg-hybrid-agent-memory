import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional

import httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import memory_store as ms
from memory_store import HybridMemoryStore, ProtocolMemory

DSN = os.getenv("DATABASE_URL", ms.DEFAULT_DSN)
BASE_DIR = Path(__file__).parent.resolve()
STATIC_DIR = BASE_DIR / "static"
FLOWS_DIR = (BASE_DIR / "flows").resolve()


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = HybridMemoryStore(DSN)
    try:
        store.init_schema()
        with store.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM device_protocol_memory;")
            n = cur.fetchone()[0]
        store.conn.rollback()
        if n == 0:
            try:
                store.seed_demo_data(reset=False)
                print("Auto-seeded demo data.")
            except Exception as e:  # Ollama 未就绪时不阻止启动
                print(f"[warn] auto-seed skipped: {e}")
    finally:
        store.close()
    yield


app = FastAPI(title="PG Hybrid Memory Demo", lifespan=lifespan)


def get_store():
    store = HybridMemoryStore(DSN)
    try:
        yield store
    finally:
        store.close()


UNIQUE_MSG = (
    "违反唯一索引 idx_active_spec_key：同一 spec_key 同一时刻只允许一条 verified 权威记录。"
    "请使用【版本取代 (Supersede)】，或先将新记录状态设为 provisional。"
)


def ollama_error(e: Exception) -> HTTPException:
    return HTTPException(503, f"Embedding 服务 (Ollama {ms.OLLAMA_BASE_URL}, 模型 {ms.EMBED_MODEL}) 不可用: {e}")


# ---------- models ----------
class SupersedeReq(BaseModel):
    old_spec_key: str
    new_memory: ProtocolMemory


class StatusReq(BaseModel):
    status: Literal["provisional", "verified", "deprecated"]


class HybridReq(BaseModel):
    query: str = Field(min_length=1)
    vendor: Optional[str] = None
    device_type: Optional[str] = None
    protocol: Optional[str] = None
    text_weight: float = 0.7
    vec_weight: float = 0.3
    rrf_k: float = 60.0
    limit: int = Field(5, ge=1, le=50)
    include_deprecated: bool = False


class JsonbReq(BaseModel):
    is_http_compatible: Optional[bool] = None
    port: Optional[int] = None
    transport: Optional[Literal["tcp", "udp"]] = None
    only_active: bool = True


# ---------- routes ----------
@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health():
    out = {"postgres": "error", "pgvector": None, "ollama": "error", "model_ready": False,
           "embed_model": ms.EMBED_MODEL, "total": None, "pg_version": None}
    try:
        with HybridMemoryStore(DSN) as s:
            st = s.get_stats()
            out.update(postgres="ok", pgvector=st["pgvector_version"], total=st["total"],
                       pg_version=st["pg_version"].split(",")[0], by_status=st["by_status"])
    except Exception as e:
        out["postgres_error"] = str(e)
    try:
        r = httpx.get(f"{ms.OLLAMA_BASE_URL}/api/tags", timeout=3.0)
        r.raise_for_status()
        out["ollama"] = "ok"
        names = [m.get("name", "") for m in r.json().get("models", [])]
        out["model_ready"] = any(n == ms.EMBED_MODEL or n.startswith(ms.EMBED_MODEL + ":") for n in names)
    except Exception as e:
        out["ollama_error"] = str(e)
    return out


@app.get("/api/stats")
def stats(store: HybridMemoryStore = Depends(get_store)):
    return store.get_stats()


@app.get("/api/memories")
def list_memories(vendor: Optional[str] = None, device_type: Optional[str] = None,
                  status: Optional[str] = None, only_active: bool = False,
                  store: HybridMemoryStore = Depends(get_store)):
    return {"items": store.list_memories(vendor, device_type, status, only_active)}


@app.post("/api/memories")
def add_memory(mem: ProtocolMemory, store: HybridMemoryStore = Depends(get_store)):
    try:
        new_id = store.add_memory(mem)
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, UNIQUE_MSG)
    except httpx.HTTPError as e:
        raise ollama_error(e)
    return {"id": new_id, "message": f"已写入记忆 #{new_id} ({mem.status})"}


@app.post("/api/memories/supersede")
def supersede(req: SupersedeReq, store: HybridMemoryStore = Depends(get_store)):
    try:
        old_id, new_id = store.supersede_memory(req.old_spec_key, req.new_memory)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except httpx.HTTPError as e:
        raise ollama_error(e)
    return {"old_id": old_id, "new_id": new_id,
            "message": f"事务已提交：#{old_id} → deprecated (superseded_by={new_id})，#{new_id} 生效"}


@app.patch("/api/memories/{memory_id}/status")
def patch_status(memory_id: int, req: StatusReq, store: HybridMemoryStore = Depends(get_store)):
    try:
        return store.update_status(memory_id, req.status)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, UNIQUE_MSG)


@app.delete("/api/memories/{memory_id}")
def delete_memory(memory_id: int, store: HybridMemoryStore = Depends(get_store)):
    if not store.delete_memory(memory_id):
        raise HTTPException(404, "not found")
    return {"deleted": memory_id}


@app.post("/api/search/hybrid")
def search_hybrid(req: HybridReq, store: HybridMemoryStore = Depends(get_store)):
    try:
        return store.hybrid_search_full(
            req.query, vendor=req.vendor, device_type=req.device_type, protocol=req.protocol,
            text_weight=req.text_weight, vec_weight=req.vec_weight, rrf_k=req.rrf_k,
            limit=req.limit, include_deprecated=req.include_deprecated,
        )
    except httpx.HTTPError as e:
        raise ollama_error(e)


@app.post("/api/search/jsonb")
def search_jsonb(req: JsonbReq, store: HybridMemoryStore = Depends(get_store)):
    return store.jsonb_port_search(req.is_http_compatible, req.port, req.transport, req.only_active)


@app.post("/api/demo/reset-seed")
def reset_seed(store: HybridMemoryStore = Depends(get_store)):
    try:
        ids = store.seed_demo_data(reset=True)
    except httpx.HTTPError as e:
        raise ollama_error(e)
    return {"ids": ids, "message": f"已重置并灌入 {len(ids)} 条初始数据"}


@app.get("/api/demo/presets")
def presets():
    return {
        "ouster_v4": ms.OUSTER_V4_MEMORY.model_dump(),
        "axis_vapix": ms.EXTRA_PRESETS["axis_vapix"].model_dump(),
        "uniview_nvr": ms.EXTRA_PRESETS["uniview_nvr"].model_dump(),
        "duplicate_hikvision": ms.DEMO_SEEDS[0].model_dump(),
    }


@app.get("/api/flows/{flow_path:path}")
def get_flow(flow_path: str):
    rel = flow_path[len("flows/"):] if flow_path.startswith("flows/") else flow_path
    target = (FLOWS_DIR / rel).resolve()
    if not target.is_relative_to(FLOWS_DIR) or not target.is_file():
        raise HTTPException(404, "flow not found")
    return {"path": f"flows/{target.name}", "content": target.read_text(encoding="utf-8")}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
