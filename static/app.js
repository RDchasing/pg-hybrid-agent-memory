/* PG Hybrid Memory Demo — vanilla JS */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let presets = {};
let pendingExp4 = false;
let supOld = null;

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.body); }
  const r = await fetch(path, init);
  let data = null;
  try { data = await r.json(); } catch (_) {}
  if (!r.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = detail.map((d) => (d.loc || []).slice(1).join(".") + ": " + d.msg).join("; ");
    const err = new Error(detail || r.statusText); err.status = r.status; throw err;
  }
  return data;
}

function toast(msg, isErr = false) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (isErr ? " err" : ""); t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), isErr ? 6000 : 3200);
}

/* ---------- tabs ---------- */
function switchTab(name) {
  $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
  if (name === "vault") loadVault();
  if (name === "schema") loadSchema();
}
$$(".tab").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

/* ---------- health & stats ---------- */
async function refreshHealth() {
  try {
    const h = await api("/api/health");
    const pg = $("#h-pg"), ol = $("#h-ollama");
    pg.className = "pill " + (h.postgres === "ok" ? "ok" : "bad");
    pg.innerHTML = `<i class="dot"></i>PostgreSQL ${esc(h.pg_version || "").replace("PostgreSQL ", "")} · pgvector ${esc(h.pgvector || "?")}`;
    const okOl = h.ollama === "ok" && h.model_ready;
    ol.className = "pill " + (okOl ? "ok" : "bad");
    ol.innerHTML = `<i class="dot"></i>Ollama · ${esc(h.embed_model)} 768d${okOl ? "" : h.ollama === "ok" ? "（模型未安装）" : "（不可达）"}`;
    const s = h.by_status || {};
    $("#c-verified").textContent = s.verified ?? 0;
    $("#c-provisional").textContent = s.provisional ?? 0;
    $("#c-deprecated").textContent = s.deprecated ?? 0;
  } catch (e) { toast("健康检查失败: " + e.message, true); }
}

async function refreshFilters() {
  const st = await api("/api/stats");
  const fill = (sel, items) => {
    const cur = sel.value;
    sel.innerHTML = '<option value="">全部</option>' + items.map((i) => `<option>${esc(i)}</option>`).join("");
    if (items.includes(cur)) sel.value = cur;
  };
  fill($("#f-vendor"), st.vendors); fill($("#f-proto"), st.protocols); fill($("#v-vendor"), st.vendors);
  return st;
}

async function refreshAll() {
  await Promise.all([refreshHealth(), refreshFilters()]);
  if ($("#tab-vault").classList.contains("active")) loadVault();
}

/* ---------- rendering helpers ---------- */
function portsHtml(ports, match) {
  return `<div class="ports">` + (ports || []).map((p) => {
    const m = match && (match.port == null || match.port === p.port) && (match.transport == null || match.transport === p.transport) &&
      (match.is_http_compatible == null || match.is_http_compatible === p.is_http_compatible);
    return `<span class="port ${p.is_http_compatible ? "http" : "bin"} ${m ? "match" : ""}" title="${esc(p.note)}">` +
      `${esc(p.transport)}/${p.port} · ${p.is_http_compatible ? "HTTP 兼容" : "禁发 HTTP"}${p.note ? " · " + esc(p.note) : ""}</span>`;
  }).join("") + `</div>`;
}
const statusChip = (s) => `<span class="chip st-${s}">${s}</span>`;
const flowBtn = (ref) => ref ? `<button class="flowbtn" data-flow="${esc(ref)}">📄 ${esc(ref)}</button>` : `<span class="muted">无 L2 工作流</span>`;

function cardCommon(r) {
  return `<h4><span class="mono">${esc(r.spec_key)}</span> ${statusChip(r.status)}</h4>
    <div class="tags"><span class="tag">vendor=${esc(r.vendor)}</span><span class="tag">type=${esc(r.device_type)}</span>
    <span class="tag">protocol=${esc(r.protocol)}</span><span class="tag">fw=${esc(r.firmware_range)}</span><span class="tag">id=#${r.id}</span>
    ${r.superseded_by ? `<span class="tag">superseded_by=#${r.superseded_by}</span>` : ""}</div>`;
}

