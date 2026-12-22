const FULLSCREEN_KEYBOARD_LOCK_WHITELIST = [
    "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
    "KeyW", "KeyT", "KeyN", "KeyR", "KeyL", "KeyG", "KeyF", "KeyP", "KeyS", "KeyH", "KeyJ",
    "Tab", "Escape"
];

function isNavbarHidden() {
    const navbar = document.querySelector(".navbar");
    return Boolean(navbar && navbar.classList.contains("navbar-hidden"));
}

function hideNavbar() {
    document.querySelectorAll(".navbar").forEach(el => el.classList.add("navbar-hidden"));
    document.querySelectorAll("main").forEach(el => el.classList.add("main-navbar-hidden"));
}

function showNavbar() {
    document.querySelectorAll(".navbar").forEach(el => el.classList.remove("navbar-hidden"));
    document.querySelectorAll("main").forEach(el => el.classList.remove("main-navbar-hidden"));
}

let workspaceNavbarHiddenBeforeFullscreen = false;

function setFullscreenIcon(active) {
    document.querySelectorAll("#fullscreen i, .workspace-fullscreen i").forEach(icon => {
        icon.classList.toggle("fa-compress", active);
        icon.classList.toggle("fa-expand", !active);
    });
}

function workspaceOwnsKeyboard() {
    const active = document.activeElement;
    if (!active || active === document.body || active === document.documentElement) return false;
    if (active.id === "workspace-iframe") return false;
    return true;
}

function safeIframeOrigin(iframe) {
    if (!iframe || !iframe.src || iframe.src === "about:blank") return null;
    try {
        const parsed = new URL(iframe.src, window.location.origin);
        return /^https?:$/.test(parsed.protocol) ? parsed.origin : null;
    } catch (_error) {
        return null;
    }
}

function focusWorkspaceKeyboard() {
    const iframe = document.getElementById("workspace-iframe");
    if (iframe && iframe.contentWindow && !workspaceOwnsKeyboard()) {
        iframe.focus({preventScroll: true});
        const targetOrigin = safeIframeOrigin(iframe);
        if (targetOrigin) {
            iframe.contentWindow.postMessage({type: "aisecedu:focus-remote-keyboard"}, targetOrigin);
        }
    }
}

async function doFullscreen() {
    const shell = document.querySelector(".workspace-shell") || document.documentElement;
    if (!document.fullscreenEnabled || !shell.requestFullscreen) {
        const expanded = isNavbarHidden();
        expanded ? showNavbar() : hideNavbar();
        setFullscreenIcon(!expanded);
        focusWorkspaceKeyboard();
        return;
    }

    if (document.fullscreenElement) {
        if (navigator.keyboard && typeof navigator.keyboard.unlock === "function") {
            navigator.keyboard.unlock();
        }
        await document.exitFullscreen();
        return;
    }

    workspaceNavbarHiddenBeforeFullscreen = isNavbarHidden();
    try {
        await shell.requestFullscreen();
        hideNavbar();
        if (navigator.keyboard && typeof navigator.keyboard.lock === "function") {
            try {
                await navigator.keyboard.lock(FULLSCREEN_KEYBOARD_LOCK_WHITELIST);
            } catch (lockError) {
                if (typeof console !== "undefined" && console.debug) console.debug("keyboard.lock skipped", lockError);
            }
        }
        focusWorkspaceKeyboard();
    } catch (error) {
        workspaceNavbarHiddenBeforeFullscreen ? showNavbar() : hideNavbar();
        setFullscreenIcon(!workspaceNavbarHiddenBeforeFullscreen);
        focusWorkspaceKeyboard();
    }
}

window.WorkspaceFullscreenController = {
    toggle: doFullscreen,
    lockWhitelist: FULLSCREEN_KEYBOARD_LOCK_WHITELIST.slice(),
};

document.addEventListener("fullscreenchange", function () {
    const active = Boolean(document.fullscreenElement);
    setFullscreenIcon(active);
    if (!active) {
        if (navigator.keyboard && navigator.keyboard.unlock) {
            navigator.keyboard.unlock();
        }
        workspaceNavbarHiddenBeforeFullscreen ? hideNavbar() : showNavbar();
    }
    focusWorkspaceKeyboard();
});

