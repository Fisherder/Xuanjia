function buildAlertHtml(variant, message) {
  const safeVariant = variant === "danger" ? "danger" : variant === "warning" ? "warning" : "success";
  const prefix = safeVariant === "danger" ? "错误：" : safeVariant === "warning" ? "警告：" : "成功：";
  return (
    '<div class="xj-inline-alert is-' + safeVariant + '" role="alert">' +
    '<span><strong>' + prefix + '</strong><span class="xj-alert-message"></span></span>' +
    '<button type="button" class="xj-icon-btn xj-icon-btn-sm" data-xj-action="dismiss-alert" aria-label="关闭">×</button>' +
    '</div>'
  );
}

function notifyToast(message, variant) {
  if (window.XJ_SHELL && typeof window.XJ_SHELL.toast === "function") {
    window.XJ_SHELL.toast({ message, variant: variant || "info" });
  } else if (window.AISecEduUI && typeof window.AISecEduUI.notify === "function") {
    window.AISecEduUI.notify(message, variant === "error" ? "danger" : variant || "info");
  }
}

function bindIdentityForm(name, endpoint, method, successMessage) {
  const form = document.getElementById(`${name}-form`);
  const results = document.getElementById(`${name}-results`);
  if (!form || !results) return;

  let submitting = false;
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (submitting) return;
    submitting = true;
    results.replaceChildren();

    const submitBtn = form.querySelector('[type="submit"]');
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.setAttribute("aria-busy", "true");
    }

    const params = {};
    new FormData(form).forEach((value, key) => {
      if (key !== "_submit") params[key] = value;
    });

    try {
      const headers = {
        Accept: "application/json",
        "Content-Type": "application/json",
      };
      const csrf = (window.init && window.init.csrfNonce) || "";
      if (csrf) headers["CSRF-Token"] = csrf;
      const fetcher = window.CTFd && typeof window.CTFd.fetch === "function" ? window.CTFd.fetch : window.fetch;
      const response = await fetcher(endpoint, {
        method,
        credentials: "same-origin",
        headers,
        body: JSON.stringify(params),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.success) {
        const msg = result.error || "更新课程身份信息失败，请稍后重试。";
        results.innerHTML = buildAlertHtml("danger", msg);
        const msgEl = results.querySelector(".xj-alert-message");
        if (msgEl) msgEl.textContent = msg;
        notifyToast(msg, "error");
      } else if (result.warning) {
        results.innerHTML = buildAlertHtml("warning", result.warning);
        const msgEl = results.querySelector(".xj-alert-message");
        if (msgEl) msgEl.textContent = result.warning;
        notifyToast(result.warning, "warning");
      } else {
        results.innerHTML = buildAlertHtml("success", successMessage);
        const msgEl = results.querySelector(".xj-alert-message");
        if (msgEl) msgEl.textContent = successMessage;
        notifyToast(successMessage, "success");
      }
    } catch (error) {
      const msg = (error && error.message) || "网络异常，无法更新课程身份信息。";
      results.innerHTML = buildAlertHtml("danger", msg);
      const msgEl = results.querySelector(".xj-alert-message");
      if (msgEl) msgEl.textContent = msg;
      notifyToast(msg, "error");
    } finally {
      submitting = false;
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.removeAttribute("aria-busy");
      }
    }
  });
}

function activateCourseTab(tabKey, pushHistory) {
  const tabs = Array.from(document.querySelectorAll('[data-course-tab]'));
  const panes = Array.from(document.querySelectorAll('[data-course-pane]'));
  if (!tabs.length || !panes.length) return;

  const targetKey = panes.some(p => p.dataset.coursePane === tabKey) ? tabKey : panes[0].dataset.coursePane;
  tabs.forEach(tab => {
    const active = tab.dataset.courseTab === targetKey;
    tab.classList.toggle("is-active", active);
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
    tab.setAttribute("tabindex", active ? "0" : "-1");
  });
  panes.forEach(pane => {
    const active = pane.dataset.coursePane === targetKey;
    pane.hidden = !active;
    pane.classList.toggle("active", active);
    pane.classList.toggle("show", active);
  });

  if (pushHistory && window.history && typeof window.history.pushState === "function") {
    const pathSegments = window.location.pathname.split("/");
    const courseIndexFromEnd = [...pathSegments].reverse().findIndex(segment => segment === "course");
    if (courseIndexFromEnd !== -1) {
      const coursePosition = pathSegments.length - courseIndexFromEnd - 1;
      const newUrl = [...pathSegments.slice(0, coursePosition + 1), targetKey].join("/");
      if (newUrl !== window.location.pathname) {
        window.history.pushState({ courseTab: targetKey }, "", newUrl);
      }
    }
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const dojoRef = (window.init && window.init.dojo) ||
    (document.querySelector("[data-xj-dojo]") && document.querySelector("[data-xj-dojo]").getAttribute("data-xj-dojo")) ||
    "";
  if (dojoRef) {
    bindIdentityForm("identity", `/dojo/${encodeURIComponent(dojoRef)}/course/identity`, "PATCH", "课程身份信息已更新。");
  }

  const tabs = Array.from(document.querySelectorAll('[data-course-tab]'));
  tabs.forEach(tab => {
    tab.addEventListener("click", event => {
      event.preventDefault();
      activateCourseTab(tab.dataset.courseTab, true);
    });
  });

  document.querySelectorAll('a[href^="#"]').forEach(link => {
    const key = (link.getAttribute("href") || "").slice(1);
    if (!key) return;
    if (document.querySelector(`[data-course-pane="${CSS.escape(key)}"]`)) {
      link.addEventListener("click", event => {
        event.preventDefault();
        activateCourseTab(key, true);
      });
    }
  });

  function syncFromLocation() {
    const hashKey = (window.location.hash || "").replace(/^#/, "");
    if (hashKey && document.querySelector(`[data-course-pane="${CSS.escape(hashKey)}"]`)) {
      activateCourseTab(hashKey, false);
      return;
    }
    const pathSegments = window.location.pathname.split("/").filter(Boolean);
    const lastSegment = pathSegments[pathSegments.length - 1];
    const secondLastSegment = pathSegments[pathSegments.length - 2];
    if (secondLastSegment === "course" && lastSegment) {
      activateCourseTab(lastSegment, false);
      return;
    }
    activateCourseTab("syllabus", false);
  }

  window.addEventListener("popstate", syncFromLocation);
  syncFromLocation();
});
