import base64
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import time
from types import SimpleNamespace


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load_module(name, rel_path):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _read_text(rel_path):
    return (REPO_ROOT / rel_path).read_text(encoding="utf-8")


class _FakeRedis:
    def __init__(self):
        self.store = {}
        self.expiry = {}

    def _purge(self, key):
        exp = self.expiry.get(key)
        if exp is not None and time.time() >= exp:
            self.store.pop(key, None)
            self.expiry.pop(key, None)

    def get(self, key):
        self._purge(key)
        return self.store.get(key)

    def set(self, key, value, nx=False, ex=None):
        self._purge(key)
        if nx and key in self.store:
            return False
        self.store[key] = str(value)
        if ex is not None:
            self.expiry[key] = time.time() + float(ex)
        return True

    def delete(self, *keys):
        removed = 0
        for key in keys:
            if key in self.store:
                removed += 1
            self.store.pop(key, None)
            self.expiry.pop(key, None)
        return removed

    def incr(self, key):
        self._purge(key)
        val = int(self.store.get(key, "0")) + 1
        self.store[key] = str(val)
        return val

    def expire(self, key, seconds):
        if key in self.store:
            self.expiry[key] = time.time() + float(seconds)
        return True

    def eval(self, _script, _numkeys, key, token):
        self._purge(key)
        if self.store.get(key) == token:
            self.delete(key)
            return 1
        return 0

    def pipeline(self, transaction=False):
        ops = []

        class _Pipe:
            def incr(self_inner, k):
                ops.append(("incr", k))

            def expire(self_inner, k, s):
                ops.append(("expire", k, s))

            def execute(self_inner):
                out = []
                for op in ops:
                    if op[0] == "incr":
                        out.append(self.incr(op[1]))
                    elif op[0] == "expire":
                        out.append(self.expire(op[1], op[2]))
                return out

        return _Pipe()


def test_coursework_drops_global_assignment_lock_and_uses_3phase():
    api_src = _read_text("dojo_plugin/api/v1/coursework.py")
    assert "assignment_for_student(assignment_id, user, lock=False)" in api_src
    assert "assignment_for_student(assignment_id, user, lock=True)" not in api_src
    assert "release_db_session(db.session, commit=True)" in api_src
    assert 'body.get("asyncGrade") is True' in api_src
    assert "batch_student_assignment_views(rows, user)" in api_src

    cw_src = _read_text("dojo_plugin/coursework.py")
    assert "def batch_student_assignment_views(" in cw_src
    assert "def snapshot_open_grade_inputs(" in cw_src
    assert "def grade_submission_by_id(" in cw_src
    assert "precomputed_ai=None" in cw_src

    js_src = _read_text("dojo_theme/static/js/dojo/learning-assignment.js")
    assert "asyncGrade: true" in js_src
    assert "PENDING_POLL_INTERVAL_MS = 1500" in js_src
    assert 'assessmentState === "PENDING"' in js_src
    assert "startPendingGradePoll()" in js_src


def test_learning_routes_and_assessment_3phase_zero_db_hold():
    assess_src = _read_text("dojo_plugin/learning/assessment.py")
    assert "release_db=False" in assess_src
    assert "release_db_session(db.session, commit=True)" in assess_src
    assert assess_src.index("release_db_session(db.session, commit=True)") < assess_src.index("container_snapshot(")

    route_src = _read_text("dojo_plugin/api/v1/learning_routes/student_and_tutor.py")
    assert "assess_attempt(attempt, release_db=True)" in route_src
    assert 'check_ai_rate_limit("tutor"' in route_src
    assert 'check_ai_rate_limit("guide"' in route_src
    assert "redis_lease(f\"lock:ai_turn:{user_id}:tutor:{attempt_id}\"" in route_src
    assert 'result["workspace"] = student_agent_snapshot(user) if agent_actions else snapshot' in route_src

    prefetch_src = _read_text("dojo_plugin/learning/solution_prefetch.py")
    assert "learning.solution_prefetch" in prefetch_src
    assert "release_db_session(db.session, commit=False)" in prefetch_src


