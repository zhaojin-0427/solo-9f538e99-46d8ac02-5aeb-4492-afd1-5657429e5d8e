/* 手摇八音盒排孔台前端逻辑（无框架，原生 JS）
 * 包含：纸带/曲谱/实孔网格/排孔求解（原有）+ 摇速卡试算、跟拍复核与逐列节拍（新增）。
 */
(function () {
  "use strict";
  const { cols: COLS, pitches: PITCHES, maxNotes: MAX_NOTES } = window.STRIP;
  const DEFAULT_RETURN_MS = 200;
  const DEFAULT_FORM = { total: 12750, min: 150, max: 1200 };

  const state = {
    tapeId: null,
    notes: [],          // 编辑中的曲谱 {beat, pitch, can_drop}
    holes: [],          // 服务端实孔 [{col, pitch}]
    plan: null,         // 最近一次排孔方案 {result...}
    speed: {
      card: null,       // 最近一次摇速卡试算返回（含 card_id）
      returnMs: {},     // pitch -> 回位时间（表单值，字符串/数字）
      candidates: new Set(), // 勾选的换速候选空列
    },
  };

  // 跟拍播放器（模块级，切换纸带时也能统一停止）
  const player = { timer: null, audio: null, running: false, col: 0, card: null };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));
  const cellKey = (col, pitch) => `${col}|${pitch}`;
  const holeSet = () => new Set(state.holes.map((h) => cellKey(h.col, h.pitch)));

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }

  // ---------------- 网络 ----------------
  async function api(method, url, body) {
    const opt = { method, headers: { "Content-Type": "application/json" } };
    if (body !== undefined) opt.body = JSON.stringify(body);
    const resp = await fetch(url, opt);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  function flash(el, text, kind) {
    el.textContent = text;
    el.className = "msg " + (kind || "");
    if (kind) setTimeout(() => { el.textContent = ""; el.className = "msg"; }, 6000);
  }

  // ---------------- 纸带 ----------------
  async function loadTapeList(selectId) {
    const data = await api("GET", "/api/tapes");
    const sel = $("#tape-select");
    sel.innerHTML = "";
    const opt0 = document.createElement("option");
    opt0.value = ""; opt0.textContent = "— 请选择 —";
    sel.appendChild(opt0);
    data.tapes.forEach((t) => {
      const o = document.createElement("option");
      o.value = t.id;
      const flag = t.last_feasible === 1 ? "（方案可行）"
        : t.last_feasible === 0 ? "（已撤下纸样）" : "";
      o.textContent = `#${t.id} ${t.name} ${flag}`;
      sel.appendChild(o);
    });
    if (selectId) sel.value = String(selectId);
  }

  async function refreshTape() {
    if (!state.tapeId) return;
    const data = await api("GET", `/api/tapes/${state.tapeId}`);
    state.notes = data.notes.map((n) => ({ ...n }));
    state.holes = data.holes;
    state.plan = data.plan;
    renderScoreRows();
    renderGridMarks();
    renderResult();
    $("#print-link").href = `/tapes/${state.tapeId}/print`;
    syncSpeedFromServer(data.speed_card);
  }

  // ---------------- 曲谱录入 ----------------
  function renderScoreRows() {
    const body = $("#score-body");
    body.innerHTML = "";
    state.notes.forEach((n, idx) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${idx + 1}</td>
        <td><input type="number" min="1" max="${COLS}" value="${n.beat}" data-f="beat"></td>
        <td><select data-f="pitch">
          ${PITCHES.map((p) => `<option value="${p}" ${p === n.pitch ? "selected" : ""}>${p}</option>`).join("")}
        </select></td>
        <td><input type="checkbox" data-f="can_drop" ${n.can_drop ? "checked" : ""}></td>
        <td><button type="button" class="del-note">删除</button></td>`;
      tr.querySelector(".del-note").addEventListener("click", () => {
        state.notes.splice(idx, 1);
        renderScoreRows();
      });
      tr.querySelectorAll("[data-f]").forEach((el) => {
        el.addEventListener("change", () => {
          const f = el.dataset.f;
          if (f === "beat") n.beat = parseInt(el.value, 10);
          else if (f === "pitch") n.pitch = el.value;
          else n.can_drop = el.checked;
        });
      });
      body.appendChild(tr);
    });
    $("#btn-add-note").disabled = state.notes.length >= MAX_NOTES;
  }

  // ---------------- 网格 ----------------
  function buildGrid() {
    const heads = $("#col-heads");
    for (let c = 1; c <= COLS; c++) {
      const s = document.createElement("span");
      s.textContent = c;
      s.dataset.col = c;
      heads.appendChild(s);
    }
    const labels = $("#row-labels");
    labels.style.gridTemplateRows = `repeat(${PITCHES.length}, var(--cell))`;
    PITCHES.forEach((p) => {
      const s = document.createElement("span");
      s.textContent = p;
      labels.appendChild(s);
    });
    const grid = $("#grid");
    PITCHES.forEach((pitch) => {
      for (let col = 1; col <= COLS; col++) {
        const cell = document.createElement("div");
        cell.className = "cell";
        cell.dataset.col = col;
        cell.dataset.pitch = pitch;
        cell.title = `${pitch} · 第 ${col} 列`;
        cell.addEventListener("click", onCellClick);
        grid.appendChild(cell);
      }
    });
  }

  async function onCellClick(ev) {
    if (!state.tapeId) { flash($("#solve-msg"), "请先新建或选择纸带", "err"); return; }
    const cell = ev.currentTarget;
    const col = parseInt(cell.dataset.col, 10);
    const pitch = cell.dataset.pitch;
    const isHole = holeSet().has(cellKey(col, pitch));
    try {
      if (isHole) {
        const r = await api("DELETE", `/api/tapes/${state.tapeId}/holes`, { col, pitch });
        state.holes = r.holes;
      } else {
        const r = await api("POST", `/api/tapes/${state.tapeId}/holes`, { col, pitch });
        state.holes = r.holes;   // 误打也照录：后端不做任何“对错”判断
      }
      renderGridMarks();
      onHolesMutated();
    } catch (e) {
      flash($("#solve-msg"), e.message, "err");
    }
  }

  function renderGridMarks() {
    const holes = holeSet();
    const covered = new Set();
    const toPunch = new Set();
    const r = state.plan && state.plan.result;
    if (r && r.feasible) {
      r.covered_holes.forEach((h) => covered.add(cellKey(h.col, h.pitch)));
      r.to_punch.forEach((h) => toPunch.add(cellKey(h.col, h.pitch)));
    }
    document.querySelectorAll(".cell").forEach((cell) => {
      const k = cellKey(cell.dataset.col, cell.dataset.pitch);
      cell.classList.toggle("hole", holes.has(k));
      cell.classList.toggle("covered", covered.has(k));
      cell.classList.toggle("punch", toPunch.has(k));
    });
  }

  // ---------------- 排孔求解结果预览 ----------------
  function renderResult() {
    const area = $("#result-area");
    const banner = $("#result-banner");
    const wrap = $("#preview-wrap");
    const r = state.plan && state.plan.result;
    if (!r) { area.hidden = true; return; }
    area.hidden = false;
    if (!r.feasible) {
      banner.className = "banner err";
      banner.textContent = "无解：" + (r.reason || "约束冲突") +
        "。实孔已全部保留，旧纸样已撤下，打印页不再标待打孔。";
      wrap.innerHTML = "";
      return;
    }
    banner.className = "banner ok";
    banner.textContent = `排孔成功：共 ${r.placements.length} 个音符，` +
      `${r.covered_holes.length} 个实孔已配给音符，待打孔 ${r.to_punch.length} 个。`;
    const rows = r.placements.map((p) => `
      <tr class="${p.is_real_hole ? "real" : ""}">
        <td>${p.note_index + 1}</td>
        <td>${p.orig_beat}</td>
        <td>${p.orig_pitch}</td>
        <td>${p.actual_beat}${p.shift ? "（后移 1 列）" : ""}</td>
        <td>${p.actual_pitch}
          ${p.dropped_octave ? '<span class="tag drop">降八度</span>' : ""}</td>
        <td>${p.is_real_hole
          ? '<span class="tag real">实孔配对</span>'
          : '<span class="tag new">待打孔</span>'}</td>
      </tr>`).join("");
    wrap.innerHTML = `
      <p class="summary">拍组移位：${Object.entries(r.shifts).map(([b, s]) => `第 ${b} 拍→${s ? "后移" : "原列"}`).join("；")}</p>
      <table class="preview">
        <thead><tr><th>音符</th><th>原拍位</th><th>原音高</th><th>实际拍位（列）</th><th>实际音高</th><th>来源</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>`;
  }

  // ================= ④ 摇速卡 =================

  // ---------- 输入面板：有孔音行回位时间 ----------
  function holePitchesInOrder() {
    const set = new Set(state.holes.map((h) => h.pitch));
    return PITCHES.filter((p) => set.has(p));
  }

  function renderReturnRows() {
    const box = $("#return-rows");
    const pitches = holePitchesInOrder();
    pitches.forEach((p) => {
      if (state.speed.returnMs[p] === undefined || state.speed.returnMs[p] === null ||
          state.speed.returnMs[p] === "") {
        state.speed.returnMs[p] = DEFAULT_RETURN_MS;
      }
    });
    if (!pitches.length) {
      box.innerHTML = '<span class="muted">请先在②点记实孔或选择纸带，这里会自动列出所有有孔音行。</span>';
      return;
    }
    box.innerHTML = "";
    pitches.forEach((p) => {
      const item = document.createElement("label");
      item.className = "return-item";
      item.innerHTML =
        `<span class="rp-pitch">${p}</span>` +
        `<input type="number" min="0" max="60000" step="1" data-rp="${p}" aria-label="${p} 行最短回位时间">` +
        `<span class="rp-unit">ms 回位</span>`;
      const inp = item.querySelector("input");
      inp.value = state.speed.returnMs[p];
      inp.addEventListener("input", () => {
        state.speed.returnMs[p] = inp.value;
        invalidateSpeedCard(`「${p}」音行回位时间已修改：旧摇速卡与节拍已收起，请重新试算。`);
      });
      box.appendChild(item);
    });
  }

  // ---------- 输入面板：换速候选空列 ----------
  function renderCandidateCols() {
    const box = $("#candidate-cols");
    const occupied = new Set(state.holes.map((h) => h.col));
    // 实孔更正后，已被占用/末列的勾选自动剔除
    Array.from(state.speed.candidates).forEach((c) => {
      if (occupied.has(c) || c >= COLS) state.speed.candidates.delete(c);
    });
    box.innerHTML = "";
    for (let c = 1; c <= COLS; c++) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "cand-chip";
      chip.dataset.col = String(c);
      chip.textContent = String(c);
      if (occupied.has(c)) {
        chip.disabled = true;
        chip.classList.add("has-hole");
        chip.title = `第 ${c} 列已有实孔，换速列只能选空列`;
      } else if (c === COLS) {
        chip.disabled = true;
        chip.classList.add("is-end");
        chip.title = `第 ${COLS} 列是末列，没有“到下一列”的步，不能换速`;
      } else {
        const checked = state.speed.candidates.has(c);
        if (checked) chip.classList.add("checked");
        chip.title = `第 ${c} 列空列：点击${checked ? "取消" : "勾选"}为换速候选`;
        chip.addEventListener("click", () => {
          if (state.speed.candidates.has(c)) state.speed.candidates.delete(c);
          else state.speed.candidates.add(c);
          chip.classList.toggle("checked");
          invalidateSpeedCard("换速候选列已修改：旧摇速卡与节拍已收起，请重新试算。");
        });
      }
      box.appendChild(chip);
    }
  }

  // ---------- 反馈与收卡 ----------
  function showSpeedFeedbackText(kind, text) {
    const fb = $("#speed-feedback");
    fb.hidden = false;
    fb.className = "banner " + (kind === "ok" ? "ok" : kind === "warn" ? "warn" : "err");
    fb.textContent = text;
  }

  function showSpeedFeedbackHtml(kind, html) {
    const fb = $("#speed-feedback");
    fb.hidden = false;
    fb.className = "banner " + (kind === "ok" ? "ok" : kind === "warn" ? "warn" : "err");
    fb.innerHTML = html;
  }

  function hideSpeedFeedback() {
    const fb = $("#speed-feedback");
    fb.hidden = true;
    fb.innerHTML = "";
    fb.className = "banner";
  }

  /** 停下旧节拍并收起旧卡（需求：改输入 / 实孔变更 / 复核不合用 / 试算无解）。 */
  function collapseSpeedCard(message, kind) {
    stopPlayback();
    state.speed.card = null;
    const box = $("#speed-card");
    box.hidden = true;
    box.innerHTML = "";
    $("#btn-follow").disabled = true;
    $("#btn-stop-follow").disabled = true;
    if (message) showSpeedFeedbackText(kind === "err" ? "err" : "warn", message);
  }

  /** 输入类改动：仅当当前有卡/在跟拍时才收卡提示，避免空页面打扰。 */
  function invalidateSpeedCard(message) {
    if (state.speed.card || player.running) collapseSpeedCard(message);
  }

  function onHolesMutated() {
    renderReturnRows();
    renderCandidateCols();
    if (state.speed.card || player.running) {
      collapseSpeedCard("实孔已点记/撤销（最新实孔已变更）：旧摇速卡与节拍已收起，请按最新实孔重新试算。");
    }
  }

  // ---------- 试算 ----------
  function parseMsField(id, label) {
    const raw = $(`#${id}`).value.trim();
    if (raw === "") throw new Error(`${label}不能为空`);
    const v = Number(raw);
    if (!Number.isInteger(v)) throw new Error(`${label}必须是 100～3000 之间的整数毫秒`);
    return v;
  }

  function collectSpeedPayload() {
    const total = parseMsField("sp-total", "总用时");
    const lo = parseMsField("sp-min", "走一列用时下限");
    const hi = parseMsField("sp-max", "走一列用时上限");
    if (lo > hi) throw new Error(`走一列用时下限 ${lo}ms 大于上限 ${hi}ms`);
    if (total <= 0) throw new Error("总用时必须是正整数毫秒");
    const returnMs = {};
    $$("#return-rows input[data-rp]").forEach((inp) => {
      const p = inp.dataset.rp;
      const raw = inp.value.trim();
      if (raw === "") throw new Error(`${p} 行的最短回位时间不能为空`);
      const v = Number(raw);
      if (!Number.isInteger(v) || v < 0) throw new Error(`${p} 行最短回位时间须为非负整数毫秒`);
      returnMs[p] = v;
    });
    return {
      total_ms: total,
      min_step_ms: lo,
      max_step_ms: hi,
      return_ms: returnMs,
      change_columns: Array.from(state.speed.candidates).sort((a, b) => a - b),
    };
  }

  function renderNoSolutionHtml(card) {
    let html = `<div><b>无解提示：</b>${esc(card.reason || "在当前输入下找不到满足全部约束的摇速卡。")}</div>`;
    const blockers = card.blockers || [];
    if (blockers.length) {
      const items = blockers.slice(0, 12)
        .map((b) => `<li>${esc(b.message || JSON.stringify(b))}</li>`).join("");
      html += `<ul class="blocker-list">${items}</ul>`;
    }
    html += `<div style="margin-top:8px">处理建议：核对总用时与每列上下限是否相容；调小相关音行的最短回位时间；` +
      `或勾选更多<b>空列</b>作为换速候选后重新试算。实孔数据原样保留。</div>`;
    return html;
  }

  function renderSpeedCard(card) {
    const box = $("#speed-card");
    const isChange = card.mode === "change";
    const c = card.change_col;

    const segRows = card.segments.map((s) => `
      <tr class="${isChange && s.segment === card.segments.length ? "seg-change" : ""}">
        <td>${esc(s.name)}</td>
        <td>第 ${s.col_from}–${s.col_to} 列${s.change_col ? `（换速列 ${s.change_col}）` : ""}</td>
        <td class="num">${s.step_count}</td>
        <td class="num"><b>${s.step_ms}</b></td>
        <td class="num">${s.duration_ms}</td>
      </tr>`).join("");

    const ruler = card.columns.map((col) => {
      const cls = ["ruler-chip", `seg${col.segment || 1}`];
      if (isChange && col.col === c) cls.push("change-col");
      const holeDot = col.holes.length ? '<span class="rc-hole" title="本列有实孔"></span>' : "";
      const tip = `第 ${col.col} 列：响拍 ${col.beat_ms} ms` +
        (col.step_ms_after != null ? `；到下一列用时 ${col.step_ms_after} ms` : "（末列）") +
        (col.holes.length ? `；实孔 ${col.holes.join("/")}` : "；空列");
      return `<div class="${cls.join(" ")}" data-col="${col.col}" title="${esc(tip)}">` +
        `${holeDot}<span class="rc-col">${col.col}</span><span class="rc-ms">${col.beat_ms}</span></div>`;
    }).join("");

    const checkTables = card.row_checks.map((rc) => {
      const rows = rc.pairs.map((p) => {
        const crossTag = p.crosses_change
          ? ` <span class="tag tag-cross" title="前段 ${p.old_segment_steps} 步 + 后段 ${p.new_segment_steps} 步">跨换速 ${p.old_segment_steps}+${p.new_segment_steps}</span>`
          : "";
        return `
        <tr>
          <td><b>${esc(rc.pitch)}</b></td>
          <td>第 ${p.col_a} → ${p.col_b} 列</td>
          <td class="num">${p.gap_ms} ms${crossTag}</td>
          <td class="num">${p.required_ms} ms</td>
          <td><span class="tag-ok">回位满足</span></td>
        </tr>`;
      }).join("");
      return `<table class="speed-table">
        <thead><tr><th>音齿（音行）</th><th>两次相邻过孔</th><th class="num">实际间隔</th>
        <th class="num">最短回位</th><th>复核</th></tr></thead>
        <tbody>${rows}</tbody></table>`;
    }).join("");

    const singleton = card.rows.filter((r) => r.cols.length === 1)
      .map((r) => `${r.pitch}（第 ${r.cols[0]} 列单孔，无相邻过孔对；回位 ${r.required_return_ms}ms 留档）`)
      .join("；");

    const trialDetails = [
      `<li>匀速试算：${card.constant_trial.feasible ? "可行" : "不可行 — " + esc(card.constant_trial.reason || "")}</li>`,
      ...card.candidate_trials.map((t) =>
        `<li>候选第 ${t.change_col} 列：${t.feasible
          ? `可行（前段 ${t.rate_a}ms / 后段 ${t.rate_b}ms）`
          : "不可行 — " + esc(t.reason || "")}</li>`),
      ...(card.candidate_audit || []).filter((a) => !a.usable)
        .map((a) => `<li>候选第 ${a.change_col} 列未采用：${esc(a.reason)}</li>`),
    ].join("");

    box.innerHTML = `
      <div id="speed-progress" class="speed-progress-line" style="font-size:13px;font-weight:600;color:var(--accent);min-height:20px;margin-bottom:8px;"></div>
      <p class="card-summary">
        <span class="mode-badge ${isChange ? "change" : "constant"}">${isChange ? "换速卡" : "匀速卡"}</span>
        ${isChange
          ? `换速列 <b>第 ${c} 列</b>（勾选的空列）；换速从 <b>第 ${c} 列 → 第 ${c + 1} 列</b> 这一步开始。` +
            `卡上每段每列用时见下表，31 步之和正好 <b>${card.total_ms} ms</b>（第 1 列 0ms 起拍，第 32 列 ${card.beat_times_ms[31]}ms）。`
          : `31 个列间步每步 <b>${card.segments[0].step_ms} ms</b>，合计 <b>${card.total_ms} ms</b>；` +
            `第 1 列 0ms 起拍，第 32 列 ${card.beat_times_ms[31]}ms。`}
      </p>
      <h3 class="sub">分段每列用时（摇速卡）</h3>
      <table class="speed-table">
        <thead><tr><th>段</th><th>覆盖列</th><th class="num">步数</th><th class="num">每列用时(ms)</th><th class="num">段用时(ms)</th></tr></thead>
        <tbody>${segRows}</tbody>
      </table>

      <h3 class="sub">逐列响拍时刻（跟拍尺：数字为该列响拍累计毫秒，右上角黑点表示本列有实孔）</h3>
      <div class="ruler-scroller" id="ruler-scroller"><div class="ruler" id="ruler">${ruler}</div></div>

      <h3 class="sub">同一音齿相邻过孔回位核对（含跨换速点）</h3>
      ${checkTables || '<p class="muted">有孔音行均只有单个实孔，没有相邻过孔对。</p>'}
      ${singleton ? `<p class="summary">${esc(singleton)}</p>` : ""}

      <details class="trial-details">
        <summary>试算明细（匀速 / 各候选列结论）</summary>
        <ul>${trialDetails}</ul>
      </details>
      <p class="fp-line">本卡按 ${card.hole_count} 个最新实孔试算（实孔指纹 ${esc(card.holes_fingerprint)}）；
        点击“跟拍”前服务器会按当前最新实孔与本卡参数重新复核，不合用将收起本卡并提示重算。</p>`;
    box.hidden = false;
  }

  async function runSpeedSolve() {
    if (!state.tapeId) { flash($("#speed-msg"), "请先新建或选择纸带", "err"); return; }
    let payload;
    try {
      payload = collectSpeedPayload();
    } catch (e) {
      showSpeedFeedbackText("err", e.message);
      return;
    }
    if (!state.holes.length) {
      showSpeedFeedbackText("err", "当前纸带还没有点记任何实孔；摇速卡按实孔计算，请先在②网格点记实孔。");
      return;
    }
    stopPlayback();
    const btn = $("#btn-speed-solve");
    btn.disabled = true;
    try {
      const card = await api("POST", `/api/tapes/${state.tapeId}/speed-card`, payload);
      state.speed.card = card;
      if (card.feasible) {
        hideSpeedFeedback();
        renderSpeedCard(card);
        $("#btn-follow").disabled = false;
        flash($("#speed-msg"),
          card.mode === "constant" ? "试算完成：匀速摇速卡" : `试算完成：第 ${card.change_col} 列换速摇速卡`, "ok");
      } else {
        $("#speed-card").hidden = true;
        $("#speed-card").innerHTML = "";
        $("#btn-follow").disabled = true;
        showSpeedFeedbackHtml("err", renderNoSolutionHtml(card));
        flash($("#speed-msg"), "试算无解，旧卡已收起", "err");
      }
    } catch (e) {
      state.speed.card = null;
      $("#speed-card").hidden = true;
      $("#speed-card").innerHTML = "";
      $("#btn-follow").disabled = true;
      showSpeedFeedbackText("err", e.message);
      flash($("#speed-msg"), e.message, "err");
    } finally {
      btn.disabled = false;
    }
  }

  /** 切换/载入纸带后，用服务端留档的最新摇速卡回填面板。 */
  function syncSpeedFromServer(sc) {
    stopPlayback();
    state.speed = { card: null, returnMs: {}, candidates: new Set() };
    hideSpeedFeedback();
    const box = $("#speed-card");
    box.hidden = true;
    box.innerHTML = "";
    $("#btn-follow").disabled = true;
    $("#btn-stop-follow").disabled = true;

    if (sc && sc.inputs) {
      const inp = sc.inputs;
      $("#sp-total").value = inp.total_ms ?? DEFAULT_FORM.total;
      $("#sp-min").value = inp.min_step_ms ?? DEFAULT_FORM.min;
      $("#sp-max").value = inp.max_step_ms ?? DEFAULT_FORM.max;
      state.speed.returnMs = { ...(inp.return_ms || {}) };
      state.speed.candidates = new Set((inp.change_columns || []).map(Number));
      state.speed.card = sc.result && sc.result.feasible ? { card_id: sc.id, ...sc.result }
        : (sc.result || null);
    } else {
      $("#sp-total").value = DEFAULT_FORM.total;
      $("#sp-min").value = DEFAULT_FORM.min;
      $("#sp-max").value = DEFAULT_FORM.max;
    }
    renderReturnRows();
    renderCandidateCols();
    if (state.speed.card && state.speed.card.feasible) {
      renderSpeedCard(state.speed.card);
      $("#btn-follow").disabled = false;
    }
  }

  // ---------- 跟拍播放 ----------
  function ensureAudio() {
    if (player.audio) {
      if (player.audio.state === "suspended") player.audio.resume().catch(() => {});
      return player.audio;
    }
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    try { player.audio = new AC(); } catch (e) { return null; }
    return player.audio;
  }

  const NOTE_SEMI = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
  function pitchFreq(pitch) {
    const m = /^([A-G])(\d)$/.exec(pitch);
    if (!m) return 440;
    const midi = (parseInt(m[2], 10) + 1) * 12 + NOTE_SEMI[m[1]];
    return 440 * Math.pow(2, (midi - 69) / 12);
  }

  function playPluck(ctx, pitch, when) {
    const freq = pitchFreq(pitch);
    const osc = ctx.createOscillator();
    const g = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = freq;
    g.gain.setValueAtTime(0.0001, when);
    g.gain.exponentialRampToValueAtTime(0.14, when + 0.008);
    g.gain.exponentialRampToValueAtTime(0.0001, when + 0.9);
    osc.connect(g); g.connect(ctx.destination);
    osc.start(when); osc.stop(when + 1.0);
    const o2 = ctx.createOscillator();
    const g2 = ctx.createGain();
    o2.type = "sine"; o2.frequency.value = freq * 2;
    g2.gain.setValueAtTime(0.0001, when);
    g2.gain.exponentialRampToValueAtTime(0.045, when + 0.008);
    g2.gain.exponentialRampToValueAtTime(0.0001, when + 0.5);
    o2.connect(g2); g2.connect(ctx.destination);
    o2.start(when); o2.stop(when + 0.6);
  }

  function playColumnSound(col) {
    const ctx = ensureAudio();
    if (!ctx) return;
    const t = ctx.currentTime + 0.01;
    const card = player.card;
    const accent = col === 1 || (card && card.mode === "change" && col === card.change_col);
    // 每列必响的节拍音
    const osc = ctx.createOscillator();
    const g = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.value = accent ? 1320 : 990;
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(accent ? 0.22 : 0.13, t + 0.003);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.05);
    osc.connect(g); g.connect(ctx.destination);
    osc.start(t); osc.stop(t + 0.06);
    // 有实孔的列顺带奏出音高（可勾选关闭）
    if ($("#sp-hole-sound").checked && card) {
      const info = card.columns[col - 1];
      (info && info.holes ? info.holes : []).forEach((p) => playPluck(ctx, p, t));
    }
  }

  function scrollHorizIntoView(containerSel, el) {
    const sc = document.querySelector(containerSel);
    if (!sc || !el || typeof sc.getBoundingClientRect !== "function") return;
    const sr = sc.getBoundingClientRect();
    const cr = el.getBoundingClientRect();
    if (!cr.width) return;
    if (cr.left < sr.left + 24 || cr.right > sr.right - 24) {
      sc.scrollLeft += (cr.left - sr.left) - sr.width / 2 + cr.width / 2;
    }
  }

  function highlightPlayColumn(col) {
    $$(".col-heads span.col-active, .cell.col-active").forEach((el) => el.classList.remove("col-active"));
    const head = document.querySelector(`#col-heads span[data-col="${col}"]`);
    if (head) head.classList.add("col-active");
    $$(`.cell[data-col="${col}"]`).forEach((c) => c.classList.add("col-active"));
    $$(".ruler-chip").forEach((ch) => ch.classList.toggle("playing", Number(ch.dataset.col) === col));
    scrollHorizIntoView(".strip-scroll", head);
    scrollHorizIntoView("#ruler-scroller", document.querySelector(`.ruler-chip[data-col="${col}"]`));
    const prog = $("#speed-progress");
    if (prog && player.card) {
      const bt = player.card.beat_times_ms[col - 1];
      prog.textContent = `跟拍中：第 ${col} / ${COLS} 列 · 本列响拍时刻 ${bt} ms`;
    }
  }

  function startPlayback(card) {
    stopPlayback();
    player.card = card;
    player.running = true;
    player.col = 1;
    $("#btn-follow").disabled = true;
    $("#btn-stop-follow").disabled = false;
    ensureAudio();   // 在点击手势内创建/恢复 AudioContext

    const tick = () => {
      if (!player.running) return;
      const col = player.col;
      highlightPlayColumn(col);
      playColumnSound(col);
      if (col < COLS) {
        const waitMs = card.steps_ms[col - 1];  // 第 col 列 -> 第 col+1 列这一步
        player.col = col + 1;
        player.timer = setTimeout(tick, waitMs);
      } else {
        finishPlayback();
      }
    };
    tick();
  }

  function finishPlayback() {
    player.running = false;
    player.timer = null;
    $$(".ruler-chip.playing").forEach((ch) => {
      ch.classList.remove("playing");
      ch.classList.add("finished");
    });
    const prog = $("#speed-progress");
    if (prog && player.card) {
      prog.textContent = `跟拍完成：已逐列走完第 1–${COLS} 列，总用时 ${player.card.total_ms} ms。`;
    }
    $("#btn-follow").disabled = false;
    $("#btn-stop-follow").disabled = true;
  }

  function stopPlayback() {
    player.running = false;
    if (player.timer) { clearTimeout(player.timer); player.timer = null; }
    $$(".col-heads span.col-active, .cell.col-active").forEach((el) => el.classList.remove("col-active"));
    $$(".ruler-chip.playing").forEach((el) => el.classList.remove("playing"));
    const bs = $("#btn-stop-follow");
    if (bs) bs.disabled = true;
    const prog = $("#speed-progress");
    if (prog) prog.textContent = "";
  }

  async function onFollowClick() {
    const card = state.speed.card;
    if (!state.tapeId || !card || !card.feasible) return;
    const btn = $("#btn-follow");
    btn.disabled = true;
    try {
      // 点跟拍前按服务器上的最新实孔 + 留档参数独立复核
      const v = await api("POST",
        `/api/tapes/${state.tapeId}/speed-cards/${card.card_id}/verify`);
      if (!v.usable) {
        if (Array.isArray(v.holes)) {
          state.holes = v.holes;
          renderGridMarks();
          renderReturnRows();
          renderCandidateCols();
        }
        collapseSpeedCard(`跟拍前按最新实孔复核未通过，原摇速卡已收起：${v.reason || "卡片与最新实孔不合用"}。` +
          "请更正实孔或调整输入后重新试算。", "err");
        flash($("#speed-msg"), "最新实孔复核未通过，请重新试算", "err");
        return;
      }
      hideSpeedFeedback();
      startPlayback(card);
    } catch (e) {
      btn.disabled = false;
      showSpeedFeedbackText("err", `跟拍复核请求失败：${e.message}`);
    }
  }

  // ---------- 演示场景 ----------
  async function loadDemoScene() {
    stopPlayback();   // 载入新纸带前先停下可能正在进行的旧节拍
    try {
      const d = await api("POST", "/api/demo/seed", {});
      state.tapeId = d.tape_id;
      state.notes = [];
      state.plan = null;
      state.holes = d.holes;
      await loadTapeList(d.tape_id);
      $("#tape-select").value = String(d.tape_id);
      $("#print-link").href = `/tapes/${d.tape_id}/print`;
      renderScoreRows();
      renderGridMarks();
      renderResult();

      const inp = d.inputs;
      $("#sp-total").value = inp.total_ms;
      $("#sp-min").value = inp.min_step_ms;
      $("#sp-max").value = inp.max_step_ms;
      state.speed = { card: null, returnMs: { ...inp.return_ms }, candidates: new Set(inp.change_columns) };
      renderReturnRows();
      renderCandidateCols();
      hideSpeedFeedback();
      $("#speed-card").hidden = true;
      $("#btn-follow").disabled = true;
      await runSpeedSolve();   // 自动试算，直接给出演示卡
      flash($("#speed-msg"), "演示纸带已载入并完成摇速卡试算", "ok");
    } catch (e) {
      flash($("#speed-msg"), e.message, "err");
    }
  }

  // ---------------- 事件绑定 ----------------
  $("#btn-new-tape").addEventListener("click", async () => {
    const name = $("#new-tape-name").value.trim();
    const data = await api("POST", "/api/tapes", { name });
    state.tapeId = data.tape_id;
    state.notes = []; state.holes = []; state.plan = null;
    renderScoreRows(); renderGridMarks(); renderResult();
    syncSpeedFromServer(null);
    $("#print-link").href = `/tapes/${state.tapeId}/print`;
    await loadTapeList(state.tapeId);
    flash($("#score-msg"), `已新建纸带 #${state.tapeId}`, "ok");
  });

  $("#tape-select").addEventListener("change", async (ev) => {
    state.tapeId = parseInt(ev.target.value, 10) || null;
    if (state.tapeId) await refreshTape();
    else syncSpeedFromServer(null);
  });

  $("#btn-add-note").addEventListener("click", () => {
    if (state.notes.length >= MAX_NOTES) return;
    const nextBeat = state.notes.reduce((m, n) => Math.max(m, n.beat), 0) + 1;
    state.notes.push({
      beat: Math.min(nextBeat, COLS),
      pitch: "C5",
      can_drop: false,
    });
    renderScoreRows();
  });

  $("#btn-save-score").addEventListener("click", async () => {
    if (!state.tapeId) return flash($("#score-msg"), "请先新建或选择纸带", "err");
    const bad = state.notes.find((n) => !n.beat || n.beat < 1 || n.beat > COLS);
    if (bad) return flash($("#score-msg"), `拍位必须在 1..${COLS}`, "err");
    try {
      const r = await api("PUT", `/api/tapes/${state.tapeId}/score`, { notes: state.notes });
      flash($("#score-msg"), `已保存 ${r.saved} 个音符`, "ok");
    } catch (e) {
      flash($("#score-msg"), e.message, "err");
    }
  });

  $("#btn-solve").addEventListener("click", async () => {
    if (!state.tapeId) return flash($("#solve-msg"), "请先新建或选择纸带", "err");
    try {
      const result = await api("POST", `/api/tapes/${state.tapeId}/solve`);
      state.plan = { result };
      renderGridMarks();
      renderResult();
      flash($("#solve-msg"), result.feasible ? "求解完成" : "无解，纸样已撤下",
        result.feasible ? "ok" : "err");
    } catch (e) {
      flash($("#solve-msg"), e.message, "err");
    }
  });

  // 摇速卡事件
  $("#btn-speed-solve").addEventListener("click", runSpeedSolve);
  $("#btn-follow").addEventListener("click", onFollowClick);
  $("#btn-stop-follow").addEventListener("click", () => {
    stopPlayback();
    if (state.speed.card && state.speed.card.feasible) $("#btn-follow").disabled = false;
    flash($("#speed-msg"), "节拍已停止", "");
  });
  $("#btn-demo").addEventListener("click", loadDemoScene);
  $("#btn-cand-all").addEventListener("click", () => {
    const occupied = new Set(state.holes.map((h) => h.col));
    for (let c = 1; c < COLS; c++) if (!occupied.has(c)) state.speed.candidates.add(c);
    renderCandidateCols();
    invalidateSpeedCard("换速候选列已修改：旧摇速卡与节拍已收起，请重新试算。");
  });
  $("#btn-cand-none").addEventListener("click", () => {
    state.speed.candidates.clear();
    renderCandidateCols();
    invalidateSpeedCard("换速候选列已修改：旧摇速卡与节拍已收起，请重新试算。");
  });
  ["sp-total", "sp-min", "sp-max"].forEach((id) => {
    $(`#${id}`).addEventListener("input", () => {
      invalidateSpeedCard("计时参数已修改：旧摇速卡与节拍已收起，请重新试算。");
    });
  });
  window.addEventListener("beforeunload", stopPlayback);

  // ---------------- 启动 ----------------
  buildGrid();
  renderReturnRows();
  renderCandidateCols();
  loadTapeList().catch((e) => flash($("#solve-msg"), e.message, "err"));
})();