document.addEventListener("click", async (e) => {
  const fb = e.target.closest("[data-flow]");
  if (fb) openFlow(fb.dataset.flow);
  if (e.target.closest("[data-close]") || e.target.classList.contains("modal")) $$(".modal").forEach((m) => (m.hidden = true));
});

async function openFlow(ref) {
  try {
    const f = await api("/api/flows/" + ref);
    $("#flow-title").textContent = "L2 工作流 · " + f.path;
    $("#flow-pre").innerHTML = esc(f.content).replace(/(\{\{vault:[^}]+\}\})/g, '<span class="v-hl">$1</span>');
    $("#modal-flow").hidden = false;
  } catch (err) { toast("无法读取工作流: " + err.message, true); }
}

/* ---------- hybrid search ---------- */
async function runSearch(overrides = {}) {
  const query = overrides.query ?? $("#q").value.trim();
  if (!query) { toast("请输入查询", true); return null; }
  const body = {
    query,
    vendor: $("#f-vendor").value || null,
    device_type: $("#f-type").value || null,
    protocol: $("#f-proto").value || null,
    text_weight: parseFloat($("#w-text").value),
    vec_weight: parseFloat($("#w-vec").value),
    limit: parseInt($("#f-limit").value) || 5,
    include_deprecated: $("#f-incl").checked,
  };
  $("#search-results").innerHTML = '<div class="empty">检索中…（首次调用需加载 Embedding 模型）</div>';
  try {
    const d = await api("/api/search/hybrid", { method: "POST", body });
    renderSearch(d, query);
    return d;
  } catch (err) {
    $("#search-results").innerHTML = `<div class="msg err">${esc(err.message)}</div>`;
    return null;
  }
}

function renderSearch(d, query) {
  $("#search-meta").innerHTML = `查询 <b>${esc(query)}</b> · 词项(OR)：<code>${esc(d.or_query)}</code> · Embedding ${d.embed_ms}ms + SQL ${d.sql_ms}ms = <b>${d.elapsed_ms}ms</b> · ${d.results.length} 条`;
  if (!d.results.length) $("#search-results").innerHTML = '<div class="card empty">无结果</div>';
  else {
    $("#search-results").innerHTML = d.results.map((r, i) => {
      const tot = (r.text_rrf + r.vec_rrf) || 1;
      const dim = r.status !== "verified" || r.superseded_by ? "dim" : "";
      return `<div class="res ${dim}"><div class="rank">#${i + 1}</div><div>
        ${cardCommon(r)}
        <div class="score-row">
          <span class="rk ${r.r_text ? "hit" : "none"}">r_text=${r.r_text ?? "None"}</span>
          <span class="rk ${r.r_vec ? "hit-v" : "none"}">r_vec=${r.r_vec ?? "None"}</span>
          <span>cos=${r.vec_similarity != null ? (r.vec_similarity * 100).toFixed(1) + "%" : "-"}</span>
          <span>ts_rank_cd=${r.text_rank != null ? r.text_rank.toFixed(3) : "-"}</span>
          <span class="bar" title="蓝=词法 RRF 贡献，紫=向量 RRF 贡献"><i class="t" style="width:${(r.text_rrf / tot) * 100}%"></i><i class="v" style="width:${(r.vec_rrf / tot) * 100}%"></i></span>
          <span>text ${r.text_rrf.toFixed(4)} + vec ${r.vec_rrf.toFixed(4)} = <b>${r.rrf_score.toFixed(4)}</b></span>
        </div>
        ${portsHtml(r.port_bindings)}
        <div class="summary">${esc(r.summary_text)}</div>
        <div>${flowBtn(r.auth_flow_ref)}</div>
      </div></div>`;
    }).join("");
  }
  $("#sql-box").hidden = false;
  $("#sql-pre").textContent = d.sql_preview;
  $("#params-pre").textContent = JSON.stringify(d.params, null, 2);
}