def test_bounded_exec_run_caps_infinite_stdout_and_kills_pgid():
    snap = _load_module("test_snapshot_exec", "dojo_plugin/learning/snapshot_exec.py")
    killed_cmds = []

    class _FakeApi:
        def exec_create(self, cid, **kwargs):
            if isinstance(kwargs["cmd"], list) and "kill -TERM" in " ".join(kwargs["cmd"]):
                killed_cmds.append(kwargs["cmd"])
                return {"Id": "kill-exec"}
            return {"Id": "main-exec"}

        def exec_start(self, exec_id, stream=False, demux=False, detach=False):
            if detach:
                return b""

            def _gen():
                for _ in range(100):
                    yield b"A" * 65536

            return _gen()

        def exec_inspect(self, exec_id):
            if exec_id == "main-exec":
                return {"Running": True, "Pid": 4242, "ExitCode": None}
            return {"Running": False, "ExitCode": 0}

    container = SimpleNamespace(id="cid-1", client=SimpleNamespace(api=_FakeApi()))
    res = snap.bounded_exec_run(container, ["/challenge/check"], user="1000", max_output_bytes=128 * 1024)
    assert res.truncated is True
    assert snap.OUTPUT_LIMIT_MARKER in res.output
    assert len(res.output) == 128 * 1024 + len(snap.OUTPUT_LIMIT_MARKER)
    assert len(killed_cmds) == 1

    lab_src = _read_text("dojo_plugin/lab_environments.py")
    assert "prlimit" not in lab_src
    assert "pg_try_advisory_xact_lock" not in lab_src
    assert "redis_lease(f'lock:lab_env:{user.id}'" in lab_src
    assert "bounded_exec_run(" in lab_src
    assert "preloaded_review=review_map.get(row_key)" in lab_src


def test_single_shot_container_snapshot_python_and_posix_fallback():
    snap = _load_module("test_snapshot_exec_2", "dojo_plugin/learning/snapshot_exec.py")

    script = snap._POSIX_FALLBACK_SCRIPT
    idx_dojo = script.index("/run/dojo/bin/python3")
    idx_local = script.index("/usr/local/bin/python3")
    idx_usr = script.index("/usr/bin/python3")
    assert idx_dojo < idx_local < idx_usr
    assert "realpath" in snap._PYTHON_SNAPSHOT_SCRIPT
    assert 'startswith("/challenge/")' in snap._PYTHON_SNAPSHOT_SCRIPT

    json_payload = {
        "format": "python-json",
        "identity": {"exitCode": 0, "output": "pwd=/challenge\nuid=1000(hacker)"},
        "processes": {"exitCode": 0, "output": "1 0 root S 00:01 sleep"},
        "ports": {"exitCode": 0, "output": ""},
        "resources": {"exitCode": 0, "output": ""},
        "workspaceChanges": {"exitCode": 0, "output": ""},
        "guestProgressRaw": '{"step":1}',
        "tree": {
            "available": True,
            "files": [
                {
                    "path": "app.py",
                    "size": 12,
                    "modified": "2026-12-10T00:00:00Z",
                    "b64": base64.b64encode(b"print('hi')\n").decode("ascii"),
                }
            ],
            "symlinks": [{"path": "link", "modified": "2026-12-10T00:00:00Z", "target": "app.py"}],
            "omittedFiles": 0,
        },
    }

    class _MockContainer:
        def __init__(self, out_bytes):
            self.calls = 0
            self.out_bytes = out_bytes

        def exec_run(self, cmd, **kwargs):
            self.calls += 1
            return SimpleNamespace(exit_code=0, output=self.out_bytes)

    c1 = _MockContainer(json.dumps(json_payload).encode("utf-8"))
    res1 = snap.single_shot_container_snapshot(c1, include_files=True)
    assert c1.calls == 1
    assert res1["format"] == "python-json"
    decoded = snap.decode_snapshot_tree(
        res1["tree"],
        content_budget=10000,
        file_view_fn=lambda rel, raw, size, modified: {
            "path": rel, "size": size, "modified": modified, "kind": "text", "content": raw.decode("utf-8"),
        },
    )
    assert decoded["available"] is True
    assert decoded["files"][0]["content"] == "print('hi')\n"
    assert decoded["files"][1]["kind"] == "symlink"

    sep = snap._POSIX_SEP
    b64_hello = base64.b64encode(b"hello").decode("ascii")
    posix_out = (
        f"{sep}IDENTITY\npwd=/challenge\n"
        f"{sep}PROCESSES\npid 1\n"
        f"{sep}PORTS\n\n"
        f"{sep}RESOURCES\n\n"
        f"{sep}WORKSPACE\n\n"
        f"{sep}GUEST\n\n"
        f"{sep}FILES\n5\t1700000000.0\t/challenge/readme.txt\t{b64_hello}\n"
        f"{sep}SYMLINKS\n1700000000.0\t/challenge/ref\treadme.txt\n"
    ).encode("utf-8")
    c2 = _MockContainer(posix_out)
    res2 = snap.single_shot_container_snapshot(c2, include_files=True)
    assert c2.calls == 1
    assert res2["format"] == "posix-sh"
    assert res2["tree"]["files"][0]["path"] == "readme.txt"
    assert res2["tree"]["files"][0]["b64"] == b64_hello

    old_flag = os.environ.get("DOJO_SNAPSHOT_SINGLE_EXEC")
    try:
        os.environ["DOJO_SNAPSHOT_SINGLE_EXEC"] = "0"
        assert snap.single_shot_container_snapshot(c1) is None
    finally:
        if old_flag is None:
            os.environ.pop("DOJO_SNAPSHOT_SINGLE_EXEC", None)
        else:
            os.environ["DOJO_SNAPSHOT_SINGLE_EXEC"] = old_flag


