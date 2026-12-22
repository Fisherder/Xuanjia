import importlib.util
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "legacy_compat_normalizers",
    ROOT / "dojo_plugin" / "compat" / "normalizers.py",
)
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

LEGACY_READONLY_ARTIFACT_TYPES = _MOD.LEGACY_READONLY_ARTIFACT_TYPES
normalize_artifact_content = _MOD.normalize_artifact_content
normalize_debate_attempt = _MOD.normalize_debate_attempt
normalize_job_record = _MOD.normalize_job_record
normalize_message_metadata = _MOD.normalize_message_metadata
normalize_rainier_session = _MOD.normalize_rainier_session
normalize_thread_context = _MOD.normalize_thread_context


SNAPSHOT_PATH = (
    pathlib.Path(__file__).resolve().parent
    / "fixtures"
    / "legacy_snapshots"
    / "snapshots.json"
)


def _snapshots():
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def test_legacy_snapshot_fixture_is_compact_and_sanitized():
    raw_text = SNAPSHOT_PATH.read_text(encoding="utf-8")
    assert SNAPSHOT_PATH.stat().st_size <= 250 * 1024
    assert not re.search(
        r"sk-[A-Za-z0-9]{10,}|Bearer [A-Za-z0-9._-]{10,}|[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+",
        raw_text,
    )
    data = _snapshots()
    assert {row["artifact_type"] for row in data["artifacts"]} >= {
        "simulation",
        "slide-deck",
        "debate",
        "interactive-lesson",
        "attack-defense-scene",
    }
    assert data["threads"]
    assert data["messages"]
    assert data["jobs"]
    assert data["debate_attempts"]
    assert data["rainier_sessions"]


def test_all_historical_artifact_snapshots_normalize_non_destructively():
    data = _snapshots()
    for row in data["artifacts"]:
        original = json.loads(json.dumps(row["content"]))
        normalized = normalize_artifact_content(row["artifact_type"], row["content"])
        assert row["content"] == original
        assert isinstance(normalized, dict)
        if row["artifact_type"] == "interactive-lesson":
            assert row["artifact_type"] in LEGACY_READONLY_ARTIFACT_TYPES
            assert isinstance(normalized["artifacts"], list)
        elif row["artifact_type"] == "attack-defense-scene":
            assert row["artifact_type"] in LEGACY_READONLY_ARTIFACT_TYPES
            assert isinstance(normalized["outline"], list)
        elif row["artifact_type"] == "debate":
            artifacts = normalized["lesson"]["artifacts"]
            debate = artifacts[0]["content"]["debate"]
            assert debate["schema"] in {"debate-v1", "debate-v2"}
            assert isinstance(debate["rounds"], list)


def test_historical_threads_messages_jobs_debates_and_rainier_normalize():
    data = _snapshots()
    for row in data["threads"]:
        ctx = normalize_thread_context(row.get("context"))
        assert isinstance(ctx, dict)
    for row in data["messages"]:
        meta = normalize_message_metadata(row.get("metadata"))
        assert isinstance(meta, dict)
    for row in data["jobs"]:
        payload, result = normalize_job_record(
            row["kind"], row.get("payload"), row.get("result")
        )
        assert isinstance(payload, dict)
        assert isinstance(result, dict)
        if row["kind"] == "agent.chat":
            assert payload["executionMode"] in {"ask", "execute", "auto", "plan"}
    for row in data["debate_attempts"]:
        attempt = normalize_debate_attempt(
            row.get("spec"), row.get("turns"), row.get("pending")
        )
        assert isinstance(attempt["spec"]["rules"], dict)
        assert isinstance(attempt["turns"], list)
    for row in data["rainier_sessions"]:
        session = normalize_rainier_session(row)
        assert isinstance(session["closed"], bool)


def test_normalize_artifact_content_handles_malformed_and_legacy_shapes():
    assert normalize_artifact_content("simulation", None) == {}
    sim = normalize_artifact_content("simulation", {"experience": "bad", "outline": None})
    assert sim["experience"] == {}
    assert sim["outline"] == []
    slide = normalize_artifact_content("slide-deck", {"slides": "bad"})
    assert slide["slides"] == []
    debate = normalize_artifact_content(
        "debate",
        {"lesson": {"artifacts": [{"content": {"debate": {"rounds": [{"prompt": "Q"}]}}}]}},
    )
    assert debate["lesson"]["artifacts"][0]["content"]["debate"]["schema"] == "debate-v1"