$("#search-form").addEventListener("submit", (e) => { e.preventDefault(); runSearch(); });
$$("[data-q]").forEach((b) => b.addEventListener("click", () => { $("#q").value = b.dataset.q; runSearch(); }));
$("#w-text").addEventListener("input", (e) => ($("#v-wt").textContent = (+e.target.value).toFixed(2)));
$("#w-vec").addEventListener("input", (e) => ($("#v-wv").textContent = (+e.target.value).toFixed(2)));

/* ---------- jsonb search ---------- */
async function runJsonb() {
  const http = $("#j-http").value;
  const body = {
    is_http_compatible: http === "" ? null : http === "true",
    port: $("#j-port").value ? parseInt($("#j-port").value) : null,
    transport: $("#j-trans").value || null,
    only_active: $("#j-active").checked,
  };
  try {
    const d = await api("/api/search/jsonb", { method: "POST", body });
    $("#jsonb-meta").innerHTML = `过滤条件 <code>${esc(JSON.stringify(d.jsonb_filter))}</code> · ${d.elapsed_ms}ms · ${d.results.length} 条`;
    const match = d.jsonb_filter[0];
    $("#jsonb-results").innerHTML = d.results.length ? d.results.map((r) => `<div class="res" style="grid-template-columns:1fr"><div>
      ${cardCommon(r)}${portsHtml(r.port_bindings, match)}<div class="summary">${esc(r.summary_text)}</div>${flowBtn(r.auth_flow_ref)}</div></div>`).join("")
      : '<div class="card empty">无匹配记录</div>';
    $("#jsonb-sqlbox").hidden = false; $("#jsonb-sql").textContent = d.sql_preview;
    return d;
  } catch (err) { toast(err.message, true); return null; }
}
$("#j-run").addEventListener("click", runJsonb);
$$("[data-jp]").forEach((b) => b.addEventListener("click", () => { $("#j-port").value = b.dataset.jp; $("#j-http").value = ""; runJsonb(); }));

/* ---------- port editor ---------- */
function addPortRow(container, p = { port: 80, transport: "tcp", is_http_compatible: true, note: "" }) {
  const row = document.createElement("div");
  row.className = "port-row";
  row.innerHTML = `<input type="number" class="p-port" min="1" max="65535" value="${p.port}" placeholder="端口">
    <select class="p-trans"><option>tcp</option><option>udp</option></select>
    <select class="p-http"><option value="true">HTTP 兼容</option><option value="false">禁发 HTTP</option></select>
    <input class="p-note" placeholder="备注" value="${esc(p.note)}"><button type="button" class="x" title="删除">×</button>`;
  $(".p-trans", row).value = p.transport; $(".p-http", row).value = String(p.is_http_compatible);
  $(".x", row).addEventListener("click", () => row.remove());
  container.appendChild(row);
}
function setPorts(container, ports) { container.innerHTML = ""; (ports || []).forEach((p) => addPortRow(container, p)); }
function readPorts(container) {
  return $$(".port-row", container).map((r) => ({
    port: parseInt($(".p-port", r).value), transport: $(".p-trans", r).value,
    is_http_compatible: $(".p-http", r).value === "true", note: $(".p-note", r).value,
  }));
}
function fillForm(form, m) {
  for (const k of ["spec_key", "vendor", "device_type", "protocol", "firmware_range", "status", "auth_flow_ref", "summary_text"]) {
    if (form.elements[k] && k in m) form.elements[k].value = m[k] ?? "";
  }
}
function readForm(form, portsEl) {
  const f = form.elements;
  const m = {
    spec_key: f.spec_key.value.trim(), vendor: f.vendor.value.trim(), device_type: f.device_type.value,
    protocol: f.protocol.value.trim(), firmware_range: f.firmware_range.value.trim() || "all",
    auth_flow_ref: f.auth_flow_ref.value.trim() || null, summary_text: f.summary_text.value.trim(),
    port_bindings: readPorts(portsEl),
  };
  if (f.status) m.status = f.status.value;
  return m;
}