def test_ai_cache_keys_circuit_breaker_lock_and_pooled_session():
    ai_cache = _load_module("test_ai_cache", "dojo_plugin/learning/ai_cache.py")
    fake_redis = _FakeRedis()
    ai_cache.get_ai_redis = lambda: fake_redis

    k1 = ai_cache.tutor_reply_cache_key(10, 2, "v1", "What is ASLR??  ", "abc")
    k2 = ai_cache.tutor_reply_cache_key(10, 2, "v1", "  what is   aslr", "abc")
    assert k1 == k2

    acquired1, tok1 = ai_cache.acquire_redis_lock("lock:test:1", ttl_seconds=30)
    acquired2, _tok2 = ai_cache.acquire_redis_lock("lock:test:1", ttl_seconds=30)
    assert acquired1 is True
    assert acquired2 is False
    ai_cache.release_redis_lock("lock:test:1", "wrong-token")
    assert fake_redis.get("lock:test:1") == tok1
    ai_cache.release_redis_lock("lock:test:1", tok1)
    assert fake_redis.get("lock:test:1") is None

    assert ai_cache.circuit_is_open("deepseek") is False
    for _ in range(4):
        assert ai_cache.circuit_record_failure("deepseek", threshold=5, cooldown_seconds=2) is False
    assert ai_cache.circuit_record_failure("deepseek", threshold=5, cooldown_seconds=2) is True
    assert ai_cache.circuit_is_open("deepseek") is True
    fake_redis.set("cb:deepseek:open_until", f"{time.time() - 1:.3f}", ex=60)
    assert ai_cache.circuit_is_open("deepseek") is False
    assert ai_cache.circuit_is_open("deepseek") is True
    ai_cache.circuit_record_success("deepseek")
    assert ai_cache.circuit_is_open("deepseek") is False

    s1 = ai_cache.get_http_session("deepseek")
    s2 = ai_cache.get_http_session("deepseek")
    assert s1 is s2

    intel_src = _read_text("dojo_plugin/learning/intelligence.py")
    assert "iter_content(chunk_size=8192)" in intel_src
    assert "iter_content(chunk_size=1)" not in intel_src
    assert 'get_http_session("deepseek")' in intel_src
    assert '"is_gui_challenge"' in intel_src


def test_screen_ocr_in_memory_tar_and_png_sha256_cache(monkeypatch):
    ai_cache = _load_module("dojo_plugin.learning.ai_cache", "dojo_plugin/learning/ai_cache.py")
    _load_module("dojo_plugin.learning.snapshot_exec", "dojo_plugin/learning/snapshot_exec.py")
    ocr_mod = _load_module("dojo_plugin.learning.screen_ocr", "dojo_plugin/learning/screen_ocr.py")

    fake_redis = _FakeRedis()
    monkeypatch.setattr(ai_cache, "get_ai_redis", lambda: fake_redis)
    monkeypatch.setattr(ocr_mod, "cache_get_json", ai_cache.cache_get_json)
    monkeypatch.setattr(ocr_mod, "cache_set_json", ai_cache.cache_set_json)

    png_bytes = b"\x89PNG\r\n\x1a\nfake-screenshot-bytes"
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tf:
        info = tarfile.TarInfo("shot.png")
        info.size = len(png_bytes)
        tf.addfile(info, io.BytesIO(png_bytes))
    tar_raw = tar_buf.getvalue()

    class _Container:
        def exec_run(self, cmd, **kwargs):
            return SimpleNamespace(exit_code=0, output=b"")

        def get_archive(self, path):
            return [tar_raw], {}

    tesseract_calls = []

    def _fake_run(cmd, input=None, capture_output=True, timeout=12):
        tesseract_calls.append((cmd, input))
        return SimpleNamespace(returncode=0, stdout=b"OllyDbg EAX=00401000\n")

    monkeypatch.setattr(ocr_mod.subprocess, "run", _fake_run)
    first = ocr_mod.screen_text(_Container())
    second = ocr_mod.screen_text(_Container())
    assert first == "OllyDbg EAX=00401000"
    assert second == "OllyDbg EAX=00401000"
    assert len(tesseract_calls) == 1
    assert tesseract_calls[0][0][:3] == ["/usr/bin/tesseract", "stdin", "stdout"]


