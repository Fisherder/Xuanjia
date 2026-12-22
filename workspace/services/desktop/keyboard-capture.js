import UI from "./ui.js";
import * as util from "../core/input/util.js";

window.AISecEduNoVNC = { UI, util };

const VALID_CHANNELS = new Set(["xuanjia:console-v2", "xuanjia:console-v1"]);
const NONCE_PATTERN = /^[a-f0-9]{32,64}$/;

function resolveParentOrigin() {
    if (typeof window.XuanjiaConsoleParentOrigin === "string" && /^https?:\/\//.test(window.XuanjiaConsoleParentOrigin)) {
        return window.XuanjiaConsoleParentOrigin;
    }
    if (typeof document !== "undefined" && document.referrer) {
        try {
            const parsed = new URL(document.referrer);
            if (parsed.protocol === "http:" || parsed.protocol === "https:") {
                return parsed.origin;
            }
        } catch (_) {
        }
    }
    const loc = window.location || (typeof location !== "undefined" ? location : null);
    if (loc && typeof loc.origin === "string" && /^https?:\/\//.test(loc.origin)) {
        return loc.origin;
    }
    return "";
}

if (window.parent !== window) {
    let bootstrapped = false;
    const expectedOrigin = resolveParentOrigin();

    const initialize = async (event) => {
        if (bootstrapped || event.source !== window.parent) return;
        if (!/^https?:\/\//.test(event.origin)) return;
        const selfOrigin = (window.location && window.location.origin) || (typeof location !== "undefined" && location.origin) || "";
        if (expectedOrigin && event.origin !== selfOrigin && event.origin !== expectedOrigin) return;
        if (!VALID_CHANNELS.has(event.data?.channel) || event.data?.type !== "init") return;
        if (!NONCE_PATTERN.test(event.data?.nonce || "")) return;

        bootstrapped = true;
        window.removeEventListener("message", initialize);
        window.XuanjiaConsoleParentOrigin = event.origin;
        window.__XuanjiaConsolePendingInit = { origin: event.origin, data: event.data };
        try {
            await import("./aisecedu-console-frame.js");
        } catch (_) {
            document.documentElement.dataset.consoleBridge = "module-unavailable";
        }
    };

    window.addEventListener("message", initialize);
    window.parent.postMessage({ channel: "xuanjia:console-v2", type: "hello", protocolVersion: 2 }, expectedOrigin || "/");
} else {
    const script = document.createElement("script");
    script.src = new URL("/workspace/console-bootstrap.js", window.location.origin).toString();
    script.dataset.consoleFrame = "1";
    document.head.append(script);
}