/* ---------- add memory ---------- */
setPorts($("#add-ports"), [{ port: 80, transport: "tcp", is_http_compatible: true, note: "" }]);
$("#add-port").addEventListener("click", () => addPortRow($("#add-ports")));
$$("[data-preset]").forEach((b) => b.addEventListener("click", () => {
  const p = presets[b.dataset.preset]; if (!p) return;
  fillForm($("#add-form"), p); setPorts($("#add-ports"), p.port_bindings);
  $("#add-msg").innerHTML = b.dataset.preset === "duplicate_hikvision"
    ? '<div class="msg err">已填入与现有 verified 记录相同的 spec_key，点击写入将触发 idx_active_spec_key 唯一索引拦截（HTTP 409）。</div>' : "";
}));
$("#add-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const box = $("#add-msg"); box.innerHTML = '<div class="msg">写入中…</div>';
  try {
    const r = await api("/api/memories", { method: "POST", body: readForm(e.target, $("#add-ports")) });
    box.innerHTML = `<div class="msg ok">✔ ${esc(r.message)}</div>`; toast(r.message); refreshAll();
  } catch (err) { box.innerHTML = `<div class="msg err">✖ [${err.status || ""}] ${esc(err.message)}</div>`; }
});

/* ---------- vault ---------- */
async function loadVault() {
  const qs = new URLSearchParams();
  if ($("#v-status").value) qs.set("status", $("#v-status").value);
  if ($("#v-vendor").value) qs.set("vendor", $("#v-vendor").value);
  if ($("#v-active").checked) qs.set("only_active", "true");
  const d = await api("/api/memories?" + qs);
  const byId = Object.fromEntries(d.items.map((i) => [i.id, i]));
  $("#vault-list").innerHTML = d.items.length ? d.items.map((r) => {
    const isActive = r.status === "verified" && !r.superseded_by;
    const lineage = r.superseded_by ? `<div class="lineage">#${r.id} [${r.status}] ──superseded_by──▶ #${r.superseded_by} [${(byId[r.superseded_by] || {}).status || "?"}]</div>` : "";
    const predecessors = d.items.filter((x) => x.superseded_by === r.id).map((x) => "#" + x.id);
    const pred = predecessors.length ? `<div class="lineage">取代了历史版本：${predecessors.join(", ")}</div>` : "";
    return `<div class="res ${isActive ? "" : "dim"}" style="grid-template-columns:1fr"><div>
      ${cardCommon(r)}${lineage}${pred}${portsHtml(r.port_bindings)}
      <div class="summary">${esc(r.summary_text)}</div>
      <div>${flowBtn(r.auth_flow_ref)}</div>
      <div class="actions">
        ${isActive ? `<button class="btn small" data-act="supersede" data-id="${r.id}">版本取代 (Supersede)</button>` : ""}
        ${r.status === "provisional" ? `<button class="btn small ok" data-act="verify" data-id="${r.id}">审批生效 (Verify)</button>` : ""}
        ${r.status === "verified" && !r.superseded_by ? `<button class="btn small" data-act="deprecate" data-id="${r.id}">标记废弃</button>` : ""}
        <button class="btn small danger" data-act="delete" data-id="${r.id}">删除</button>
      </div></div></div>`;
  }).join("") : '<div class="card empty">记忆库为空，请点击右上角“重置并灌入初始 Demo 数据”</div>';
  $("#vault-list").dataset.items = JSON.stringify(d.items);
}
["v-status", "v-vendor", "v-active"].forEach((id) => $("#" + id).addEventListener("change", loadVault));
$("#v-refresh").addEventListener("click", loadVault);

