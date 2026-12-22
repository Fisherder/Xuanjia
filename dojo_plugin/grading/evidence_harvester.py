from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import stat
from typing import Any


MAX_SINGLE_ARTIFACT_BYTES = 16 * 1024 * 1024
MAX_TOTAL_SNAPSHOT_BYTES = 64 * 1024 * 1024
UNTRUSTED_SELF_REPORT_BASENAMES = frozenset({"result.txt", "self-result.txt", "my_score.txt"})
DEFAULT_HMAC_KEY = os.getenv("DOJO_GRADING_HMAC_SECRET", "aisecedu-grading-deb-signing-key").encode("utf-8")


class SymlinkEscapeError(PermissionError):
    pass


class ArtifactTooLargeError(ValueError):
    pass


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sign_evidence_bundle(bundle: dict[str, Any], secret: bytes | None = None) -> str:
    key = secret or DEFAULT_HMAC_KEY
    return hmac.new(key, canonical_json(bundle).encode("utf-8"), hashlib.sha256).hexdigest()


def verify_evidence_bundle(bundle: dict[str, Any], signature: str, secret: bytes | None = None) -> bool:
    if not signature or not isinstance(signature, str):
        return False
    expected = sign_evidence_bundle(bundle, secret=secret)
    return hmac.compare_digest(expected, signature.strip().lower())


def safe_read_confined_file(
    root_dir: str | Path,
    relative_path: str,
    *,
    max_bytes: int = MAX_SINGLE_ARTIFACT_BYTES,
) -> tuple[bytes, str]:
    """Read a workspace artifact strictly inside root_dir without following symlinks."""
    rel = str(relative_path or "").replace("\\", "/").strip()
    posix = PurePosixPath(rel)
    if not rel or posix.is_absolute() or ".." in posix.parts or rel.startswith("/"):
        raise SymlinkEscapeError(f"Path traversal blocked: {relative_path}")

    root = Path(root_dir).resolve()
    cursor = root
    for part in posix.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise SymlinkEscapeError(f"Symlink escape blocked at: {part}")

    resolved = cursor.resolve()
    if root != resolved and root not in resolved.parents:
        raise SymlinkEscapeError(f"Path escaped workspace root: {relative_path}")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(cursor), flags)
    except OSError as exc:
        if cursor.is_symlink():
            raise SymlinkEscapeError(f"O_NOFOLLOW blocked symlink: {relative_path}") from exc
        raise FileNotFoundError(relative_path) from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise SymlinkEscapeError(f"Non-regular file rejected: {relative_path}")
        if st.st_size > max_bytes:
            raise ArtifactTooLargeError(f"Artifact exceeds {max_bytes} bytes: {relative_path}")
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise ArtifactTooLargeError(f"Artifact exceeded limit during read: {relative_path}")
    finally:
        os.close(fd)
    return data, hashlib.sha256(data).hexdigest()


def preflight_workspace_artifacts(
    root_dir: str | Path | None,
    harvest_spec: dict[str, Any],
    *,
    baseline_digests: dict[str, str] | None = None,
) -> dict[str, Any]:
    targets = harvest_spec.get("collect_paths") or []
    baselines = {str(k).replace("\\", "/"): str(v).lower() for k, v in (baseline_digests or {}).items()}
    statuses: list[dict[str, Any]] = []
    security_alerts: list[str] = []
    total_bytes = 0
    required_count = 0
    required_ready = 0
    unmodified_required = 0

    for item in targets:
        rel = str(item.get("relative_path") or "").replace("\\", "/").strip()
        target_id = str(item.get("id") or rel)
        required = bool(item.get("required", True))
        must_differ = bool(item.get("must_differ_from_baseline", True))
        max_b = min(int(item.get("max_bytes") or MAX_SINGLE_ARTIFACT_BYTES), MAX_SINGLE_ARTIFACT_BYTES)
        if required:
            required_count += 1

        if Path(rel).name.lower() in UNTRUSTED_SELF_REPORT_BASENAMES:
            security_alerts.append(f"UNTRUSTED_SELF_REPORT_IGNORED:{rel}")
            statuses.append({
                "targetId": target_id,
                "relativePath": rel,
                "state": "missing",
                "diffSummary": "Ignored untrusted self-reported file",
            })
            continue

        if root_dir is None or not Path(root_dir).exists():
            statuses.append({"targetId": target_id, "relativePath": rel, "state": "missing"})
            continue

        try:
            data, sha = safe_read_confined_file(root_dir, rel, max_bytes=max_b)
        except SymlinkEscapeError:
            security_alerts.append(f"SYMLINK_ESCAPE_ATTEMPT:{rel}")
            statuses.append({"targetId": target_id, "relativePath": rel, "state": "missing", "diffSummary": "Symlink blocked"})
            continue
        except ArtifactTooLargeError:
            statuses.append({"targetId": target_id, "relativePath": rel, "state": "too_large"})
            continue
        except FileNotFoundError:
            statuses.append({"targetId": target_id, "relativePath": rel, "state": "missing"})
            continue

        total_bytes += len(data)
        base_sha = baselines.get(rel) or baselines.get(target_id)
        if must_differ and base_sha and sha == base_sha:
            state = "unmodified_baseline"
            if required:
                unmodified_required += 1
        elif len(data) == 0 and required:
            state = "unmodified_baseline"
            unmodified_required += 1
        else:
            state = "ready_modified"
            if required:
                required_ready += 1

        statuses.append({
            "targetId": target_id,
            "relativePath": rel,
            "state": state,
            "sizeBytes": len(data),
            "sha256Short": sha[:12],
            "sha256": sha,
            "diffSummary": "Modified from baseline" if state == "ready_modified" else "Matches unmodified template",
        })

    blank_guard_triggered = required_count > 0 and required_ready == 0
    return {
        "studentRoot": str(harvest_spec.get("student_root") or ""),
        "runtime": str(harvest_spec.get("runtime") or "linux_container"),
        "artifacts": statuses,
        "totalBytes": total_bytes,
        "exceedsSnapshotBudget": total_bytes > int(harvest_spec.get("max_total_bytes") or MAX_TOTAL_SNAPSHOT_BYTES),
        "blankGuardTriggered": blank_guard_triggered,
        "requiredCount": required_count,
        "requiredReadyCount": required_ready,
        "unmodifiedRequiredCount": unmodified_required,
        "securityAlerts": security_alerts,
    }


