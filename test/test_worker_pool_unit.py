"""Unit tests for multi-stream Redis worker consumption and stream rerouting."""

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from _source_tree import parse_module_tree


ROOT = Path(__file__).resolve().parents[1]
JOBS_PATH = ROOT / "dojo_plugin" / "agent_runtime" / "jobs.py"


def _jobs_namespace(extra=None):
    tree = parse_module_tree("dojo_plugin/agent_runtime/jobs.py")
    selected = [
        node
        for node in tree.body
        if (
            isinstance(node, ast.FunctionDef)
            and node.name
            in {
                "_stream_for_job_kind",
                "_stream_for_job",
                "parse_worker_streams",
                "ensure_group",
                "_reroute_queued_job_message",
                "_consume_stream_message",
                "consume_jobs",
            }
        )
        or (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id
            in {
                "STREAM",
                "CODING_STREAM",
                "AUTHORING_STREAM",
                "MATERIAL_INDEX_STREAM",
                "MATERIAL_STREAM",
                "SUPPORTED_STREAMS",
                "GROUP",
                "AUTHORING_JOB_KINDS",
            }
        )
    ]
    ns = {
        "json": json,
        "time": __import__("time"),
        "logger": SimpleNamespace(info=lambda *_, **__: None, exception=lambda *_, **__: None),
        "redis": SimpleNamespace(ResponseError=RuntimeError),
        "set_background_trace_context": lambda *_: None,
        "clear_background_trace_context": lambda: None,
        "_new_worker_id": lambda: "worker-1",
        "_start_worker_liveness_heartbeat": lambda *_: (SimpleNamespace(set=lambda: None), SimpleNamespace(join=lambda **_: None)),
        "_clear_worker_liveness": lambda *_: None,
        "recover_expired_jobs": lambda **_: None,
        "recover_unleased_queued_jobs": lambda: None,
        "publish_pending_outbox": lambda: None,
    }
    if extra:
        ns.update(extra)
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(JOBS_PATH), "exec"), ns)
    return ns


def test_parse_worker_streams_validates_and_deduplicates():
    ns = _jobs_namespace()
    parse = ns["parse_worker_streams"]
    assert parse("teaching:jobs, teaching:coding-review, teaching:jobs") == (
        "teaching:jobs",
        "teaching:coding-review",
    )
    assert parse(None, "teaching:authoring") == ("teaching:authoring",)
    assert parse(None, None) == ("teaching:jobs",)
    with pytest.raises(RuntimeError):
        parse("teaching:jobs,teaching:unknown")


def test_reroute_respects_active_streams_handled_by_same_worker():
    added = []
    client = SimpleNamespace(xadd=lambda stream, data, maxlen=0: added.append((stream, json.loads(data["data"]), maxlen)))
    job_rows = {"job-1": SimpleNamespace(id="job-1", kind="coding.review", status="QUEUED")}
    jobs_model = SimpleNamespace(query=SimpleNamespace(filter_by=lambda **kw: SimpleNamespace(first=lambda: job_rows.get(kw["id"]))))
    ns = _jobs_namespace({"TeachingJobs": jobs_model})
    payload = {"job_id": "job-1"}

    assert ns["_reroute_queued_job_message"](client, "teaching:jobs", payload, active_streams=("teaching:jobs", "teaching:coding-review")) is False
    assert added == []

    assert ns["_reroute_queued_job_message"](client, "teaching:jobs", payload, active_streams=("teaching:jobs",)) is True
    assert added == [("teaching:coding-review", payload, 100000)]


def test_consume_jobs_reads_multiple_streams_and_acks_exact_stream():
    ensured = []
    acked = []
    deleted = []
    processed = []
    read_cursors_seen = []
    loop_count = {"n": 0}

    class FakeRedis:
        def xgroup_create(self, stream, group, id="0", mkstream=True):
            ensured.append((stream, group, id, mkstream))

        def xautoclaim(self, *_args, **_kwargs):
            return ("0-0", [])

        def xreadgroup(self, _group, _worker, streams, **_kwargs):
            read_cursors_seen.append(dict(streams))
            loop_count["n"] += 1
            return [(b"teaching:materials", [("1-0", {"data": json.dumps({"job_id": "job-mat", "trace_id": "tr-1"})})])]

        def xack(self, stream, group, msg_id):
            acked.append((stream, group, msg_id))

        def xdel(self, stream, msg_id):
            deleted.append((stream, msg_id))

    client = FakeRedis()
    jobs_model = SimpleNamespace(query=SimpleNamespace(filter_by=lambda **_: SimpleNamespace(first=lambda: None)))
    ns = _jobs_namespace({
        "_redis": lambda: client,
        "TeachingJobs": jobs_model,
        "process_job": lambda job_id, worker_id=None: processed.append((job_id, worker_id)),
    })

    ns["consume_jobs"](
        streams="teaching:jobs,teaching:materials",
        stop_requested=lambda: loop_count["n"] >= 1,
        block_ms=10,
    )
    assert ensured == [
        ("teaching:jobs", "teaching-workers", "0", True),
        ("teaching:materials", "teaching-workers", "0", True),
    ]
    assert read_cursors_seen == [{"teaching:jobs": ">", "teaching:materials": ">"}]
    assert processed == [("job-mat", "worker-1")]
    assert acked == [("teaching:materials", "teaching-workers", "1-0")]
    assert deleted == [("teaching:materials", "1-0")]
