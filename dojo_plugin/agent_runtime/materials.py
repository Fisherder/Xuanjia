import json
import re
from types import SimpleNamespace

from sqlalchemy import or_

from ..models import (
    MaterialLibraryItems,
    MaterialLibraryVersions,
    TeachingMaterialChunks,
    TeachingMaterialRevisions,
    TeachingMaterials,
)


MATERIAL_ANALYSIS_VERSION = "complete-map-reduce-v1"
MATERIAL_INDEX_VERSION = "source-index-v1"
LEGACY_COMPLETE_ANALYSIS_LIMIT = 140_000
DEFAULT_EXCERPT_BUDGET = 80_000
SUPPORTED_SOURCE_REF_TYPES = frozenset({"material", "library-item"})


class MaterialContextError(ValueError):
    pass


def _search_terms(value):
    text = str(value or "").lower()
    terms = {
        item
        for item in re.findall(r"[a-z0-9_+#.-]{3,}|[\u4e00-\u9fff]{2,12}", text)
        if len(item) >= 2
    }
    for run in re.findall(r"[\u4e00-\u9fff]{4,24}", text):
        for width in (2, 3, 4):
            terms.update(run[index : index + width] for index in range(len(run) - width + 1))
    return sorted(terms, key=len, reverse=True)[:160]


def course_material_grounding_requested(value):
    """Return whether a prompt explicitly asks to use course materials.

    Explicit attachment references are handled separately by callers; this
    predicate covers natural-language requests for the whole course material set.
    """

    text = str(value or "").strip()
    if not text:
        return False
    return bool(
        re.search(
            r"(?:根据|基于|结合|引用|使用|依照|围绕).{0,18}"
            r"(?:课件|资料|讲义|附件|教材|文档|上传文件)",
            text,
        )
        or re.search(
            r"(?:课件|资料|讲义|附件|教材|文档|上传文件).{0,18}"
            r"(?:内容|知识|生成|出题|题目|设计)",
            text,
        )
        or re.search(
            r"\b(?:based on|using|from)\b.{0,36}"
            r"\b(?:slides?|materials?|handouts?|attachments?|documents?)\b",
            text,
            flags=re.IGNORECASE,
        )
    )


def singular_material_reference_requested(value):
    text = str(value or "").strip()
    if not text:
        return False
    material = r"(?:课件|资料|讲义|附件|教材|文档|文件|PPT|PDF)"
    return bool(
        re.search(rf"(?:这|那|该|此)(?:一)?(?:份|个|篇|套)?\s*{material}", text, re.IGNORECASE)
        or re.search(rf"(?:刚才|刚刚|刚|上面|此前|之前).{{0,12}}(?:上传|发送|发给你).{{0,12}}{material}", text, re.IGNORECASE)
        or re.search(rf"(?:本次|我|刚刚)?上传的\s*{material}", text, re.IGNORECASE)
    )


def _latest_revisions(material_ids):
    revisions = (
        TeachingMaterialRevisions.query.filter(
            TeachingMaterialRevisions.material_id.in_(material_ids)
        )
        .order_by(
            TeachingMaterialRevisions.material_id,
            TeachingMaterialRevisions.revision.desc(),
        )
        .all()
        if material_ids
        else []
    )
    latest = {}
    by_id = {}
    for revision in revisions:
        latest.setdefault(revision.material_id, revision)
        by_id[revision.id] = revision
    return latest, by_id


def _requested_revision(ref, material, latest, by_id):
    revision_id = str(ref.get("revisionId") or "") if isinstance(ref, dict) else ""
    revision_num = ref.get("revision") if isinstance(ref, dict) else None
    revision = by_id.get(revision_id) if revision_id else None
    if revision is None and isinstance(revision_num, int) and not isinstance(revision_num, bool):
        for candidate in by_id.values():
            if candidate.material_id == material.id and candidate.revision == revision_num:
                revision = candidate
                break
    if revision is None and not revision_id and revision_num is None:
        revision = latest.get(material.id)
    if revision is None or revision.material_id != material.id:
        return None
    expected_sha = str(ref.get("sha256") or "") if isinstance(ref, dict) else ""
    if expected_sha and expected_sha != revision.sha256:
        return None
    return revision


