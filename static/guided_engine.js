/* Reusable Data-Driven Guided Practice Engine (LAB-02 / LAB-03 P1)
 * Supports: single / spot_error, multi, cloze (IME-safe), tool_select (selection vs sandbox run),
 * transfer_text (normalized dates/variants), transfer_multi, and review_and_bring.
 * Persists per-learner state cleanly in localStorage with zero model calls during guided steps.
 */

window.GuidedEngine = (() => {
  "use strict";

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toHalfWidth(str) {
    return String(str || "")
      .replace(/[\uFF01-\uFF5E]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) - 0xfee0))
      .replace(/\u3000/g, " ")
      .trim();
  }

  function parseChineseMonthDay(raw) {
    const s = toHalfWidth(raw).replace(/\s+/g, "");
    // Direct numeric patterns: 5月18日, 05/18, 5-18, 5.18, 2026年5月18日
    const mNum = s.match(/(?:\d{4}[年\-/.])?0?(\d{1,2})[月\-/.]0?(\d{1,2})日?/);
    if (mNum) {
      return `${parseInt(mNum[1], 10)}-${parseInt(mNum[2], 10)}`;
    }
    // Chinese numerals: 五月十八日 / 五月六日
    const cnMap = { 零: 0, 一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 };
    function cnToInt(part) {
      if (!part) return NaN;
      if (part === "十") return 10;
      if (part.includes("十")) {
        const [a, b] = part.split("十");
        const tens = a ? cnMap[a] : 1;
        const ones = b ? cnMap[b] : 0;
        if (tens == null || ones == null) return NaN;
        return tens * 10 + ones;
      }
      return cnMap[part] ?? NaN;
    }
    const mCn = s.match(/^([一二三四五六七八九十]+)月([一二三四五六七八九十]+)日?$/);
    if (mCn) {
      const mm = cnToInt(mCn[1]);
      const dd = cnToInt(mCn[2]);
      if (!Number.isNaN(mm) && !Number.isNaN(dd)) return `${mm}-${dd}`;
    }
    return s.toLowerCase();
  }

  function storageKey(learnerId, taskId) {
    return `ai_lab_guided_v2:${learnerId || "guest"}:${taskId}`;
  }

  function loadState(learnerId, cfg) {
    const fallback = {
      version: cfg.version || 2,
      stepIdx: 0,
      steps: {}, // stepId -> { attempts, firstCorrect, passed, hintUsed, selection, sandboxRan, transferPassed }
      ruleDraft: "",
      completedAt: null,
    };
    try {
      const raw = localStorage.getItem(storageKey(learnerId, cfg.taskId));
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        return { ...fallback, ...parsed, steps: parsed.steps || {} };
      }
    } catch {
      // ignore corrupted storage
    }
    return fallback;
  }

  function saveState(learnerId, taskId, st) {
    try {
      localStorage.setItem(storageKey(learnerId, taskId), JSON.stringify(st));
    } catch {
      // storage full fallback
    }
  }

  function getProgressSummary(learnerId) {
    const configs = window.GUIDED_CONFIGS || {};
    const ids = Object.keys(configs);
    let completed = 0;
    let firstCorrectTotal = 0;
    let firstAttemptTotal = 0;
    let transferPassedCount = 0;
    const perTask = {};
    ids.forEach((tid) => {
      const cfg = configs[tid];
      const st = loadState(learnerId, cfg);
      const interactiveSteps = cfg.steps.filter((s) => s.type !== "review_and_bring");
      const doneSteps = interactiveSteps.filter((s) => st.steps[s.stepId]?.passed).length;
      const isDone = doneSteps === interactiveSteps.length && interactiveSteps.length > 0;
      if (isDone) completed += 1;
      interactiveSteps.forEach((s) => {
        const rec = st.steps[s.stepId];
        if (rec && rec.attempts > 0) {
          firstAttemptTotal += 1;
          if (rec.firstCorrect) firstCorrectTotal += 1;
          if ((s.type === "transfer_text" || s.type === "transfer_multi") && rec.passed) {
            transferPassedCount += 1;
          }
        }
      });
      perTask[tid] = {
        doneSteps,
        totalSteps: interactiveSteps.length,
        completed: isDone,
        stepIdx: st.stepIdx || 0,
      };
    });
    return {
      configuredCount: ids.length,
      completedCount: completed,
      firstCorrectTotal,
      firstAttemptTotal,
      transferPassedCount,
      perTask,
    };
  }

  function render(mountEl, taskId, options = {}) {
    const cfg = window.GUIDED_CONFIGS?.[taskId];
    if (!mountEl || !cfg) return false;

    const learnerId = options.learnerId || "guest";
    const onBringToEditor = options.onBringToEditor || (() => {});
    const onSwitchFree = options.onSwitchFree || (() => {});
    const onJumpConcept = options.onJumpConcept || (() => {});

    let st = loadState(learnerId, cfg);
    if (st.stepIdx >= cfg.steps.length) st.stepIdx = 0;
    let imeComposing = false;

    function getRec(stepId) {
      if (!st.steps[stepId]) {
        st.steps[stepId] = {
          attempts: 0,
          firstCorrect: null,
          passed: false,
          hintUsed: false,
          selection: null,
          sandboxRan: false,
          lastFeedback: null,
        };
      }
      return st.steps[stepId];
    }

    function persist() {
      const interactive = cfg.steps.filter((s) => s.type !== "review_and_bring");
      if (interactive.every((s) => st.steps[s.stepId]?.passed) && !st.completedAt) {
        st.completedAt = new Date().toISOString();
      }
      saveState(learnerId, taskId, st);
    }

    function renderMaterialBox(segments, activeEvidenceIds = [], title = "") {
      const evSet = new Set(activeEvidenceIds || []);
      return `
        <div class="gp-material-card">
          <div class="gp-material-head">
            <span class="badge badge-soft">${esc(title || cfg.material.title)}</span>
            <span class="gp-material-src">${esc(cfg.materialSource)}</span>
          </div>
          <p class="gp-material-body">
            ${segments
              .map((seg) =>
                evSet.has(seg.id)
                  ? `<mark class="gp-evidence-mark" data-ev-id="${esc(seg.id)}">${esc(seg.text)}</mark>`
                  : `<span>${esc(seg.text)}</span>`
              )
              .join("")}
          </p>
        </div>
      `;
    }

    function draw() {
      const step = cfg.steps[st.stepIdx];
      const rec = getRec(step.stepId);
      const total = cfg.steps.length;
      const interactiveSteps = cfg.steps.filter((s) => s.type !== "review_and_bring");
      const firstOkCount = interactiveSteps.filter((s) => st.steps[s.stepId]?.firstCorrect === true).length;
      const correctedCount = interactiveSteps.filter(
        (s) => st.steps[s.stepId]?.passed && st.steps[s.stepId]?.firstCorrect === false
      ).length;
      const transferStep = interactiveSteps.find(
        (s) => s.type === "transfer_text" || s.type === "transfer_multi"
      );
      const transferRec = transferStep ? st.steps[transferStep.stepId] : null;

      const stepperHtml = cfg.steps
        .map((s, idx) => {
          const sr = st.steps[s.stepId];
          const isCur = idx === st.stepIdx;
          const isDone = sr?.passed || (s.type === "review_and_bring" && interactiveSteps.every((x) => st.steps[x.stepId]?.passed));
          return `
            <button type="button" class="gp-step-pill ${isCur ? "active" : ""} ${isDone ? "done" : ""}" data-gp-jump="${idx}">
              <span class="gp-step-num">${isDone ? "✓" : idx + 1}</span>
              <span>${esc(s.title.replace(/^第\s*\d+\s*步\s*·\s*/, ""))}</span>
            </button>
          `;
        })
        .join("");

      const activeEvidence = rec.passed || rec.attempts > 0 ? step.evidenceIds || [] : [];
      let stepBodyHtml = "";

      if (step.type === "single") {
        const chosen = rec.selection || "";
        stepBodyHtml = `
          ${renderMaterialBox(cfg.material.segments, rec.passed ? activeEvidence : [])}
          <p class="gp-prompt">${esc(step.prompt)}</p>
          <div class="gp-option-list" role="radiogroup" aria-label="${esc(step.title)}">
            ${step.options
              .map((opt) => {
                const isSel = chosen === opt.id;
                let cls = "";
                if (rec.attempts > 0 && isSel) {
                  cls = step.answerSpec.accepted.includes(opt.id) ? "is-correct" : "is-wrong";
                }
                return `
                  <button type="button" class="gp-option-btn ${isSel ? "selected" : ""} ${cls}" data-gp-opt="${esc(opt.id)}" aria-pressed="${isSel}">
                    <span class="gp-opt-letter">${esc(opt.label)}</span>
                    <span class="gp-opt-text">${esc(opt.text)}</span>
                  </button>
                `;
              })
              .join("")}
          </div>
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">${rec.passed ? "已通过 · 再核对一次" : "提交判断"}</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入下一步 →</button>` : ""}
          </div>
        `;
      } else if (step.type === "multi") {
        const chosenSet = new Set(Array.isArray(rec.selection) ? rec.selection : []);
        const evSummaryHtml = (step.evidenceSummary || [])
          .map(
            (ev) => `
            <div class="gp-ev-chip-row">
              <span class="badge badge-blue">${esc(ev.tag)}</span>
              <span>${esc(ev.text)}</span>
            </div>`
          )
          .join("");
        stepBodyHtml = `
          ${renderMaterialBox(cfg.material.segments, [])}
          ${evSummaryHtml ? `<div class="gp-ev-summary">${evSummaryHtml}</div>` : ""}
          <p class="gp-prompt">${esc(step.prompt)}（需选 ${step.requiredCount} 项，当前已选 ${chosenSet.size} 项）</p>
          <div class="gp-option-list">
            ${step.options
              .map((opt) => {
                const isSel = chosenSet.has(opt.id);
                let cls = "";
                if (rec.attempts > 0 && isSel) {
                  cls = step.answerSpec.accepted.includes(opt.id) ? "is-correct" : "is-wrong";
                }
                return `
                  <button type="button" class="gp-option-btn ${isSel ? "selected" : ""} ${cls}" data-gp-mopt="${esc(opt.id)}" aria-pressed="${isSel}">
                    <span class="gp-opt-letter">${isSel ? "☑" : "☐"} ${esc(opt.label)}</span>
                    <span class="gp-opt-text">${esc(opt.text)}</span>
                  </button>
                `;
              })
              .join("")}
          </div>
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">提交多选（${chosenSet.size}/${step.requiredCount}）</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入下一步 →</button>` : ""}
          </div>
        `;
      } else if (step.type === "cloze") {
        const vals = rec.selection && typeof rec.selection === "object" ? rec.selection : {};
        stepBodyHtml = `
          ${renderMaterialBox(cfg.material.segments, ["signup", "time"])}
          <p class="gp-prompt">${esc(step.prompt)}</p>
          <div class="gp-cloze-list">
            ${step.blanks
              .map((b) => {
                const v = vals[b.id] || "";
                const checked = rec.attempts > 0;
                const ok = b.accepted.includes(v);
                return `
                  <div class="gp-cloze-row ${checked ? (ok ? "is-correct" : "is-wrong") : ""}">
                    <div class="gp-cloze-line">
                      <span>${esc(b.prefix)}</span>
                      <select class="select-input gp-cloze-select" data-gp-blank="${esc(b.id)}">
                        <option value="">-- 请选择 --</option>
                        ${b.choices
                          .map((c) => `<option value="${esc(c.id)}" ${v === c.id ? "selected" : ""}>${esc(c.label)}</option>`)
                          .join("")}
                      </select>
                      <span>${esc(b.suffix)}</span>
                    </div>
                    ${
                      checked
                        ? `<div class="gp-blank-fb ${ok ? "ok" : "err"}">${esc(ok ? b.okFeedback : b.errorFeedback)}</div>`
                        : ""
                    }
                  </div>
                `;
              })
              .join("")}
          </div>
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">检查两处规则</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入下一步 →</button>` : ""}
          </div>
        `;
      } else if (step.type === "tool_select") {
        const chosenSet = new Set(Array.isArray(rec.selection) ? rec.selection : []);
        const selectedMetas = step.tools.filter((t) => chosenSet.has(t.id));
        stepBodyHtml = `
          ${renderMaterialBox(cfg.material.segments, [])}
          <p class="gp-prompt">${esc(step.prompt)}（已选择 ${chosenSet.size} 个）</p>
          <div class="gp-tool-grid">
            ${step.tools
              .map((t) => {
                const isSel = chosenSet.has(t.id);
                return `
                  <button type="button" class="gp-tool-card ${isSel ? "selected" : ""}" data-gp-tool="${esc(t.id)}" aria-pressed="${isSel}">
                    <div class="gp-tool-head">
                      <strong>${esc(t.name)}</strong>
                      <span class="badge ${isSel ? "badge-blue" : "badge-soft"}">${isSel ? "已勾选" : "点击选择"}</span>
                    </div>
                    <p>${esc(t.desc)}</p>
                  </button>
                `;
              })
              .join("")}
          </div>
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">确认所选工具并在模拟沙盒试跑</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入下一步 →</button>` : ""}
          </div>
          ${
            rec.sandboxRan && selectedMetas.length
              ? `<div class="gp-sandbox-box">
                  <div class="block-label">模拟沙盒执行结果（与「已勾选状态」分开显示 · 离线教学数据）</div>
                  ${selectedMetas
                    .map(
                      (t) => `
                    <div class="gp-sandbox-item">
                      <strong>/${esc(t.id)} · ${esc(t.name)}</strong>
                      <p>${esc(t.mockOutput)}</p>
                    </div>
                  `
                    )
                    .join("")}
                </div>`
              : ""
          }
        `;
      } else if (step.type === "pair_map") {
        const vals = rec.selection && typeof rec.selection === "object" ? rec.selection : {};
        const showMd = Boolean(rec.showRawMd);
        let livePreviewHtml = "";
        if (step.previewTable) {
          const rowsHtml = step.rows
            .map((r) => `<tr><td>${esc(r.sourceLabel)}</td><td>${esc((r.choices.find((c) => c.id === vals[r.id]) || {}).label || "待选择")}</td></tr>`)
            .join("");
          const mdLines = [
            `| ${step.previewTable.colA || "项目"} | ${step.previewTable.colB || "对应值"} |`,
            "| --- | --- |",
            ...step.rows.map((r) => `| ${r.sourceLabel} | ${(r.choices.find((c) => c.id === vals[r.id]) || {}).label || "待选择"} |`),
          ].join("\n");
          livePreviewHtml = `
            <div class="gp-sandbox-box" style="margin-top:10px;">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                <span class="block-label" style="margin:0;">实时预览</span>
                <button type="button" class="btn btn-xs btn-ghost" id="gpToggleMdBtn">${showMd ? "切回表格视图" : "查看 Markdown 原文"}</button>
              </div>
              ${
                showMd
                  ? `<pre class="res-code-pre">${esc(mdLines)}</pre>`
                  : `<table class="data-table"><thead><tr><th>${esc(step.previewTable.colA || "项目")}</th><th>${esc(step.previewTable.colB || "对应值")}</th></tr></thead><tbody>${rowsHtml}</tbody></table>`
              }
            </div>
          `;
        }
        stepBodyHtml = `
          ${cfg.material?.segments ? renderMaterialBox(cfg.material.segments, []) : ""}
          <p class="gp-prompt">${esc(step.prompt)}</p>
          <div class="gp-cloze-list">
            ${step.rows
              .map((r) => {
                const v = vals[r.id] || "";
                const checked = rec.attempts > 0;
                const ok = Array.isArray(r.accepted) ? r.accepted.includes(v) : v === r.accepted;
                return `
                  <div class="gp-cloze-row ${checked ? (ok ? "is-correct" : "is-wrong") : ""}">
                    <div class="gp-cloze-line">
                      <strong style="min-width:160px;">${esc(r.sourceLabel)}</strong>
                      <div style="display:flex;gap:6px;flex-wrap:wrap;">
                        ${r.choices
                          .map(
                            (c) => `
                          <button type="button" class="btn btn-xs ${v === c.id ? "btn-primary" : "btn-outline"}" data-gp-pmrow="${esc(r.id)}" data-gp-pmval="${esc(c.id)}">
                            ${esc(c.label)}
                          </button>
                        `
                          )
                          .join("")}
                      </div>
                    </div>
                    ${checked ? `<div class="gp-blank-fb ${ok ? "ok" : "err"}">${esc(ok ? r.okFeedback : r.errFeedback)}</div>` : ""}
                  </div>
                `;
              })
              .join("")}
          </div>
          ${livePreviewHtml}
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">检查全部配对</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入下一步 →</button>` : ""}
          </div>
        `;
      } else if (step.type === "segment_select") {
        const pickedSet = new Set(Array.isArray(rec.selection) ? rec.selection : []);
        const previewText = step.segments
          .map((seg) => (pickedSet.has(seg.id) ? (seg.maskedPreview || `【已标记：${seg.text}】`) : seg.text))
          .join("");
        stepBodyHtml = `
          <p class="gp-prompt">${esc(step.prompt)}（当前已点选 ${pickedSet.size} 处）</p>
          <div class="gp-material-card">
            <div class="gp-material-head">
              <span class="badge badge-soft">${esc(step.materialTitle || "点击下方片段进行标记/取消")}</span>
              <span class="gp-material-src">${esc(cfg.materialSource)}</span>
            </div>
            <div class="gp-seg-wrap">
              ${step.segments
                .map((seg) => {
                  const isSel = pickedSet.has(seg.id);
                  const checked = rec.attempts > 0 && isSel;
                  const isTarget = (step.accepted || []).includes(seg.id);
                  const cls = checked ? (isTarget ? "is-correct" : "is-wrong") : isSel ? "selected" : "";
                  return seg.clickable === false
                    ? `<span class="gp-seg-plain">${esc(seg.text)}</span>`
                    : `<button type="button" class="gp-seg-btn ${cls}" data-gp-seg="${esc(seg.id)}" aria-pressed="${isSel}">${esc(seg.text)}</button>`;
                })
                .join("")}
            </div>
          </div>
          ${
            step.showMaskedPreview
              ? `<div class="gp-sandbox-box">
                  <div class="block-label">实时处理预览（仅替换已勾选片段，保留公共/合法信息）</div>
                  <p style="margin:4px 0 0;font-size:13.5px;color:#112947;line-height:1.6;">${esc(previewText)}</p>
                </div>`
              : ""
          }
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">确认点选结果</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入下一步 →</button>` : ""}
          </div>
        `;
      } else if (step.type === "order_steps") {
        const order = Array.isArray(rec.selection) && rec.selection.length ? rec.selection : step.initialOrder.slice();
        stepBodyHtml = `
          ${cfg.material?.segments ? renderMaterialBox(cfg.material.segments, []) : ""}
          <p class="gp-prompt">${esc(step.prompt)}</p>
          <div class="ce-wf-order-list">
            ${order
              .map((itemId, idx) => {
                const meta = step.items.find((x) => x.id === itemId) || { label: itemId };
                return `
                  <div class="ce-wf-order-row">
                    <span><strong>${idx + 1}.</strong> ${esc(meta.label)}</span>
                    <div style="display:flex;gap:4px;">
                      <button type="button" class="btn btn-xs btn-ghost" data-gp-ord="${idx}" data-gp-dir="-1" ${idx === 0 ? "disabled" : ""}>↑ 上移</button>
                      <button type="button" class="btn btn-xs btn-ghost" data-gp-ord="${idx}" data-gp-dir="1" ${idx === order.length - 1 ? "disabled" : ""}>↓ 下移</button>
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">检查执行顺序</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入下一步 →</button>` : ""}
          </div>
        `;
      } else if (step.type === "json_repair") {
        const val = typeof rec.selection === "string" ? rec.selection : step.initialBroken;
        const schemaRows = (step.schemaSpec || [])
          .map((s) => `<tr><td><code>${esc(s.key)}</code></td><td>${esc(s.type)}</td><td>${esc(s.nullable)}</td><td>${esc(s.desc)}</td></tr>`)
          .join("");
        stepBodyHtml = `
          ${cfg.material?.segments ? renderMaterialBox(cfg.material.segments, []) : ""}
          ${
            schemaRows
              ? `<div class="gp-sandbox-box" style="margin-bottom:10px;">
                  <div class="block-label">目标 JSON 字段约定（语法 → 字段 → 原文依据逐层校验）</div>
                  <table class="data-table"><thead><tr><th>字段名</th><th>类型</th><th>缺失约定</th><th>含义</th></tr></thead><tbody>${schemaRows}</tbody></table>
                </div>`
              : ""
          }
          <p class="gp-prompt">${esc(step.prompt)}</p>
          <textarea id="gpJsonInput" class="composer-textarea gp-rule-textarea" rows="5" style="font-family:ui-monospace,Consolas,monospace;font-size:13px;">${esc(val)}</textarea>
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">分层校验 JSON（语法 → 字段 → 依据）</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpResetBrokenBtn">还原故障初稿</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入下一步 →</button>` : ""}
          </div>
        `;
      } else if (step.type === "transfer_text") {
        const val = typeof rec.selection === "string" ? rec.selection : "";
        const charCountInfo = step.maxChars
          ? `<span class="meta-count" id="gpTransferCharCnt">当前 ${val.length} / ${step.maxChars} 字（含标点，与后端一致）</span>`
          : "";
        stepBodyHtml = `
          ${renderMaterialBox(
            step.transferMaterialSegments,
            rec.attempts > 0 ? step.evidenceIds : [],
            step.transferMaterialTitle
          )}
          <p class="gp-prompt">${esc(step.prompt)}</p>
          <div class="gp-transfer-input-row">
            <input type="text" id="gpTransferInput" class="text-input" value="${esc(val)}" placeholder="${esc(step.placeholder)}" autocomplete="off" />
            ${charCountInfo}
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">检验答案</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
          </div>
          ${rec.passed ? `<div class="gp-action-row"><button type="button" class="btn btn-soft" id="gpNextBtn">查看复盘并带入规则 →</button></div>` : ""}
        `;
      } else if (step.type === "transfer_multi") {
        const vals = rec.selection && typeof rec.selection === "object" ? rec.selection : {};
        stepBodyHtml = `
          <p class="gp-prompt">${esc(step.prompt)}</p>
          <div class="gp-subq-list">
            ${step.subQuestions
              .map((sq, idx) => {
                const v = vals[sq.id] || "";
                const checked = rec.attempts > 0;
                const ok = v === sq.accepted;
                return `
                  <div class="gp-subq-card ${checked ? (ok ? "is-correct" : "is-wrong") : ""}">
                    <div class="gp-subq-mat">${esc(sq.material)}</div>
                    <div class="gp-subq-q">${idx + 1}. ${esc(sq.question)}</div>
                    <div class="gp-subq-choices">
                      ${sq.choices
                        .map(
                          (c) => `
                        <button type="button" class="gp-option-btn ${v === c.id ? "selected" : ""}" data-gp-subq="${esc(sq.id)}" data-gp-subc="${esc(c.id)}">
                          <span class="gp-opt-text">${esc(c.label)}</span>
                        </button>
                      `
                        )
                        .join("")}
                    </div>
                    ${checked ? `<div class="gp-blank-fb ${ok ? "ok" : "err"}">${esc(ok ? sq.okFeedback : sq.errFeedback)}</div>` : ""}
                  </div>
                `;
              })
              .join("")}
          </div>
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpSubmitBtn">提交两项迁移判断</button>
            <button type="button" class="btn btn-ghost btn-sm" id="gpHintBtn">${rec.hintUsed ? "隐藏提示" : "看提示"}</button>
            ${rec.passed ? `<button type="button" class="btn btn-soft" id="gpNextBtn">进入第 5 步 · 带入实训 →</button>` : ""}
          </div>
        `;
      } else if (step.type === "review_and_bring") {
        const draftVal = st.ruleDraft || step.defaultRule;
        const toolsBadges = (step.recommendedTools || [])
          .map((t) => `<span class="badge badge-blue">/${esc(t)}</span>`)
          .join("");
        stepBodyHtml = `
          <div class="gp-review-grid">
            <div class="gp-stat-card">
              <div class="gp-stat-label">首次直接做对</div>
              <div class="gp-stat-val">${firstOkCount} / ${interactiveSteps.length} 步</div>
            </div>
            <div class="gp-stat-card">
              <div class="gp-stat-label">提示/复核后订正</div>
              <div class="gp-stat-val">${correctedCount} 步</div>
            </div>
            <div class="gp-stat-card">
              <div class="gp-stat-label">换材料独立迁移</div>
              <div class="gp-stat-val">${transferRec?.passed ? (transferRec.firstCorrect ? "首次通过 ✓" : "订正后通过 ✓") : "尚未完成"}</div>
            </div>
          </div>
          <p class="gp-prompt">${esc(step.prompt)}</p>
          ${toolsBadges ? `<div class="gp-tools-confirm"><strong>将同步勾选的沙盒工具卡：</strong>${toolsBadges}</div>` : ""}
          <label class="block-label" for="gpRuleEditor">即将带入原题的可编辑通用规则草稿：</label>
          <textarea id="gpRuleEditor" class="composer-textarea gp-rule-textarea" rows="6">${esc(draftVal)}</textarea>
          <div id="gpHardcodeWarn" class="gp-fb-box err hidden"></div>
          <p class="sub-hint" style="margin-top:8px;">${esc(step.nextHint)}</p>
          <div class="gp-action-row">
            <button type="button" class="btn btn-primary" id="gpBringBtn">带入自由指令台（由我手动运行）→</button>
            <button type="button" class="btn btn-outline" id="gpResetGuidedBtn">重新完整跟练一次</button>
          </div>
        `;
      }

      const hintBoxHtml =
        rec.hintUsed && step.hint
          ? `<div class="gp-hint-box"><strong>思路提示：</strong>${esc(step.hint)}</div>`
          : "";
      const fbBoxHtml =
        rec.lastFeedback
          ? `<div class="gp-fb-box ${rec.lastFeedback.ok ? "ok" : "err"}">${esc(rec.lastFeedback.text)}</div>`
          : "";

      mountEl.innerHTML = `
        <div class="panel gp-shell">
          <div class="gp-header">
            <div>
              <h2 class="gp-title">${esc(cfg.title)}</h2>
              <p class="gp-sub">${esc(cfg.roleGoal)}</p>
            </div>
            <div class="gp-header-actions">
              <span class="gp-progress-chip">第 ${st.stepIdx + 1} / ${total} 步</span>
            </div>
          </div>

          <div class="gp-stepper" role="tablist">${stepperHtml}</div>

          <div class="gp-stage">
            <h3 class="gp-step-title">${esc(step.title)}</h3>
            ${stepBodyHtml}
            ${hintBoxHtml}
            ${fbBoxHtml}
          </div>
        </div>
      `;

      // Bind navigation & concept jump
      mountEl.querySelectorAll("[data-gp-jump]").forEach((btn) => {
        btn.onclick = () => {
          st.stepIdx = Number(btn.dataset.gpJump);
          persist();
          draw();
        };
      });
      mountEl.querySelector("#gpSkipFreeBtn")?.addEventListener("click", () => onSwitchFree());
      mountEl.querySelectorAll("[data-gp-concept]").forEach((btn) => {
        btn.onclick = () => onJumpConcept(btn.dataset.gpConcept);
      });
      mountEl.querySelector("#gpHintBtn")?.addEventListener("click", () => {
        rec.hintUsed = !rec.hintUsed;
        persist();
        draw();
      });
      mountEl.querySelector("#gpNextBtn")?.addEventListener("click", () => {
        if (st.stepIdx < total - 1) {
          st.stepIdx += 1;
          persist();
          draw();
        }
      });

      // Step-type specific bindings
      if (step.type === "single") {
        mountEl.querySelectorAll("[data-gp-opt]").forEach((btn) => {
          btn.onclick = () => {
            rec.selection = btn.dataset.gpOpt;
            persist();
            draw();
          };
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          if (!rec.selection) {
            rec.lastFeedback = { ok: false, text: "请先点选一个选项，再提交判断。" };
            draw();
            return;
          }
          rec.attempts += 1;
          const ok = step.answerSpec.accepted.includes(rec.selection);
          if (rec.firstCorrect === null) rec.firstCorrect = ok;
          if (ok) rec.passed = true;
          rec.lastFeedback = { ok, text: step.feedbackByChoice[rec.selection] || (ok ? "回答正确！" : "再对照原文核对一下。") };
          persist();
          draw();
        });
      } else if (step.type === "multi") {
        mountEl.querySelectorAll("[data-gp-mopt]").forEach((btn) => {
          btn.onclick = () => {
            const set = new Set(Array.isArray(rec.selection) ? rec.selection : []);
            const id = btn.dataset.gpMopt;
            if (set.has(id)) set.delete(id);
            else set.add(id);
            rec.selection = Array.from(set);
            persist();
            draw();
          };
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          const arr = Array.isArray(rec.selection) ? rec.selection : [];
          if (arr.length === 0) {
            rec.lastFeedback = { ok: false, text: `请至少选择 ${step.requiredCount} 项缺失记录。` };
            draw();
            return;
          }
          rec.attempts += 1;
          const acc = new Set(step.answerSpec.accepted);
          const wrongPicks = arr.filter((id) => !acc.has(id));
          const missingPicks = step.answerSpec.accepted.filter((id) => !arr.includes(id));
          const ok = wrongPicks.length === 0 && missingPicks.length === 0;
          if (rec.firstCorrect === null) rec.firstCorrect = ok;
          if (ok) rec.passed = true;
          if (ok) {
            rec.lastFeedback = {
              ok: true,
              text: "全部找准！校规 R-102 要求「综测专业前 15%」和「无纪律处分」，但这只是门槛要求，成绩单中并没有提供这两项个人证明。",
            };
          } else {
            const parts = [];
            if (arr.length !== step.requiredCount) parts.push(`本题应选 ${step.requiredCount} 项，当前选了 ${arr.length} 项。`);
            wrongPicks.forEach((id) => {
              if (step.feedbackByChoice[id]) parts.push(`误选提示：${step.feedbackByChoice[id]}`);
            });
            if (missingPicks.length) parts.push(`还有 ${missingPicks.length} 项缺失证据未选出，请对照 R-102 第三条再查。`);
            rec.lastFeedback = { ok: false, text: parts.join(" ") };
          }
          persist();
          draw();
        });
      } else if (step.type === "cloze") {
        mountEl.querySelectorAll("[data-gp-blank]").forEach((sel) => {
          sel.onchange = () => {
            const vals = rec.selection && typeof rec.selection === "object" ? { ...rec.selection } : {};
            vals[sel.dataset.gpBlank] = sel.value;
            rec.selection = vals;
            persist();
          };
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          const vals = rec.selection && typeof rec.selection === "object" ? rec.selection : {};
          const unfilled = step.blanks.filter((b) => !vals[b.id]);
          if (unfilled.length) {
            rec.lastFeedback = { ok: false, text: `还有 ${unfilled.length} 个空未选择，请先补齐后再检查。` };
            draw();
            return;
          }
          rec.attempts += 1;
          const allOk = step.blanks.every((b) => b.accepted.includes(vals[b.id]));
          if (rec.firstCorrect === null) rec.firstCorrect = allOk;
          if (allOk) rec.passed = true;
          rec.lastFeedback = {
            ok: allOk,
            text: allOk ? "两处规则都补对了！下面换一条新通知独立检验一下。" : "已标出有问题的空位，请只修改标红那一项再试。",
          };
          persist();
          draw();
        });
      } else if (step.type === "tool_select") {
        mountEl.querySelectorAll("[data-gp-tool]").forEach((btn) => {
          btn.onclick = () => {
            const set = new Set(Array.isArray(rec.selection) ? rec.selection : []);
            const tid = btn.dataset.gpTool;
            if (set.has(tid)) set.delete(tid);
            else set.add(tid);
            rec.selection = Array.from(set);
            persist();
            draw();
          };
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          const arr = Array.isArray(rec.selection) ? rec.selection : [];
          if (!arr.length) {
            rec.lastFeedback = { ok: false, text: "请先勾选工具卡，再运行模拟沙盒。" };
            draw();
            return;
          }
          rec.attempts += 1;
          rec.sandboxRan = true;
          const reqIds = step.tools.filter((t) => t.role === "required").map((t) => t.id);
          const missing = reqIds.filter((id) => !arr.includes(id));
          const extra = arr.filter((id) => !reqIds.includes(id));
          const ok = missing.length === 0 && extra.length === 0;
          if (rec.firstCorrect === null) rec.firstCorrect = ok;
          if (ok) rec.passed = true;
          if (ok) {
            rec.lastFeedback = {
              ok: true,
              text: "工具选配精准！下方已展示模拟沙盒返回的 R-102 门槛与 20260101 完整学年成绩，请点击下一步核对缺失证据。",
            };
          } else {
            const msgs = [];
            missing.forEach((id) => msgs.push(step.missingFeedback[id]));
            if (extra.length) msgs.push(step.extraFeedback);
            rec.lastFeedback = { ok: false, text: msgs.join(" ") };
          }
          persist();
          draw();
        });
      } else if (step.type === "pair_map") {
        mountEl.querySelectorAll("[data-gp-pmrow]").forEach((btn) => {
          btn.onclick = () => {
            const vals = rec.selection && typeof rec.selection === "object" ? { ...rec.selection } : {};
            vals[btn.dataset.gpPmrow] = btn.dataset.gpPmval;
            rec.selection = vals;
            persist();
            draw();
          };
        });
        mountEl.querySelector("#gpToggleMdBtn")?.addEventListener("click", () => {
          rec.showRawMd = !rec.showRawMd;
          draw();
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          const vals = rec.selection && typeof rec.selection === "object" ? rec.selection : {};
          const missing = step.rows.filter((r) => !vals[r.id]);
          if (missing.length) {
            rec.lastFeedback = { ok: false, text: `还有 ${missing.length} 项未选择归类，请全部选完再检查。` };
            draw();
            return;
          }
          rec.attempts += 1;
          const allOk = step.rows.every((r) => (Array.isArray(r.accepted) ? r.accepted.includes(vals[r.id]) : vals[r.id] === r.accepted));
          if (rec.firstCorrect === null) rec.firstCorrect = allOk;
          if (allOk) rec.passed = true;
          rec.lastFeedback = {
            ok: allOk,
            text: allOk ? (step.okFeedback || "全部核对准确！保留的正确项与依据完全一致。") : (step.errFeedback || "已标红有误的条目，保留正确项并只修改标红行即可。"),
          };
          persist();
          draw();
        });
      } else if (step.type === "segment_select") {
        mountEl.querySelectorAll("[data-gp-seg]").forEach((btn) => {
          btn.onclick = () => {
            const set = new Set(Array.isArray(rec.selection) ? rec.selection : []);
            const sid = btn.dataset.gpSeg;
            if (set.has(sid)) set.delete(sid);
            else set.add(sid);
            rec.selection = Array.from(set);
            persist();
            draw();
          };
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          const arr = Array.isArray(rec.selection) ? rec.selection : [];
          const acc = new Set(step.accepted || []);
          rec.attempts += 1;
          const wrong = arr.filter((x) => !acc.has(x));
          const missed = (step.accepted || []).filter((x) => !arr.includes(x));
          const ok = wrong.length === 0 && missed.length === 0;
          if (rec.firstCorrect === null) rec.firstCorrect = ok;
          if (ok) rec.passed = true;
          if (ok) {
            rec.lastFeedback = { ok: true, text: step.okFeedback || "精准定位全部目标片段，且未误伤合法公共信息！" };
          } else {
            const parts = [];
            if (wrong.length) parts.push(step.wrongPickFeedback || `误选了 ${wrong.length} 处不应修改/遮挡的正常信息，请取消标红项。`);
            if (missed.length) parts.push(step.missedFeedback || `还漏选了 ${missed.length} 处需要处理的片段。`);
            rec.lastFeedback = { ok: false, text: parts.join(" ") };
          }
          persist();
          draw();
        });
      } else if (step.type === "order_steps") {
        mountEl.querySelectorAll("[data-gp-ord]").forEach((btn) => {
          btn.onclick = () => {
            const order = Array.isArray(rec.selection) && rec.selection.length ? [...rec.selection] : step.initialOrder.slice();
            const idx = Number(btn.dataset.gpOrd);
            const dir = Number(btn.dataset.gpDir);
            const tgt = idx + dir;
            if (tgt < 0 || tgt >= order.length) return;
            [order[idx], order[tgt]] = [order[tgt], order[idx]];
            rec.selection = order;
            persist();
            draw();
          };
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          const order = Array.isArray(rec.selection) && rec.selection.length ? rec.selection : step.initialOrder.slice();
          rec.attempts += 1;
          let firstConflict = null;
          for (const dep of step.dependencies || []) {
            if (order.indexOf(dep.before) > order.indexOf(dep.after)) {
              firstConflict = dep.message;
              break;
            }
          }
          const ok = !firstConflict;
          if (rec.firstCorrect === null) rec.firstCorrect = ok;
          if (ok) rec.passed = true;
          rec.lastFeedback = {
            ok,
            text: ok ? (step.okFeedback || "顺序完全满足全部先后依赖（等价合规顺序均被接受）！") : `首个依赖冲突：${firstConflict}`,
          };
          persist();
          draw();
        });
      } else if (step.type === "json_repair") {
        const ta = mountEl.querySelector("#gpJsonInput");
        if (ta) {
          ta.addEventListener("input", () => {
            rec.selection = ta.value;
            persist();
          });
        }
        mountEl.querySelector("#gpResetBrokenBtn")?.addEventListener("click", () => {
          rec.selection = step.initialBroken;
          persist();
          draw();
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          const raw = (ta?.value || "").trim();
          rec.selection = raw;
          rec.attempts += 1;
          let parsed = null;
          try {
            parsed = JSON.parse(raw);
          } catch (_) {
            if (rec.firstCorrect === null) rec.firstCorrect = false;
            rec.lastFeedback = { ok: false, text: "第 1 层语法校验未通过：请去掉前后寒暄文字，并补齐引号与逗号，使其成为合法纯 JSON。" };
            persist();
            draw();
            return;
          }
          const missingKeys = (step.requiredKeys || []).filter((k) => !(k in parsed));
          if (missingKeys.length) {
            if (rec.firstCorrect === null) rec.firstCorrect = false;
            rec.lastFeedback = { ok: false, text: `第 2 层字段校验未通过：缺少约定字段 ${missingKeys.join("、")}。` };
            persist();
            draw();
            return;
          }
          for (const rule of step.valueChecks || []) {
            const v = String(parsed[rule.key] ?? "").trim();
            if (rule.mustInclude && !rule.mustInclude.some((opt) => v.includes(opt))) {
              if (rec.firstCorrect === null) rec.firstCorrect = false;
              rec.lastFeedback = { ok: false, text: `第 3 层依据校验未通过（${rule.key}）：${rule.message}` };
              persist();
              draw();
              return;
            }
            if (rule.mustNotInclude && rule.mustNotInclude.some((bad) => v.includes(bad))) {
              if (rec.firstCorrect === null) rec.firstCorrect = false;
              rec.lastFeedback = { ok: false, text: `第 3 层防编造校验未通过（${rule.key}）：${rule.message}` };
              persist();
              draw();
              return;
            }
          }
          if (rec.firstCorrect === null) rec.firstCorrect = true;
          rec.passed = true;
          rec.lastFeedback = { ok: true, text: step.okFeedback || "三层校验全部通过（合法纯 JSON + 字段齐全 + 事实忠实且缺失值填「未提及」）！" };
          persist();
          draw();
        });
      } else if (step.type === "transfer_text") {
        const inp = mountEl.querySelector("#gpTransferInput");
        const submitTransfer = () => {
          const raw = (inp?.value || "").trim();
          rec.selection = raw;
          if (!raw) {
            rec.lastFeedback = { ok: false, text: "请先输入答案后再检验。" };
            draw();
            return;
          }
          rec.attempts += 1;
          let ok = false;
          let errMsg = step.wrongFeedback;
          if (step.maxChars) {
            const lenOk = raw.length <= step.maxChars && raw.length >= (step.minChars || 4);
            const kwOk = (step.mustIncludeAny || []).length === 0 || step.mustIncludeAny.some((k) => raw.includes(k));
            const noBad = (step.forbiddenWords || []).every((w) => !raw.includes(w));
            ok = lenOk && kwOk && noBad;
            if (!lenOk) errMsg = `字数超限或过短：当前 ${raw.length} 字（含标点），须控制在 ${step.minChars || 4}–${step.maxChars} 字以内。`;
            else if (!noBad) errMsg = "包含夸张或标题党禁用词，请去掉夸大措辞后重试。";
            else if (!kwOk) errMsg = `标题需忠实涵盖论文核心主题词（如：${(step.mustIncludeAny || []).join(" / ")}）。`;
          } else {
            const norm = step.normalizer === "month_day" ? parseChineseMonthDay(raw) : toHalfWidth(raw).toLowerCase();
            ok = (step.acceptedNormalized || []).includes(norm);
            const trapMsg = step.trapNormalized?.[norm];
            if (trapMsg) errMsg = trapMsg;
          }
          if (rec.firstCorrect === null) rec.firstCorrect = ok;
          if (ok) rec.passed = true;
          rec.lastFeedback = {
            ok,
            text: ok ? step.okFeedback : errMsg,
          };
          persist();
          draw();
        };
        if (inp) {
          inp.addEventListener("compositionstart", () => { imeComposing = true; });
          inp.addEventListener("compositionend", () => { imeComposing = false; });
          inp.addEventListener("input", () => {
            rec.selection = inp.value;
            const cnt = mountEl.querySelector("#gpTransferCharCnt");
            if (cnt && step.maxChars) cnt.textContent = `当前 ${inp.value.length} / ${step.maxChars} 字（含标点，与后端一致）`;
            persist();
          });
          inp.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && !imeComposing && !e.isComposing) {
              e.preventDefault();
              submitTransfer();
            }
          });
        }
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", submitTransfer);
      } else if (step.type === "transfer_multi") {
        mountEl.querySelectorAll("[data-gp-subq]").forEach((btn) => {
          btn.onclick = () => {
            const vals = rec.selection && typeof rec.selection === "object" ? { ...rec.selection } : {};
            vals[btn.dataset.gpSubq] = btn.dataset.gpSubc;
            rec.selection = vals;
            persist();
            draw();
          };
        });
        mountEl.querySelector("#gpSubmitBtn")?.addEventListener("click", () => {
          const vals = rec.selection && typeof rec.selection === "object" ? rec.selection : {};
          const missing = step.subQuestions.filter((sq) => !vals[sq.id]);
          if (missing.length) {
            rec.lastFeedback = { ok: false, text: `还有 ${missing.length} 道迁移小题未作答。` };
            draw();
            return;
          }
          rec.attempts += 1;
          const allOk = step.subQuestions.every((sq) => vals[sq.id] === sq.accepted);
          if (rec.firstCorrect === null) rec.firstCorrect = allOk;
          if (allOk) rec.passed = true;
          rec.lastFeedback = {
            ok: allOk,
            text: allOk
              ? "两份新样例均判断准确！你已经分清了「明确未达标」「数据范围不足」「缺资料待核实」三种情形。"
              : "请查看标红小题的解析后修正选择。",
          };
          persist();
          draw();
        });
      } else if (step.type === "review_and_bring") {
        const ta = mountEl.querySelector("#gpRuleEditor");
        const warnEl = mountEl.querySelector("#gpHardcodeWarn");
        const checkHardcode = (txt) => {
          const hits = (step.forbiddenHardcoded || []).filter((w) => txt.includes(w));
          if (hits.length && warnEl) {
            warnEl.textContent = `提醒：检测到具体样例内容「${hits.join("、")}」，通用指令不应写死单次练习的具体日期或数值，建议删掉后再带入。`;
            warnEl.classList.remove("hidden");
            return true;
          }
          if (warnEl) warnEl.classList.add("hidden");
          return false;
        };
        if (ta) {
          ta.addEventListener("input", () => {
            st.ruleDraft = ta.value;
            checkHardcode(ta.value);
            persist();
          });
        }
        mountEl.querySelector("#gpBringBtn")?.addEventListener("click", () => {
          const text = (ta?.value || step.defaultRule).trim();
          if (checkHardcode(text)) return;
          st.ruleDraft = text;
          persist();
          onBringToEditor({
            taskId: cfg.taskId,
            promptText: text,
            tools: step.recommendedTools || [],
            assistance: "guided_brought",
          });
        });
        mountEl.querySelector("#gpResetGuidedBtn")?.addEventListener("click", () => {
          st = {
            version: cfg.version || 2,
            stepIdx: 0,
            steps: {},
            ruleDraft: "",
            completedAt: null,
          };
          persist();
          draw();
        });
      }
    }

    draw();
    return true;
  }

  return {
    render,
    getProgressSummary,
    parseChineseMonthDay,
  };
})();
