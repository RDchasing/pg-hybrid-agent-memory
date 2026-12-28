import os
from memory_store import HybridMemoryStore, PortBinding, ProtocolMemory, DEMO_SEEDS, OUSTER_V4_MEMORY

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
    for s in DEMO_SEEDS:
        store.add_memory(s)
    print(f"Seeded {len(DEMO_SEEDS)} protocol memories.")

    # 实验 1：精确符号召回（观察 r_text=1 的绝对主导作用）
    print_results("实验1：搜精确错误码 'ErrorCode 216'", store.hybrid_search("ErrorCode 216"))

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
    old_id, new_id = store.supersede_memory("ouster:lidar:config", OUSTER_V4_MEMORY)
    print(f"\nSuperseded Ouster memory: old_id={old_id} -> new_id={new_id}")

    # 取代后再搜 Ouster：旧的 TCP 7501 彻底消失，只返回 v4.0
    print_results(
        "实验4：版本取代后再搜 Ouster 'sensor config'",
        store.hybrid_search("sensor config", vendor="ouster"),
    )
    with store.conn.cursor() as cur:
        cur.execute("SELECT id, status, superseded_by FROM device_protocol_memory ORDER BY id;")
        print("\n全表状态 (id, status, superseded_by):", cur.fetchall())


if __name__ == "__main__":
    main()