def _latest_library_versions(item_ids):
    rows = (
        MaterialLibraryVersions.query.filter(
            MaterialLibraryVersions.item_id.in_(item_ids)
        )
        .order_by(
            MaterialLibraryVersions.item_id,
            MaterialLibraryVersions.version.desc(),
        )
        .all()
        if item_ids
        else []
    )
    latest = {}
    by_id = {}
    by_item_version = {}
    for row in rows:
        latest.setdefault(row.item_id, row)
        by_id[row.id] = row
        by_item_version[(row.item_id, row.version)] = row
    return latest, by_id, by_item_version


def _requested_library_version(ref, item, latest, by_id, by_item_version):
    if not isinstance(ref, dict):
        return latest.get(item.id)
    version_id = str(ref.get("versionId") or ref.get("revisionId") or "").strip()
    version_num = ref.get("version")
    row = None
    if version_id:
        row = by_id.get(version_id)
    elif isinstance(version_num, int) and not isinstance(version_num, bool):
        row = by_item_version.get((item.id, version_num))
    else:
        row = by_item_version.get((item.id, item.version)) or latest.get(item.id)
    if row is None or row.item_id != item.id:
        return None
    expected_sha = str(ref.get("sha256") or ref.get("contentHash") or "").strip()
    if expected_sha and expected_sha != row.content_hash:
        return None
    return row