$("#vault-list").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]"); if (!b) return;
  const id = +b.dataset.id, act = b.dataset.act;
  const items = JSON.parse($("#vault-list").dataset.items || "[]");
  try {
    if (act === "supersede") openSupersede(items.find((i) => i.id === id));
    else if (act === "verify" || act === "deprecate") {
      await api(`/api/memories/${id}/status`, { method: "PATCH", body: { status: act === "verify" ? "verified" : "deprecated" } });
      toast(act === "verify" ? `#${id} 已审批生效` : `#${id} 已标记废弃`); refreshAll();
    } else if (act === "delete") {
      if (!confirm(`确认删除 #${id}？`)) return;
      await api("/api/memories/" + id, { method: "DELETE" }); toast(`#${id} 已删除`); refreshAll();
    }
  } catch (err) { toast(`[${err.status || ""}] ${err.message}`, true); }
});

/* ---------- supersede modal ---------- */
function openSupersede(old) {
  if (!old) return;
  supOld = old;
  $("#sup-old").innerHTML = `<b>当前生效版本 #${old.id}</b> <span class="mono">${esc(old.spec_key)}</span> fw=${esc(old.firmware_range)} protocol=${esc(old.protocol)}${portsHtml(old.port_bindings)}<div class="summary">${esc(old.summary_text)}</div>`;
  fillForm($("#sup-form"), old); setPorts($("#sup-ports"), old.port_bindings);
  $("#sup-fill-ouster").hidden = old.spec_key !== "ouster:lidar:config";
  $("#modal-sup").hidden = false;
}
$("#sup-add-port").addEventListener("click", () => addPortRow($("#sup-ports")));
$("#sup-fill-ouster").addEventListener("click", () => {
  const p = presets.ouster_v4; fillForm($("#sup-form"), p); setPorts($("#sup-ports"), p.port_bindings);
});
$("#sup-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const r = await api("/api/memories/supersede", { method: "POST", body: { old_spec_key: supOld.spec_key, new_memory: readForm(e.target, $("#sup-ports")) } });
    $("#modal-sup").hidden = true; toast(r.message); await refreshAll();
    if (pendingExp4) {
      pendingExp4 = false;
      switchTab("search"); $("#q").value = "sensor config"; $("#f-vendor").value = "ouster"; $("#f-incl").checked = false;
      const d = await runSearch();
      const old = supOld;
      hint(`实验 4 完成：旧记录 #${r.old_id} 在「记忆库」中保留为 deprecated（superseded_by=#${r.new_id}）。当前检索 <code>sensor config</code>（vendor=ouster）仅返回 v4.0 的 HTTP /api/v1/sensor/config，旧 TCP 7501 已消失。` +
        `可勾选「包含已废弃」对比，或到「④ 记忆库」查看版本谱系。`);
    } else if ($("#tab-vault").classList.contains("active")) loadVault();
  } catch (err) { toast(`[${err.status || ""}] ${err.message}`, true); }
});

/* ---------- schema tab ---------- */
const IDX_DESC = {
  idx_active_spec_key: "部分唯一索引：同一 spec_key 同一时刻仅允许 1 条 verified 且未被取代的权威记录，保留全部历史。",
  idx_dpm_filter: "元数据前置硬过滤复合索引（vendor, device_type, protocol），仅覆盖生效记录。",
  idx_dpm_ports_gin: "JSONB GIN：支持 port_bindings @> … 精确反查（如非 HTTP 端口、37777）。",
  idx_dpm_fts_gin: "tsvector GIN（'simple' 配置）：保留 RPC2_Login / ErrorCode 216 等精确符号。",
  idx_dpm_vec_hnsw: "pgvector HNSW（余弦距离）：近似最近邻语义召回。",
  device_protocol_memory_pkey: "主键索引。",
};
async function loadSchema() {
  const st = await api("/api/stats");
  $("#env-info").innerHTML = `${esc(st.pg_version)}<br>pgvector ${esc(st.pgvector_version)} · 共 ${st.total} 条记忆（verified ${st.by_status.verified} / provisional ${st.by_status.provisional} / deprecated ${st.by_status.deprecated}）`;
  $("#idx-table tbody").innerHTML = st.indexes.map((i) => `<tr><td class="mono"><b>${esc(i.name)}</b></td><td>${esc(IDX_DESC[i.name] || "")}</td><td class="mono">${esc(i.definition)}</td></tr>`).join("");
}

