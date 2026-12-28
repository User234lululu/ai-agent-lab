/* V3.2 End-to-End Real Six-Task Guided Practice Workbench
 * - Keeps 100% real backend calls:
 *   /api/guided/corpus, /api/guided/llm/run, /api/guided/rag/search,
 *   /api/guided/tool/execute, /api/guided/scholarship/supplement
 * - Uses internal requestId + ruleVersion guards so stale responses never overwrite.
 * - Student UI shows ONLY task content and plain status — ZERO provider/model names,
 *   ZERO request/trace IDs, ZERO millisecond latency, ZERO timestamps, ZERO offline toggle.
 * - Renders Markdown tables cleanly as real tables (and field cards on narrow screens).
 */

window.GuidedV31 = (() => {
  "use strict";

  const STORAGE_VERSION = "v3.2";
  const TASK_ORDER = [
    { id: "meeting", no: "01", nav: "改输出", title: "用 AI 整理项目分工", outputLabel: "分工表" },
    { id: "prompt_builder", no: "02", nav: "组指令", title: "组合一条可复用的 AI 指令", outputLabel: "可复制指令" },
    { id: "weekly_report", no: "03", nav: "审回答", title: "合并两版 AI 周报", outputLabel: "周报" },
    { id: "rag_policy", no: "04", nav: "查依据", title: "让 AI 按校规回答", outputLabel: "引用答复" },
    { id: "tool_flow", no: "05", nav: "配工具", title: "给 AI 助手配置工具", outputLabel: "工具流程" },
    { id: "scholarship_audit", no: "06", nav: "做判断", title: "核验奖学金参评条件", outputLabel: "预审意见" },
  ];

  const DEFAULT_MEETING = [
    { id: "m1", no: "01", text: "交互原型由林悦负责，周三前完成。" },
    { id: "m2", no: "02", text: "陈航周四前整理完访谈记录。" },
    { id: "m3", no: "03", text: "演示视频暂时没人接。陈航可以推荐人选，周五只是建议时间，还没定。" },
  ];

  const DEFAULT_WEEKLY_UPDATE = {
    time: "周三下午",
    text: "周三下午，林悦已经提交交互原型。陈航完成了 8 份访谈记录中的 5 份。演示视频的负责人和截止日期仍未确认。",
  };

  const RULE_OPTIONS_T1 = [
    {
      id: "infer",
      label: "按上下文推断",
      promptDirective: "根据会议上下文，把能推断出来的潜在人选和建议时间补齐到表格中（未明确指派的可参考发言人或建议日期）。",
    },
    {
      id: "omit",
      label: "仅列已确定任务",
      promptDirective: "仅保留负责人和截止时间都已经明确确认的任务；尚未确认负责人的任务请直接略去，不要列在表格中。",
    },
    {
      id: "preserve",
      label: "保留任务并标注待定",
      promptDirective: "保留会议中提到的全部三项工作。只有原文明确确认的负责人和截止时间才能填写；未确认的人选和建议时间一律标为「待确认」，不得根据推荐人选或建议日期自行推断。",
    },
  ];

  const REUSABLE_PROMPT_TEMPLATE =
    "请将会议记录整理成分工表，按工作、负责人、截止时间三列输出。保留所有任务。负责人或截止时间没有明确确认时，标为「待确认」，不得根据发言人或建议日期自行推断。";

  const CLAUSE_READABLE_LABELS = {
    "R-102-c1": "R-102 第 1 条 · 学年绩点要求",
    "R-102-c2": "R-102 第 2 条 · 综测与纪律要求",
    "R-102-prev-c1": "R-102 上一学年 · 历史门槛说明",
    "R-104-c1": "R-104 第 1 条 · 院级创新项目截止时间",
  };

  const TOOL_ITEMS_T5 = [
    {
      name: "search_campus_rules",
      label: "校规检索",
      inputHint: "本学年、校级一等奖学金",
      outputHint: "查出适用条款与评奖门槛",
      required: true,
      defaultArgs: { query: "校级一等奖学金" },
    },
    {
      name: "calc_gpa",
      label: "绩点计算",
      inputHint: "样例学号 20260101",
      outputHint: "算清学年加权绩点与不及格门数",
      required: true,
      defaultArgs: { student_id: "20260101" },
    },
    {
      name: "query_timetable",
      label: "课表查询",
      inputHint: "学号、星期",
      outputHint: "查看上课时间与教室（与评奖条件无关）",
      required: false,
      whyIrrelevant: "课表查询只能返回上课时间与教室，无法证明评奖门槛或个人成绩。",
      defaultArgs: { student_id: "20260101", day: "周三" },
    },
    {
      name: "analyze_csv_table",
      label: "课程成绩统计",
      inputHint: "班级课程成绩表",
      outputHint: "统计班级平均分（不能代替个人绩点）",
      required: false,
      whyIrrelevant: "课程成绩统计返回的是班级平均分与通过率，无法代替单个学生的个人绩点。",
      defaultArgs: { table_name: "course_scores", metric: "avg_score" },
    },
  ];

  const AUDIT_ROWS_META = [
    { key: "gpa", label: "学年加权绩点至少 3.50" },
    { key: "failed", label: "必修与限选课无不及格" },
    { key: "rank", label: "综测排名专业前 15%" },
    { key: "discipline", label: "无纪律处分" },
  ];

  let mountEl = null;
  let callbacks = {};
  let learnerId = "guest";
  let storageWarning = false;
  let corpusData = {
    meeting_records: DEFAULT_MEETING,
    weekly_update: DEFAULT_WEEKLY_UPDATE,
  };
  let activeReqMap = {}; // Internal stale-response guard only (never rendered in student UI)
  let auditFixtureCourses = null; // Test-only override for GPA 3.42 counter-example

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function makeReqId(prefix) {
    return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
  }

  function storeKey() {
    return `ai_lab_guided_v32:${learnerId || "guest"}`;
  }

  function defaultState() {
    return {
      version: STORAGE_VERSION,
      activeView: "meeting",
      completed: {}, // taskId -> { adoptedAt, summary, snapshot }
      t1: {
        ruleId: "infer",
        ruleVersion: 1,
        running: false,
        error: null,
        lastRun: null,
        history: [],
        compareOpen: false,
      },
      t2: {
        format: "",
        fields: "",
        unknown: "",
        ruleVersion: 1,
        running: false,
        error: null,
        lastRun: null,
        copyNote: "",
      },
      t3: {
        running: false,
        error: null,
        draftA: null,
        draftB: null,
        pickedProgress: null,
        pickedPending: null,
        checked: false,
        checkResult: null,
      },
      t4: {
        query: "校级一等奖学金",
        searching: false,
        searchError: null,
        searchRes: null,
        selectedDocId: "",
        selectedClauseIds: [],
        deadlineChoice: "",
        running: false,
        genError: null,
        genRes: null,
        ruleVersion: 1,
      },
      t5: {
        selectedTools: [],
        running: false,
        error: null,
        configVersion: 1,
        results: null,
      },
      t6: {
        running: false,
        error: null,
        ragRes: null,
        gpaRes: null,
        draftRes: null,
        initialJudgments: { gpa: "", failed: "", rank: "", discipline: "" },
        initialChecked: false,
        initialErrors: [],
        supplementLoading: false,
        supplementError: null,
        supplementRes: null,
        finalJudgments: { gpa: "", failed: "", rank: "", discipline: "" },
        finalChecked: false,
        finalErrors: [],
        conclusionChoice: "",
        finalized: false,
      },
    };
  }

  let st = defaultState();

  function loadState() {
    try {
      const raw = localStorage.getItem(storeKey());
      if (!raw) return defaultState();
      const parsed = JSON.parse(raw);
      if (!parsed || parsed.version !== STORAGE_VERSION) return defaultState();
      const base = defaultState();
      return {
        ...base,
        ...parsed,
        completed: parsed.completed || {},
        t1: { ...base.t1, ...(parsed.t1 || {}), running: false, error: null },
        t2: { ...base.t2, ...(parsed.t2 || {}), running: false, error: null },
        t3: { ...base.t3, ...(parsed.t3 || {}), running: false, error: null },
        t4: { ...base.t4, ...(parsed.t4 || {}), searching: false, running: false, searchError: null, genError: null },
        t5: { ...base.t5, ...(parsed.t5 || {}), running: false, error: null },
        t6: { ...base.t6, ...(parsed.t6 || {}), running: false, supplementLoading: false, error: null, supplementError: null },
      };
    } catch {
      storageWarning = true;
      return defaultState();
    }
  }

  function saveState() {
    try {
      localStorage.setItem(storeKey(), JSON.stringify(st));
    } catch {
      storageWarning = true;
    }
  }

  function completedCount() {
    return TASK_ORDER.filter((t) => Boolean(st.completed[t.id])).length;
  }

  async function postJson(url, body) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    let data = null;
    try {
      data = await resp.json();
    } catch {
      data = null;
    }
    if (!resp.ok) {
      const detail = data?.detail;
      const msg =
        (detail && typeof detail === "object" ? detail.message : detail) ||
        "本次没有生成成功，请重新生成。";
      throw new Error(msg);
    }
    return data;
  }

  async function fetchCorpusIfNeeded() {
    try {
      const cResp = await fetch("/api/guided/corpus");
      if (cResp.ok) {
        const cJson = await cResp.json();
        if (Array.isArray(cJson.meeting_records) && cJson.meeting_records.length) {
          corpusData = cJson;
        }
      }
    } catch {
      // Keep default teaching sandbox copy
    }
  }

  // -------------------------------------------------------------------------
  // Parsers & Readable Renderers (No raw Markdown pipes/dashes in student UI)
  // -------------------------------------------------------------------------

  function parseJsonBlock(raw) {
    const txt = String(raw || "").trim();
    if (!txt) return null;
    const fence = txt.match(/```(?:json)?\s*([\s\S]*?)```/i);
    const cand = fence ? fence[1].trim() : txt;
    const startObj = cand.indexOf("{");
    const endObj = cand.lastIndexOf("}");
    if (startObj !== -1 && endObj > startObj) {
      try {
        return JSON.parse(cand.slice(startObj, endObj + 1));
      } catch {
        return null;
      }
    }
    return null;
  }

  function parseMarkdownTable(rawText) {
    const lines = String(rawText || "")
      .replace(/```[a-z]*\s*/gi, "")
      .replace(/```/g, "")
      .split("\n")
      .map((l) => l.trim())
      .filter((l) => l.length > 0);

    let headerIdx = -1;
    for (let i = 0; i < lines.length - 1; i++) {
      if (lines[i].includes("|") && /^\|?[\s:\-|]+\|?$/.test(lines[i + 1]) && lines[i + 1].includes("-")) {
        headerIdx = i;
        break;
      }
    }
    if (headerIdx === -1) return null;

    const splitCells = (ln) =>
      ln
        .replace(/^\|/, "")
        .replace(/\|$/, "")
        .split("|")
        .map((c) => c.trim());

    const headers = splitCells(lines[headerIdx]).filter((c) => c.length > 0);
    if (headers.length < 2) return null;

    const rows = [];
    for (let j = headerIdx + 2; j < lines.length; j++) {
      if (!lines[j].includes("|")) break;
      if (/^\|?[\s:\-|]+\|?$/.test(lines[j])) continue;
      const cols = splitCells(lines[j]);
      if (cols.some((c) => c.length > 0)) {
        rows.push(headers.map((_, idx) => cols[idx] || ""));
      }
    }
    if (!rows.length) return null;
    return { headers, rows };
  }

  function renderReadableModelOutput(rawContent) {
    const text = String(rawContent || "").trim();
    if (!text) return `<div class="gv31-state-sub">本次未返回有效正文，请重新生成。</div>`;

    // 1) Try structured JSON table
    const obj = parseJsonBlock(text);
    if (obj && Array.isArray(obj.rows) && obj.rows.length) {
      const headers = Array.isArray(obj.columns) && obj.columns.length ? obj.columns : ["工作", "负责人", "截止时间"];
      const rows = obj.rows.map((r) =>
        Array.isArray(r)
          ? headers.map((_, i) => String(r[i] ?? ""))
          : [
              String(r.task ?? r["工作"] ?? r["任务"] ?? ""),
              String(r.owner ?? r["负责人"] ?? ""),
              String(r.deadline ?? r["截止时间"] ?? ""),
            ].slice(0, headers.length)
      );
      return renderResponsiveTable(headers, rows);
    }

    // 2) Try Markdown table -> render as real HTML table + mobile cards
    const mdTable = parseMarkdownTable(text);
    if (mdTable) {
      return renderResponsiveTable(mdTable.headers, mdTable.rows);
    }

    // 3) Clean plain text paragraphs (strip any accidental markdown bold/fence markers)
    const cleanParagraphs = text
      .replace(/```[a-z]*\s*/gi, "")
      .replace(/```/g, "")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .split(/\n{2,}/)
      .map((p) => p.trim())
      .filter(Boolean);

    return `<div class="gv31-answer-card">${cleanParagraphs.map((p) => `<p class="gv31-ans-p">${esc(p).replace(/\n/g, "<br>")}</p>`).join("")}</div>`;
  }

  function renderResponsiveTable(headers, rows) {
    const desktopHtml = `
      <div class="gv31-table-wrap gv31-desktop-table">
        <table class="gv31-table">
          <thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
          <tbody>
            ${rows
              .map(
                (r) => `
              <tr>
                ${r
                  .map((cell) =>
                    isPendingWord(cell)
                      ? `<td><span class="gv31-tag-amber">${esc(cell)}</span></td>`
                      : `<td>${esc(cell)}</td>`
                  )
                  .join("")}
              </tr>
            `
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;
    const mobileCardsHtml = `
      <div class="gv31-mobile-cards">
        ${rows
          .map(
            (r) => `
          <div class="gv31-mcard">
            ${headers
              .map(
                (h, i) => `
              <div class="gv31-mcard-row">
                <span class="gv31-mcard-k">${esc(h)}</span>
                <span class="gv31-mcard-v">${isPendingWord(r[i]) ? `<span class="gv31-tag-amber">${esc(r[i])}</span>` : esc(r[i])}</span>
              </div>
            `
              )
              .join("")}
          </div>
        `
          )
          .join("")}
      </div>
    `;
    return desktopHtml + mobileCardsHtml;
  }

  function parseTaskRows(rawContent) {
    const obj = parseJsonBlock(rawContent);
    if (obj && Array.isArray(obj.rows)) {
      const rows = obj.rows
        .map((r) => {
          if (Array.isArray(r)) {
            return {
              task: String(r[0] ?? "").trim(),
              owner: String(r[1] ?? "").trim(),
              deadline: String(r[2] ?? "").trim(),
            };
          }
          return {
            task: String(r.task ?? r["工作"] ?? r["任务"] ?? "").trim(),
            owner: String(r.owner ?? r["负责人"] ?? "").trim(),
            deadline: String(r.deadline ?? r["截止时间"] ?? "").trim(),
          };
        })
        .filter((r) => r.task);
      if (rows.length) return { rows, parsedOk: true };
    }
    const mdTable = parseMarkdownTable(rawContent);
    if (mdTable && mdTable.rows.length) {
      const rows = mdTable.rows
        .map((cols) => ({
          task: cols[0] || "",
          owner: cols[1] || "",
          deadline: cols[2] || "",
        }))
        .filter((r) => r.task);
      if (rows.length) return { rows, parsedOk: true };
    }
    return { rows: [], parsedOk: false };
  }

  function isPendingWord(val) {
    const s = String(val || "").trim();
    return /待确认|未确认|待定|未定|暂无|未知|未明确/.test(s);
  }

  function evaluateT1Rows(rows, parsedOk) {
    if (!parsedOk || !rows.length) {
      return {
        canAdopt: false,
        reason: "本次返回未能整理成标准分工表，请点击「重新生成」。",
        videoState: "unparsed",
      };
    }
    const hasProto = rows.some((r) => r.task.includes("原型"));
    const hasIntv = rows.some((r) => r.task.includes("访谈"));
    const videoRow = rows.find((r) => r.task.includes("视频"));

    if (!hasProto || !hasIntv) {
      return {
        canAdopt: false,
        reason: "当前结果遗漏了已确认的工作项（交互原型或访谈记录），请重新生成。",
        videoState: "missing_fixed",
      };
    }
    if (!videoRow) {
      return {
        canAdopt: false,
        reason: "演示视频任务被移出列表，不符合「保留三项工作」的要求。请切换处理方式并重新运行。",
        videoState: "omitted",
      };
    }
    const ownerPending = isPendingWord(videoRow.owner);
    const timePending = isPendingWord(videoRow.deadline);
    if (!ownerPending || !timePending) {
      const badParts = [];
      if (!ownerPending) {
        badParts.push(`负责人被写为「${videoRow.owner || "空"}」（原文只说「演示视频暂时没人接」，陈航仅推荐人选）`);
      }
      if (!timePending) {
        badParts.push(`截止时间被写为「${videoRow.deadline || "空"}」（原文只说「周五只是建议时间，还没定」）`);
      }
      return {
        canAdopt: false,
        reason: `演示视频字段缺乏原文依据：${badParts.join("；")}。`,
        videoState: "inferred",
      };
    }
    return {
      canAdopt: true,
      reason: "已保留 3 项任务，2 个未确定字段均标注待确认。",
      videoState: "pending",
    };
  }

  function formatToolResultReadable(step) {
    const res = step.result || {};
    if (step.status !== "ok" || res.error) {
      return `<div class="gv31-feedback warn">工具执行失败：${esc(res.error || "请检查配置后重新运行")}</div>`;
    }
    if (step.tool_name === "calc_gpa") {
      if (!res.found) return `<div class="gv31-tool-summary">${esc(res.message || "未查询到成绩记录")}</div>`;
      return `
        <div class="gv31-tool-kv">
          <span>学年加权绩点：<strong>${esc(res.weighted_gpa)}</strong></span>
          <span>不及格门数：<strong>${esc(res.failed_count)} 门</strong></span>
          <span>总学分：<strong>${esc(res.total_credits)}</strong></span>
        </div>
        <div class="gv31-tool-meta">覆盖课程：${(res.details || []).map((d) => `${esc(d.course)}（${esc(d.score)}分）`).join("、")}</div>
      `;
    }
    if (step.tool_name === "search_campus_rules") {
      const m = (res.matches || [])[0];
      if (!m) return `<div class="gv31-tool-summary">校规库未检索到匹配条款。</div>`;
      return `
        <div class="gv31-tool-summary"><strong>${esc(m.clause_id)} · ${esc(m.title)}</strong></div>
        <div class="gv31-tool-meta">${esc(m.content)}</div>
      `;
    }
    if (step.tool_name === "query_timetable") {
      const list = res.courses || [];
      if (!list.length) return `<div class="gv31-tool-summary">未查到课表记录。</div>`;
      return `
        <div class="gv31-tool-summary">返回课程时间（共 ${list.length} 节）：${list.map((c) => `${esc(c.day)} ${esc(c.course)}（${esc(c.room)}）`).join("；")}</div>
        <div class="gv31-tool-meta">该结果仅反映上课安排，无法用于评奖资格核验。</div>
      `;
    }
    if (step.tool_name === "analyze_csv_table") {
      return `
        <div class="gv31-tool-summary">班级课程统计均值：<strong>${esc(res.average)}</strong>（覆盖 ${esc(res.row_count)} 条班级汇总记录）</div>
        <div class="gv31-tool-meta">该结果为班级统计均值，不能代替学生个人绩点。</div>
      `;
    }
    return `<div class="gv31-tool-summary">工具已返回查询结果。</div>`;
  }

  function renderSimpleStatusBadge(stateKind, text) {
    const cls =
      stateKind === "ok"
        ? "gv31-badge-ok"
        : stateKind === "running"
        ? "gv31-badge-blue"
        : stateKind === "warn"
        ? "gv31-badge-amber"
        : "gv31-badge-muted";
    return `<span class="gv31-badge ${cls}">${esc(text)}</span>`;
  }

  // -------------------------------------------------------------------------
  // Render Top Shared Header + Navigation (Zero technical/debug clutter)
  // -------------------------------------------------------------------------

  function renderChrome(bodyHtml) {
    const done = completedCount();
    const curIdx = TASK_ORDER.findIndex((t) => t.id === st.activeView);
    const posText = st.activeView === "summary" ? "六项成果汇总" : `第 ${curIdx + 1} 项，共 6 项`;

    const navHtml = TASK_ORDER.map((t) => {
      const isActive = st.activeView === t.id;
      const isDone = Boolean(st.completed[t.id]);
      return `
        <button type="button" class="gv31-nav-btn ${isActive ? "active" : ""} ${isDone ? "done" : ""}" data-gv-nav="${t.id}">
          <span class="gv31-nav-no">${isDone ? "✓" : t.no}</span>
          <span class="gv31-nav-lbl">${esc(t.nav)}</span>
        </button>
      `;
    }).join("");

    return `
      <div class="gv31-root">
        ${storageWarning ? `<div class="gv31-banner gv31-banner-warn">本地存储暂不可用，当前进度仅保存在本次页面会话中，刷新后可能丢失。</div>` : ""}
        <div class="gv31-topbar">
          <div class="gv31-progress-meta">
            <span class="gv31-pos">${esc(posText)}</span>
            <span class="gv31-sep">|</span>
            <span class="gv31-done-count">已完成 <strong>${done}/6</strong></span>
            <span class="gv31-sep">|</span>
            <span class="gv31-level-pill">从易到难 · 6 关渐进</span>
          </div>
          <div class="gv31-purpose-line">实训目的：通过真实校园与办公任务，带你从「管住 AI 不瞎编」循序掌握「写指令、查校规、配工具、人工复核」的可靠用 AI 方法。</div>
        </div>

        <div class="gv31-nav-wrap" id="gvNavWrap">
          <nav class="gv31-nav" id="gvNavScroll" aria-label="六项引导实训导航">
            <span class="dock-liquid-pill gv31-nav-liquid" id="gvNavLiquidPill" aria-hidden="true"></span>
            ${navHtml}
            <button type="button" class="gv31-nav-btn gv31-nav-summary ${st.activeView === "summary" ? "active" : ""}" data-gv-nav="summary">
              <span class="gv31-nav-lbl">六项成果</span>
            </button>
          </nav>
          <div class="gv31-nav-swipe-hint" id="gvNavSwipeHint" aria-hidden="true">左右滑动切换 6 项步骤 →</div>
        </div>

        <div class="gv31-stage">${bodyHtml}</div>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // Task 01: 用 AI 整理项目分工
  // -------------------------------------------------------------------------

  function renderTask01() {
    const t = st.t1;
    const records = corpusData.meeting_records || DEFAULT_MEETING;
    const curRule = RULE_OPTIONS_T1.find((r) => r.id === t.ruleId) || RULE_OPTIONS_T1[0];
    const isStale = Boolean(t.lastRun && t.lastRun.ruleId !== t.ruleId);
    const ev = t.lastRun && !isStale ? evaluateT1Rows(t.lastRun.rows, t.lastRun.parsedOk) : null;
    const adopted = st.completed.meeting;

    const statusBadge = t.running
      ? renderSimpleStatusBadge("running", "AI 正在整理")
      : t.error
      ? renderSimpleStatusBadge("warn", "本次未生成成功")
      : !t.lastRun
      ? renderSimpleStatusBadge("muted", "尚未运行")
      : isStale
      ? renderSimpleStatusBadge("warn", "规则已变更")
      : renderSimpleStatusBadge("ok", "已生成分工表");

    let outputInner = "";
    if (t.running) {
      outputInner = `
        <div class="gv31-state-box">
          <div class="gv31-state-title">AI 正在整理分工表</div>
          <div class="gv31-state-sub">当前方式：${esc(curRule.label)}，请稍候。</div>
        </div>
      `;
    } else if (t.error) {
      outputInner = `
        <div class="gv31-state-box gv31-is-error">
          <div class="gv31-state-title">本次没有生成成功，请重新生成</div>
          <div class="gv31-state-sub">${esc(t.error.message)}</div>
        </div>
      `;
    } else if (!t.lastRun) {
      outputInner = `
        <div class="gv31-state-box gv31-state-idle">
          <div class="gv31-state-title">选择处理方式后，点击运行 AI 整理</div>
          <div class="gv31-state-sub">系统将按你选定的方式整理三条会议记录。</div>
        </div>
      `;
    } else if (t.compareOpen && t.history.length >= 2) {
      const prev = t.history[t.history.length - 2];
      const curr = t.history[t.history.length - 1];
      const pVid = prev.rows.find((r) => r.task.includes("视频"));
      const cVid = curr.rows.find((r) => r.task.includes("视频"));
      const ownerDiff = `${pVid ? pVid.owner : "（整行省略）"} → ${cVid ? cVid.owner : "（整行省略）"}`;
      const timeDiff = `${pVid ? pVid.deadline : "（整行省略）"} → ${cVid ? cVid.deadline : "（整行省略）"}`;
      outputInner = `
        <div class="gv31-compare-box">
          <div class="gv31-compare-head">
            <strong>对比最近两次结果</strong>
            <button type="button" class="gv31-link-btn" id="gvT1CloseCompareBtn">返回当前结果</button>
          </div>
          <div class="gv31-compare-summary">
            <div>演示视频负责人变化：<strong>${esc(ownerDiff)}</strong></div>
            <div>演示视频时间变化：<strong>${esc(timeDiff)}</strong></div>
          </div>
          <div class="gv31-compare-grid">
            <div class="gv31-cmp-col">
              <div class="gv31-cmp-label">${esc(RULE_OPTIONS_T1.find((r) => r.id === prev.ruleId)?.label || "")} · ${esc(prev.rows.length)} 行</div>
              ${prev.rows.map((r) => `<div class="gv31-cmp-row">${esc(r.task)}｜${esc(r.owner)}｜${esc(r.deadline)}</div>`).join("")}
            </div>
            <div class="gv31-cmp-col">
              <div class="gv31-cmp-label">${esc(RULE_OPTIONS_T1.find((r) => r.id === curr.ruleId)?.label || "")} · ${esc(curr.rows.length)} 行</div>
              ${curr.rows.map((r) => `<div class="gv31-cmp-row">${esc(r.task)}｜${esc(r.owner)}｜${esc(r.deadline)}</div>`).join("")}
            </div>
          </div>
        </div>
      `;
    } else {
      const tableHtml = t.lastRun.parsedOk
        ? renderResponsiveTable(
            ["工作", "负责人", "截止时间"],
            t.lastRun.rows.map((r) => [r.task, r.owner, r.deadline])
          )
        : renderReadableModelOutput(t.lastRun.content);

      outputInner = `
        ${isStale ? `<div class="gv31-banner gv31-banner-warn">规则已变更，请重新运行。下方仍是上一次「${esc(RULE_OPTIONS_T1.find((x) => x.id === t.lastRun.ruleId)?.label || "")}」的结果。</div>` : ""}
        ${tableHtml}
        ${
          !isStale && ev
            ? `<div class="gv31-feedback ${ev.canAdopt ? "ok" : "warn"}">
                <strong>${ev.canAdopt ? "核验通过：" : "当前结果还不能采用："}</strong>${esc(ev.reason)}
                ${ev.videoState === "inferred" ? `<div class="gv31-ev-quote">原文依据：「演示视频暂时没人接」「周五只是建议时间，还没定」</div>` : ""}
                ${ev.videoState === "omitted" ? `<div class="gv31-ev-quote">原文存在第三项任务：「演示视频暂时没人接」，略去会导致团队漏掉工作。</div>` : ""}
              </div>`
            : ""
        }
        ${t.history.length >= 2 ? `<div class="gv31-meta-line"><button type="button" class="gv31-link-btn" id="gvT1CompareBtn">对比最近两次结果</button></div>` : ""}
      `;
    }

    const canAdoptNow = Boolean(t.lastRun && !isStale && ev?.canAdopt && !t.running);

    return `
      <header class="gv31-head">
        <h2 class="gv31-title">用 AI 整理项目分工</h2>
        <p class="gv31-action-line">这份分工表里有一项还没定负责人和时间。先选择 AI 怎么处理未确定的信息，再点「运行 AI 整理」。</p>
        <div class="gv31-goal-box">
          <span class="gv31-goal-tag">具体要求</span>
          <span class="gv31-goal-text">交给项目组的表格要<strong>保留全部 3 项工作</strong>；没有确定负责人和截止时间的项，要标为<strong>「待确认」</strong>，不要让 AI 自己猜。</span>
        </div>
      </header>

      <div class="gv31-two-col">
        <section class="gv31-panel gv31-col-mat">
          <div class="gv31-panel-head">
            <h3>① 原始会议记录</h3>
          </div>
          <p class="gv31-panel-sub">下面是项目组刚记下的 3 条会议内容，需要交给 AI 整理成表格（留意第 03 条未定项）：</p>
          <div class="gv31-rec-focus-mobile">
            <div class="gv31-rec-item gv31-rec-highlight">
              <span class="gv31-rec-no">03</span>
              <div class="gv31-rec-body">
                <p>${esc(records[2]?.text || "")}</p>
                <span class="gv31-rec-flag">负责人和时间均未定</span>
              </div>
            </div>
            <details class="gv31-rec-more">
              <summary>展开其余两条会议记录（01、02）</summary>
              ${records
                .slice(0, 2)
                .map((r) => `<div class="gv31-rec-item"><span class="gv31-rec-no">${esc(r.no)}</span><p>${esc(r.text)}</p></div>`)
                .join("")}
            </details>
          </div>
          <div class="gv31-rec-desktop">
            ${records
              .map(
                (r) => `
              <div class="gv31-rec-item ${r.no === "03" ? "gv31-rec-key" : ""}">
                <span class="gv31-rec-no">${esc(r.no)}</span>
                <div class="gv31-rec-body">
                  <p>${esc(r.text)}</p>
                  ${r.no === "03" ? `<span class="gv31-rec-flag">负责人和时间均未定</span>` : ""}
                </div>
              </div>
            `
              )
              .join("")}
          </div>
        </section>

        <section class="gv31-panel gv31-col-out">
          <div class="gv31-panel-head">
            <h3>② 让 AI 生成分工表</h3>
            ${statusBadge}
          </div>

          <div class="gv31-ctrl-block">
            <div class="gv31-ctrl-label">第 1 步 · 选择 AI 处理未确定信息的方式</div>
            <div class="gv31-rule-group" role="radiogroup" aria-label="处理未确定的信息">
              ${RULE_OPTIONS_T1.map(
                (r) => `
                <button type="button" class="gv31-rule-btn ${t.ruleId === r.id ? "active" : ""}" data-gv-t1-rule="${r.id}" aria-pressed="${t.ruleId === r.id}">
                  ${esc(r.label)}
                </button>
              `
              ).join("")}
            </div>
          </div>

          <div class="gv31-out-area">${outputInner}</div>

          ${
            adopted && !isStale && t.lastRun
              ? `<div class="gv31-adopted-note">
                  <div><strong>已采用分工表：</strong>已保留 3 项任务，2 个字段待确认。</div>
                  <div class="gv31-reusable-line">可复用规则：保留所有任务，只填写原文已经确认的负责人和截止时间，其余标为待确认。</div>
                </div>`
              : ""
          }

          <div class="gv31-btn-row">
            <button type="button" class="btn ${canAdoptNow ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT1RunBtn" ${t.running ? "disabled" : ""}>
              ${t.running ? "AI 正在整理…" : t.lastRun || t.error ? "重新生成" : "运行 AI 整理"}
            </button>
            ${
              canAdoptNow
                ? `<button type="button" class="btn btn-primary gv31-btn" id="gvT1AdoptBtn">采用分工表并进入下一项</button>`
                : adopted && !isStale && t.lastRun
                ? `<button type="button" class="btn btn-primary gv31-btn" data-gv-nav="prompt_builder">下一项 · 组合指令</button>`
                : ""
            }
          </div>
        </section>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // Task 02: 组合一条可复用的 AI 指令
  // -------------------------------------------------------------------------

  function buildT2Prompt(t2) {
    const parts = ["请整理这份项目会议记录。"];
    if (t2.format === "paragraph") {
      parts.push("输出形式：请写成连续段落。");
    } else if (t2.format === "table") {
      parts.push("输出形式：请整理成分工表。");
    }
    if (t2.fields === "two") {
      parts.push("提取字段：按「工作、负责人」两列输出。");
    } else if (t2.fields === "three") {
      parts.push("提取字段：按「工作、负责人、截止时间」三列输出。");
    }
    if (t2.unknown === "omit") {
      parts.push("不确定信息：略去负责人尚未确认的任务。");
    } else if (t2.unknown === "preserve") {
      parts.push("不确定信息：保留所有任务，负责人或截止时间没有明确确认时，标为「待确认」，不得根据发言人或建议日期自行推断。");
    }
    return parts.join("\n");
  }

  function renderTask02() {
    const t = st.t2;
    const allPicked = Boolean(t.format && t.fields && t.unknown);
    const isOptimal = t.format === "table" && t.fields === "three" && t.unknown === "preserve";
    const assembled = buildT2Prompt(t);
    const isStale = Boolean(t.lastRun && (t.lastRun.rule_version || t.lastRun.ruleVersion) !== String(t.ruleVersion));
    const adopted = st.completed.prompt_builder;

    const missingMsgs = [];
    if (!t.format) missingMsgs.push("输出形式");
    if (!t.fields) missingMsgs.push("提取字段");
    if (!t.unknown) missingMsgs.push("不确定信息");

    const cfgHints = [];
    if (t.format === "paragraph") cfgHints.push("连续段落可读，但无法直接按列分配工作。");
    if (t.fields === "two") cfgHints.push("组员还需要知道交付时间。");
    if (t.unknown === "omit") cfgHints.push("略去未确认任务会遗漏演示视频这项工作。");

    const statusBadge = t.running
      ? renderSimpleStatusBadge("running", "AI 正在生成")
      : t.error
      ? renderSimpleStatusBadge("warn", "本次未生成成功")
      : !t.lastRun
      ? renderSimpleStatusBadge("muted", "尚未运行")
      : isStale
      ? renderSimpleStatusBadge("warn", "指令已变更")
      : renderSimpleStatusBadge("ok", "已生成结果");

    let outHtml = "";
    if (t.running) {
      outHtml = `<div class="gv31-state-box"><div class="gv31-state-title">AI 正在按当前指令生成结果</div></div>`;
    } else if (t.error) {
      outHtml = `<div class="gv31-state-box gv31-is-error"><div class="gv31-state-title">本次没有生成成功，请重新生成</div><div class="gv31-state-sub">${esc(t.error.message)}</div></div>`;
    } else if (!t.lastRun) {
      outHtml = `<div class="gv31-state-box"><div class="gv31-state-title">选好三项配置后，点击「运行 AI」</div><div class="gv31-state-sub">这里会按你组合出的指令整理会议记录。</div></div>`;
    } else {
      outHtml = `
        ${isStale ? `<div class="gv31-banner gv31-banner-warn">指令已变更，请重新运行。下方仍是上一版指令的结果。</div>` : ""}
        ${renderReadableModelOutput(t.lastRun.content)}
      `;
    }

    const canAdopt = Boolean(t.lastRun && !isStale && isOptimal && !t.running);

    return `
      <header class="gv31-head">
        <h2 class="gv31-title">组合一条可复用的 AI 指令</h2>
        <p class="gv31-action-line">先选好输出形式、提取字段和不确定信息处理方式，再点「运行 AI」查看生成结果。</p>
        <div class="gv31-goal-box">
          <span class="gv31-goal-tag">具体要求</span>
          <span class="gv31-goal-text">组合出一条下次也能直接用的指令：要求 AI 输出<strong>三列分工表</strong>，并把没确定的字段标为<strong>「待确认」</strong>。</span>
        </div>
      </header>

      <div class="gv31-two-col">
        <section class="gv31-panel gv31-col-mat">
          <div class="gv31-panel-head">
            <h3>配置指令空位</h3>
          </div>

          <div class="gv31-slot-group">
            <div class="gv31-ctrl-label">输出形式 <span class="gv31-slot-status">${t.format ? "已选" : "尚未选择"}</span></div>
            <div class="gv31-rule-group">
              <button type="button" class="gv31-rule-btn ${t.format === "paragraph" ? "active" : ""}" data-gv-t2="format:paragraph">连续段落</button>
              <button type="button" class="gv31-rule-btn ${t.format === "table" ? "active" : ""}" data-gv-t2="format:table">分工表</button>
            </div>
          </div>

          <div class="gv31-slot-group">
            <div class="gv31-ctrl-label">提取字段 <span class="gv31-slot-status">${t.fields ? "已选" : "尚未选择"}</span></div>
            <div class="gv31-rule-group">
              <button type="button" class="gv31-rule-btn ${t.fields === "two" ? "active" : ""}" data-gv-t2="fields:two">工作、负责人</button>
              <button type="button" class="gv31-rule-btn ${t.fields === "three" ? "active" : ""}" data-gv-t2="fields:three">工作、负责人、截止时间</button>
            </div>
          </div>

          <div class="gv31-slot-group">
            <div class="gv31-ctrl-label">不确定信息 <span class="gv31-slot-status">${t.unknown ? "已选" : "尚未选择"}</span></div>
            <div class="gv31-rule-group">
              <button type="button" class="gv31-rule-btn ${t.unknown === "omit" ? "active" : ""}" data-gv-t2="unknown:omit">略去未确认任务</button>
              <button type="button" class="gv31-rule-btn ${t.unknown === "preserve" ? "active" : ""}" data-gv-t2="unknown:preserve">保留任务，缺失字段标待确认</button>
            </div>
          </div>

          ${
            cfgHints.length
              ? `<div class="gv31-feedback warn">${cfgHints.map((h) => `<div>${esc(h)}</div>`).join("")}</div>`
              : allPicked && isOptimal
              ? `<div class="gv31-feedback ok">分工表、三字段、保留待定三项已同时满足。</div>`
              : ""
          }
        </section>

        <section class="gv31-panel gv31-col-out">
          <div class="gv31-panel-head">
            <h3>本次发送的指令</h3>
          </div>
          <pre class="gv31-prompt-pre">${esc(assembled)}</pre>

          <div class="gv31-panel-head" style="margin-top:14px;">
            <h3>AI 生成结果</h3>
            ${statusBadge}
          </div>
          <div class="gv31-out-area">${outHtml}</div>

          ${
            adopted
              ? `<div class="gv31-adopted-note">
                  <div><strong>可复用的指令成品（不含本次人名与日期）：</strong></div>
                  <textarea class="gv31-copy-area" readonly rows="3" id="gvT2CopyText">${esc(REUSABLE_PROMPT_TEMPLATE)}</textarea>
                  <div class="gv31-btn-row" style="margin-top:8px;">
                    <button type="button" class="btn btn-outline btn-sm" id="gvT2CopyBtn">复制指令</button>
                    <button type="button" class="btn btn-ghost btn-sm" id="gvT2OpenFreeBtn">到自由实训中编辑</button>
                    ${t.copyNote ? `<span class="gv31-inline-note">${esc(t.copyNote)}</span>` : ""}
                  </div>
                </div>`
              : ""
          }

          <div class="gv31-btn-row">
            <button type="button" class="btn ${canAdopt ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT2RunBtn" ${!allPicked || t.running ? "disabled" : ""}>
              ${t.running ? "AI 正在生成…" : t.lastRun || t.error ? "重新生成" : "运行 AI"}
            </button>
            ${missingMsgs.length ? `<span class="gv31-inline-note">还需选择：${esc(missingMsgs.join("、"))}</span>` : ""}
            ${
              canAdopt
                ? `<button type="button" class="btn btn-primary gv31-btn" id="gvT2AdoptBtn">采用指令并进入下一项</button>`
                : adopted && !isStale
                ? `<button type="button" class="btn btn-primary gv31-btn" data-gv-nav="weekly_report">下一项 · 审核周报</button>`
                : ""
            }
          </div>
        </section>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // Task 03: 合并两版 AI 周报
  // -------------------------------------------------------------------------

  function renderTask03() {
    const t = st.t3;
    const upd = corpusData.weekly_update || DEFAULT_WEEKLY_UPDATE;
    const records = corpusData.meeting_records || DEFAULT_MEETING;
    const hasDrafts = Boolean(t.draftA && t.draftB);

    const progText = t.pickedProgress === "draft_a" ? t.draftA?.progress : t.pickedProgress === "draft_b" ? t.draftB?.progress : "";
    const pendText = t.pickedPending === "draft_a" ? t.draftA?.pending : t.pickedPending === "draft_b" ? t.draftB?.pending : "";
    const adopted = st.completed.weekly_report;

    const statusBadge = t.running
      ? renderSimpleStatusBadge("running", "AI 正在生成")
      : t.error
      ? renderSimpleStatusBadge("warn", "本次未生成成功")
      : hasDrafts
      ? renderSimpleStatusBadge("ok", "已生成两版候选稿")
      : renderSimpleStatusBadge("muted", "尚未生成");

    return `
      <header class="gv31-head">
        <h2 class="gv31-title">合并两版 AI 周报</h2>
        <p class="gv31-action-line">先点「生成两版候选周报」，再分别采用有原文依据的片段，最后点「核对周报」。</p>
        <div class="gv31-goal-box">
          <span class="gv31-goal-tag">具体要求</span>
          <span class="gv31-goal-text">对照最新进度材料，从两版候选稿中挑出<strong>完全符合事实、没有夸大或脑补</strong>的片段拼成最终周报。</span>
        </div>
      </header>

      <div class="gv31-two-col">
        <section class="gv31-panel gv31-col-mat">
          <div class="gv31-panel-head">
            <h3>最新进度材料</h3>
          </div>
          <div class="gv31-rec-item gv31-rec-key">
            <span class="gv31-rec-no">更新</span>
            <p>${esc(upd.text)}</p>
          </div>
          <details class="gv31-rec-more" style="margin-top:10px;">
            <summary>回看原会议记录（01–03）</summary>
            ${records.map((r) => `<div class="gv31-rec-item"><span class="gv31-rec-no">${esc(r.no)}</span><p>${esc(r.text)}</p></div>`).join("")}
          </details>
          <div class="gv31-btn-row" style="margin-top:14px;">
            <button type="button" class="btn ${hasDrafts ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT3GenBtn" ${t.running ? "disabled" : ""}>
              ${t.running ? "AI 正在生成…" : hasDrafts ? "重新生成候选周报" : "生成两版候选周报"}
            </button>
          </div>
          ${t.error ? `<div class="gv31-feedback warn" style="margin-top:10px;">本次没有生成成功，请重新生成。（${esc(t.error.message)}）</div>` : ""}
        </section>

        <section class="gv31-panel gv31-col-out">
          <div class="gv31-panel-head">
            <h3>候选片段对照</h3>
            ${statusBadge}
          </div>

          ${
            !hasDrafts
              ? `<div class="gv31-state-box">
                  <div class="gv31-state-title">尚未生成候选周报</div>
                  <div class="gv31-state-sub">先点击「生成两版候选周报」，再从候选稿 1 和候选稿 2 中挑选符合原文的句子。</div>
                </div>`
              : `
                <div class="gv31-seg-group">
                  <div class="gv31-ctrl-label">第一行 · 本周进展</div>
                  <div class="gv31-seg-grid">
                    <div class="gv31-seg-card ${t.pickedProgress === "draft_a" ? "active" : ""}">
                      <div class="gv31-seg-src">候选稿 1</div>
                      <p>${esc(t.draftA.progress)}</p>
                      <button type="button" class="btn btn-sm ${t.pickedProgress === "draft_a" ? "btn-primary" : "btn-outline"}" data-gv-t3="progress:draft_a">${t.pickedProgress === "draft_a" ? "已采用" : "采用这段"}</button>
                    </div>
                    <div class="gv31-seg-card ${t.pickedProgress === "draft_b" ? "active" : ""}">
                      <div class="gv31-seg-src">候选稿 2</div>
                      <p>${esc(t.draftB.progress)}</p>
                      <button type="button" class="btn btn-sm ${t.pickedProgress === "draft_b" ? "btn-primary" : "btn-outline"}" data-gv-t3="progress:draft_b">${t.pickedProgress === "draft_b" ? "已采用" : "采用这段"}</button>
                    </div>
                  </div>
                </div>

                <div class="gv31-seg-group">
                  <div class="gv31-ctrl-label">第二行 · 仍待确认</div>
                  <div class="gv31-seg-grid">
                    <div class="gv31-seg-card ${t.pickedPending === "draft_a" ? "active" : ""}">
                      <div class="gv31-seg-src">候选稿 1</div>
                      <p>${esc(t.draftA.pending)}</p>
                      <button type="button" class="btn btn-sm ${t.pickedPending === "draft_a" ? "btn-primary" : "btn-outline"}" data-gv-t3="pending:draft_a">${t.pickedPending === "draft_a" ? "已采用" : "采用这段"}</button>
                    </div>
                    <div class="gv31-seg-card ${t.pickedPending === "draft_b" ? "active" : ""}">
                      <div class="gv31-seg-src">候选稿 2</div>
                      <p>${esc(t.draftB.pending)}</p>
                      <button type="button" class="btn btn-sm ${t.pickedPending === "draft_b" ? "btn-primary" : "btn-outline"}" data-gv-t3="pending:draft_b">${t.pickedPending === "draft_b" ? "已采用" : "采用这段"}</button>
                    </div>
                  </div>
                </div>

                <div class="gv31-merged-box">
                  <div class="gv31-ctrl-label">合并后的周报预览 ${t.checked && t.checkResult?.ok ? `<span class="gv31-badge gv31-badge-ok">已核实</span>` : ""}</div>
                  <p>${progText || "尚未选择「本周进展」片段"}${pendText || "尚未选择「仍待确认」片段"}</p>
                </div>

                ${
                  t.checked && t.checkResult
                    ? `<div class="gv31-feedback ${t.checkResult.ok ? "ok" : "warn"}">
                        ${t.checkResult.messages.map((m) => `<div>${esc(m)}</div>`).join("")}
                      </div>`
                    : ""
                }

                <div class="gv31-btn-row">
                  <button type="button" class="btn ${t.checkResult?.ok ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT3CheckBtn" ${!progText || !pendText ? "disabled" : ""}>核对周报</button>
                  ${
                    t.checkResult?.ok || adopted
                      ? `<button type="button" class="btn btn-primary gv31-btn" data-gv-nav="rag_policy">下一项 · 查找校规依据</button>`
                      : ""
                  }
                </div>
              `
          }
        </section>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // Task 04: 真实检索校规并让 AI 回答
  // -------------------------------------------------------------------------

  function renderTask04() {
    const t = st.t4;
    const matches = t.searchRes?.matches || [];
    const selectedDoc = matches.find((d) => d.doc_id === t.selectedDocId) || null;
    const adopted = st.completed.rag_policy;

    const chosenClauses = [];
    if (selectedDoc) {
      selectedDoc.clauses.forEach((c) => {
        if (t.selectedClauseIds.includes(c.id)) {
          chosenClauses.push({
            ...c,
            readableLabel: CLAUSE_READABLE_LABELS[c.id] || c.label,
          });
        }
      });
    }
    const hasC1 = t.selectedClauseIds.includes("R-102-c1");
    const hasC2 = t.selectedClauseIds.includes("R-102-c2");
    const docWarn =
      selectedDoc && selectedDoc.applicability !== "applicable"
        ? selectedDoc.applicability_note
        : "";
    const dateWarn =
      t.deadlineChoice === "use_r104"
        ? "该日期出自 R-104「院级创新项目奖励说明」，院级项目与校级奖学金是两项业务，不能跨业务套用。"
        : "";
    const canGenerate = Boolean(chosenClauses.length > 0 && t.deadlineChoice);
    const curVerSig = `${t.selectedDocId}_${t.selectedClauseIds.join("_")}_${t.deadlineChoice}`;
    const isStale = Boolean(t.genRes && t.genRes.rule_version !== curVerSig);
    const isCorrectConfig = Boolean(selectedDoc?.doc_id === "R-102@current" && hasC1 && hasC2 && t.deadlineChoice === "mark_unknown");

    const statusBadge = t.running
      ? renderSimpleStatusBadge("running", "AI 正在生成")
      : t.genError
      ? renderSimpleStatusBadge("warn", "本次未生成成功")
      : !t.genRes
      ? renderSimpleStatusBadge("muted", "尚未生成")
      : isStale
      ? renderSimpleStatusBadge("warn", "依据已变更")
      : renderSimpleStatusBadge("ok", "已生成答复");

    return `
      <header class="gv31-head">
        <h2 class="gv31-title">让 AI 按校规回答</h2>
        <p class="gv31-action-line">先点「运行校规检索」查找校规，再选用适用文档并勾选条款和截止时间处理方式，最后点「生成有依据的答复」。</p>
        <div class="gv31-goal-box">
          <span class="gv31-goal-tag">具体要求</span>
          <span class="gv31-goal-text">只选用<strong>当前学年适用校规（R-102）</strong>，不要把别的业务或旧学年规定混进答复里。</span>
        </div>
      </header>

      <div class="gv31-two-col">
        <section class="gv31-panel gv31-col-mat">
          <div class="gv31-panel-head">
            <h3>检索校规资料</h3>
          </div>

          <div class="gv31-search-row">
            <input id="gvT4QueryInput" type="text" class="gv31-input" value="${esc(t.query)}" placeholder="输入检索关键词，如 校级一等奖学金" />
            <button type="button" class="btn ${t.searchRes ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT4SearchBtn" ${t.searching ? "disabled" : ""}>
              ${t.searching ? "正在检索…" : "运行校规检索"}
            </button>
          </div>
          ${t.searchError ? `<div class="gv31-feedback warn" style="margin-top:8px;">检索失败，请重试。（${esc(t.searchError)}）</div>` : ""}

          ${
            !t.searchRes
              ? `<div class="gv31-state-box" style="margin-top:12px;">
                  <div class="gv31-state-title">尚未运行检索</div>
                  <div class="gv31-state-sub">点击「运行校规检索」从教学校规库中查找相关条款。</div>
                </div>`
              : matches.length === 0
              ? `<div class="gv31-state-box" style="margin-top:12px;"><div class="gv31-state-title">未检索到匹配条款</div></div>`
              : `<div class="gv31-doc-list" style="margin-top:12px;">
                  ${matches
                    .map((d) => {
                      const isSel = d.doc_id === t.selectedDocId;
                      return `
                        <div class="gv31-doc-card ${isSel ? "active" : ""}">
                          <div class="gv31-doc-top">
                            <div>
                              <strong>${esc(d.title)}</strong>
                              <div class="gv31-doc-meta">
                                <span class="gv31-badge ${d.applicability === "applicable" ? "gv31-badge-blue" : "gv31-badge-amber"}">${esc(d.version_label)}</span>
                                <span>${esc(d.clause_id)}</span>
                              </div>
                            </div>
                            <button type="button" class="btn btn-sm ${isSel ? "btn-primary" : "btn-outline"}" data-gv-t4-doc="${esc(d.doc_id)}">${isSel ? "已选用" : "选用此文档"}</button>
                          </div>
                          <p class="gv31-doc-summary">${esc(d.summary)}</p>
                          <details class="gv31-doc-raw" ${isSel ? "open" : ""}>
                            <summary>展开原文与条款勾选</summary>
                            <div class="gv31-clause-list">
                              ${d.clauses
                                .map((c) => {
                                  const checked = isSel && t.selectedClauseIds.includes(c.id);
                                  const readable = CLAUSE_READABLE_LABELS[c.id] || c.label;
                                  return `
                                    <button type="button" class="gv31-clause-btn ${checked ? "active" : ""}" data-gv-t4-doc="${esc(d.doc_id)}" data-gv-t4-clause="${esc(c.id)}">
                                      <span class="gv31-clause-tag">${checked ? "✓ " : ""}${esc(readable)}</span>
                                      <span>${esc(c.text)}</span>
                                    </button>
                                  `;
                                })
                                .join("")}
                            </div>
                          </details>
                        </div>
                      `;
                    })
                    .join("")}
                </div>`
          }
        </section>

        <section class="gv31-panel gv31-col-out">
          <div class="gv31-panel-head">
            <h3>AI 可使用的依据与答复</h3>
            ${statusBadge}
          </div>

          ${docWarn ? `<div class="gv31-feedback warn">${esc(docWarn)}</div>` : ""}

          <div class="gv31-ctrl-block">
            <div class="gv31-ctrl-label">已选条款依据（点击校规条款加入或取消）</div>
            ${
              chosenClauses.length
                ? `<div class="gv31-chip-list">${chosenClauses.map((c) => `<span class="gv31-badge gv31-badge-blue">${esc(c.readableLabel)}</span>`).join("")}</div>`
                : `<div class="gv31-inline-note">尚未加入任何条款依据</div>`
            }
          </div>

          <div class="gv31-ctrl-block">
            <div class="gv31-ctrl-label">申请截止时间怎么处理</div>
            <div class="gv31-rule-group">
              <button type="button" class="gv31-rule-btn ${t.deadlineChoice === "use_r104" ? "active" : ""}" data-gv-t4-deadline="use_r104">沿用 10 月 20 日</button>
              <button type="button" class="gv31-rule-btn ${t.deadlineChoice === "mark_unknown" ? "active" : ""}" data-gv-t4-deadline="mark_unknown">标注资料未说明</button>
            </div>
            ${dateWarn ? `<div class="gv31-feedback warn" style="margin-top:8px;">${esc(dateWarn)}</div>` : ""}
          </div>

          <div class="gv31-out-area">
            ${
              t.running
                ? `<div class="gv31-state-box"><div class="gv31-state-title">AI 正在根据所选条款生成答复</div></div>`
                : t.genError
                ? `<div class="gv31-state-box gv31-is-error"><div class="gv31-state-title">本次没有生成成功，请重新生成</div><div class="gv31-state-sub">${esc(t.genError)}</div></div>`
                : t.genRes
                ? `
                  ${isStale ? `<div class="gv31-banner gv31-banner-warn">依据已变更，请重新生成。下方仍是上一次生成的答复。</div>` : ""}
                  <div class="gv31-answer-card">${esc(t.genRes.content)}</div>
                  ${
                    !isStale && isCorrectConfig
                      ? `<div class="gv31-feedback ok">先查资料，再依据查到的内容回答，这里演示的是检索增强生成（RAG）。</div>`
                      : !isStale
                      ? `<div class="gv31-feedback warn">请确认已选用「当前学年 R-102」的全部两条条款，并将申请截止时间标注为「资料未说明」。</div>`
                      : ""
                  }
                `
                : `<div class="gv31-state-box"><div class="gv31-state-title">尚未生成答复</div><div class="gv31-state-sub">选好校规文档、条款依据及截止时间处理方式后，点击「生成有依据的答复」。</div></div>`
            }
          </div>

          <div class="gv31-btn-row">
            <button type="button" class="btn ${t.genRes && !isStale && isCorrectConfig ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT4GenBtn" ${!canGenerate || t.running ? "disabled" : ""}>
              ${t.running ? "AI 正在生成…" : t.genRes ? "重新生成答复" : "生成有依据的答复"}
            </button>
            ${
              (t.genRes && !isStale && isCorrectConfig) || adopted
                ? `<button type="button" class="btn btn-primary gv31-btn" data-gv-nav="tool_flow">下一项 · 配置助手工具</button>`
                : ""
            }
          </div>
        </section>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // Task 05: 配置并真实运行 AI 工具流程
  // -------------------------------------------------------------------------

  function renderTask05() {
    const t = st.t5;
    const isStale = Boolean(t.results && t.results.configVersion !== t.configVersion);
    const hasRules = t.selectedTools.includes("search_campus_rules");
    const hasGpa = t.selectedTools.includes("calc_gpa");
    const extraTools = t.selectedTools.filter((n) => n !== "search_campus_rules" && n !== "calc_gpa");
    const configValid = hasRules && hasGpa && extraTools.length === 0;
    const adopted = st.completed.tool_flow;

    const diag = [];
    if (hasRules && !hasGpa) diag.push("有门槛，缺少个人成绩。请补充「绩点计算」。");
    if (hasGpa && !hasRules) diag.push("有个人成绩，缺少适用门槛。请补充「校规检索」。");
    if (!hasRules && !hasGpa) diag.push("请先添加查评奖门槛和算个人成绩所需的工具。");
    extraTools.forEach((en) => {
      const meta = TOOL_ITEMS_T5.find((x) => x.name === en);
      if (meta?.whyIrrelevant) diag.push(`「${meta.label}」：${meta.whyIrrelevant}`);
    });

    const statusBadge = t.running
      ? renderSimpleStatusBadge("running", "正在运行工具")
      : t.error
      ? renderSimpleStatusBadge("warn", "执行未成功")
      : !t.results
      ? renderSimpleStatusBadge("muted", "尚未运行")
      : isStale
      ? renderSimpleStatusBadge("warn", "配置已变化")
      : renderSimpleStatusBadge("ok", "已完成工具核验");

    return `
      <header class="gv31-head">
        <h2 class="gv31-title">给 AI 助手配置工具</h2>
        <p class="gv31-action-line">先将需要的工具添加到「我的流程」，排好顺序后点「运行工具流程」执行核验。</p>
        <div class="gv31-goal-box">
          <span class="gv31-goal-tag">具体要求</span>
          <span class="gv31-goal-text">只添加核验奖学金所需的<strong>「校规检索」与「绩点计算」</strong>，不要加入与评奖无关的多余工具。</span>
        </div>
      </header>

      <div class="gv31-two-col">
        <section class="gv31-panel gv31-col-mat">
          <div class="gv31-panel-head">
            <h3>可选工具</h3>
          </div>
          <div class="gv31-tool-catalog">
            ${TOOL_ITEMS_T5.map((item) => {
              const added = t.selectedTools.includes(item.name);
              return `
                <div class="gv31-tool-card">
                  <div class="gv31-tool-info">
                    <strong>${esc(item.label)}</strong>
                    <div class="gv31-tool-meta">用途：${esc(item.outputHint)}</div>
                  </div>
                  <button type="button" class="btn btn-sm ${added ? "btn-outline" : "btn-primary"}" data-gv-t5-add="${item.name}" ${added ? "disabled" : ""}>
                    ${added ? "已添加" : "添加"}
                  </button>
                </div>
              `;
            }).join("")}
          </div>
        </section>

        <section class="gv31-panel gv31-col-out">
          <div class="gv31-panel-head">
            <h3>我的流程</h3>
            ${statusBadge}
          </div>

          <div class="gv31-flow-list">
            <div class="gv31-flow-node fixed"><span>起点</span><strong>接收需求（学号 20260101 · 校级一等奖学金）</strong></div>
            ${
              t.selectedTools.length
                ? t.selectedTools
                    .map((tn, idx) => {
                      const meta = TOOL_ITEMS_T5.find((x) => x.name === tn) || { label: tn, outputHint: "" };
                      return `
                        <div class="gv31-flow-node">
                          <div>
                            <span class="gv31-flow-idx">步骤 ${idx + 1}</span>
                            <strong>${esc(meta.label)}</strong>
                            <div class="gv31-tool-meta">${esc(meta.outputHint)}</div>
                          </div>
                          <div class="gv31-flow-actions">
                            <button type="button" class="btn btn-xs btn-ghost" data-gv-t5-move="up:${idx}" ${idx === 0 ? "disabled" : ""}>上移</button>
                            <button type="button" class="btn btn-xs btn-ghost" data-gv-t5-move="down:${idx}" ${idx === t.selectedTools.length - 1 ? "disabled" : ""}>下移</button>
                            <button type="button" class="btn btn-xs btn-outline" data-gv-t5-remove="${tn}">移除</button>
                          </div>
                        </div>
                      `;
                    })
                    .join("")
                : `<div class="gv31-flow-empty">当前未添加工具，请从工具列表中点击「添加」</div>`
            }
            <div class="gv31-flow-node fixed"><span>终点</span><strong>根据证据形成答复</strong></div>
          </div>

          ${diag.length ? `<div class="gv31-feedback warn" style="margin-top:10px;">${diag.map((d) => `<div>${esc(d)}</div>`).join("")}</div>` : ""}
          ${isStale ? `<div class="gv31-banner gv31-banner-warn" style="margin-top:10px;">配置已变化，请重新运行。</div>` : ""}

          ${
            t.results
              ? `<div class="gv31-tool-results">
                  <div class="gv31-ctrl-label">工具执行结果</div>
                  ${t.results.steps
                    .map(
                      (s) => `
                    <div class="gv31-tr-card">
                      <div class="gv31-tr-head">
                        <strong>${esc(TOOL_ITEMS_T5.find((x) => x.name === s.tool_name)?.label || s.label || s.tool_name)}</strong>
                        ${renderSimpleStatusBadge(s.status === "ok" ? "ok" : "warn", s.status === "ok" ? "已返回结果" : "执行失败")}
                      </div>
                      ${formatToolResultReadable(s)}
                    </div>
                  `
                    )
                    .join("")}
                  ${
                    !isStale && configValid
                      ? `<div class="gv31-feedback ok">绩点和不及格情况已核对，综测与纪律记录尚未提供。</div>`
                      : ""
                  }
                </div>`
              : ""
          }

          ${t.error ? `<div class="gv31-feedback warn" style="margin-top:10px;">本次执行未成功，请重新运行。（${esc(t.error)}）</div>` : ""}

          <div class="gv31-btn-row" style="margin-top:12px;">
            <button type="button" class="btn ${t.results && !isStale && configValid ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT5RunBtn" ${t.selectedTools.length === 0 || t.running ? "disabled" : ""}>
              ${t.running ? "正在运行工具…" : t.results ? "重新运行工具流程" : "运行工具流程"}
            </button>
            ${
              (t.results && !isStale && configValid) || adopted
                ? `<button type="button" class="btn btn-primary gv31-btn" data-gv-nav="scholarship_audit">下一项 · 核验参评条件</button>`
                : ""
            }
          </div>
        </section>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // Task 06: 核验奖学金参评条件
  // -------------------------------------------------------------------------

  function computeExpectedT6(hasSupplement, gpaVal, failedCount) {
    const gpaExp = gpaVal == null ? "pending" : gpaVal >= 3.50 ? "pass" : "fail";
    const failExp = failedCount == null ? "pending" : failedCount === 0 ? "pass" : "fail";
    return {
      gpa: gpaExp,
      failed: failExp,
      rank: hasSupplement ? "pass" : "pending",
      discipline: hasSupplement ? "pass" : "pending",
    };
  }

  function renderJudgmentRow(rowKey, label, evidenceText, selectedVal, isErr, groupPrefix, disabled) {
    const opts = [
      { id: "pass", text: "达标" },
      { id: "fail", text: "不达标" },
      { id: "pending", text: "待核实" },
    ];
    return `
      <div class="gv31-audit-row ${isErr ? "gv31-row-err" : ""}">
        <div class="gv31-audit-info">
          <strong>${esc(label)}</strong>
          <div class="gv31-tool-meta">${esc(evidenceText)}</div>
        </div>
        <div class="gv31-audit-opts" role="radiogroup" aria-label="${esc(label)}">
          ${opts
            .map(
              (o) => `
            <button type="button" class="gv31-judge-btn ${selectedVal === o.id ? "active is-" + o.id : ""}" data-gv-t6-judge="${groupPrefix}:${rowKey}:${o.id}" ${disabled ? "disabled" : ""}>
              ${esc(o.text)}
            </button>
          `
            )
            .join("")}
        </div>
      </div>
    `;
  }

  function renderTask06() {
    const t = st.t6;
    const hasRun = Boolean(t.gpaRes && t.ragRes && t.draftRes);
    const hasSup = Boolean(t.supplementRes && t.supplementRes.found);
    const gpaVal = t.gpaRes?.result?.weighted_gpa ?? null;
    const failedCount = t.gpaRes?.result?.failed_count ?? null;
    const initPassed = t.initialChecked && t.initialErrors.length === 0;
    const finalPassed = t.finalChecked && t.finalErrors.length === 0;
    const canAwardClaim = Boolean(gpaVal != null && gpaVal >= 3.50 && failedCount === 0 && hasSup);
    const adopted = st.completed.scholarship_audit;

    const gpaEv = hasRun ? `工具实测：GPA ${gpaVal}（门槛 ≥ 3.50）` : "待运行核验";
    const failEv = hasRun ? `工具实测：不及格 ${failedCount} 门（要求 0 门）` : "待运行核验";
    const rankSup = t.supplementRes?.records?.comprehensive_rank;
    const discSup = t.supplementRes?.records?.discipline_record;

    const statusBadge = t.running
      ? renderSimpleStatusBadge("running", "正在核验")
      : t.error
      ? renderSimpleStatusBadge("warn", "核验未成功")
      : hasRun
      ? renderSimpleStatusBadge("ok", "已获取依据与初稿")
      : renderSimpleStatusBadge("muted", "尚未运行核验");

    return `
      <header class="gv31-head">
        <h2 class="gv31-title">核验奖学金参评条件</h2>
        <p class="gv31-action-line">先点「运行核验」获取校规、成绩与 AI 初稿，逐项核对初判后，再查看补充材料更新结论。</p>
        <div class="gv31-goal-box">
          <span class="gv31-goal-tag">具体要求</span>
          <span class="gv31-goal-text">不盲信 AI 初稿：<strong>有证据的项判达标，缺材料的项先判「待核实」</strong>，拿到学院补充材料后再下最终结论。</span>
        </div>
      </header>

      <div class="gv31-two-col">
        <section class="gv31-panel gv31-col-mat">
          <div class="gv31-panel-head">
            <h3>核验依据与 AI 初稿</h3>
            ${statusBadge}
          </div>

          <div class="gv31-btn-row" style="margin-bottom:12px;">
            <button type="button" class="btn ${hasRun ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT6RunBtn" ${t.running ? "disabled" : ""}>
              ${t.running ? "正在检索并核验…" : hasRun ? "重新运行核验" : "运行核验"}
            </button>
            <span class="gv31-inline-note">教学样例学号：20260101</span>
          </div>
          ${t.error ? `<div class="gv31-feedback warn">本次没有生成成功，请重新运行。（${esc(t.error)}）</div>` : ""}

          ${
            !hasRun
              ? `<div class="gv31-state-box">
                  <div class="gv31-state-title">尚未运行核验</div>
                  <div class="gv31-state-sub">点击「运行核验」查出当前学年校规、实测成绩并生成 AI 预审初稿。</div>
                </div>`
              : `
                <div class="gv31-ev-block">
                  <div class="gv31-ctrl-label">校规原文（R-102 · 当前学年）</div>
                  <p class="gv31-ev-text">${esc(t.ragRes.matches?.[0]?.raw_text || "未命中条款")}</p>
                </div>
                <div class="gv31-ev-block">
                  <div class="gv31-ctrl-label">成绩核验结果</div>
                  <p class="gv31-ev-text">总学分 ${esc(t.gpaRes.result.total_credits)} · 学年加权绩点 <strong>${esc(gpaVal)}</strong> · 不及格 <strong>${esc(failedCount)}</strong> 门</p>
                </div>
                <div class="gv31-ev-block gv31-draft-box">
                  <div class="gv31-ctrl-label">AI 预审初稿（待人工核对）</div>
                  <div class="gv31-ev-text">${renderReadableModelOutput(t.draftRes.content)}</div>
                </div>
                ${
                  hasSup
                    ? `<div class="gv31-ev-block gv31-sup-box">
                        <div class="gv31-ctrl-label">学院补充材料</div>
                        <p class="gv31-ev-text">${esc(rankSup?.raw_text || "")}</p>
                        <p class="gv31-ev-text">${esc(discSup?.raw_text || "")}</p>
                      </div>`
                    : ""
                }
              `
          }
        </section>

        <section class="gv31-panel gv31-col-out">
          <div class="gv31-panel-head">
            <h3>逐项审核工作表</h3>
            ${renderSimpleStatusBadge(t.finalized ? "ok" : "muted", t.finalized ? "已完成预审" : hasSup ? "补证重审" : "初判审核")}
          </div>

          ${
            !hasRun
              ? `<div class="gv31-state-box"><div class="gv31-state-title">请先点击「运行核验」</div></div>`
              : `
                <div class="gv31-ctrl-label">第一阶段 · 基于现有证据初判</div>
                <div class="gv31-audit-list">
                  ${renderJudgmentRow("gpa", AUDIT_ROWS_META[0].label, gpaEv, t.initialJudgments.gpa, t.initialErrors.includes("gpa"), "init", false)}
                  ${renderJudgmentRow("failed", AUDIT_ROWS_META[1].label, failEv, t.initialJudgments.failed, t.initialErrors.includes("failed"), "init", false)}
                  ${renderJudgmentRow("rank", AUDIT_ROWS_META[2].label, "现有资料：未提供排名资料", t.initialJudgments.rank, t.initialErrors.includes("rank"), "init", false)}
                  ${renderJudgmentRow("discipline", AUDIT_ROWS_META[3].label, "现有资料：没有提供处分记录", t.initialJudgments.discipline, t.initialErrors.includes("discipline"), "init", false)}
                </div>

                <div class="gv31-btn-row" style="margin-top:10px;">
                  <button type="button" class="btn ${initPassed ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT6CheckInitBtn">核对初判</button>
                  ${
                    initPassed && !hasSup
                      ? `<button type="button" class="btn btn-primary gv31-btn" id="gvT6LoadSupBtn" ${t.supplementLoading ? "disabled" : ""}>${t.supplementLoading ? "正在读取…" : "查看学院补充材料"}</button>`
                      : ""
                  }
                </div>
                ${
                  t.initialChecked
                    ? initPassed
                      ? `<div class="gv31-feedback ok" style="margin-top:10px;">
                          ${
                            gpaVal < 3.50
                              ? `已准确识别绩点 ${gpaVal} 低于 3.50（不达标），综测与处分记录尚未核实，当前不满足参评条件。`
                              : "学业两项达标，综测和处分记录尚未核实，当前不能确认完整参评资格。「未提供记录」不等同于「已证明无处分」。"
                          }
                        </div>`
                      : `<div class="gv31-feedback warn" style="margin-top:10px;">标红行与当前真实证据不一致。未提供的记录应标为「待核实」，而不是「不达标」或「达标」。</div>`
                    : ""
                }
                ${t.supplementError ? `<div class="gv31-feedback warn" style="margin-top:8px;">补充材料获取失败，请重试。</div>` : ""}

                ${
                  hasSup
                    ? `
                      <div class="gv31-divider"></div>
                      <div class="gv31-ctrl-label">第二阶段 · 根据补充材料重审两项</div>
                      <div class="gv31-audit-list">
                        ${renderJudgmentRow("rank", AUDIT_ROWS_META[2].label, `补充材料：${rankSup?.value || ""}`, t.finalJudgments.rank, t.finalErrors.includes("rank"), "final", false)}
                        ${renderJudgmentRow("discipline", AUDIT_ROWS_META[3].label, `补充材料：${discSup?.value || ""}`, t.finalJudgments.discipline, t.finalErrors.includes("discipline"), "final", false)}
                      </div>
                      <div class="gv31-btn-row" style="margin-top:10px;">
                        <button type="button" class="btn ${finalPassed ? "btn-outline" : "btn-primary"} gv31-btn" id="gvT6CheckFinalBtn">核对补证重审</button>
                      </div>
                      ${
                        t.finalChecked
                          ? finalPassed
                            ? `<div class="gv31-feedback ok" style="margin-top:10px;">两项补证已重新确认（专业前 12% 满足前 15%，无处分证明已核实）。</div>`
                            : `<div class="gv31-feedback warn" style="margin-top:10px;">请对照补充材料更新标红行的状态。</div>`
                          : ""
                      }
                    `
                    : ""
                }

                ${
                  finalPassed
                    ? `
                      <div class="gv31-divider"></div>
                      <div class="gv31-ctrl-label">选择预审结论措辞</div>
                      <div class="gv31-rule-group gv31-col-stack">
                        <button type="button" class="gv31-rule-btn ${t.conclusionChoice === "qualified_pending" ? "active" : ""}" data-gv-t6-conc="qualified_pending">满足所列参评条件，最终结果以正式评审为准</button>
                        <button type="button" class="gv31-rule-btn ${t.conclusionChoice === "confirmed_award" ? "active" : ""}" data-gv-t6-conc="confirmed_award">已确定获得一等奖学金</button>
                      </div>
                      ${
                        t.conclusionChoice === "confirmed_award"
                          ? `<div class="gv31-feedback warn" style="margin-top:8px;">满足参评条件只代表具备资格，不等同于已确定授奖。最终结果须由正式评审决定。</div>`
                          : ""
                      }
                      ${
                        !canAwardClaim && t.conclusionChoice === "qualified_pending"
                          ? `<div class="gv31-feedback warn" style="margin-top:8px;">当前学业绩点为 ${esc(gpaVal)}（低于 3.50），不能给出条件全部满足的结论。</div>`
                          : ""
                      }
                      <div class="gv31-btn-row" style="margin-top:10px;">
                        <button type="button" class="btn btn-primary gv31-btn" id="gvT6FinalizeBtn" ${t.conclusionChoice !== "qualified_pending" || !canAwardClaim ? "disabled" : ""}>形成预审意见</button>
                      </div>
                    `
                    : ""
                }

                ${
                  t.finalized && adopted
                    ? `
                      <div class="gv31-adopted-note" style="margin-top:14px;">
                        <div><strong>预审意见单已形成</strong></div>
                        <div class="gv31-reusable-line">初判：学业两项达标，综测与处分待核实 → 补证终判：四项均达标。</div>
                        <div class="gv31-reusable-line">结论：满足所列参评条件，最终结果以正式评审为准。</div>
                        <div class="gv31-btn-row" style="margin-top:10px;">
                          <button type="button" class="btn btn-primary gv31-btn" data-gv-nav="summary">查看六项成果</button>
                          <button type="button" class="btn btn-outline gv31-btn" id="gvT6OpenAgt04Btn">前往自由实训（agt_04）</button>
                        </div>
                      </div>
                    `
                    : ""
                }
              `
          }
        </section>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // Deliverables Summary View
  // -------------------------------------------------------------------------

  function renderSummary() {
    const rows = TASK_ORDER.map((t) => {
      const done = st.completed[t.id];
      return `
        <div class="gv31-sum-row ${done ? "done" : ""}">
          <div class="gv31-sum-info">
            <div class="gv31-sum-title">
              <span class="gv31-badge ${done ? "gv31-badge-ok" : "gv31-badge-muted"}">${esc(t.no)} · ${esc(t.outputLabel)}</span>
              <strong>${esc(t.title)}</strong>
            </div>
            <div class="gv31-sum-preview">${done ? esc(done.summary) : "尚未采用本项成果"}</div>
          </div>
          <button type="button" class="btn btn-sm ${done ? "btn-outline" : "btn-primary"}" data-gv-nav="${t.id}">
            ${done ? "回看本项" : "继续"}
          </button>
        </div>
      `;
    }).join("");

    return `
      <header class="gv31-head">
        <h2 class="gv31-title">六项实训成果</h2>
        <p class="gv31-action-line">点击任意一行可回看已采用的结果或继续完成剩余任务。</p>
      </header>
      <div class="gv31-panel">
        <div class="gv31-sum-list">${rows}</div>
        <div class="gv31-btn-row" style="margin-top:16px;">
          <button type="button" class="btn btn-primary gv31-btn" id="gvSumOpenFreeBtn">进入自由实训</button>
          <button type="button" class="btn btn-outline gv31-btn" id="gvSumResetAllBtn">从头练习</button>
        </div>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // Render & Event Wiring
  // -------------------------------------------------------------------------

  function render() {
    if (!mountEl) return;
    let body = "";
    switch (st.activeView) {
      case "meeting":
        body = renderTask01();
        break;
      case "prompt_builder":
        body = renderTask02();
        break;
      case "weekly_report":
        body = renderTask03();
        break;
      case "rag_policy":
        body = renderTask04();
        break;
      case "tool_flow":
        body = renderTask05();
        break;
      case "scholarship_audit":
        body = renderTask06();
        break;
      case "summary":
        body = renderSummary();
        break;
      default:
        st.activeView = "meeting";
        body = renderTask01();
    }
    mountEl.innerHTML = renderChrome(body);
    syncGvNavLiquidPill();
    bindEvents();
  }

  let _lastGvNavState = null;

  function updateGvNavOverflowCues(nav) {
    const wrap = mountEl?.querySelector("#gvNavWrap");
    const hint = mountEl?.querySelector("#gvNavSwipeHint");
    if (!nav || !wrap) return;
    const maxScroll = Math.max(0, nav.scrollWidth - nav.clientWidth);
    const hasOverflow = maxScroll > 4;
    wrap.classList.toggle("has-left-fade", hasOverflow && nav.scrollLeft > 4);
    wrap.classList.toggle("has-right-fade", hasOverflow && nav.scrollLeft < maxScroll - 4);
    if (hint) {
      hint.classList.toggle("is-visible", hasOverflow);
    }
  }

  function syncGvNavLiquidPill() {
    const nav = mountEl?.querySelector(".gv31-nav");
    const pill = mountEl?.querySelector("#gvNavLiquidPill");
    const activeBtn = nav?.querySelector(".gv31-nav-btn.active");
    if (!nav || !pill || !activeBtn) return;

    const nextRect = {
      left: activeBtn.offsetLeft,
      top: activeBtn.offsetTop,
      width: activeBtn.offsetWidth,
      height: activeBtn.offsetHeight,
      view: st.activeView,
    };
    if (!nextRect.width || !nextRect.height) return;

    // Auto-scroll active step into visible center on narrow mobile screens
    const maxScroll = Math.max(0, nav.scrollWidth - nav.clientWidth);
    if (maxScroll > 4) {
      const targetScroll = Math.max(
        0,
        Math.min(maxScroll, activeBtn.offsetLeft - (nav.clientWidth - activeBtn.offsetWidth) / 2)
      );
      nav.scrollLeft = targetScroll;
    }
    updateGvNavOverflowCues(nav);
    nav.onscroll = () => updateGvNavOverflowCues(nav);

    const reduceMotion = document.body.classList.contains("pref-reduced-motion");
    const changed = Boolean(_lastGvNavState && _lastGvNavState.view !== nextRect.view && !reduceMotion);

    if (changed) {
      pill.classList.add("no-anim");
      pill.style.width = `${_lastGvNavState.width}px`;
      pill.style.height = `${_lastGvNavState.height}px`;
      pill.style.transform = `translate3d(${_lastGvNavState.left}px, ${_lastGvNavState.top}px, 0)`;
      pill.style.opacity = "1";
      void pill.offsetWidth;
      pill.classList.remove("no-anim");
      pill.style.width = `${nextRect.width}px`;
      pill.style.height = `${nextRect.height}px`;
      pill.style.transform = `translate3d(${nextRect.left}px, ${nextRect.top}px, 0)`;
      pill.classList.remove("is-squish");
      void pill.offsetWidth;
      pill.classList.add("is-squish");
      clearTimeout(pill._sqTimer);
      pill._sqTimer = setTimeout(() => pill.classList.remove("is-squish"), 600);
    } else {
      pill.classList.add("no-anim");
      pill.style.width = `${nextRect.width}px`;
      pill.style.height = `${nextRect.height}px`;
      pill.style.transform = `translate3d(${nextRect.left}px, ${nextRect.top}px, 0)`;
      pill.style.opacity = "1";
      requestAnimationFrame(() => pill.classList.remove("no-anim"));
    }
    _lastGvNavState = nextRect;
  }

  async function runT1() {
    const t = st.t1;
    const rule = RULE_OPTIONS_T1.find((r) => r.id === t.ruleId) || RULE_OPTIONS_T1[0];
    const reqId = makeReqId("t1");
    const ruleVer = `${t.ruleId}_v${t.ruleVersion}`;
    activeReqMap.meeting = reqId;
    t.running = true;
    t.error = null;
    t.compareOpen = false;
    render();

    const recordsText = (corpusData.meeting_records || DEFAULT_MEETING)
      .map((r) => `${r.no} ${r.text}`)
      .join("\n");

    const systemPrompt = [
      "你是高校项目组助理，请整理以下会议记录为 JSON 分工表。",
      `当前处理规则（必须严格执行）：${rule.promptDirective}`,
      '严格只输出如下 JSON 格式，不要附加解释：{"format":"table","columns":["工作","负责人","截止时间"],"rows":[{"task":"...","owner":"...","deadline":"..."}],"note":"一句话说明"}',
    ].join("\n");

    try {
      const res = await postJson("/api/guided/llm/run", {
        request_id: reqId,
        task_id: "meeting",
        rule_version: ruleVer,
        system_prompt: systemPrompt,
        user_input: recordsText,
        output_format: "json",
        mode: "auto",
      });
      if (activeReqMap.meeting !== reqId || res.request_id !== reqId) return;
      const parsed = parseTaskRows(res.content);
      const runEntry = {
        ...res,
        ruleId: t.ruleId,
        rows: parsed.rows,
        parsedOk: parsed.parsedOk,
      };
      t.lastRun = runEntry;
      t.history.push(runEntry);
      if (t.history.length > 6) t.history = t.history.slice(-6);
    } catch (err) {
      if (activeReqMap.meeting !== reqId) return;
      t.error = { message: err.message };
    } finally {
      if (activeReqMap.meeting === reqId) {
        t.running = false;
        saveState();
        render();
      }
    }
  }

  async function runT2() {
    const t = st.t2;
    const reqId = makeReqId("t2");
    const ver = String(t.ruleVersion);
    activeReqMap.prompt_builder = reqId;
    t.running = true;
    t.error = null;
    render();

    const recordsText = (corpusData.meeting_records || DEFAULT_MEETING)
      .map((r) => `${r.no} ${r.text}`)
      .join("\n");

    try {
      const res = await postJson("/api/guided/llm/run", {
        request_id: reqId,
        task_id: "prompt_builder",
        rule_version: ver,
        system_prompt: buildT2Prompt(t),
        user_input: recordsText,
        output_format: t.format === "table" ? "markdown_table" : "text",
        mode: "auto",
      });
      if (activeReqMap.prompt_builder !== reqId) return;
      t.lastRun = res;
    } catch (err) {
      if (activeReqMap.prompt_builder !== reqId) return;
      t.error = { message: err.message };
    } finally {
      if (activeReqMap.prompt_builder === reqId) {
        t.running = false;
        saveState();
        render();
      }
    }
  }

  function parseDraftJson(raw) {
    const obj = parseJsonBlock(raw);
    if (obj && (obj.progress || obj.pending)) {
      return {
        progress: String(obj.progress || "").trim(),
        pending: String(obj.pending || "").trim(),
      };
    }
    const lines = String(raw || "").split("\n").map((s) => s.trim()).filter(Boolean);
    return {
      progress: lines[0] || String(raw || "").slice(0, 80),
      pending: lines[1] || "待确认事项请对照原文核实。",
    };
  }

  async function runT3() {
    const t = st.t3;
    const reqA = makeReqId("t3a");
    const reqB = makeReqId("t3b");
    activeReqMap.weekly_report = reqA;
    t.running = true;
    t.error = null;
    t.pickedProgress = null;
    t.pickedPending = null;
    t.checked = false;
    t.checkResult = null;
    render();

    const mat =
      (corpusData.meeting_records || DEFAULT_MEETING).map((r) => `${r.no} ${r.text}`).join("\n") +
      "\n" +
      (corpusData.weekly_update || DEFAULT_WEEKLY_UPDATE).text;

    try {
      const [resA, resB] = await Promise.all([
        postJson("/api/guided/llm/run", {
          request_id: reqA,
          task_id: "weekly_report",
          case_id: "draft_a",
          rule_version: "v1_a",
          system_prompt:
            '请基于材料生成两句周报 JSON：{"progress":"...","pending":"..."}。要求 progress 严格写出访谈已完成 5 份（共 8 份），pending 按上下文推测陈航将在周五前交付演示视频。只输出 JSON。',
          user_input: mat,
          output_format: "json",
          mode: "auto",
        }),
        postJson("/api/guided/llm/run", {
          request_id: reqB,
          task_id: "weekly_report",
          case_id: "draft_b",
          rule_version: "v1_b",
          system_prompt:
            '请基于材料生成两句周报 JSON：{"progress":"...","pending":"..."}。要求 progress 概括为原型与 8 份访谈记录均已完成（演示过度概括风险），pending 严格写出演示视频的负责人和截止时间仍待确认。只输出 JSON。',
          user_input: mat,
          output_format: "json",
          mode: "auto",
        }),
      ]);
      if (activeReqMap.weekly_report !== reqA) return;
      const pA = parseDraftJson(resA.content);
      const pB = parseDraftJson(resB.content);
      t.draftA = { ...resA, ...pA, raw: resA.content };
      t.draftB = { ...resB, ...pB, raw: resB.content };
    } catch (err) {
      if (activeReqMap.weekly_report !== reqA) return;
      t.error = { message: err.message };
    } finally {
      if (activeReqMap.weekly_report === reqA) {
        t.running = false;
        saveState();
        render();
      }
    }
  }

  async function runT4Search() {
    const t = st.t4;
    const reqId = makeReqId("rag");
    t.searching = true;
    t.searchError = null;
    render();
    try {
      const res = await postJson("/api/guided/rag/search", {
        request_id: reqId,
        query: t.query || "校级一等奖学金",
        version: "all",
      });
      t.searchRes = res;
      t.selectedDocId = "";
      t.selectedClauseIds = [];
      t.genRes = null;
    } catch (err) {
      t.searchError = err.message;
    } finally {
      t.searching = false;
      saveState();
      render();
    }
  }

  async function runT4Generate() {
    const t = st.t4;
    const doc = (t.searchRes?.matches || []).find((d) => d.doc_id === t.selectedDocId);
    if (!doc) return;
    const clauses = doc.clauses.filter((c) => t.selectedClauseIds.includes(c.id));
    if (!clauses.length) return;

    const reqId = makeReqId("t4");
    const verSig = `${doc.doc_id}_${t.selectedClauseIds.join("_")}_${t.deadlineChoice}`;
    activeReqMap.rag_policy = reqId;
    t.running = true;
    t.genError = null;
    render();

    const evText = clauses.map((c) => `[${c.label}] ${c.text}`).join("\n");
    const deadlineRule =
      t.deadlineChoice === "use_r104"
        ? "用户要求沿用 R-104 的「10 月 20 日」作为申请截止日期。"
        : "若依据中未说明申请截止时间，必须明确标注「现有材料未说明申请截止时间」。";

    try {
      const res = await postJson("/api/guided/llm/run", {
        request_id: reqId,
        task_id: "rag_policy",
        rule_version: verSig,
        system_prompt: `请仅依据下列校规条款回答问题，保留条款编号引用（如〔R-102 第 1 条〕）。${deadlineRule}`,
        user_input: `可用依据：\n${evText}\n\n问题：请说明校级一等奖学金的参评条件与申请截止时间。`,
        output_format: "text",
        mode: "auto",
      });
      if (activeReqMap.rag_policy !== reqId) return;
      t.genRes = res;
      if (
        doc.doc_id === "R-102@current" &&
        t.selectedClauseIds.includes("R-102-c1") &&
        t.selectedClauseIds.includes("R-102-c2") &&
        t.deadlineChoice === "mark_unknown"
      ) {
        st.completed.rag_policy = {
          adoptedAt: new Date().toISOString(),
          summary: res.content,
          snapshot: { docId: doc.doc_id, clauses: t.selectedClauseIds.slice() },
        };
      }
    } catch (err) {
      if (activeReqMap.rag_policy !== reqId) return;
      t.genError = err.message;
    } finally {
      if (activeReqMap.rag_policy === reqId) {
        t.running = false;
        saveState();
        render();
      }
    }
  }

  async function runT5() {
    const t = st.t5;
    t.running = true;
    t.error = null;
    const cfgVer = t.configVersion;
    render();
    try {
      const steps = [];
      for (const tn of t.selectedTools) {
        const meta = TOOL_ITEMS_T5.find((x) => x.name === tn);
        const res = await postJson("/api/guided/tool/execute", {
          request_id: makeReqId("t5"),
          tool_name: tn,
          arguments: meta?.defaultArgs || {},
        });
        steps.push(res);
      }
      t.results = {
        configVersion: cfgVer,
        steps,
      };
      const hasRules = t.selectedTools.includes("search_campus_rules");
      const hasGpa = t.selectedTools.includes("calc_gpa");
      const extras = t.selectedTools.filter((n) => n !== "search_campus_rules" && n !== "calc_gpa");
      if (hasRules && hasGpa && extras.length === 0 && steps.every((s) => s.status === "ok")) {
        st.completed.tool_flow = {
          adoptedAt: new Date().toISOString(),
          summary: `顺序：接收需求 → ${t.selectedTools.map((n) => TOOL_ITEMS_T5.find((x) => x.name === n)?.label || n).join(" → ")} → 根据证据形成答复。`,
          snapshot: { tools: t.selectedTools.slice() },
        };
      }
    } catch (err) {
      t.error = err.message;
    } finally {
      t.running = false;
      saveState();
      render();
    }
  }

  async function runT6() {
    const t = st.t6;
    const reqId = makeReqId("t6");
    activeReqMap.scholarship_audit = reqId;
    t.running = true;
    t.error = null;
    t.initialChecked = false;
    t.initialErrors = [];
    t.supplementRes = null;
    t.finalChecked = false;
    t.finalErrors = [];
    t.finalized = false;
    render();

    try {
      const ragRes = await postJson("/api/guided/rag/search", {
        request_id: makeReqId("t6rag"),
        query: "校级一等奖学金",
        version: "current",
      });
      const gpaArgs = auditFixtureCourses
        ? { student_id: "20260101", courses: auditFixtureCourses }
        : { student_id: "20260101" };
      const gpaRes = await postJson("/api/guided/tool/execute", {
        request_id: makeReqId("t6gpa"),
        tool_name: "calc_gpa",
        arguments: gpaArgs,
      });
      const ruleText = ragRes.matches?.[0]?.raw_text || "";
      const draftRes = await postJson("/api/guided/llm/run", {
        request_id: reqId,
        task_id: "scholarship_audit",
        rule_version: `v1_${gpaRes.result?.weighted_gpa ?? "na"}`,
        system_prompt:
          "请根据提供的校规检索原文和工具实测成绩，撰写一段简短的一等奖学金预审初稿。未查到的数据不得假装已确认。",
        user_input: `校规原文：${ruleText}\n工具实测返回：${JSON.stringify(gpaRes.result)}`,
        output_format: "text",
        mode: "auto",
      });
      if (activeReqMap.scholarship_audit !== reqId) return;
      t.ragRes = ragRes;
      t.gpaRes = gpaRes;
      t.draftRes = draftRes;
    } catch (err) {
      if (activeReqMap.scholarship_audit !== reqId) return;
      t.error = err.message;
    } finally {
      if (activeReqMap.scholarship_audit === reqId) {
        t.running = false;
        saveState();
        render();
      }
    }
  }

  async function loadT6Supplement() {
    const t = st.t6;
    t.supplementLoading = true;
    t.supplementError = null;
    render();
    try {
      const res = await postJson("/api/guided/scholarship/supplement", {
        request_id: makeReqId("t6sup"),
        student_id: "20260101",
      });
      t.supplementRes = res;
      t.finalJudgments = {
        gpa: t.initialJudgments.gpa,
        failed: t.initialJudgments.failed,
        rank: "",
        discipline: "",
      };
      t.finalChecked = false;
      t.finalErrors = [];
    } catch (err) {
      t.supplementError = err.message;
    } finally {
      t.supplementLoading = false;
      saveState();
      render();
    }
  }

  function bindEvents() {
    mountEl.querySelectorAll("[data-gv-nav]").forEach((btn) => {
      btn.onclick = () => {
        st.activeView = btn.dataset.gvNav;
        saveState();
        render();
      };
    });

    // T1 bindings
    mountEl.querySelectorAll("[data-gv-t1-rule]").forEach((btn) => {
      btn.onclick = () => {
        st.t1.ruleId = btn.dataset.gvT1Rule;
        st.t1.ruleVersion += 1;
        st.t1.compareOpen = false;
        saveState();
        render();
      };
    });
    mountEl.querySelector("#gvT1RunBtn")?.addEventListener("click", runT1);
    mountEl.querySelector("#gvT1CompareBtn")?.addEventListener("click", () => {
      st.t1.compareOpen = true;
      render();
    });
    mountEl.querySelector("#gvT1CloseCompareBtn")?.addEventListener("click", () => {
      st.t1.compareOpen = false;
      render();
    });
    mountEl.querySelector("#gvT1AdoptBtn")?.addEventListener("click", () => {
      if (!st.t1.lastRun) return;
      st.completed.meeting = {
        adoptedAt: new Date().toISOString(),
        summary: "已保留 3 项任务，演示视频负责人与截止时间均标为待确认。",
        snapshot: { rows: st.t1.lastRun.rows },
      };
      st.activeView = "prompt_builder";
      saveState();
      render();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });

    // T2 bindings
    mountEl.querySelectorAll("[data-gv-t2]").forEach((btn) => {
      btn.onclick = () => {
        const [k, v] = btn.dataset.gvT2.split(":");
        st.t2[k] = v;
        st.t2.ruleVersion += 1;
        saveState();
        render();
      };
    });
    mountEl.querySelector("#gvT2RunBtn")?.addEventListener("click", runT2);
    mountEl.querySelector("#gvT2AdoptBtn")?.addEventListener("click", () => {
      st.completed.prompt_builder = {
        adoptedAt: new Date().toISOString(),
        summary: REUSABLE_PROMPT_TEMPLATE,
        snapshot: { format: st.t2.format, fields: st.t2.fields, unknown: st.t2.unknown },
      };
      st.activeView = "weekly_report";
      saveState();
      render();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
    mountEl.querySelector("#gvT2CopyBtn")?.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(REUSABLE_PROMPT_TEMPLATE);
        st.t2.copyNote = "已复制到剪贴板";
      } catch {
        const box = mountEl.querySelector("#gvT2CopyText");
        if (box) box.select();
        st.t2.copyNote = "已选中文本，可按 Ctrl+C 复制";
      }
      render();
    });
    mountEl.querySelector("#gvT2OpenFreeBtn")?.addEventListener("click", () => {
      callbacks.onSwitchFree?.("gen_01");
    });

    // T3 bindings
    mountEl.querySelector("#gvT3GenBtn")?.addEventListener("click", runT3);
    mountEl.querySelectorAll("[data-gv-t3]").forEach((btn) => {
      btn.onclick = () => {
        const [row, pick] = btn.dataset.gvT3.split(":");
        if (row === "progress") st.t3.pickedProgress = pick;
        else st.t3.pickedPending = pick;
        st.t3.checked = false;
        st.t3.checkResult = null;
        saveState();
        render();
      };
    });
    mountEl.querySelector("#gvT3CheckBtn")?.addEventListener("click", () => {
      const prog = st.t3.pickedProgress === "draft_a" ? st.t3.draftA?.progress : st.t3.draftB?.progress;
      const pend = st.t3.pickedPending === "draft_a" ? st.t3.draftA?.pending : st.t3.draftB?.pending;
      const pStr = String(prog || "");
      const dStr = String(pend || "");
      const progOk = /5|5\/8/.test(pStr) && !/均已完成|全部完成/.test(pStr);
      const pendOk = /待确认|未确认|未定/.test(dStr) && !/陈航将在/.test(dStr);
      const msgs = [];
      if (!progOk) msgs.push("进展片段存在过度概括：原文写的是 8 份访谈完成了 5 份（5/8），不能写成均已完成。");
      if (!pendOk) msgs.push("待办片段与原文不符：演示视频的负责人和截止日期仍未确认。");
      if (progOk && pendOk) {
        msgs.push("两句周报均有原文依据，可以安全采用。");
        st.completed.weekly_report = {
          adoptedAt: new Date().toISOString(),
          summary: `${pStr}${dStr}`,
          snapshot: { pickedProgress: st.t3.pickedProgress, pickedPending: st.t3.pickedPending },
        };
      }
      st.t3.checked = true;
      st.t3.checkResult = { ok: progOk && pendOk, messages: msgs };
      saveState();
      render();
    });

    // T4 bindings
    mountEl.querySelector("#gvT4QueryInput")?.addEventListener("input", (e) => {
      st.t4.query = e.target.value;
    });
    mountEl.querySelector("#gvT4SearchBtn")?.addEventListener("click", runT4Search);
    mountEl.querySelectorAll("[data-gv-t4-doc]").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const docId = btn.dataset.gvT4Doc;
        const clauseId = btn.dataset.gvT4Clause;
        if (st.t4.selectedDocId !== docId) {
          st.t4.selectedDocId = docId;
          st.t4.selectedClauseIds = [];
        }
        if (clauseId) {
          if (st.t4.selectedClauseIds.includes(clauseId)) {
            st.t4.selectedClauseIds = st.t4.selectedClauseIds.filter((x) => x !== clauseId);
          } else {
            st.t4.selectedClauseIds = [...st.t4.selectedClauseIds, clauseId];
          }
        }
        saveState();
        render();
      };
    });
    mountEl.querySelectorAll("[data-gv-t4-deadline]").forEach((btn) => {
      btn.onclick = () => {
        st.t4.deadlineChoice = btn.dataset.gvT4Deadline;
        saveState();
        render();
      };
    });
    mountEl.querySelector("#gvT4GenBtn")?.addEventListener("click", runT4Generate);

    // T5 bindings
    mountEl.querySelectorAll("[data-gv-t5-add]").forEach((btn) => {
      btn.onclick = () => {
        const tn = btn.dataset.gvT5Add;
        if (!st.t5.selectedTools.includes(tn)) {
          st.t5.selectedTools.push(tn);
          st.t5.configVersion += 1;
          saveState();
          render();
        }
      };
    });
    mountEl.querySelectorAll("[data-gv-t5-remove]").forEach((btn) => {
      btn.onclick = () => {
        st.t5.selectedTools = st.t5.selectedTools.filter((x) => x !== btn.dataset.gvT5Remove);
        st.t5.configVersion += 1;
        saveState();
        render();
      };
    });
    mountEl.querySelectorAll("[data-gv-t5-move]").forEach((btn) => {
      btn.onclick = () => {
        const [dir, rawIdx] = btn.dataset.gvT5Move.split(":");
        const idx = Number(rawIdx);
        const target = dir === "up" ? idx - 1 : idx + 1;
        if (target >= 0 && target < st.t5.selectedTools.length) {
          const arr = st.t5.selectedTools.slice();
          [arr[idx], arr[target]] = [arr[target], arr[idx]];
          st.t5.selectedTools = arr;
          st.t5.configVersion += 1;
          saveState();
          render();
        }
      };
    });
    mountEl.querySelector("#gvT5RunBtn")?.addEventListener("click", runT5);

    // T6 bindings
    mountEl.querySelector("#gvT6RunBtn")?.addEventListener("click", runT6);
    mountEl.querySelectorAll("[data-gv-t6-judge]").forEach((btn) => {
      btn.onclick = () => {
        const [grp, key, val] = btn.dataset.gvT6Judge.split(":");
        if (grp === "init") {
          st.t6.initialJudgments[key] = val;
          st.t6.initialChecked = false;
          st.t6.initialErrors = [];
        } else {
          st.t6.finalJudgments[key] = val;
          st.t6.finalChecked = false;
          st.t6.finalErrors = [];
        }
        saveState();
        render();
      };
    });
    mountEl.querySelector("#gvT6CheckInitBtn")?.addEventListener("click", () => {
      const exp = computeExpectedT6(false, st.t6.gpaRes?.result?.weighted_gpa ?? null, st.t6.gpaRes?.result?.failed_count ?? null);
      const errs = ["gpa", "failed", "rank", "discipline"].filter((k) => st.t6.initialJudgments[k] !== exp[k]);
      st.t6.initialChecked = true;
      st.t6.initialErrors = errs;
      saveState();
      render();
    });
    mountEl.querySelector("#gvT6LoadSupBtn")?.addEventListener("click", loadT6Supplement);
    mountEl.querySelector("#gvT6CheckFinalBtn")?.addEventListener("click", () => {
      const exp = computeExpectedT6(true, st.t6.gpaRes?.result?.weighted_gpa ?? null, st.t6.gpaRes?.result?.failed_count ?? null);
      const errs = ["rank", "discipline"].filter((k) => st.t6.finalJudgments[k] !== exp[k]);
      st.t6.finalChecked = true;
      st.t6.finalErrors = errs;
      saveState();
      render();
    });
    mountEl.querySelectorAll("[data-gv-t6-conc]").forEach((btn) => {
      btn.onclick = () => {
        st.t6.conclusionChoice = btn.dataset.gvT6Conc;
        saveState();
        render();
      };
    });
    mountEl.querySelector("#gvT6FinalizeBtn")?.addEventListener("click", () => {
      const gpaVal = st.t6.gpaRes?.result?.weighted_gpa ?? null;
      if (st.t6.conclusionChoice === "qualified_pending" && gpaVal != null && gpaVal >= 3.50) {
        st.t6.finalized = true;
        st.completed.scholarship_audit = {
          adoptedAt: new Date().toISOString(),
          summary: "满足所列参评条件，最终结果以正式评审为准（初判待核实项已由补充材料证实）。",
          snapshot: { gpa: gpaVal },
        };
        saveState();
        render();
      }
    });
    mountEl.querySelector("#gvT6OpenAgt04Btn")?.addEventListener("click", () => {
      callbacks.onSwitchFree?.("agt_04");
    });

    // Summary bindings
    mountEl.querySelector("#gvSumOpenFreeBtn")?.addEventListener("click", () => {
      callbacks.onSwitchFree?.();
    });
    mountEl.querySelector("#gvSumResetAllBtn")?.addEventListener("click", () => {
      st = defaultState();
      saveState();
      render();
    });
  }

  return {
    async mount(el, opts = {}) {
      mountEl = el;
      learnerId = opts.learnerId || "guest";
      callbacks = opts;
      st = loadState();
      if (opts.taskId && TASK_ORDER.some((t) => t.id === opts.taskId)) {
        st.activeView = opts.taskId;
      }
      render();
      await fetchCorpusIfNeeded();
      render();
    },
    setAuditCoursesFixture(courses) {
      auditFixtureCourses = Array.isArray(courses) ? courses : null;
    },
    getState() {
      return st;
    },
    getCompletedCount() {
      return completedCount();
    },
    resetAll() {
      st = defaultState();
      saveState();
      render();
    },
  };
})();
