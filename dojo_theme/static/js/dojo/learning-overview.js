(function () {
  "use strict";

  const root = document.getElementById("learning-overview");
  const api = window.DojoLearning;
  if (!root || !api) return;

  const notice = document.getElementById("learning-overview-notice");
  const pageStartedAt = performance.now();

  function escape(value) {
    return api.escapeHtml(value);
  }

  function unwrap(payload) {
    if (!payload || payload.success !== true) {
      throw new Error(api.errorMessage(payload, "无法加载今天的学习安排。"));
    }
    return payload.data || payload;
  }

  function normalizeCourseCode(value) {
    const code = String(value || "").replace(/[\s-]+/g, "").toUpperCase();
    return /^[A-HJ-NP-Z2-9]{8}$/.test(code) ? code : "";
  }

  function notifyToast(message, variant) {
    if (window.XJ_SHELL && typeof window.XJ_SHELL.toast === "function") {
      window.XJ_SHELL.toast({ message, variant: variant || "info" });
    } else if (window.AISecEduUI && typeof window.AISecEduUI.notify === "function") {
      window.AISecEduUI.notify(message, variant === "error" ? "danger" : variant || "info");
    }
  }

  function telemetry(event, properties) {
    api.json("POST", "/learning/telemetry", {event, properties}).catch(err => {
      if (typeof console !== "undefined" && console.debug) console.debug("telemetry skipped", err);
    });
  }

  function dateLabel(value) {
    if (!value) return "长期开放";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "时间待确认";
    const hours = Math.ceil((date.getTime() - Date.now()) / 3600000);
    if (hours < 0) return "已截止";
    if (hours < 24) return `${Math.max(1, hours)} 小时后截止`;
    if (hours < 168) return `${Math.ceil(hours / 24)} 天后截止`;
    return `${date.getMonth() + 1} 月 ${date.getDate()} 日截止`;
  }

  function activityLabel(state) {
    return ({
      NOT_STARTED: "未开始",
      IN_PROGRESS: "作答已保存",
      SUBMITTED: "等待评分",
      COMPLETED: "已完成",
    })[state] || "状态待同步";
  }

  function kindMeta(kind) {
    return ({
      HOMEWORK: ["作业", "fa-pen-nib"],
      QUIZ: ["测验", "fa-check-double"],
      PRACTICE: ["练习", "fa-gamepad"],
      LAB: ["实验", "fa-terminal"],
      DEBATE: ["讨论", "fa-comments"],
    })[kind] || ["任务", "fa-clipboard-check"];
  }

  async function joinCourseByCode(trigger) {
    if (!window.AISecEduUI || !trigger) return;
    const value = await window.AISecEduUI.prompt(
      "输入授课教师提供的 8 位课程码，不区分大小写。",
      {
        title: "加入课程",
        inputLabel: "课程码",
        placeholder: "例如 ABCD-EFGH",
        maxLength: 16,
        confirmLabel: "确认加入",
      },
    );
    if (value === null) return;
    const code = normalizeCourseCode(value);
    if (!code) {
      window.AISecEduUI.notify("课程码格式不正确，请检查后重试。", "warning");
      trigger.focus();
      return;
    }
    const original = trigger.innerHTML;
    trigger.disabled = true;
    trigger.innerHTML = '<i class="fas fa-spinner fa-spin" aria-hidden="true"></i>正在加入…';
    try {
      const result = unwrap(await api.json("POST", "/dojos/enrollment/code", {course_code: code}));
      const course = result.course || {};
      const enrollment = result.enrollment || {};
      window.AISecEduUI.notify(
        enrollment.alreadyEnrolled
          ? `你已经加入《${course.name || enrollment.courseName || "这门课程"}》。`
          : `已加入《${course.name || enrollment.courseName || "课程"}》。`,
        "success",
      );
      window.setTimeout(() => window.location.assign(course.learningUrl || "/student"), 450);
    } catch (error) {
      window.AISecEduUI.notify(error.message || "暂时无法加入课程，请核对课程码后重试。", "danger");
      trigger.disabled = false;
      trigger.innerHTML = original;
      trigger.focus();
    }
  }

  function nextActionIcon(type) {
    return ({
      CONTINUE_ATTEMPT: "fa-terminal",
      ASSIGNMENT: "fa-clipboard-check",
      PRACTICE: "fa-bullseye",
      COURSE_ITEM: "fa-book-open",
      COURSE_REVIEW: "fa-chart-line",
      JOIN_COURSE: "fa-key",
    })[type] || "fa-arrow-right";
  }

  function csrfHeaders() {
    const nonce = (window.init && window.init.csrfNonce) || "";
    return Object.assign(
      { "Content-Type": "application/json", Accept: "application/json" },
      nonce ? { "CSRF-Token": nonce } : {},
    );
  }

  function triggerPrewarm(meta) {
    if (!meta || !meta.dojoRef || !meta.moduleId || !meta.itemId) return;
    if (!["challenge", "coding", "workspace"].includes(String(meta.itemType || ""))) return;
    fetch("/pwncollege_api/v1/workspace/prewarm", {
      method: "POST",
      credentials: "same-origin",
      headers: csrfHeaders(),
      body: JSON.stringify({ dojo: meta.dojoRef, module: meta.moduleId, challenge: meta.itemId }),
    }).catch(err => {
      if (typeof console !== "undefined" && console.debug) console.debug("prewarm skipped", err);
    });
  }

  function renderWeeklyGoal(resumeState) {
    const wg = resumeState && resumeState.weeklyGoal;
    const summaryEl = document.getElementById("xj-rhythm-summary");
    if (!wg || !summaryEl) return;
    const mins = wg.minutesDone || 0;
    const targetMins = wg.targetMinutes || 180;
    const streak = wg.streakDays || 0;
    summaryEl.textContent = `本周已学 ${mins} / ${targetMins} 分钟 · 连续 ${streak} 天`;
    const today = new Date().getDay() || 7;
    document.querySelectorAll("#xj-rhythm-dots .xj-rhythm-day").forEach(el => {
      const d = Number(el.getAttribute("data-day"));
      el.classList.toggle("is-today", d === today);
      el.classList.toggle("is-done", d <= today && streak > 0 && (today - d) < streak);
    });
  }

  function mergeNextAction(action, resumeState) {
    const base = action && typeof action === "object" ? action : {};
    const resumeItem = resumeState && resumeState.nextItem;
    const activeRuntime = resumeState && resumeState.activeRuntime;
    const resumeCourse = resumeState && resumeState.activeCourse;
    const runtimeRunning = Boolean(activeRuntime && activeRuntime.running);
    const hasOverviewAction = Boolean(base.href && base.type && base.type !== "COURSE_REVIEW" && base.type !== "JOIN_COURSE");

    if (hasOverviewAction) {
      const ctx = base.context || {};
      const sameItem = Boolean(
        resumeItem
        && (
          (ctx.challengeId && resumeItem.itemId && String(ctx.challengeId) === String(resumeItem.itemId))
          || (ctx.courseId && resumeItem.dojoRef && String(ctx.courseId) === String(resumeItem.dojoRef) && base.type === "CONTINUE_ATTEMPT")
        )
      );
      return {
        type: base.type,
        reasonCode: base.reasonCode,
        state: base.state,
        label: base.label || "继续学习",
        title: base.title || (sameItem && resumeItem.title) || "继续今天的学习",
        courseId: ctx.courseId || (resumeCourse && resumeCourse.dojoRef) || null,
        courseName: ctx.courseName || (resumeCourse && (resumeCourse.name || resumeCourse.title)) || null,
        href: base.href,
        dueAt: base.dueAt || null,
        estimatedMinutes: (sameItem && resumeItem.estMinutes) || base.estimatedMinutes || null,
        saved: Boolean(base.saved),
        savedState: base.savedState || null,
        runtimeRunning: runtimeRunning && (base.type === "CONTINUE_ATTEMPT" || sameItem),
        cursor: sameItem ? (resumeItem.resumeCursor || null) : null,
        prewarm: sameItem
          ? resumeItem
          : (ctx.courseId && ctx.moduleId && ctx.challengeId
              ? { dojoRef: ctx.courseId, moduleId: ctx.moduleId, itemId: ctx.challengeId, itemType: "challenge" }
              : null),
      };
    }

    if (resumeItem && resumeItem.href) {
      return {
        type: runtimeRunning ? "CONTINUE_ATTEMPT" : "COURSE_ITEM",
        reasonCode: "RESUME_CURSOR",
        state: resumeItem.status || "IN_PROGRESS",
        label: runtimeRunning ? "继续实验" : "继续学习",
        title: resumeItem.title || resumeItem.itemId || "继续上次学习",
        courseId: resumeItem.dojoRef || null,
        courseName: (resumeCourse && (resumeCourse.name || resumeCourse.title)) || null,
        href: resumeItem.href,
        dueAt: null,
        estimatedMinutes: resumeItem.estMinutes || null,
        saved: true,
        savedState: runtimeRunning ? "实验进行中 · 已保留环境" : null,
        runtimeRunning,
        cursor: resumeItem.resumeCursor || null,
        prewarm: resumeItem,
      };
    }

    const ctx = base.context || {};
    return {
      type: base.type || "COURSE_REVIEW",
      reasonCode: base.reasonCode || "DEFAULT",
      state: base.state || "NOT_STARTED",
      label: base.label || "继续学习",
      title: base.title || "浏览课程目录",
      courseId: ctx.courseId || null,
      courseName: ctx.courseName || null,
      href: base.href || "/dojos?tab=mine",
      dueAt: base.dueAt || null,
      estimatedMinutes: base.estimatedMinutes || null,
      saved: Boolean(base.saved),
      savedState: base.savedState || null,
      runtimeRunning: false,
      cursor: null,
      prewarm: null,
    };
  }

  function renderNextAction(action, resumeState) {
    const target = document.getElementById("learning-next-action");
    if (!target) return;
    const item = mergeNextAction(action, resumeState);
    const kicker = [item.label, item.courseName].filter(Boolean).join(" · ");
    const metaParts = [];
    const cursor = item.cursor || {};
    if (cursor.slidePage) metaParts.push(`<code>课件 P.${escape(cursor.slidePage)}</code>`);
    if (cursor.codeFile) {
      metaParts.push(`<code>${escape(cursor.codeFile)}${cursor.codeLine ? `:L${escape(cursor.codeLine)}` : ""}</code>`);
    }
    if (cursor.simStep) metaParts.push(`<code>仿真节点 ${escape(cursor.simStep)}</code>`);
    if (item.runtimeRunning || item.type === "CONTINUE_ATTEMPT") {
      metaParts.push("实验进行中 · 已保留环境");
    } else if (item.saved && item.savedState) {
      metaParts.push(escape(item.savedState));
    }
    if (item.dueAt) metaParts.push(escape(dateLabel(item.dueAt)));
    if (item.estimatedMinutes && !metaParts.length) {
      metaParts.push(`约 ${escape(item.estimatedMinutes)} 分钟`);
    }

    target.innerHTML = `
      <article class="sl-next-card">
        <div class="sl-next-copy">
          <span class="sl-next-kicker">${escape(kicker || "继续学习")}</span>
          <h2>${escape(item.title)}</h2>
          ${metaParts.length ? `<div class="sl-next-meta">${metaParts.join(" · ")}</div>` : ""}
        </div>
        <a id="learning-next-action-start" class="xj-btn xj-btn-primary xj-btn-md" href="${escape(item.href)}" data-xj-prewarm-trigger>${escape(item.label || "继续学习")}</a>
      </article>`;
    telemetry("student_next_action_viewed", {
      type: item.type,
      reasonCode: item.reasonCode,
      courseId: item.courseId,
      state: item.state,
    });
    const cta = document.getElementById("learning-next-action-start");
    if (cta) {
      let prewarmTimer = null;
      if (item.prewarm) {
        cta.addEventListener("mouseenter", () => {
          window.clearTimeout(prewarmTimer);
          prewarmTimer = window.setTimeout(() => triggerPrewarm(item.prewarm), 300);
        });
        cta.addEventListener("mouseleave", () => window.clearTimeout(prewarmTimer));
      }
      cta.addEventListener("click", () => {
        telemetry("student_next_action_started", {
          type: item.type,
          latencyMs: Math.round(performance.now() - pageStartedAt),
          sourcePage: "today",
        });
      });
    }
  }

  function renderAssignments(rows) {
    const list = document.getElementById("learning-assignment-list");
    const empty = document.getElementById("learning-assignment-empty");
    const pending = [...rows]
      .filter(item => item.status === "PUBLISHED" && item.activityState !== "COMPLETED")
      .sort((a, b) => new Date(a.dueAt || "2999-12-31") - new Date(b.dueAt || "2999-12-31"));
    list.innerHTML = pending.slice(0, 3).map(item => {
      const [label, icon] = kindMeta(item.kind);
      return `<a class="sl-task-card" href="${escape(`/learning/assignments/${encodeURIComponent(item.id)}`)}">
        <span class="sl-task-icon"><i class="fas ${icon}" aria-hidden="true"></i></span>
        <span><small>${escape(label)} · ${escape(item.courseName || "课程任务")}</small><strong>${escape(item.title || "未命名任务")}</strong><em>${escape(activityLabel(item.activityState))}</em></span>
        <span class="sl-task-due">${escape(dateLabel(item.dueAt))}<i class="fas fa-chevron-right" aria-hidden="true"></i></span>
      </a>`;
    }).join("");
    empty.hidden = pending.length !== 0;
    const badge = document.getElementById("learning-assignment-count");
    if (badge) {
      badge.hidden = pending.length === 0;
      badge.textContent = pending.length ? `${pending.length} 项待办` : "";
      badge.className = `xj-pill ${pending.length ? "xj-pill-neutral" : ""}`;
    }
  }

  function renderCourses(courses) {
    const list = document.getElementById("learning-course-list");
    const empty = document.getElementById("learning-course-empty");
    list.innerHTML = courses.slice(0, 3).map(course => {
      const progress = course.progress || {};
      if (progress.percent === null || progress.state === "NOT_APPLICABLE") {
        const readingMeta = course.moduleCount ? `阅读课程 · ${course.moduleCount} 章节` : "阅读课程";
        return `<a class="sl-course-card is-reading" href="${escape(course.learningUrl)}">
          <span><small>${escape(readingMeta)}</small><strong>${escape(course.name)}</strong></span>
          <i class="fas fa-arrow-right" aria-hidden="true"></i>
        </a>`;
      }
      const percent = Math.max(0, Math.min(100, Number(progress.percent || 0)));
      return `<a class="sl-course-card" href="${escape(course.learningUrl)}">
        <span><small>${escape(progress.label || "课程进度")}</small><strong>${escape(course.name)}</strong><em>${course.moduleCount} 个章节${course.nextItem ? ` · 下一项：${escape(course.nextItem.name)}` : ""}</em></span>
        <span class="sl-course-progress"><b>${Math.round(percent)}%</b><i><em style="width:${percent}%"></em></i><span class="sr-only">课程完成 ${Math.round(percent)}%</span></span>
      </a>`;
    }).join("");
    empty.hidden = courses.length !== 0;
    const first = courses[0];
    if (first) document.getElementById("learning-progress-link").href = first.learningUrl;
  }

  function renderMastery(overview) {
    const summary = overview.masterySummary || {};
    const skills = (overview.profile && overview.profile.weakestSkills || [])
      .filter(item => item.masteryState && item.masteryState.state !== "UNKNOWN")
      .slice(0, 3);
    const summaryTarget = document.getElementById("learning-mastery-summary");
    const list = document.getElementById("learning-skill-list");
    const empty = document.getElementById("learning-skill-empty");
    const remediation = document.getElementById("learning-remediation-strip");
    if (summaryTarget) {
      summaryTarget.hidden = skills.length === 0;
      summaryTarget.innerHTML = skills.length
        ? `<span class="sl-evidence-state is-available"><i class="fas fa-shield-alt" aria-hidden="true"></i>${escape(summary.label || "已有可核验学习证据")}</span>`
        : "";
    }
    list.innerHTML = skills.map(item => {
      const state = item.masteryState;
      return `<a class="sl-skill-row" href="/dojo/${encodeURIComponent(item.courseId)}/learning">
        <span><strong>${escape(item.label || "课程能力")}</strong><small>${escape(item.course || "课程")} · ${Number(item.evidenceCount || 0)} 条可核验证据</small></span>
        <span><em>${escape(state.label)}</em><i class="fas fa-arrow-right" aria-hidden="true"></i></span>
      </a>`;
    }).join("");
    if (empty) empty.hidden = skills.length !== 0;
    if (remediation) remediation.hidden = skills.length === 0;
  }

  function renderDegraded(components) {
    const readyContainer = document.getElementById("learning-ready");
    if (!readyContainer) return;
    readyContainer.querySelectorAll(".sl-degraded").forEach(node => node.remove());
    const labels = {courses: "课程", assignments: "近期任务", profile: "学习证据", workspace: "个人成果"};
    const failed = Object.keys(components || {}).filter(key => components[key] === "DEGRADED");
    if (!failed.length) return;
    const box = document.createElement("div");
    box.className = "sl-degraded";
    box.setAttribute("role", "status");
    box.innerHTML = `<i class="fas fa-exclamation-triangle" aria-hidden="true"></i><span><strong>部分信息暂未同步</strong><small>${escape(failed.map(key => labels[key] || key).join("、"))}稍后会恢复，其他内容仍可使用。</small></span><button type="button" class="xj-btn xj-btn-secondary xj-btn-sm">重新同步</button>`;
    box.querySelector("button").addEventListener("click", () => init());
    readyContainer.prepend(box);
  }

  function renderStaleContext(context) {
    document.querySelectorAll(".sl-stale-context").forEach(node => node.remove());
    if (!context || context.state !== "STALE") return;
    const recovery = context.recovery || {};
    const box = document.createElement("div");
    box.className = "sl-stale-context";
    box.setAttribute("role", "status");
    box.innerHTML = `<i class="fas fa-history" aria-hidden="true"></i><span><strong>已忽略过期的学习位置</strong><small>${escape(context.message || "旧课程位置已失效，不会影响今天的推荐。")}</small></span><button type="button" class="xj-btn xj-btn-secondary xj-btn-sm">${escape(recovery.label || "清除旧记录")}</button>`;
    box.querySelector("button").addEventListener("click", async event => {
      const button = event.currentTarget;
      button.disabled = true;
      button.textContent = "正在清除…";
      try {
        await api.json("DELETE", recovery.href || "/learning/attempts/current");
        box.remove();
        api.showNotice(notice, "旧学习位置已清除，正在重新计算今天的下一步。", "success");
        notifyToast("旧学习位置已清除。", "success");
        await init();
      } catch (error) {
        api.showNotice(notice, error.message || "暂时无法清除，请稍后重试。", "danger");
        notifyToast(error.message || "暂时无法清除，请稍后重试。", "error");
        button.disabled = false;
        button.textContent = recovery.label || "清除旧记录";
      }
    });
    const main = document.querySelector(".sl-today-main");
    const loading = document.getElementById("learning-overview-loading");
    if (main && loading) main.insertBefore(box, loading.nextSibling);
  }

  function showOnboarding() {
    document.getElementById("learning-onboarding").hidden = false;
    const button = document.getElementById("learning-join-course-code");
    button.addEventListener("click", () => joinCourseByCode(button));
    if (window.location.hash === "#join-course") button.focus();
  }

  function showReady(overview, resumeState) {
    document.getElementById("learning-ready").hidden = false;
    document.getElementById("learning-today-date").textContent = new Intl.DateTimeFormat("zh-CN", {month: "long", day: "numeric", weekday: "long"}).format(new Date());
    renderNextAction(overview.nextAction || {}, resumeState);
    renderWeeklyGoal(resumeState);
    renderAssignments(overview.assignments || []);
    renderCourses(overview.enrolledCourses || []);
    renderMastery(overview);
    renderDegraded(overview.components || {});
  }

  async function init() {
    const slowTimer = window.setTimeout(() => {
      api.showNotice(notice, "正在同步课程权限、截止任务和学习证据，请稍候…", "info");
    }, 8000);
    try {
      const [overviewPayload, resumePayload] = await Promise.all([
        api.request("/learning/overview?view=home"),
        api.request("/learning/resume-state").catch(() => null),
      ]);
      const overview = unwrap(overviewPayload);
      const resumeState = resumePayload && (resumePayload.data || resumePayload);
      root.dataset.variant = overview.experience && overview.experience.variant || "v2";
      renderStaleContext(overview.staleContext);
      if (overview.state === "ONBOARDING") showOnboarding();
      else showReady(overview, resumeState);
    } catch (error) {
      api.showNotice(notice, error.message || "暂时无法加载今天的学习安排。请刷新页面，或先浏览课程。", "danger");
      document.getElementById("learning-onboarding").hidden = false;
      document.querySelector(".sl-onboarding-copy h1").textContent = "学习安排暂时没有同步好";
      document.querySelector(".sl-onboarding-copy p").textContent = "你仍可以浏览课程或使用课程码加入；刷新后会重新计算今天的下一步。";
      const button = document.getElementById("learning-join-course-code");
      button.addEventListener("click", () => joinCourseByCode(button));
    } finally {
      window.clearTimeout(slowTimer);
      document.getElementById("learning-overview-loading").hidden = true;
      root.setAttribute("aria-busy", "false");
    }
  }

  init();
})();