def harvest_windows_guest_progress(state_dir: str | Path) -> dict[str, Any]:
    """Ingest Windows lab JSON telemetry/verification snapshots from /var/lib/windows-lab or mounted copy."""
    base = Path(state_dir)
    result: dict[str, Any] = {
        "stateDirExists": base.is_dir(),
        "guestProgress": None,
        "verifiedReceipts": {},
        "graderStatus": None,
        "collectedFiles": [],
    }
    if not base.is_dir():
        return result
    for entry in sorted(base.iterdir()):
        if not entry.is_file() or entry.suffix.lower() != ".json" or entry.is_symlink():
            continue
        if entry.stat().st_size > 2 * 1024 * 1024:
            continue
        try:
            payload = json.loads(entry.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            continue
        name = entry.name
        result["collectedFiles"].append(name)
        if name == "guest-progress.json":
            result["guestProgress"] = payload
        elif name == "grader-status.json":
            result["graderStatus"] = payload
        elif "verified" in name or name.endswith("-last.json"):
            result["verifiedReceipts"][name] = payload
    return result


def _parse_ts(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, datetime.datetime):
        return val.timestamp()
    try:
        return datetime.datetime.fromisoformat(str(val).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def build_process_evidence_timeline(
    evidence_events: list[dict[str, Any]],
    *,
    tutor_messages: list[dict[str, Any]] | None = None,
    guest_progress: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an objective, auditable Process Evidence Timeline (never computes black-box AI percentages)."""
    sorted_events = sorted(
        evidence_events or [],
        key=lambda ev: (int(ev.get("sequence") or 0), _parse_ts(ev.get("occurred")) or 0.0),
    )
    timestamps = [t for ev in sorted_events if (t := _parse_ts(ev.get("occurred"))) is not None]
    active_sec = 0.0
    for prev, curr in zip(timestamps, timestamps[1:]):
        gap = curr - prev
        if 0 < gap <= 600.0:
            active_sec += gap

    verify_events = [
        ev for ev in sorted_events
        if str(ev.get("eventType") or ev.get("event_type") or "")
        in {"coding.submission.verified", "flag.compared", "oracle.observed", "terminal.command.completed", "terminal.command.failed"}
    ]
    save_events = [
        ev for ev in sorted_events
        if str(ev.get("eventType") or ev.get("event_type") or "") == "workspace.file.saved"
    ]
    max_delta_chars = max(
        (int((ev.get("payload") or {}).get("deltaChars") or 0) for ev in save_events),
        default=0,
    )
    total_chars = max(
        (int((ev.get("payload") or {}).get("totalChars") or 0) for ev in save_events),
        default=0,
    )
    burst_paste_ratio = round(min(1.0, max_delta_chars / total_chars), 3) if total_chars > 0 else 0.0

    tutor_msgs = tutor_messages or []
    if not sorted_events and not guest_progress:
        pattern = "ZERO_TELEMETRY_DIRECT_DROP"
    elif tutor_msgs and len(verify_events) >= 2:
        pattern = "SOCRATIC_BREAKTHROUGH"
    else:
        pattern = "INDEPENDENT_DEBUG"

    chain_valid = True
    prev_hash = None
    for ev in sorted_events:
        if prev_hash is not None and ev.get("previousHash") and ev.get("previousHash") != prev_hash:
            chain_valid = False
            break
        if ev.get("eventHash"):
            prev_hash = ev["eventHash"]

    timeline_rows = [
        {
            "sequence": ev.get("sequence"),
            "eventType": ev.get("eventType") or ev.get("event_type"),
            "source": ev.get("source", "PLATFORM"),
            "trustLevel": int(ev.get("trustLevel") or ev.get("trust_level") or 2),
            "occurred": str(ev.get("occurred") or ""),
        }
        for ev in sorted_events[:120]
    ]
    return {
        "activeEditingDurationSec": round(active_sec, 1),
        "verificationIterationCount": len(verify_events),
        "saveEventCount": len(save_events),
        "burstPasteRatio": burst_paste_ratio,
        "tutorInteractionCount": len(tutor_msgs),
        "tutorScaffoldingPattern": pattern,
        "evidenceChainValid": chain_valid,
        "guestProgressObserved": bool(guest_progress),
        "events": timeline_rows,
    }