function initializeWorkspaceNavigation() {
    const navigation = document.querySelector("[data-workspace-navigation]");
    if (!navigation || !window.DojoLearning) {
        return;
    }

    const toggle = navigation.querySelector(".workspace-navigation-toggle");
    const toggleIcon = navigation.querySelector("[data-workspace-navigation-toggle-icon]");
    const courseSelect = navigation.querySelector("[data-workspace-course]");
    const moduleSelect = navigation.querySelector("[data-workspace-module]");
    const challengeList = navigation.querySelector("[data-workspace-challenges]");
    const status = navigation.querySelector("[data-workspace-navigation-status]");
    const currentDojo = navigation.dataset.currentDojo;
    const currentModule = navigation.dataset.currentModule;
    const currentChallenge = navigation.dataset.currentChallenge;
    let courses = [];

    function setCollapsed(collapsed) {
        navigation.classList.toggle("is-collapsed", collapsed);
        if (window.matchMedia("(max-width: 700px)").matches) {
            navigation.classList.toggle("is-mobile-open", !collapsed);
            const backdrop = document.querySelector("[data-workspace-mobile-backdrop]");
            if (backdrop) backdrop.hidden = collapsed;
        }
        if (toggle) {
            toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
            toggle.setAttribute("title", collapsed ? "展开课程导航" : "收起课程导航");
            toggle.setAttribute("aria-label", collapsed ? "展开课程导航" : "收起课程导航");
        }
        if (toggleIcon) {
            toggleIcon.className = collapsed ? "fas fa-sitemap" : "fas fa-chevron-left";
        }
        if (!window.matchMedia("(max-width: 700px)").matches) {
            localStorage.setItem("workspace_navigation_collapsed", collapsed ? "true" : "false");
        }
        window.dispatchEvent(new CustomEvent("dojo:workspace-panel", {detail: {panel: collapsed ? "workspace" : "navigation"}}));
    }

    function setStatus(message, error) {
        status.textContent = message || "";
        status.style.color = error ? "#ff6b6b" : "#aaa";
    }

    function option(value, label) {
        const element = document.createElement("option");
        element.value = value;
        element.textContent = label || value;
        return element;
    }

    function selectedCourse() {
        return courses.find(course => course.id === courseSelect.value) || null;
    }

    function selectedModule() {
        const course = selectedCourse();
        return course && course.modules.find(module => module.id === moduleSelect.value) || null;
    }

    function setNavigationBusy(busy) {
        courseSelect.disabled = busy;
        moduleSelect.disabled = busy;
        challengeList.querySelectorAll("button").forEach(button => {
            button.disabled = busy || button.dataset.locked === "true" || button.dataset.active === "true";
        });
    }

    async function switchChallenge(course, module, challenge, button) {
        if (button.dataset.active === "true" || button.dataset.locked === "true") {
            return;
        }
        const confirmFn = (window.XJ_SHELL && typeof window.XJ_SHELL.confirm === "function")
            ? window.XJ_SHELL.confirm
            : (window.AISecEduUI && typeof window.AISecEduUI.confirm === "function" ? window.AISecEduUI.confirm : null);
        const confirmed = confirmFn ? await confirmFn(
            `当前运行中的题目环境会被替换。切换到“${challenge.name || challenge.id}”后，可保留的工作区数据和历史回放仍会保留。`,
            {
                title: "切换题目",
                subtitle: `${course.name || course.id} · ${module.name || module.id}`,
                confirmLabel: "切换并启动",
            }
        ) : true;
        if (!confirmed) return;

        if (window.matchMedia("(max-width: 700px)").matches) setCollapsed(true);
        setNavigationBusy(true);
        setStatus(`正在启动 ${challenge.name || challenge.id}…`);
        try {
            const requestKey = typeof crypto !== "undefined" && crypto.randomUUID
                ? crypto.randomUUID()
                : Date.now().toString(36) + "-" + Math.random().toString(36).slice(2) + "-" + Math.random().toString(36).slice(2);
            const response = await CTFd.fetch("/pwncollege_api/v1/docker", {
                method: "POST",
                credentials: "same-origin",
                headers: {
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Prefer": "respond-async",
                    "Idempotency-Key": requestKey
                },
                body: JSON.stringify({
                    dojo: course.id,
                    module: module.id,
                    challenge: challenge.id,
                    practice: false
                })
            });
            if (response.status === 403) {
                window.location = CTFd.config.urlRoot + "/login?next=" + encodeURIComponent(window.location.pathname + window.location.search);
                return;
            }
            let result = await response.json();
            if (result && result.accepted && result.operationId) {
                if (window.AISecEduWorkspaceLifecycle && typeof window.AISecEduWorkspaceLifecycle.waitOperation === "function") {
                    result = await window.AISecEduWorkspaceLifecycle.waitOperation(result.operationId);
                } else {
                    const deadline = Date.now() + 300000;
                    while (Date.now() < deadline) {
                        const opResp = await CTFd.fetch("/pwncollege_api/v1/docker/operations/" + result.operationId, {
                            method: "GET",
                            credentials: "same-origin",
                            cache: "no-store",
                            headers: {"Accept": "application/json"}
                        });
                        const opPayload = await opResp.json();
                        const job = opPayload && opPayload.operation;
                        if (job && (job.status === "succeeded" || job.status === "failed")) {
                            if (job.status === "failed") {
                                throw new Error(job.error || (job.result && job.result.error) || "切换练习失败。");
                            }
                            result = job.result || {success: true};
                            break;
                        }
                        await new Promise(resolve => setTimeout(resolve, 1000 + Math.random() * 500));
                    }
                }
            }
            if (!result.success) {
                throw new Error(result.error || "切换练习失败。");
            }
            const nextParams = new URLSearchParams(window.location.search);
            nextParams.set("dojo", course.id);
            nextParams.set("module", module.id);
            nextParams.set("challenge", challenge.id);
            window.location.assign(`/workspace?${nextParams.toString()}`);
        } catch (error) {
            setNavigationBusy(false);
            setStatus(error.message || "切换练习失败。", true);
        }
    }

    function renderChallenges() {
        const course = selectedCourse();
        const module = selectedModule();
        challengeList.replaceChildren();
        if (!course || !module) {
            setStatus("此单元没有可用练习。");
            return;
        }

        const items = module.publishedItems || [];
        items.forEach(challenge => {
            const active = course.id === currentDojo && module.id === currentModule && challenge.id === currentChallenge;
            const button = document.createElement("button");
            button.type = "button";
            button.className = "workspace-navigation-challenge" + (active ? " is-active" : "");
            button.dataset.active = active ? "true" : "false";
            button.dataset.locked = challenge.locked ? "true" : "false";
            button.disabled = active || Boolean(challenge.locked);
            const icon = document.createElement("i");
            icon.className = challenge.locked ? "fas fa-lock" : challenge.completed ? "fas fa-flag" : "far fa-flag";
            const label = document.createElement("span");
            label.textContent = challenge.name || challenge.id;
            button.append(icon, label);
            button.addEventListener("click", function () {
                switchChallenge(course, module, challenge, button);
            });
            challengeList.appendChild(button);
        });
        setStatus(items.length ? `${items.length} 个练习` : "此单元没有可用练习。");
    }

    function renderModules(preferredModule) {
        const course = selectedCourse();
        moduleSelect.replaceChildren();
        (course && course.modules || []).forEach(module => {
            moduleSelect.appendChild(option(module.id, module.name || module.id));
        });
        const requested = (course && course.modules || []).find(module => module.id === preferredModule);
        if (requested) {
            moduleSelect.value = requested.id;
        }
        renderChallenges();
    }

    async function loadCourses() {
        try {
            const response = await window.DojoLearning.request("/learning/overview?view=navigation");
            courses = response.courses || [];
            courseSelect.replaceChildren();
            courses.forEach(course => {
                courseSelect.appendChild(option(course.id, course.name || course.id));
            });
            const activeCourse = courses.find(course => course.id === currentDojo);
            if (activeCourse) {
                courseSelect.value = activeCourse.id;
            }
            renderModules(activeCourse ? currentModule : null);
        } catch (error) {
            setStatus(error.message || "无法加载课程导航。", true);
        }
    }

    if (toggle) {
        toggle.addEventListener("click", function () {
            setCollapsed(!navigation.classList.contains("is-collapsed"));
        });
    }
    if (courseSelect) {
        courseSelect.addEventListener("change", function () {
            renderModules(null);
        });
    }
    if (moduleSelect) {
        moduleSelect.addEventListener("change", renderChallenges);
    }
    if (!navigation.closest("#xj-left-spine")) {
        setCollapsed(window.matchMedia("(max-width: 700px)").matches || localStorage.getItem("workspace_navigation_collapsed") === "true");
    }
    loadCourses();
}

