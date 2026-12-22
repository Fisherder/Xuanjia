from __future__ import annotations

import hashlib
import math
import re
from typing import Any


C_KEYWORDS = frozenset({
    "auto", "break", "case", "char", "const", "continue", "default", "do", "double", "else",
    "enum", "extern", "float", "for", "goto", "if", "inline", "int", "long", "register",
    "restrict", "return", "short", "signed", "sizeof", "static", "struct", "switch", "typedef",
    "union", "unsigned", "void", "volatile", "while", "size_t", "NULL", "true", "false",
})
PY_KEYWORDS = frozenset({
    "def", "class", "import", "from", "as", "try", "except", "with", "in", "is", "not", "and", "or",
    "if", "elif", "else", "for", "while", "return", "break", "continue", "None", "True", "False",
})
IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
COMMENT_RE = re.compile(r"/\*.*?\*/|//[^\n]*|#[^\n]*", re.S)


def alpha_rename_code(source: str) -> str:
    """Normalize local variable/helper identifiers to v0, v1, ... for structure-preserving similarity."""
    no_comments = COMMENT_RE.sub(" ", str(source or ""))
    is_py = bool(re.search(r"(?m)^\s*(?:def|import|from)\s+", no_comments)) and "{" not in no_comments
    keywords = PY_KEYWORDS if is_py else C_KEYWORDS
    mapping: dict[str, str] = {}

    def _repl(match: re.Match) -> str:
        tok = match.group(0)
        if tok in keywords:
            return tok
        if tok not in mapping:
            mapping[tok] = f"v{len(mapping)}"
        return mapping[tok]

    normalized = IDENT_RE.sub(_repl, no_comments)
    return re.sub(r"\s+", " ", normalized).strip()


def shingles(text: str, k: int = 5) -> set[str]:
    tokens = re.findall(r"[A-Za-z0-9_]+|[^\s\w]|[\u4e00-\u9fff]", str(text or ""))
    if len(tokens) < k:
        return {" ".join(tokens)} if tokens else set()
    return {" ".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1)}


def jaccard_similarity(set_a: set[str], set_b: set[str]) -> float:
    if not set_a or not set_b:
        return 0.0
    union = len(set_a | set_b)
    return round(len(set_a & set_b) / union, 4) if union else 0.0


def compute_structural_fingerprint(run_record: dict[str, Any]) -> dict[str, Any]:
    """Compute canonical cluster_key and feature set across binary RE, secure coding, exploit, and report tasks."""
    sym = run_record.get("symEvidence") or {}
    if sym.get("m1_patches"):
        key_parts = [f"{p['offset']}:{p['strategyClass']}" for p in sym["m1_patches"]]
        if sym.get("m2_patches"):
            key_parts.extend(f"m2:{p['offset']}:{p['strategyClass']}" for p in sym["m2_patches"])
        cluster_key = "bin:" + "|".join(sorted(key_parts))
        label = " + ".join(sorted(set(sym.get("m1_classes", []) + sym.get("m2_classes", [])))) or "Binary Patch"
        feats = set(key_parts)
        return {"clusterKey": cluster_key[:128], "strategyLabel": label[:160], "features": feats}

    source_text = str(run_record.get("sourceText") or "")
    if source_text.strip():
        canon = alpha_rename_code(source_text)
        feats = shingles(canon, k=5)
        sig = hashlib.sha256("|".join(sorted(list(feats)[:32])).encode("utf-8")).hexdigest()[:12]
        mode_tag = "safe_guard" if ("NULL" in source_text and "0" in source_text) else "basic_impl"
        return {"clusterKey": f"code:{mode_tag}:{sig}", "strategyLabel": f"Code Cluster ({mode_tag})", "features": feats}

    report_text = str(run_record.get("reportText") or "")
    feats = shingles(report_text, k=5)
    sig = hashlib.sha256("|".join(sorted(list(feats)[:24])).encode("utf-8")).hexdigest()[:12]
    return {"clusterKey": f"text:{sig}", "strategyLabel": "Report Cluster", "features": feats}


