(function () {
  "use strict";

  function ready(callback) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", callback, {once: true});
    } else {
      callback();
    }
  }

  function activateTab(link) {
    const list = link.closest(".nav-tabs");
    if (!list) return;
    const panel = list.parentElement?.querySelector(":scope > .tab-content");
    if (!panel) return;
    list.querySelectorAll('a[data-toggle="tab"]').forEach(candidate => {
      const active = candidate === link;
      candidate.classList.toggle("active", active);
      candidate.setAttribute("aria-selected", String(active));
      candidate.setAttribute("tabindex", active ? "0" : "-1");
    });
    panel.querySelectorAll(":scope > .tab-pane").forEach(candidate => {
      const active = `#${candidate.id}` === link.getAttribute("href");
      candidate.classList.toggle("active", active);
      candidate.hidden = !active;
    });
  }

  function normalize(value) {
    if (value === "true") return true;
    if (value === "false") return false;
    return value;
  }

  function serialize(form) {
    const values = {};
    Array.from(form.elements).forEach(control => {
      if (!control.name || control.disabled || ["submit", "button", "file"].includes(control.type)) return;
      if (control.name === "nonce") return;
      if (control.type === "radio" && !control.checked) return;
      if (control.type === "checkbox") {
        values[control.name] = control.checked;
        return;
      }
      values[control.name] = normalize(control.value);
    });
    if (values.mail_useauth === false) {
      values.mail_username = null;
      values.mail_password = null;
    } else if (values.mail_useauth === true) {
      if (!values.mail_username) delete values.mail_username;
      if (!values.mail_password) delete values.mail_password;
    }
    return values;
  }

  function showToast(message, variant, options) {
    if (window.XJ_SHELL?.toast) {
      window.XJ_SHELL.toast({ title: message, variant: variant === "danger" ? "error" : variant || "info", duration: options?.duration });
      return null;
    }
    return window.AISecEduUI?.notify(message, variant, options);
  }

  function enhanceNativeSelects(root) {
    if (document.documentElement.dataset.xjUi !== "v4") return;
    root.querySelectorAll("select:not(.xj-sr-native)").forEach(select => {
      if (select.closest("[data-xj-select-wrap]") || select.multiple) return;
      const wrap = document.createElement("div");
      wrap.className = "xj-select-wrap";
      wrap.setAttribute("data-xj-select-wrap", "");
      select.parentNode.insertBefore(wrap, select);
      select.classList.add("xj-sr-native");
      select.hidden = true;
      select.tabIndex = -1;
      select.setAttribute("aria-hidden", "true");
      wrap.appendChild(select);

      const trigger = document.createElement("button");
      trigger.type = "button";
      trigger.className = "xj-select-trigger";
      trigger.setAttribute("role", "combobox");
      trigger.setAttribute("aria-haspopup", "listbox");
      trigger.setAttribute("aria-expanded", "false");
      trigger.setAttribute("data-xj-select-trigger", "");
      if (select.disabled) trigger.disabled = true;
      const label = document.createElement("span");
      label.className = "xj-select-label";
      label.setAttribute("data-xj-select-label", "");
      const currentOpt = select.selectedIndex >= 0 ? select.options[select.selectedIndex] : select.options[0];
      label.textContent = currentOpt ? currentOpt.textContent.trim() : "请选择";
      trigger.appendChild(label);
      trigger.insertAdjacentHTML("beforeend", '<svg class="ui-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>');
      wrap.appendChild(trigger);

      const menu = document.createElement("div");
      menu.className = "xj-popover xj-select-menu";
      menu.setAttribute("role", "listbox");
      menu.setAttribute("data-xj-select-menu", "");
      menu.hidden = true;
      Array.from(select.options).forEach(opt => {
        const item = document.createElement("button");
        item.type = "button";
        item.className = "xj-select-option";
        item.setAttribute("role", "option");
        item.setAttribute("data-xj-select-option", "");
        item.setAttribute("data-value", opt.value);
        const active = opt.value === select.value;
        item.setAttribute("aria-selected", active ? "true" : "false");
        if (active) item.classList.add("is-selected");
        item.textContent = opt.textContent.trim();
        menu.appendChild(item);
      });
      wrap.appendChild(menu);

      if (!window.__xjConfigSelectBound) {
        trigger.addEventListener("click", ev => {
          if (window.__xjRovingControlsActive) return;
          ev.stopPropagation();
          const open = menu.hidden;
          document.querySelectorAll("[data-xj-select-menu]").forEach(m => { m.hidden = true; });
          document.querySelectorAll("[data-xj-select-trigger]").forEach(t => { t.setAttribute("aria-expanded", "false"); });
          menu.hidden = !open;
          trigger.setAttribute("aria-expanded", open ? "true" : "false");
        });
        menu.addEventListener("click", ev => {
          if (window.__xjRovingControlsActive) return;
          const optBtn = ev.target.closest("[data-xj-select-option]");
          if (!optBtn) return;
          const val = optBtn.getAttribute("data-value") || "";
          select.value = val;
          label.textContent = optBtn.textContent.trim();
          menu.querySelectorAll("[data-xj-select-option]").forEach(btn => {
            const isSel = btn === optBtn;
            btn.classList.toggle("is-selected", isSel);
            btn.setAttribute("aria-selected", isSel ? "true" : "false");
          });
          menu.hidden = true;
          trigger.setAttribute("aria-expanded", "false");
          select.dispatchEvent(new Event("input", { bubbles: true }));
          select.dispatchEvent(new Event("change", { bubbles: true }));
        });
      }
    });
  }

  ready(function () {
    const root = document.querySelector("[data-admin-config-section]");
    if (!root) return;
    enhanceNativeSelects(root);

    root.querySelectorAll(".nav-tabs").forEach(list => {
      const links = Array.from(list.querySelectorAll('a[data-toggle="tab"]'));
      const selected = links.find(link => link.classList.contains("active")) || links[0];
      if (selected) activateTab(selected);
    });
    root.addEventListener("click", event => {
      const link = event.target.closest('a[data-toggle="tab"]');
      if (!link || !root.contains(link)) return;
      event.preventDefault();
      activateTab(link);
    });

    if (root.dataset.adminConfigNative === "true") return;

    root.querySelectorAll(".config-section > form:not(.form-upload, .custom-config-form)").forEach(form => {
      form.addEventListener("submit", async event => {
        event.preventDefault();
        const submit = event.submitter || form.querySelector('[type="submit"]');
        const originalLabel = submit?.value || submit?.textContent || "保存";
        if (submit) {
          submit.disabled = true;
          if (submit.tagName === "INPUT") submit.value = "正在保存…";
          else submit.textContent = "正在保存…";
        }
        const progress = window.AISecEduUI?.notify("正在保存配置…", "progress", {
          duration: 0,
          closeable: false,
          dedupeKey: "admin-config-save",
        });
        try {
          await window.AISecEdu.request("/api/v1/configs", {
            method: "PATCH",
            json: serialize(form),
            unwrap: false,
            timeoutMs: 15000,
          });
          progress?.close();
          showToast("配置已保存并生效。", "success", {duration: 4500});
        } catch (error) {
          progress?.close();
          showToast(error.message || "配置未保存，请检查后重试。", "danger", {
            duration: 7000,
            dedupeKey: "admin-config-save-error",
          });
        } finally {
          if (submit) {
            submit.disabled = false;
            if (submit.tagName === "INPUT") submit.value = originalLabel;
            else submit.textContent = originalLabel;
          }
        }
      });
    });

    const mailAuth = root.querySelector("#mail_useauth");
    const mailCredentials = root.querySelector("#mail_username_password");
    const syncMailCredentials = () => {
      if (mailCredentials && mailAuth) mailCredentials.hidden = !mailAuth.checked;
    };
    mailAuth?.addEventListener("change", syncMailCredentials);
    syncMailCredentials();
  });
})();
