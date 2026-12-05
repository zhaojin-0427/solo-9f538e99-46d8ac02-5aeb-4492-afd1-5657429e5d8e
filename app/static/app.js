/* 手摇八音盒排孔台前端逻辑（无框架，原生 JS） */
(function () {
  "use strict";
  const { cols: COLS, pitches: PITCHES, maxNotes: MAX_NOTES } = window.STRIP;

  const state = {
    tapeId: null,
    notes: [],          // 编辑中的曲谱 {beat, pitch, can_drop}
    holes: [],          // 服务端实孔 [{col, pitch}]
    plan: null,         // 最近一次方案 {result...}
  };

  const $ = (sel) => document.querySelector(sel);
  const cellKey = (col, pitch) => `${col}|${pitch}`;
  const holeSet = () => new Set(state.holes.map((h) => cellKey(h.col, h.pitch)));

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

  // ---------------- 求解结果预览 ----------------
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

  // ---------------- 事件绑定 ----------------
  $("#btn-new-tape").addEventListener("click", async () => {
    const name = $("#new-tape-name").value.trim();
    const data = await api("POST", "/api/tapes", { name });
    state.tapeId = data.tape_id;
    state.notes = []; state.holes = []; state.plan = null;
    renderScoreRows(); renderGridMarks(); renderResult();
    $("#print-link").href = `/tapes/${state.tapeId}/print`;
    await loadTapeList(state.tapeId);
    flash($("#score-msg"), `已新建纸带 #${state.tapeId}`, "ok");
  });

  $("#tape-select").addEventListener("change", async (ev) => {
    state.tapeId = parseInt(ev.target.value, 10) || null;
    if (state.tapeId) await refreshTape();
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

  // ---------------- 启动 ----------------
  buildGrid();
  loadTapeList().catch((e) => flash($("#solve-msg"), e.message, "err"));
})();