def build_solution_clusters(runs: list[dict[str, Any]], *, merge_threshold: float = 0.82) -> list[dict[str, Any]]:
    """Group class submissions into Gradescope-style semantic clusters for O(K) batch grading."""
    fingerprints = [(run, compute_structural_fingerprint(run)) for run in runs]
    buckets: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}

    for run, fp in fingerprints:
        key = fp["clusterKey"]
        if key in buckets:
            buckets[key].append((run, fp))
            continue
        merged_key = None
        for existing_key, members in buckets.items():
            rep_feats = members[0][1]["features"]
            if jaccard_similarity(fp["features"], rep_feats) >= merge_threshold:
                merged_key = existing_key
                break
        buckets.setdefault(merged_key or key, []).append((run, fp))

    clusters: list[dict[str, Any]] = []
    for idx, (ckey, members) in enumerate(sorted(buckets.items(), key=lambda kv: len(kv[1]), reverse=True), 1):
        rep_run, rep_fp = members[0]
        pass_cnt = sum(1 for r, _ in members if bool(r.get("probePassed", True)))
        avg_conf = round(sum(float(r.get("confidenceScore") or 0.0) for r, _ in members) / len(members), 3)
        clusters.append({
            "clusterId": f"clus_{hashlib.sha256(ckey.encode()).hexdigest()[:12]}",
            "clusterKey": ckey,
            "strategyLabel": rep_fp["strategyLabel"],
            "memberCount": len(members),
            "probePassCount": pass_cnt,
            "avgConfidence": avg_conf,
            "teacherVerified": bool(rep_run.get("teacherVerified", False)),
            "representativeRunId": str(rep_run.get("runId") or f"run_{idx}"),
            "representativeDiff": rep_run.get("representativeDiff") or {},
            "needsTeacherDecision": avg_conf < 0.85 or pass_cnt < len(members),
            "runIds": [str(r.get("runId") or "") for r, _ in members],
        })
    return clusters


def build_collusion_edges(
    runs: list[dict[str, Any]],
    *,
    min_similarity: float = 0.78,
    min_collusion_score: float = 0.65,
) -> list[dict[str, Any]]:
    """IDF rarity-weighted collusion graph: separates legitimate common solutions from rare-feature copying."""
    n_docs = max(1, len(runs))
    run_feats: list[tuple[dict[str, Any], set[str]]] = []
    df: dict[str, int] = {}

    for run in runs:
        fp = compute_structural_fingerprint(run)
        feats = fp["features"]
        run_feats.append((run, feats))
        for f in feats:
            df[f] = df.get(f, 0) + 1

    edges: list[dict[str, Any]] = []
    for i in range(len(run_feats)):
        run_a, feats_a = run_feats[i]
        for j in range(i + 1, len(run_feats)):
            run_b, feats_b = run_feats[j]
            if run_a.get("userId") == run_b.get("userId"):
                continue
            sim = jaccard_similarity(feats_a, feats_b)
            if sim < min_similarity:
                continue
            shared = feats_a & feats_b
            if not shared:
                continue
            avg_idf = sum(math.log((n_docs + 1.0) / (df.get(f, 1) + 0.5)) for f in shared) / len(shared)
            norm_idf = min(1.0, avg_idf / max(1.0, math.log(n_docs + 1.0)))

            zero_telemetry = bool(run_a.get("zeroTelemetryBurst") or run_b.get("zeroTelemetryBurst"))
            close_time = (
                run_a.get("submittedTs") is not None
                and run_b.get("submittedTs") is not None
                and abs(float(run_a["submittedTs"]) - float(run_b["submittedTs"])) < 180.0
            )
            boost = 1.0 + (0.20 if zero_telemetry else 0.0) + (0.15 if close_time else 0.0)
            score = round(min(1.0, sim * norm_idf * boost), 4)
            if score >= min_collusion_score:
                edges.append({
                    "runAId": str(run_a.get("runId") or ""),
                    "runBId": str(run_b.get("runId") or ""),
                    "userAId": int(run_a.get("userId") or 0),
                    "userBId": int(run_b.get("userId") or 0),
                    "structuralSimilarity": sim,
                    "rarityIdf": round(norm_idf, 4),
                    "collusionScore": score,
                    "signals": {"sharedFeatures": len(shared), "zeroTelemetryBurst": zero_telemetry, "closeSubmitWindow": close_time},
                    "reviewStatus": "OPEN",
                })
    edges.sort(key=lambda e: e["collusionScore"], reverse=True)
    return edges
