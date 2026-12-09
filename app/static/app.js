/* JIT bailout recovery analyzer — vanilla JS frontend. */
"use strict";

const REGISTERS = ["A", "B", "C"];
const MAX_INSTR = 12;
const MAX_EXITS = 64;

const state = {
  instructions: [],
  exits: [],
  allow_xor: true,
  snapshot_policy: "auto",
};
let lastResponse = null;
let scenarios = [];

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function maskBin(m) { return Number(m).toString(2).padStart(3, "0"); }
function maskFormula(m) {
  const regs = REGISTERS.filter((_, i) => m & (1 << i));
  return regs.length ? regs.map((r) => `${r}₀`).join(" ⊕ ") : "0";
}
function snapName(s) { return s === null || s === undefined ? "禁用快照" : `入口留存 ${s}`; }
function modeKey(s) { return s === null ? "off" : s; }

function toast(msg) {
  let el = $(".toast");
  if (!el) {
    el = document.createElement("div");
    el.className = "toast";
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), 2200);
}

/* ---------------- scenario presets ---------------- */
async function loadExamples() {
  try {
    const resp = await fetch("/api/examples");
    const data = await resp.json();
    scenarios = data.scenarios || [];
  } catch (e) {
    scenarios = [];
  }
  const box = $("#preset-list");
  box.innerHTML = "";
  scenarios.forEach((s) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "preset-btn";
    btn.innerHTML = `<span class="p-name">${esc(s.name)}</span><span class="p-desc">${esc(s.description)}</span>`;
    btn.addEventListener("click", () => loadPayload(s.payload));
    box.appendChild(btn);
  });
}

function loadPayload(p) {
  state.instructions = (p.instructions || []).map((i) => ({ ...i }));
  state.exits = (p.exits || []).map((e) => ({ ...e }));
  state.allow_xor = p.allow_xor !== false;
  state.snapshot_policy = p.snapshot_policy || "auto";
  $("#allow-xor").checked = state.allow_xor;
  $("#snap-policy").value = state.snapshot_policy;
  renderInstructions();
  renderExits();
  analyze();
}

/* ---------------- instruction editor ---------------- */
function regOptions(selected) {
  return REGISTERS.map((r) =>
    `<option value="${r}"${r === selected ? " selected" : ""}>${r}</option>`).join("");
}
function opSymbol(type) {
  return type === "copy" ? "←" : type === "zero" ? "← 0" : "^=";
}

function renderInstructions() {
  const list = $("#instr-list");
  list.innerHTML = "";
  state.instructions.forEach((ins, i) => {
    const row = document.createElement("div");
    row.className = "instr-row";
    row.innerHTML = `
      <span class="idx">${i + 1}</span>
      <div class="row-controls">
        <select data-act="type" data-i="${i}" aria-label="指令类型">
          <option value="copy">复制</option>
          <option value="zero">清零</option>
          <option value="xor">异或</option>
        </select>
        <span class="op-label">左</span>
        <select data-act="dst" data-i="${i}" class="reg-sel" aria-label="目的寄存器">${regOptions(ins.dst)}</select>
        <span class="op-arrow" data-role="op">${opSymbol(ins.type)}</span>
        <span class="op-label" data-role="src-label">右</span>
        <select data-act="src" data-i="${i}" class="reg-sel" data-role="src" aria-label="源寄存器">${regOptions(ins.src || "A")}</select>
      </div>
      <button class="row-del" data-act="del-ins" data-i="${i}" title="删除该指令" aria-label="删除指令">✕</button>`;
    row.querySelector('[data-act="type"]').value = ins.type;
    row.querySelector('[data-act="dst"]').value = ins.dst;
    const srcSel = row.querySelector('[data-act="src"]');
    srcSel.value = ins.src || "A";
    const isZero = ins.type === "zero";
    srcSel.style.display = isZero ? "none" : "";
    row.querySelector('[data-role="src-label"]').style.display = isZero ? "none" : "";
    list.appendChild(row);
  });
  $("#instr-count").textContent = state.instructions.length;
  $("#add-instr").disabled = state.instructions.length >= MAX_INSTR;
}