/* ---------- walkthrough ---------- */
function hint(html) { const h = $("#exp-hint"); h.innerHTML = html; h.hidden = false; h.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
async function resetFilters() {
  $("#f-vendor").value = ""; $("#f-type").value = ""; $("#f-proto").value = ""; $("#f-incl").checked = false;
  $("#w-text").value = 0.7; $("#w-vec").value = 0.3; $("#v-wt").textContent = "0.70"; $("#v-wv").textContent = "0.30";
}
async function runExp(n) {
  try {
    if (n === 1) {
      switchTab("search"); resetFilters(); $("#q").value = "ErrorCode 216";
      const d = await runSearch(); if (!d) return;
      const t = d.results[0];
      hint(`实验 1：<code>ErrorCode 216</code> 的词法排名 <b>r_text=${t.r_text}</b> 命中 <span class="mono">${esc(t.spec_key)}</span> 并位列第 1（词法权重 0.7 主导，向量 r_vec=${t.r_vec}）。精确符号靠 tsvector('simple')，不会被向量“模糊化”。`);
    } else if (n === 2) {
      switchTab("search"); resetFilters(); $("#f-type").value = "camera"; $("#q").value = "how to login with password hash and get cookie";
      const d = await runSearch(); if (!d) return;
      const s = d.results.map((r) => `${r.spec_key}(r_text=${r.r_text ?? "None"}, r_vec=${r.r_vec ?? "None"})`).join("； ");
      hint(`实验 2：查询里没有 ErrorCode/端口等精确标识符，主要靠向量语义召回登录协议：${esc(s)}。` +
        `（普通英文词如 login 可能产生少量词法命中；想看完全 r_text=None，可点「纯语义（无词重叠）」示例。）`);
    } else if (n === 3) {
      switchTab("jsonb"); $("#j-http").value = "false"; $("#j-port").value = ""; $("#j-trans").value = ""; $("#j-active").checked = true;
      const d = await runJsonb(); if (!d) return;
      hint(`实验 3：<code>port_bindings @&gt; '[{"is_http_compatible": false}]'</code> 命中 ${d.results.map((r) => `<span class="mono">${esc(r.spec_key)}</span>`).join("、")}，黄框为命中的二进制端口——Agent 据此禁止对这些端口发 HTTP。`);
    } else if (n === 4) {
      const d = await api("/api/memories?vendor=ouster&only_active=true");
      const cur = d.items.find((i) => i.spec_key === "ouster:lidar:config");
      if (!cur) { toast("当前无生效的 Ouster 记录（可能已取代过），请先点“重置并灌入初始 Demo 数据”", true); return; }
      if (cur.protocol !== "tcp_plaintext") { toast("Ouster 已是新版本，请先重置 Demo 数据再演示", true); return; }
      pendingExp4 = true; openSupersede(cur);
      const p = presets.ouster_v4; fillForm($("#sup-form"), p); setPorts($("#sup-ports"), p.port_bindings);
      hint("实验 4：已预填 Ouster v4.0（http_rest, >=4.0, 端口 80 /api/v1/sensor/config）。点击「提交事务取代」完成 ACID 版本取代。");
    }
  } catch (err) { toast(err.message, true); }
}
$$(".exp-card").forEach((c) => c.addEventListener("click", () => runExp(+c.dataset.exp)));

/* ---------- reset ---------- */
$("#btn-reset").addEventListener("click", async () => {
  if (!confirm("将清空整张表并重新灌入 3 条初始数据，确认？")) return;
  try {
    const r = await api("/api/demo/reset-seed", { method: "POST" });
    toast(r.message); $("#exp-hint").hidden = true; $("#search-results").innerHTML = ""; $("#search-meta").textContent = "";
    refreshAll();
  } catch (err) { toast(err.message, true); }
});

/* ---------- init ---------- */
(async function init() {
  presets = await api("/api/demo/presets");
  await refreshAll();
  setInterval(refreshHealth, 20000);
})();