def test_file_preview_caches_meta_and_rendered_jpeg(tmp_path):
    fp_src = _read_text("dojo_plugin/agent_runtime/file_preview.py")
    assert "_meta_cache_path" in fp_src
    assert "_page_cache_path" in fp_src
    assert "def pregenerate_docx_preview(" in fp_src
    assert "_write_atomic(" in fp_src


def test_skills_single_yaml_parse_mtime_cache_and_no_circular_http():
    skills_src = _read_text("dojo_plugin/agent_runtime/skills.py")
    assert "def _parse_skill_full(" in skills_src
    assert "_BUILTIN_CATALOG_CACHE" in skills_src
    assert "_BUILTIN_SKILL_CACHE" in skills_src
    assert "def merged_skill_catalog(" in skills_src

    routes_src = _read_text("dojo_plugin/api/v1/teaching_routes/skills_and_threads.py")
    assert "merged_skill_catalog(user)" in routes_src
    assert "/api/integration/skills" not in routes_src

    metrics_src = _read_text("dojo_plugin/agent_runtime/metrics.py")
    assert "_METRICS_CACHE_TTL_SECONDS" in metrics_src
    assert "get_ai_redis" in metrics_src


def test_jobs_payloads_delta_throttle_and_worker_count1_pel_fix():
    payloads_src = _read_text("dojo_plugin/agent_runtime/jobs_payloads.py")
    assert "DELTA_FLUSH_INTERVAL_SECONDS = 0.30" in payloads_src
    assert "def _merge_delta_events(" in payloads_src
    assert 'get_http_session("agent-runtime")' in payloads_src

    worker_src = _read_text("dojo_plugin/agent_runtime/jobs_worker.py")
    assert "count=1," in worker_src
    assert 'min_idle_ms = max(120_000,' in worker_src
    assert 'WORKER_LIVENESS_TTL_SECONDS' in worker_src
    assert "job.kind == 'coursework.grade'" in worker_src
    assert "job.kind == 'learning.solution_prefetch'" in worker_src

    pj_src = _read_text("dojo_plugin/agent_runtime/provider_journal.py")
    assert "TeachingAgentEventOutbox.payload[\"callId\"].astext.in_(tuple(call_ids))" in pj_src