function initializeWorkspaceMobilePanels() {
    const controls = Array.from(document.querySelectorAll("[data-workspace-mobile-panel]"));
    if (!controls.length) return;
    const navigation = document.querySelector("[data-workspace-navigation]");
    const backdrop = document.querySelector("[data-workspace-mobile-backdrop]");
    const tutor = document.querySelector("[data-learning-tutor]");
    const media = window.matchMedia("(max-width: 700px)");
    const background = [document.querySelector(".challenge-workspace"), document.querySelector(".product-navbar")].filter(Boolean);
    let previousFocus = null;
    let priorInert = null;

    function syncNavigationFocus() {
        if (!navigation) return;
        const open = media.matches && navigation.classList.contains("is-mobile-open");
        navigation.inert = media.matches && !open;
        if (open) {
            navigation.setAttribute("role", "dialog");
            navigation.setAttribute("aria-modal", "true");
            navigation.setAttribute("aria-label", "课程导航");
            if (!priorInert) {
                previousFocus = document.activeElement;
                priorInert = background.map(element => element.inert);
                background.forEach(element => { element.inert = true; });
                navigation.querySelector(".workspace-navigation-toggle")?.focus({preventScroll: true});
            }
        } else {
            navigation.removeAttribute("role");
            navigation.removeAttribute("aria-modal");
            if (priorInert) {
                background.forEach((element, index) => { element.inert = priorInert[index]; });
                priorInert = null;
                if (previousFocus?.isConnected && !previousFocus.closest("[inert]")) previousFocus.focus({preventScroll: true});
                previousFocus = null;
            }
        }
    }

    function mark(panel) {
        controls.forEach(button => {
            const active = button.dataset.workspaceMobilePanel === panel;
            button.classList.toggle("is-active", active);
            button.setAttribute("aria-pressed", active ? "true" : "false");
        });
        syncNavigationFocus();
    }

    function closeTutor() {
        const toggle = tutor && tutor.querySelector(".learning-tutor-toggle");
        if (tutor && !tutor.classList.contains("is-collapsed")) toggle?.click();
    }

    function select(panel) {
        if (panel === "navigation") {
            closeTutor();
            navigation?.classList.remove("is-collapsed");
            navigation?.classList.add("is-mobile-open");
            navigation?.querySelector(".workspace-navigation-toggle")?.setAttribute("aria-expanded", "true");
            if (backdrop) backdrop.hidden = false;
        } else {
            navigation?.classList.add("is-collapsed");
            navigation?.classList.remove("is-mobile-open");
            navigation?.querySelector(".workspace-navigation-toggle")?.setAttribute("aria-expanded", "false");
            if (backdrop) backdrop.hidden = true;
            if (panel === "tutor" && tutor?.classList.contains("is-collapsed")) {
                tutor.querySelector(".learning-tutor-toggle")?.click();
            } else if (panel !== "tutor") {
                closeTutor();
            }
        }
        mark(panel);
    }

    controls.forEach(button => button.addEventListener("click", () => select(button.dataset.workspaceMobilePanel)));
    backdrop?.addEventListener("click", () => select("workspace"));
    window.addEventListener("dojo:workspace-panel", event => {
        if (!window.matchMedia("(max-width: 700px)").matches) return;
        mark(event.detail && event.detail.panel || "workspace");
    });
    let removeMobileEsc = null;
    function syncMobileEsc(open) {
        if (removeMobileEsc) {
            removeMobileEsc();
            removeMobileEsc = null;
        }
        const escStack = window.XJ_SHELL && window.XJ_SHELL.escStack;
        if (open && escStack && typeof escStack.push === "function") {
            removeMobileEsc = escStack.push("workspace-mobile-nav", 4, () => {
                select("workspace");
                return true;
            });
        }
    }

    document.addEventListener("keydown", event => {
        if (!media.matches) return;
        if (event.key === "Tab" && priorInert) {
            const focusable = [...navigation.querySelectorAll("button:not([disabled]),select:not([disabled]),a[href],[tabindex='0']")].filter(element => element.getClientRects().length);
            const first = focusable[0];
            const last = focusable[focusable.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last?.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first?.focus();
            }
        }
    });
    media.addEventListener("change", () => {
        syncNavigationFocus();
        syncMobileEsc(media.matches && Boolean(navigation && navigation.classList.contains("is-mobile-open")));
    });
    syncNavigationFocus();
    syncMobileEsc(media.matches && Boolean(navigation && navigation.classList.contains("is-mobile-open")));
}