$("#instr-list").addEventListener("change", (e) => {
  const el = e.target;
  const act = el.dataset.act;
  const i = Number(el.dataset.i);
  if (!act || Number.isNaN(i) || !state.instructions[i]) return;
  const ins = state.instructions[i];
  if (act === "type") {
    ins.type = el.value;
    if (ins.type !== "zero" && !ins.src) ins.src = "A";
    renderInstructions();
    renderExits();
  } else if (act === "dst") {
    ins.dst = el.value;
  } else if (act === "src") {
    ins.src = el.value;
  }
});
$("#instr-list").addEventListener("click", (e) => {
  const btn = e.target.closest('[data-act="del-ins"]');
  if (!btn) return;
  state.instructions.splice(Number(btn.dataset.i), 1);
  renderInstructions();
  renderExits();
});
$("#add-instr").addEventListener("click", () => {
  if (state.instructions.length >= MAX_INSTR) return;
  state.instructions.push({ type: "xor", dst: "A", src: "B" });
  renderInstructions();
  renderExits();
});

/* ---------------- exit editor ---------------- */
function positionOptions(selected) {
  let opts = `<option value="0">入口（第 0 条之前）</option>`;
  for (let k = 1; k <= state.instructions.length; k++) {
    opts += `<option value="${k}"${Number(selected) === k ? " selected" : ""}>第 ${k} 条指令后</option>`;
  }
  if (Number(selected) > state.instructions.length) {
    opts += `<option value="${selected}" selected>第 ${selected} 条后（超出）</option>`;
  }
  return opts;
}

function renderExits() {
  const list = $("#exit-list");
  list.innerHTML = "";
  const n = state.instructions.length;
  state.exits.forEach((ex, i) => {
    if (Number(ex.after) > n) ex.after = n;
    const row = document.createElement("div");
    row.className = "exit-row";
    row.innerHTML = `
      <span class="idx">E${i + 1}</span>
      <div class="row-controls">
        <select data-act="after" data-i="${i}" aria-label="退出点位置">${positionOptions(ex.after)}</select>
        <span class="op-label">需要</span>
        <select data-act="reg" data-i="${i}" class="reg-sel" aria-label="需要的入口寄存器">${regOptions(ex.reg)}</select>
        <span class="op-label">₀</span>
      </div>
      <button class="row-del" data-act="del-exit" data-i="${i}" title="删除退出点" aria-label="删除退出点">✕</button>`;
    row.querySelector('[data-act="after"]').value = String(ex.after);
    row.querySelector('[data-act="reg"]').value = ex.reg;
    list.appendChild(row);
  });
  $("#exit-count").textContent = state.exits.length;
  $("#add-exit").disabled = state.exits.length >= MAX_EXITS;
}

$("#exit-list").addEventListener("change", (e) => {
  const el = e.target;
  const act = el.dataset.act;
  const i = Number(el.dataset.i);
  if (!act || Number.isNaN(i) || !state.exits[i]) return;
  if (act === "after") state.exits[i].after = Number(el.value);
  if (act === "reg") state.exits[i].reg = el.value;
});
$("#exit-list").addEventListener("click", (e) => {
  const btn = e.target.closest('[data-act="del-exit"]');
  if (!btn) return;
  state.exits.splice(Number(btn.dataset.i), 1);
  renderExits();
});
$("#add-exit").addEventListener("click", () => {
  if (state.exits.length >= MAX_EXITS) return;
  state.exits.push({ after: state.instructions.length, reg: "A" });
  renderExits();
});

$("#allow-xor").addEventListener("change", (e) => { state.allow_xor = e.target.checked; });
$("#snap-policy").addEventListener("change", (e) => { state.snapshot_policy = e.target.value; });