def test_deepseek_harness_compile_bypass_and_fifo_queue():
    script = r"""
import { register } from 'node:module';
register('data:text/javascript,' + encodeURIComponent(`
  export async function resolve(specifier, context, nextResolve) {
    if (specifier.startsWith('@deepseek-ai/')) {
      return {
        shortCircuit: true,
        url: 'data:text/javascript,export const NativeToolExecutor = class {}; export const ToolExecutor = class {}; export const createTool = () => ({}); export default {};',
      };
    }
    return nextResolve(specifier, context);
  }
`));
const { createService } = await import('./services/deepseek-harness/server.mjs');
let releaseFirst;
const firstStarted = new Promise(r => { releaseFirst = r; });
let finishFirst;
const firstDone = new Promise(r => { finishFirst = r; });
let calls = 0;
const engine = {
  async turn(messages, signal) {
    calls += 1;
    if (calls === 1) {
      releaseFirst();
      await firstDone;
      return { text: 'first', model: 'deepseek', usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 } };
    }
    return { text: 'second', model: 'deepseek', usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 } };
  },
};
const server = createService({
  secret: 'unit-test-secret-0123456789',
  engine,
  maxConcurrentTurns: 1,
  maxQueued: 1,
  queueWaitTimeoutMs: 5000,
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const { port } = server.address();
const base = `http://127.0.0.1:${port}`;
const headers = { Authorization: 'Bearer unit-test-secret-0123456789', 'Content-Type': 'application/json' };
const body = JSON.stringify({ messages: [{ role: 'user', content: 'hi' }] });
const p1 = fetch(`${base}/v1/turn`, { method: 'POST', headers, body });
await firstStarted;
const p2 = fetch(`${base}/v1/turn`, { method: 'POST', headers, body });
await new Promise(r => setTimeout(r, 30));
const p3 = await fetch(`${base}/v1/turn`, { method: 'POST', headers, body });
if (p3.status !== 503) throw new Error(`Expected 503 overflow, got ${p3.status}`);
const compileRes = await fetch(`${base}/v1/courseware-compile`, {
  method: 'POST',
  headers,
  body: JSON.stringify({ invalid: true }),
});
if (compileRes.status !== 400) throw new Error(`Expected compile route to bypass turn gate with 400, got ${compileRes.status}`);
finishFirst();
const [r1, r2] = await Promise.all([p1, p2]);
if (r1.status !== 200 || r2.status !== 200) throw new Error(`Expected 200/200, got ${r1.status}/${r2.status}`);
server.close();
console.log('HARNESS_OK');
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert "HARNESS_OK" in proc.stdout

    engine_src = _read_text("services/deepseek-harness/engine.mjs")
    assert "warmImageEnginePromise" in engine_src
    assert "getWarmImageEngine" in engine_src


def test_agent_runtime_journal_coalescing_gates_and_caches():
    journal_src = _read_text("services/agent-runtime/lib/ai/provider-transport-journal.ts")
    assert "AGENT_JOURNAL_COALESCE_BYTES" in journal_src
    assert "flushJournalFrame" in journal_src
    assert "if (pendingJournalBytes > 0 && !active.journalFailure)" in journal_src

    gate_src = _read_text("services/agent-runtime/lib/ai/model-call-gate.ts")
    assert "export const interactiveModelGate" in gate_src
    assert "export const batchModelGate" in gate_src
    assert "64," in gate_src
    assert "24," in gate_src

    skills_ts = _read_text("services/agent-runtime/lib/server/agent-skills.ts")
    assert "builtinEntriesCache" in skills_ts
    assert "builtinSkillBodyCache" in skills_ts

    loader_ts = _read_text("services/agent-runtime/lib/prompts/loader.ts")
    assert "snippetCache" in loader_ts
    assert "promptCache" in loader_ts
    assert "staticPrefix + interpolateVariables(" in loader_ts


def test_courseware_inspector_warm_context_pool_and_50_run_recycle():
    script = r"""
import { InspectionQueue } from './services/courseware-inspector/queue.mjs';
import { inspectCourseware } from './services/courseware-inspector/inspector.mjs';

const q = new InspectionQueue();
if (q.concurrency !== 4) throw new Error(`Expected default concurrency 4, got ${q.concurrency}`);

let createdContexts = 0;
let closedContexts = 0;
const fakePng = Buffer.from('89504e470d0a1a0a', 'hex');
const browser = {
  async newContext() {
    createdContexts += 1;
    let closed = false;
    return {
      async route() {},
      async newPage() {
        return {
          on() {},
          off() {},
          isClosed: () => closed,
          async goto() { return { ok: () => true, status: () => 200 }; },
          async waitForFunction() {},
          async evaluate(fn, arg) {
            if (arg && typeof arg === 'object' && 'encoded' in arg) return [];
            if (Array.isArray(arg)) return { issues: [], text: [], pathFills: [], renderedCharts: 0 };
            return undefined;
          },
          locator() { return { screenshot: async () => fakePng, first: () => ({ waitFor: async () => {} }) }; },
          async addStyleTag() { return { evaluate: async () => {} }; },
        };
      },
      async close() { closed = true; closedContexts += 1; },
    };
  },
};

const sample = { page: { schema: 'courseware-page-v2', visual: { kind: 'diagram' }, beats: [{ id: 'b1' }] } };
const opts = { data: sample, renderOrigin: 'http://127.0.0.1:3000', serviceToken: 't'.repeat(32) };
await inspectCourseware(browser, opts);
await inspectCourseware(browser, opts);
await inspectCourseware(browser, opts);
if (createdContexts !== 1) throw new Error(`Expected 1 reused context for 3 runs, got ${createdContexts}`);
if (closedContexts !== 0) throw new Error(`Expected 0 closed contexts before max runs, got ${closedContexts}`);
console.log('INSPECTOR_OK');
"""
    env = {**os.environ, "INSPECTOR_CONTEXT_MAX_RUNS": "50"}
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert "INSPECTOR_OK" in proc.stdout