document.addEventListener("DOMContentLoaded", () => {
    if (new URLSearchParams(window.location.search).has("hide-navbar")) {
        hideNavbar();
    }
    document.querySelectorAll(".close-link, footer").forEach(el => {
        el.style.display = "none";
    });
    initializeWorkspaceNavigation();
    initializeWorkspaceMobilePanels();

    const searchParams = new URLSearchParams(window.location.search);
    if (searchParams.get("detached") === "1" && typeof BroadcastChannel === "function") {
        const shell = document.querySelector(".workspace-shell");
        const sessionId = searchParams.get("session") || (shell && shell.dataset.xjChallenge) || "default";
        const labSync = new BroadcastChannel("xj:lab:sync:v1");
        const activeTab = () => {
            const btn = document.querySelector(".workspace-service.active");
            return btn ? String(btn.getAttribute("data-service") || "desktop").split(":")[0] : "desktop";
        };
        const emitState = (type) => {
            try {
                labSync.postMessage({ type, sessionId, activeTab: activeTab(), ts: Date.now() });
            } catch (_err) {}
        };
        emitState("lab.detached.ready");
        const hb = window.setInterval(() => emitState("lab.detached.heartbeat"), 2000);
        const closeDetached = () => {
            window.clearInterval(hb);
            emitState("lab.detached.closed");
            try { labSync.close(); } catch (_err) {}
        };
        window.addEventListener("pagehide", closeDetached, { once: true });
        window.addEventListener("beforeunload", closeDetached, { once: true });
        labSync.addEventListener("message", async event => {
            const msg = event.data;
            if (!msg || msg.sessionId !== sessionId || msg.type !== "lab.prose.inject") return;
            try {
                const consoleInst = window.AISecEduRemoteConsole && window.AISecEduRemoteConsole.forElement(shell);
                if (msg.action === "clipboard" || msg.action === "type-text") {
                    if (consoleInst && typeof consoleInst.paste === "function") {
                        await consoleInst.paste(msg.payload);
                    }
                } else if (consoleInst && typeof consoleInst.command === "function") {
                    await consoleInst.command("chord", { name: msg.action });
                }
                labSync.postMessage({ type: "lab.prose.ack", sessionId, requestId: msg.requestId, ok: true });
            } catch (err) {
                labSync.postMessage({ type: "lab.prose.ack", sessionId, requestId: msg.requestId, ok: false, error: err && err.message ? err.message : "注入失败" });
            }
        });
    }

    if (typeof channel !== "undefined" && channel && typeof channel.addEventListener === "function") {
        channel.addEventListener("message", event => {
            if (window.AISecEduWorkspaceLifecycle && typeof window.AISecEduWorkspaceLifecycle.refresh === "function") {
                window.AISecEduWorkspaceLifecycle.refresh();
            } else {
                window.dispatchEvent(new CustomEvent("aisecedu:workspace-status", { detail: event.data || {} }));
            }
            if (window.XJ_SHELL && typeof window.XJ_SHELL.toast === "function") {
                window.XJ_SHELL.toast({ message: "实训会话状态已在其他标签页更新。", variant: "info", dedupeKey: "workspace-sync" });
            }
        });
    }
});