def _library_payload_chunks(item, version_row):
    payload = version_row.payload if isinstance(version_row.payload, dict) else {"content": version_row.payload}
    segments = []
    header = "\n".join(
        part for part in (str(item.title or "").strip(), str(item.description or "").strip()) if part
    )
    if header:
        segments.append(header)
    for key in ("markdown", "text", "content", "summary", "instructions", "description", "prompt"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            segments.append(val.strip())
        elif isinstance(val, (dict, list)):
            segments.append(json.dumps(val, ensure_ascii=False))
    for list_key in ("slides", "sections", "items", "files", "starterFiles"):
        rows = payload.get(list_key)
        if isinstance(rows, list):
            for entry in rows[:50]:
                if isinstance(entry, str) and entry.strip():
                    segments.append(entry.strip())
                elif isinstance(entry, dict):
                    piece = "\n".join(
                        str(entry.get(field) or "").strip()
                        for field in ("path", "title", "heading", "prompt", "content", "body", "notes")
                        if str(entry.get(field) or "").strip()
                    )
                    if piece:
                        segments.append(piece)
    if not segments:
        segments.append(json.dumps(payload, ensure_ascii=False))
    chunks = []
    for idx, text_piece in enumerate(segments):
        chunks.append(
            SimpleNamespace(
                ordinal=idx,
                source_locator={
                    "sourceType": "library-item",
                    "libraryItemId": item.id,
                    "version": version_row.version,
                },
                content=text_piece[:8000],
            )
        )
    return chunks


def _analysis_complete(analysis, total_characters, chunk_count):
    if not isinstance(analysis, dict) or not analysis or chunk_count <= 0:
        return False
    coverage = analysis.get("coverage")
    if isinstance(coverage, dict):
        try:
            extracted = int(coverage.get("extractedCharacters") or 0)
            analyzed = int(
                (coverage.get("indexedCharacters") if coverage.get("analysisVersion") == MATERIAL_INDEX_VERSION
                 else coverage.get("analyzedCharacters")) or 0
            )
        except (TypeError, ValueError):
            return False
        return bool(
            coverage.get("complete") is True
            and extracted > 0
            and analyzed >= extracted
            and analyzed >= total_characters
            and str(coverage.get("analysisVersion") or "")
            in {MATERIAL_ANALYSIS_VERSION, MATERIAL_INDEX_VERSION}
        )
    return total_characters <= LEGACY_COMPLETE_ANALYSIS_LIMIT


def _excerpt_rows(chunks, terms, budget):
    if not chunks or budget <= 0:
        return []
    scored = []
    last_index = len(chunks) - 1
    for index, chunk in enumerate(chunks):
        lowered = str(chunk.content or "").lower()
        score = sum(3 if term in lowered else 0 for term in terms)
        if index == 0:
            score += 2
        if index == last_index:
            score += 1
        scored.append((score, index, chunk))
    ordered = sorted(scored, key=lambda item: (-item[0], item[1]))
    selected = []
    remaining = budget
    for _score, _index, chunk in ordered:
        if remaining <= 0:
            break
        content = str(chunk.content or "")
        limit = min(5_000, remaining)
        if limit < 300 and selected:
            break
        excerpt = content[:limit]
        if not excerpt:
            continue
        selected.append(
            {
                "ordinal": chunk.ordinal,
                "sourceLocator": chunk.source_locator or {},
                "content": excerpt,
            }
        )
        remaining -= len(excerpt)
        if len(selected) >= 8:
            break
    return sorted(selected, key=lambda item: item["ordinal"])


def _material_refs(materials, revisions):
    refs = []
    for material in materials:
        revision = revisions.get(material.id)
        if revision is None:
            refs.append({"type": "material", "id": material.id})
            continue
        refs.append(
            {
                "type": "material",
                "id": material.id,
                "revisionId": revision.id,
                "sha256": revision.sha256,
            }
        )
    return refs


def _library_item_ref(item, version_row):
    if version_row is None:
        return {"type": "library-item", "id": item.id}
    return {
        "type": "library-item",
        "id": item.id,
        "version": version_row.version,
        "versionId": version_row.id,
        "sha256": version_row.content_hash,
    }


def freeze_selected_material_refs(owner_id, dojo_id, source_refs):
    """Resolve selected course materials and cross-course library items without ID prefix collisions."""
    if not isinstance(source_refs, list) or len(source_refs) > 80:
        raise MaterialContextError("请选择最多 80 份教学资料。")
    if not source_refs:
        return []
    ordered_keys = []
    selected_materials = {}
    selected_library_items = {}
    for ref in source_refs:
        if not isinstance(ref, dict):
            raise MaterialContextError("所选资料引用无效，请重新选择。")
        ref_type = ref.get("type")
        ref_id = ref.get("id")
        if ref_type not in SUPPORTED_SOURCE_REF_TYPES or not isinstance(ref_id, str) or not ref_id.strip():
            raise MaterialContextError("所选资料引用无效，请重新选择。")
        compound_key = (ref_type, ref_id)
        if compound_key in ordered_keys:
            raise MaterialContextError("所选资料引用无效，请重新选择。")
        ordered_keys.append(compound_key)
        if ref_type == "material":
            selected_materials[ref_id] = ref
        else:
            selected_library_items[ref_id] = ref

    materials_by_id = {}
    revisions_by_material = {}
    if selected_materials:
        materials = TeachingMaterials.query.filter(
            TeachingMaterials.id.in_(selected_materials),
            TeachingMaterials.owner_id == owner_id,
            or_(TeachingMaterials.dojo_id == dojo_id, TeachingMaterials.dojo_id.is_(None)),
            or_(TeachingMaterials.status != "ARCHIVED", TeachingMaterials.status.is_(None)),
        ).all()
        materials_by_id = {material.id: material for material in materials}
        if set(materials_by_id) != set(selected_materials):
            raise MaterialContextError("所选教学资料已移除或不属于当前教师和课程。")
        latest, versions = _latest_revisions(list(selected_materials))
        revisions_by_material = {
            key: _requested_revision(ref, materials_by_id[key], latest, versions)
            for key, ref in selected_materials.items()
        }
        if any(
            row is None or not re.fullmatch(r"[a-f0-9]{64}", row.sha256 or "")
            for row in revisions_by_material.values()
        ):
            raise MaterialContextError("所选教学资料版本不可用，请重新选择。")

    library_by_id = {}
    versions_by_library = {}
    if selected_library_items:
        lib_items = MaterialLibraryItems.query.filter(
            MaterialLibraryItems.id.in_(selected_library_items),
            MaterialLibraryItems.archived.is_(False),
            or_(
                MaterialLibraryItems.owner_id == owner_id,
                MaterialLibraryItems.visibility != "private",
            ),
        ).all()
        library_by_id = {item.id: item for item in lib_items}
        if set(library_by_id) != set(selected_library_items):
            raise MaterialContextError("所选跨课程素材不存在、已归档或无访问权限。")
        lib_latest, lib_by_id, lib_by_ver = _latest_library_versions(list(selected_library_items))
        versions_by_library = {
            key: _requested_library_version(ref, library_by_id[key], lib_latest, lib_by_id, lib_by_ver)
            for key, ref in selected_library_items.items()
        }
        if any(
            row is None or not re.fullmatch(r"[a-f0-9]{64}", row.content_hash or "")
            for row in versions_by_library.values()
        ):
            raise MaterialContextError("所选跨课程素材版本不可用，请重新选择。")

    frozen = []
    for ref_type, ref_id in ordered_keys:
        if ref_type == "material":
            frozen.extend(_material_refs([materials_by_id[ref_id]], revisions_by_material))
        else:
            frozen.append(_library_item_ref(library_by_id[ref_id], versions_by_library[ref_id]))
    return frozen


def build_course_material_context(
    *,
    owner_id,
    dojo_id,
    prompt="",
    source_refs=None,
    require_complete=False,
    excerpt_budget=DEFAULT_EXCERPT_BUDGET,
):
    explicit_materials = {}
    explicit_library_items = {}
    ordered_explicit = []
    for ref in source_refs or []:
        if not isinstance(ref, dict) or not ref.get("id"):
            continue
        ref_id = str(ref["id"])
        ref_type = ref.get("type")
        if ref_type == "material" and ref_id not in explicit_materials:
            explicit_materials[ref_id] = ref
            ordered_explicit.append(("material", ref_id))
        elif ref_type == "library-item" and ref_id not in explicit_library_items:
            explicit_library_items[ref_id] = ref
            ordered_explicit.append(("library-item", ref_id))

    explicit_ids = set(explicit_materials)
    explicit_library_ids = set(explicit_library_items)
    has_explicit_refs = bool(explicit_ids or explicit_library_ids)

    if dojo_id is None and not has_explicit_refs:
        return {
            "sourceRefs": [],
            "sourceMaterials": [],
            "coverage": {
                "policy": "conversation-attachments-v1",
                "required": bool(require_complete),
                "expectedMaterialCount": 0,
                "includedMaterialCount": 0,
                "complete": True,
                "incomplete": [],
            },
        }

    materials = []
    if explicit_ids or not has_explicit_refs:
        material_query = TeachingMaterials.query.filter(
            TeachingMaterials.owner_id == owner_id,
            or_(
                TeachingMaterials.status != "ARCHIVED",
                TeachingMaterials.status.is_(None),
            ),
        )
        if explicit_ids:
            material_query = material_query.filter(
                TeachingMaterials.id.in_(explicit_ids),
                or_(
                    TeachingMaterials.dojo_id == dojo_id,
                    TeachingMaterials.dojo_id.is_(None),
                ),
            )
        else:
            material_query = material_query.filter(TeachingMaterials.dojo_id == dojo_id)
        materials = material_query.order_by(
            TeachingMaterials.created, TeachingMaterials.id
        ).all()

    material_ids = [material.id for material in materials]
    missing_material_ids = sorted(explicit_ids.difference(material_ids))
    latest, by_id = _latest_revisions(material_ids)
    revisions = {
        material.id: _requested_revision(
            explicit_materials.get(material.id) or {}, material, latest, by_id
        )
        for material in materials
    }
    revision_ids = [revision.id for revision in revisions.values() if revision]
    chunks_by_revision = {revision_id: [] for revision_id in revision_ids}
    if revision_ids:
        chunks = (
            TeachingMaterialChunks.query.filter(
                TeachingMaterialChunks.revision_id.in_(revision_ids)
            )
            .order_by(
                TeachingMaterialChunks.revision_id,
                TeachingMaterialChunks.ordinal,
            )
            .all()
        )
        for chunk in chunks:
            chunks_by_revision.setdefault(chunk.revision_id, []).append(chunk)

    library_items = []
    library_versions = {}
    missing_library_ids = []
    if explicit_library_ids:
        library_items = (
            MaterialLibraryItems.query.filter(
                MaterialLibraryItems.id.in_(explicit_library_ids),
                MaterialLibraryItems.archived.is_(False),
                or_(
                    MaterialLibraryItems.owner_id == owner_id,
                    MaterialLibraryItems.visibility != "private",
                ),
            )
            .order_by(MaterialLibraryItems.created, MaterialLibraryItems.id)
            .all()
        )
        found_lib_ids = {item.id for item in library_items}
        missing_library_ids = sorted(explicit_library_ids.difference(found_lib_ids))
        lib_latest, lib_by_id, lib_by_ver = _latest_library_versions(list(found_lib_ids))
        library_versions = {
            item.id: _requested_library_version(
                explicit_library_items.get(item.id) or {}, item, lib_latest, lib_by_id, lib_by_ver
            )
            for item in library_items
        }

    terms = _search_terms(prompt)
    total_source_count = max(1, len(materials) + len(library_items))
    per_material_budget = max(600, int(excerpt_budget / total_source_count))
    source_materials = []
    incomplete = [
        {
            "id": material_id,
            "sourceType": "material",
            "title": f"附件 {material_id}",
            "status": "UNAVAILABLE",
            "reason": "material-not-found-or-not-accessible",
        }
        for material_id in missing_material_ids
    ] + [
        {
            "id": item_id,
            "sourceType": "library-item",
            "title": f"素材 {item_id}",
            "status": "UNAVAILABLE",
            "reason": "library-item-not-found-or-not-accessible",
        }
        for item_id in missing_library_ids
    ]

    for material in materials:
        revision = revisions.get(material.id)
        if revision is None:
            incomplete.append(
                {
                    "id": material.id,
                    "sourceType": "material",
                    "title": material.title,
                    "status": material.status,
                    "reason": "missing-revision",
                }
            )
            continue
        chunks = chunks_by_revision.get(revision.id) or []
        total_characters = sum(len(str(chunk.content or "")) for chunk in chunks)
        analysis = (revision.metadata_json or {}).get("analysis") or {}
        ready = (
            material.status == "READY"
            and revision.status == "READY"
            and _analysis_complete(analysis, total_characters, len(chunks))
        )
        if not ready:
            incomplete.append(
                {
                    "id": material.id,
                    "sourceType": "material",
                    "title": material.title,
                    "status": material.status,
                    "analysisStatus": revision.status,
                    "reason": (
                        "analysis-incomplete"
                        if revision.status == "READY"
                        else "analysis-not-ready"
                    ),
                }
            )
            continue
        source_materials.append(
            {
                "sourceType": "material",
                "id": material.id,
                "title": material.title,
                "filename": material.filename,
                "revisionId": revision.id,
                "revision": revision.revision,
                "sha256": revision.sha256,
                "analysis": analysis,
                "coverage": {
                    "chunkCount": len(chunks),
                    "totalCharacters": total_characters,
                    "complete": True,
                },
                "excerpts": _excerpt_rows(chunks, terms, per_material_budget),
            }
        )

    for item in library_items:
        lib_ver = library_versions.get(item.id)
        if lib_ver is None:
            incomplete.append(
                {
                    "id": item.id,
                    "sourceType": "library-item",
                    "title": item.title,
                    "status": "UNAVAILABLE",
                    "reason": "missing-library-version",
                }
            )
            continue
        lib_chunks = _library_payload_chunks(item, lib_ver)
        total_characters = sum(len(str(chunk.content or "")) for chunk in lib_chunks)
        source_materials.append(
            {
                "sourceType": "library-item",
                "id": item.id,
                "title": item.title,
                "filename": f"{item.title} (v{lib_ver.version})",
                "revisionId": lib_ver.id,
                "version": lib_ver.version,
                "sha256": lib_ver.content_hash,
                "analysis": {
                    "summary": item.description or item.title,
                    "contentType": item.content_type,
                },
                "coverage": {
                    "chunkCount": len(lib_chunks),
                    "totalCharacters": total_characters,
                    "complete": True,
                },
                "excerpts": _excerpt_rows(lib_chunks, terms, per_material_budget),
            }
        )

    expected_material_count = (
        len(explicit_ids) + len(explicit_library_ids)
        if has_explicit_refs
        else len(materials)
    )
    complete = (
        len(source_materials) == expected_material_count and not incomplete
    )
    coverage = {
        "policy": (
            "conversation-attachments-v1"
            if has_explicit_refs
            else "all-course-materials-v1"
        ),
        "required": bool(require_complete),
        "expectedMaterialCount": expected_material_count,
        "includedMaterialCount": len(source_materials),
        "complete": complete,
        "incomplete": incomplete,
        "materialIds": sorted(explicit_ids) if has_explicit_refs else material_ids,
        "libraryItemIds": sorted(explicit_library_ids),
        "revisionIds": [
            revisions[material.id].id
            for material in materials
            if revisions.get(material.id) is not None
        ] + [
            library_versions[item.id].id
            for item in library_items
            if library_versions.get(item.id) is not None
        ],
    }
    if require_complete and not complete:
        labels = "、".join(
            str(item.get("title") or item.get("id")) for item in incomplete[:5]
        )
        suffix = "等" if len(incomplete) > 5 else ""
        raise MaterialContextError(
            "引用的课程资料尚不可读："
            f"{len(incomplete)} 份文件仍在建立原文索引或提取失败（{labels}{suffix}）。"
            "本轮不会跳过这些资料继续生成。请在原文索引完成后重试；"
            "若文件无法提取，请重新上传可读取的版本。"
        )

    resolved_refs = _material_refs(materials, revisions)
    for item in library_items:
        resolved_refs.append(_library_item_ref(item, library_versions.get(item.id)))
    if ordered_explicit:
        by_compound = {(ref["type"], ref["id"]): ref for ref in resolved_refs}
        resolved_refs = [by_compound[key] for key in ordered_explicit if key in by_compound]

    return {
        "sourceRefs": resolved_refs,
        "sourceMaterials": source_materials,
        "coverage": coverage,
    }


def compact_material_grounding(context, max_characters=120_000):
    sources = context.get("sourceMaterials") or []
    materials = []
    for source in sources:
        entry = {
            "id": source.get("id"),
            "title": source.get("title"),
            "filename": source.get("filename"),
            "revisionId": source.get("revisionId"),
            "sha256": source.get("sha256"),
            "analysis": source.get("analysis") or {},
            "coverage": source.get("coverage") or {},
            "excerpts": [],
        }
        if source.get("sourceType"):
            entry["sourceType"] = source["sourceType"]
        if source.get("version") is not None:
            entry["version"] = source["version"]
        materials.append(entry)
    dossier = {
        "coverage": context.get("coverage") or {},
        "materials": materials,
    }
    serialized = json.dumps(dossier, ensure_ascii=False, separators=(",", ":"))
    if len(serialized) > max_characters:
        raise MaterialContextError(
            "课程资料的完整分析档案超过生成上下文上限。为避免只读取部分资料，本次任务已停止；"
            "请归档无关资料或拆分课程后重试。"
        )
    remaining = max_characters - len(serialized)
    excerpt_lists = [source.get("excerpts") or [] for source in sources]
    for excerpt_index in range(max((len(items) for items in excerpt_lists), default=0)):
        for material_index, excerpts in enumerate(excerpt_lists):
            if excerpt_index >= len(excerpts):
                continue
            excerpt = excerpts[excerpt_index]
            candidate = [*materials[material_index]["excerpts"], excerpt]
            extra = len(
                json.dumps(candidate, ensure_ascii=False, separators=(",", ":"))
            ) - len(
                json.dumps(
                    materials[material_index]["excerpts"],
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
            if extra > remaining:
                continue
            materials[material_index]["excerpts"] = candidate
            remaining -= extra
    return dossier
