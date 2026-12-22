(function () {
  "use strict";

  function ready(callback) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", callback, {once: true});
    } else {
      callback();
    }
  }

  function formatTimestamp(raw) {
    if (!raw) return "—";
    const parsed = new Date(raw);
    if (Number.isNaN(parsed.getTime())) return raw;
    const pad = n => String(n).padStart(2, "0");
    return `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())} ${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
  }

  function hydrateSubmissionTimes() {
    document.querySelectorAll("[data-time]").forEach(node => {
      const iso = node.getAttribute("data-time");
      if (!iso) return;
      const formatted = formatTimestamp(iso);
      if (formatted) {
        node.textContent = formatted;
        if (!node.getAttribute("title")) node.setAttribute("title", iso);
      }
    });
  }

  ready(function () {
    hydrateSubmissionTimes();
    const selectAll = document.querySelector("[data-checkbox-all]");
    const getSelections = () => Array.from(document.querySelectorAll("[data-submission-id][type='checkbox']"));
    const deleteButton = document.getElementById("submission-delete-button");
    const correctButton = document.getElementById("correct-flags-button");
    const status = document.getElementById("submission-selection-status");
    const bulkBar = document.querySelector("[data-xj-bulk-bar]");
    const notify = (message, kind, options) => {
      if (window.XJ_SHELL?.toast) {
        window.XJ_SHELL.toast(message, {
          variant: kind === "danger" ? "error" : kind || "info",
          durationMs: options?.duration,
          dedupeKey: options?.dedupeKey,
        });
        return null;
      }
      return window.AISecEduUI?.notify(message, kind, options);
    };

    async function apiFetch(url, options) {
      if (window.AISecEdu?.request) {
        return window.AISecEdu.request(url, options);
      }
      const headers = { Accept: "application/json" };
      const nonce = window.init?.csrfNonce;
      if (nonce) headers["CSRF-Token"] = nonce;
      const method = options?.method || "GET";
      let body;
      if (options?.json !== undefined) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(options.json);
      }
      const res = await fetch(url, { method, credentials: "same-origin", headers, body });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.message || data?.error || `请求失败 (${res.status})`);
      return options?.unwrap === false ? data : (data?.data ?? data);
    }

    async function copyToClipboard(text) {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        try {
          await navigator.clipboard.writeText(text);
          return;
        } catch {
          void 0;
        }
      }
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "true");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }

    function selectedIds() {
      return getSelections().filter(input => input.checked).map(input => Number(input.dataset.submissionId));
    }

    function updateSelectionState() {
      const selections = getSelections();
      const count = selectedIds().length;
      if (status) status.textContent = count ? `已选择 ${count} 条提交` : "尚未选择提交";
      if (bulkBar) bulkBar.setAttribute("data-visible", count > 0 ? "true" : "false");
      if (deleteButton) deleteButton.disabled = count === 0;
      if (correctButton) correctButton.disabled = count === 0;
      if (selectAll) {
        selectAll.checked = selections.length > 0 && count === selections.length;
        selectAll.indeterminate = count > 0 && count < selections.length;
      }
    }

    selectAll?.addEventListener("change", function () {
      getSelections().forEach(input => { input.checked = selectAll.checked; });
      updateSelectionState();
    });
    document.addEventListener("change", function (event) {
      if (event.target.matches("[data-submission-id][type='checkbox']")) updateSelectionState();
    });

    async function loadSubmission(submissionId) {
      return apiFetch(`/api/v1/submissions/${submissionId}`, {
        timeoutMs: 10000,
        cacheTtlMs: 5000,
        dedupeKey: `admin-submission-${submissionId}`,
      });
    }

    document.addEventListener("click", async function (event) {
      const copy = event.target.closest(".copy-flag[data-submission-id]");
      if (!copy) return;
      event.preventDefault();
      event.stopPropagation();
      const submissionId = Number(copy.dataset.submissionId);
      copy.setAttribute("aria-pressed", "true");
      copy.disabled = true;
      try {
        const submission = await loadSubmission(submissionId);
        const provided = String(submission?.provided || copy.closest("td")?.querySelector("code")?.textContent || "");
        if (!provided) throw new Error("该提交没有可复制的内容。");
        await copyToClipboard(provided);
        notify(`已复制提交 #${submissionId} 的完整内容。`, "success");
      } catch (error) {
        notify(error.message || "暂时无法读取提交内容。", "danger", {
          duration: 6500,
          dedupeKey: `submission-copy-${submissionId}`,
        });
      } finally {
        copy.disabled = false;
        window.setTimeout(() => {
          if (copy.isConnected) copy.removeAttribute("aria-pressed");
        }, 1800);
      }
    });

    function applySoftUpdate(action, fulfilledIds) {
      const deleting = action === "delete";
      fulfilledIds.forEach(submissionId => {
        const cell = document.getElementById(`submission-row-${submissionId}`);
        const row = cell?.closest("tr");
        if (!row) return;
        if (deleting) {
          row.remove();
        } else {
          const pill = row.querySelector("td[data-label='结果'] .xj-pill");
          if (pill) {
            pill.setAttribute("data-kind", "success");
            pill.textContent = "正确";
          }
          const checkbox = row.querySelector("[data-submission-id][type='checkbox']");
          if (checkbox) checkbox.checked = false;
        }
      });
      if (deleting) {
        const totalEl = document.querySelector("[data-admin-summary-total]");
        if (totalEl) {
          const nextTotal = Math.max(0, Number(totalEl.textContent) - fulfilledIds.length);
          totalEl.textContent = String(nextTotal);
        }
      }
      updateSelectionState();
    }

    async function mutateSelected(action) {
      const ids = selectedIds();
      if (!ids.length) {
        notify("请先选择至少一条提交。", "warning");
        return;
      }
      const deleting = action === "delete";
      const confirmFn = window.XJ_SHELL?.confirm
        ? () => window.XJ_SHELL.confirm({
            title: deleting ? "删除提交" : "更正判题结果",
            description: deleting
              ? `确定删除所选 ${ids.length} 条提交吗？删除后将重新计算相关成绩。`
              : `确定把所选 ${ids.length} 条提交标记为正确吗？`,
            confirmLabel: deleting ? "确认删除" : "确认更正",
            variant: deleting ? "danger" : "primary",
          })
        : () => window.AISecEduUI.confirm(
            deleting
              ? `确定删除所选 ${ids.length} 条提交吗？删除后将重新计算相关成绩。`
              : `确定把所选 ${ids.length} 条提交标记为正确吗？`,
            {
              title: deleting ? "删除提交" : "更正判题结果",
              kind: deleting ? "danger" : "warning",
              confirmLabel: deleting ? "确认删除" : "确认更正",
              confirmStyle: deleting ? "danger" : "primary",
            },
          );
      const confirmed = await confirmFn();
      if (!confirmed) return;

      [deleteButton, correctButton].filter(Boolean).forEach(button => { button.disabled = true; });
      const progress = window.AISecEduUI?.notify(
        deleting ? `正在删除 ${ids.length} 条提交…` : `正在更正 ${ids.length} 条提交…`,
        "progress",
        {duration: 0, closeable: false},
      );
      const results = await Promise.allSettled(ids.map(submissionId => (
        apiFetch(`/api/v1/submissions/${submissionId}`, {
          method: deleting ? "DELETE" : "PATCH",
          json: deleting ? undefined : {type: "correct"},
          unwrap: false,
          timeoutMs: 15000,
          idempotencyKey: `admin-submission-${action}-${submissionId}`,
        }).then(() => submissionId)
      )));
      progress?.close();
      const fulfilledIds = results.filter(result => result.status === "fulfilled").map(result => result.value);
      const failed = results.length - fulfilledIds.length;
      if (fulfilledIds.length) applySoftUpdate(action, fulfilledIds);
      if (!failed) {
        notify(deleting ? `已删除 ${fulfilledIds.length} 条提交。` : `已更正 ${fulfilledIds.length} 条判题结果。`, "success", {duration: 4500});
      } else if (fulfilledIds.length) {
        notify(`已完成 ${fulfilledIds.length} 条，${failed} 条未完成。`, "warning", {duration: 6500});
      } else {
        const first = results.find(result => result.status === "rejected");
        notify(first?.reason?.message || "操作未完成，请稍后重试。", "danger", {duration: 7000});
        updateSelectionState();
      }
    }

    deleteButton?.addEventListener("click", () => mutateSelected("delete"));
    correctButton?.addEventListener("click", () => mutateSelected("correct"));
    updateSelectionState();
  });
})();
