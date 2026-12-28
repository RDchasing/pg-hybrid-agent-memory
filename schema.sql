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