$("#reset-btn").addEventListener("click", () => {
  state.instructions = [];
  state.exits = [];
  state.allow_xor = true;
  state.snapshot_policy = "auto";
  $("#allow-xor").checked = true;
  $("#snap-policy").value = "auto";
  renderInstructions();
  renderExits();
  lastResponse = null;
  $("#result-body").hidden = true;
  $("#result-body").innerHTML = "";
  $("#result-empty").hidden = false;
});

/* ---------------- analysis ---------------- */
function buildPayload() {
  return {
    instructions: state.instructions.map((ins) =>
      ins.type === "zero"
        ? { type: "zero", dst: ins.dst }
        : { type: ins.type, dst: ins.dst, src: ins.src }),
    exits: state.exits.map((e) => ({ after: Number(e.after), reg: e.reg })),
    allow_xor: state.allow_xor,
    snapshot_policy: state.snapshot_policy,
  };
}

function showError(msg) {
  const box = $("#form-error");
  box.textContent = msg;
  box.hidden = false;
}
function hideError() { $("#form-error").hidden = true; }

$("#analyze-btn").addEventListener("click", () => analyze());

async function analyze(policyOverride) {
  hideError();
  state.allow_xor = $("#allow-xor").checked;
  state.snapshot_policy = $("#snap-policy").value;
  if (policyOverride) {
    state.snapshot_policy = policyOverride;
    $("#snap-policy").value = policyOverride;
  }
  const btn = $("#analyze-btn");
  btn.disabled = true;
  const oldText = btn.textContent;
  btn.textContent = "分析中…";
  try {
    const resp = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(buildPayload()),
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      showError(data.error || `分析请求失败（HTTP ${resp.status}）`);
      return;
    }
    lastResponse = data;
    renderResult(data);
    updateTopCoqBadge(data.coqc_available, data.coqc_version, null);
    runCoqVerification(data.coq_source);
  } catch (err) {
    showError(`无法连接分析服务：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
}

/* ---------------- result rendering ---------------- */
function poolAtom(pool, idx) {
  const s = pool[idx];
  if (s.kind === "live") {
    return `<span class="val-chip live" title="现场寄存器 ${s.reg} 在第 ${s.after} 条指令后的掩码 ${maskBin(s.mask)}（${esc(maskFormula(s.mask))}）">${s.reg}<sub>${s.after}</sub></span>`;
  }
  return `<span class="val-chip snap" title="入口留存的 ${s.reg} 入口字节，所有退出点共用（掩码 ${maskBin(s.mask)}）">S<sub>${s.reg}</sub></span>`;
}

function formulaHTML(er) {
  const ch = er.chosen;
  let core;
  if (ch.kind === "one") {
    core = poolAtom(er.pool, ch.slots[0]);
  } else {
    core = `${poolAtom(er.pool, ch.slots[0])}<span class="xor-op">⊕</span>${poolAtom(er.pool, ch.slots[1])}`;
  }
  return `
    <div class="recovery-formula">
      ${core}
      <span class="formula-eq">=</span>
      <span class="formula-target">${er.target_reg}<sub>0</sub></span>
      <span class="kind-pill">${ch.kind === "one" ? "直接取值" : "异或一次"}</span>
    </div>
    <div class="mask-check">掩码等式：<span class="mask-bits">${maskBin(ch.mask)}</span>
      = 目标单位掩码 <span class="mask-bits">${maskBin(er.target_mask)}</span>
      （即 ${esc(er.target_formula)}）<span class="ok">　✓ 对任意入口字节成立</span></div>`;
}

function candidateTraceHTML(er) {
  const rows = er.candidates.map((c) => {
    const isChosen = er.chosen && c.coq === er.chosen.coq;
    const hit = c.mask === er.target_mask;
    return `<tr>
      <td>${esc(c.display)}</td>
      <td>${maskBin(c.mask)}</td>
      <td>${esc(maskFormula(c.mask))}</td>
      <td class="${hit ? "match-yes" : "match-no"}">${hit ? "命中 ✓" : "—"}${isChosen ? "（采用）" : ""}</td>
    </tr>`;
  }).join("");
  const poolRows = er.pool.map((s) => `
    <tr><td>${s.kind === "live" ? `现场 ${s.reg}[${s.after}]` : `快照 S_${s.reg}`}</td>
      <td>${maskBin(s.mask)}</td><td>${esc(maskFormula(s.mask))}</td></tr>`).join("");
  return `
    <details class="trace">
      <summary>掩码推演与本退出点的 ${er.candidates.length} 个合法恢复式枚举</summary>
      <table class="trace-grid">
        <thead><tr><th>恢复池取值</th><th>掩码</th><th>入口组成</th></tr></thead>
        <tbody>${poolRows}</tbody>
      </table>
      <table class="trace-grid">
        <thead><tr><th>恢复式</th><th>结果掩码</th><th>组成</th><th>是否等于 ${er.target_reg}₀</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="trace-note">文法：每个池值可直接取；勾选允许异或时，还可取任意两个不同池值异或一次。求解器按「直接取值优先、池序优先」选择采用式，Coq 证书逐式给出机器校验。</p>
    </details>`;
}

function modeChipsHTML(res) {
  const feasible = res.modes.filter((m) => m.feasible);
  if (res.modes.length <= 1) return "";
  const current = res.solution ? modeKey(res.solution.snapshot) : null;
  const chips = res.modes.map((m) => {
    const key = modeKey(m.snapshot);
    const cls = m.feasible ? "mode-chip feasible" : "mode-chip";
    const cur = key === current ? " current" : "";
    const label = m.snapshot === null ? "禁用快照" : `留存 ${m.snapshot}`;
    const title = m.feasible ? "该策略可行，点击切换并重新生成对应证书" : "该策略无解";
    return `<button type="button" class="${cls}${cur}" data-mode="${key}" ${m.feasible ? "" : "disabled"} title="${esc(title)}">${label}${key === current ? " · 当前" : m.feasible ? " ✓" : " ✗"}</button>`;
  }).join("");
  return `<div class="mode-chips"><span class="hint" style="align-self:center">其他快照策略：</span>${chips}</div>`;
}

function solutionHTML(data) {
  const res = data.result;
  const sol = res.solution;
  const snapText = sol.snapshot === null
    ? "禁用快照：所有恢复值都取自退出点的现场寄存器 A/B/C。"
    : `在入口留存寄存器 <b>${sol.snapshot}</b> 的原始字节（S_${sol.snapshot} = ${sol.snapshot}₀），全部 ${res.problem.exits.length} 个退出点共用这一份快照。`;
  const cards = sol.exits.map((er, i) => `
    <article class="card exit-card">
      <div class="exit-head">
        <div class="exit-title"><span class="e-tag">退出点 ${i + 1}</span>第 ${er.after} 条指令之后</div>
        <div class="need-tag">需要入口值 ${er.target_reg}₀</div>
      </div>
      ${formulaHTML(er)}
      ${candidateTraceHTML(er)}
    </article>`).join("");
  return `
    <div class="banner banner-good">
      <h2><span class="verdict-icon">✓</span>有解 —— 已找到兼顾全部退出点的恢复方案</h2>
      <p>${esc(data.summary)}</p>
      <div class="snap-choice">
        <span class="sc-label">快照选择</span>
        <span class="sc-value">${sol.snapshot === null ? "SNAPSHOT OFF" : `SNAPSHOT = ${sol.snapshot}（入口留存）`}</span>
      </div>
      <p style="margin-top:10px">${snapText}</p>
      ${modeChipsHTML(res)}
    </div>
    <h2 style="margin:6px 2px 0;font-size:1.05rem">各处恢复式（${sol.exits.length}）</h2>
    ${cards}
    ${coqCardHTML(data)}`;
}

function unsatHTML(data) {
  const res = data.result;
  const blocks = res.modes.map((m) => {
    const bi = m.blocking_exit;
    const er = m.exits[bi];
    const cands = er.candidates.map((c) =>
      `<span class="cand-tag">${esc(c.formula)} <span class="cm">→ ${maskBin(c.mask)} ≠ ${maskBin(er.target_mask)}</span></span>`).join("");
    return `
      <div class="blocker-card">
        <h3>快照策略「${esc(snapName(m.snapshot))}」：阻塞于退出点 ${bi + 1}（第 ${er.after} 条指令后需要 ${er.target_reg}₀）</h3>
        <p>该退出点的恢复池掩码为 ${er.pool.map((s) => `${s.kind === "live" ? s.reg + "[" + s.after + "]" : "S_" + s.reg}=${maskBin(s.mask)}`).join("，")}；
           文法允许的 ${er.candidates.length} 个恢复式（${res.problem.allow_xor ? "直接取值 + 两两异或" : "仅直接取值"}）的结果掩码无一等于目标 ${maskBin(er.target_mask)}（${esc(er.target_formula)}）。</p>
        <div class="cand-list">${cands}</div>
      </div>`;
  }).join("");
  return `
    <div class="banner banner-bad">
      <h2><span class="verdict-icon">✕</span>无解 —— 在所给限制下没有方案能兼顾所有退出点</h2>
      <p>${esc(data.summary)}</p>
      <p>下方对每种允许的快照策略给出阻塞退出点与全部合法表达式的穷尽枚举；Coq 证书将这些有限枚举与掩码分离引理组合，机器证明不存在任何合法计划。</p>
    </div>
    ${blocks}
    ${coqCardHTML(data)}`;
}

function coqCardHTML(data) {
  return `
    <section class="card coq-card" id="coq-card">
      <div class="coq-head">
        <h2>Coq 独立校验证书 <span class="hint" id="coq-filename">${esc(data.coq_filename)}</span></h2>
        <div class="coq-actions">
          <button type="button" class="btn btn-soft btn-small" data-coq-action="copy">复制源码</button>
          <button type="button" class="btn btn-soft btn-small" data-coq-action="download">下载 .v</button>
          <button type="button" class="btn btn-soft btn-small" data-coq-action="reverify">重新校验</button>
        </div>
      </div>
      <div class="coq-body">
        <div id="coq-status" class="coq-status-line">
          <span class="spinner"></span><span>证书已生成（${data.coq_source.length} 字符），等待 coqc 校验…</span>
        </div>
        <pre id="coq-output" class="coq-output" hidden></pre>
        <details class="coq-source-wrap">
          <summary>查看生成的 Coq 源码（自包含、无 Require、无公理）</summary>
          <pre id="coq-source" class="coq-source"></pre>
        </details>
        <p class="coq-hint">可将 .v 文件交给任意 Coq 8.12+ 环境执行 <code>coqc ${esc(data.coq_filename)}</code>；末尾的
          <code>Print Assumptions</code> 应输出 <b>Closed under the global context</b>。Docker Compose 镜像内置 Coq，本页会自动完成校验。</p>
      </div>
    </section>`;
}

function renderResult(data) {
  const body = $("#result-body");
  body.hidden = false;
  $("#result-empty").hidden = true;
  body.innerHTML = data.result.solvable ? solutionHTML(data) : unsatHTML(data);
  const srcPre = $("#coq-source");
  if (srcPre) srcPre.textContent = data.coq_source;
}

/* mode-chip switching (re-analyze under a fixed policy) */
$("#result-body").addEventListener("click", (e) => {
  const chip = e.target.closest("[data-mode]");
  if (chip && !chip.disabled) {
    const key = chip.dataset.mode;
    analyze(key === "off" ? "off" : key);
    window.scrollTo({ top: $("#result-body").getBoundingClientRect().top + window.scrollY - 80, behavior: "smooth" });
    return;
  }
  const actionBtn = e.target.closest("[data-coq-action]");
  if (actionBtn) handleCoqAction(actionBtn.dataset.coqAction);
});

function currentCoqSource() {
  return lastResponse ? lastResponse.coq_source : "";
}

function handleCoqAction(action) {
  const src = currentCoqSource();
  if (!src) return;
  if (action === "download") {
    const blob = new Blob([src], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = lastResponse.coq_filename || "certificate.v";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    toast("已下载 Coq 证书 .v");
  } else if (action === "copy") {
    const done = () => toast("Coq 源码已复制到剪贴板");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(src).then(done).catch(() => fallbackCopy(src, done));
    } else {
      fallbackCopy(src, done);
    }
  } else if (action === "reverify") {
    runCoqVerification(src);
  }
}

function fallbackCopy(text, done) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); done(); } catch (e) { toast("复制失败，请手动选择源码"); }
  ta.remove();
}

function updateTopCoqBadge(available, version, report) {
  const badge = $("#coqc-badge");
  if (report) {
    if (report.available && report.ok && report.axiom_free) {
      badge.className = "badge badge-good";
      badge.innerHTML = `<span class="dot"></span>coqc 校验通过 · 无公理${report.version ? " · " + esc(report.version.split(",")[0]) : ""}`;
    } else if (report.available && !report.ok) {
      badge.className = "badge badge-bad";
      badge.innerHTML = `<span class="dot"></span>coqc 编译失败`;
    } else if (!report.available) {
      badge.className = "badge badge-warn";
      badge.innerHTML = `<span class="dot"></span>服务端无 coqc · 可下载 .v 校验`;
    }
  } else if (available) {
    badge.className = "badge badge-muted";
    badge.innerHTML = `<span class="dot"></span>检测到 ${esc(version || "coqc")}，校验中…`;
  } else {
    badge.className = "badge badge-warn";
    badge.innerHTML = `<span class="dot"></span>服务端未安装 coqc`;
  }
}

async function runCoqVerification(source) {
  const status = $("#coq-status");
  const out = $("#coq-output");
  if (!status) return;
  out.hidden = true;
  out.textContent = "";
  status.className = "coq-status-line";
  status.innerHTML = `<span class="spinner"></span><span>正在调用 coqc 编译证书（包含有限枚举证明，约 20 秒）…</span>`;
  try {
    const resp = await fetch("/api/verify-coq", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source }),
    });
    const data = await resp.json();
    const report = data.report;
    if (!report) throw new Error(data.error || "校验无响应");
    if (!report.available) {
      status.innerHTML = `<span class="badge badge-warn">coqc 不可用</span><span>${esc(report.message || "")}</span>`;
      updateTopCoqBadge(false, null, report);
      return;
    }
    if (report.ok && report.axiom_free) {
      status.innerHTML = `<span class="badge badge-good">✓ coqc 通过 · 无额外公理</span>
        <span class="hint">${esc(report.version || "Coq")}；Print Assumptions: Closed under the global context</span>`;
    } else if (report.ok) {
      status.innerHTML = `<span class="badge badge-warn">coqc 编译通过，但未能确认无公理</span>`;
    } else {
      status.innerHTML = `<span class="badge badge-bad">✕ coqc 编译失败（returncode ${report.returncode}）</span>`;
    }
    if (report.output) {
      out.hidden = false;
      out.textContent = report.output;
    }
    updateTopCoqBadge(report.available, report.version, report);
  } catch (err) {
    status.innerHTML = `<span class="badge badge-bad">校验请求失败</span><span>${esc(err.message)}</span>`;
  }
}

/* ---------------- boot ---------------- */
(async function init() {
  renderInstructions();
  renderExits();
  await loadExamples();
  const preferred = scenarios.find((s) => s.id === "mixed_snapshot") || scenarios[0];
  if (preferred) loadPayload(preferred.payload);
  else analyze();
})();
