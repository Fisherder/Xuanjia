from __future__ import annotations

import argparse
import datetime
import json
import sys

from sqlalchemy import bindparam, text


def _runtime_imports():
    if __package__:
        from CTFd.models import db
        from ..agent_runtime.session_events import (
            append_message_checkpoint,
            project_session_events,
            session_history_replayable,
        )
        from ..models import (
            ConversationCards,
            DojoAdmins,
            Dojos,
            TeachingAgentMessages,
            TeachingAgentThreads,
            TeachingArtifactRevisions,
            TeachingCourseProjects,
        )
        from ..models.global_agent import teaching_id
    else:
        from CTFd.models import db
        from CTFd.plugins.dojo_plugin.agent_runtime.session_events import (
            append_message_checkpoint,
            project_session_events,
            session_history_replayable,
        )
        from CTFd.plugins.dojo_plugin.models import (
            ConversationCards,
            DojoAdmins,
            Dojos,
            TeachingAgentMessages,
            TeachingAgentThreads,
            TeachingArtifactRevisions,
            TeachingCourseProjects,
        )
        from CTFd.plugins.dojo_plugin.models.global_agent import teaching_id
    return {
        "db": db,
        "append_message_checkpoint": append_message_checkpoint,
        "project_session_events": project_session_events,
        "session_history_replayable": session_history_replayable,
        "ConversationCards": ConversationCards,
        "DojoAdmins": DojoAdmins,
        "Dojos": Dojos,
        "TeachingAgentMessages": TeachingAgentMessages,
        "TeachingAgentThreads": TeachingAgentThreads,
        "TeachingArtifactRevisions": TeachingArtifactRevisions,
        "TeachingCourseProjects": TeachingCourseProjects,
        "teaching_id": teaching_id,
    }


def _dialect_name(session) -> str:
    bind = getattr(session, "bind", None)
    if bind is None:
        raw = session() if callable(session) else session
        bind = getattr(raw, "bind", None) or raw.get_bind()
    return bind.dialect.name if bind is not None else "sqlite"


def _write_v2_checkpoint_if_replayable(session, thread_id: str, messages: list, deps: dict) -> bool:
    if not deps["session_history_replayable"](thread_id):
        return False
    projection = deps["project_session_events"](thread_id, limit=1000)
    if projection is None:
        return False
    seq = deps["append_message_checkpoint"](
        thread_id,
        messages,
        source_through_sequence=projection["lastSequence"],
    )
    return seq is not None


def _backfill_artifact_links_for_messages(session, messages: list, deps: dict) -> int:
    msg_by_id = {msg.id: msg for msg in messages}
    if not msg_by_id:
        return 0
    ConversationCards = deps["ConversationCards"]
    TeachingArtifactRevisions = deps["TeachingArtifactRevisions"]
    cards = (
        session.query(ConversationCards)
        .filter(
            ConversationCards.message_id.in_(list(msg_by_id)),
            ConversationCards.object_type == "artifact",
            ConversationCards.revision_id.isnot(None),
        )
        .all()
    )
    linked = 0
    for card in cards:
        msg = msg_by_id.get(card.message_id)
        if msg is None:
            continue
        if msg.artifact_revision_id is None:
            msg.artifact_revision_id = card.revision_id
            linked += 1
        rev = session.query(TeachingArtifactRevisions).filter_by(id=card.revision_id).first()
        if rev is not None and rev.source_message_id is None:
            rev.source_message_id = msg.id
    return linked


def backfill_linear_threads_dag(session=None, *, batch_size: int = 500, dry_run: bool = False, deps: dict | None = None) -> dict:
    deps = deps or _runtime_imports()
    session = session or deps["db"].session
    TeachingAgentThreads = deps["TeachingAgentThreads"]
    TeachingAgentMessages = deps["TeachingAgentMessages"]
    dialect = _dialect_name(session)

    all_thread_ids = [
        row[0]
        for row in session.query(TeachingAgentThreads.id)
        .filter(TeachingAgentThreads.status != "SUPERSEDED")
        .order_by(TeachingAgentThreads.id.asc())
        .all()
    ]

    threads_backfilled = 0
    messages_linked = 0
    checkpoints_written = 0
    artifact_links = 0

    lag_query = text(
        "SELECT id, thread_id, LAG(id) OVER (PARTITION BY thread_id ORDER BY id ASC) AS prev_id "
        "FROM teaching_agent_messages WHERE thread_id IN :thread_ids ORDER BY thread_id, id"
    ).bindparams(bindparam("thread_ids", expanding=True))

    for offset in range(0, len(all_thread_ids), max(1, int(batch_size))):
        batch_ids = all_thread_ids[offset : offset + max(1, int(batch_size))]
        if not batch_ids:
            continue

        lag_rows = session.execute(lag_query, {"thread_ids": batch_ids}).fetchall()
        lag_prev_by_msg_id = {int(r[0]): (int(r[2]) if r[2] is not None else None) for r in lag_rows}

        threads = (
            session.query(TeachingAgentThreads)
            .filter(TeachingAgentThreads.id.in_(batch_ids))
            .order_by(TeachingAgentThreads.id.asc())
            .all()
        )
        msgs_all = (
            session.query(TeachingAgentMessages)
            .filter(TeachingAgentMessages.thread_id.in_(batch_ids))
            .order_by(TeachingAgentMessages.thread_id.asc(), TeachingAgentMessages.id.asc())
            .all()
        )
        msgs_by_thread: dict[str, list] = {}
        for msg in msgs_all:
            msgs_by_thread.setdefault(msg.thread_id, []).append(msg)

        for thread in threads:
            thread_msgs = msgs_by_thread.get(thread.id, [])
            if not thread_msgs:
                continue
            modified = False
            is_legacy_flat = len(thread_msgs) > 1 and all(
                m.parent_message_id is None and int(m.branch_index or 0) == 0
                for m in thread_msgs
            )
            if is_legacy_flat:
                for msg in thread_msgs:
                    prev_id = lag_prev_by_msg_id.get(msg.id)
                    if prev_id is not None:
                        msg.parent_message_id = prev_id
                        msg.branch_index = 0
                        messages_linked += 1
                        modified = True
            if thread.active_leaf_message_id is None:
                thread.active_leaf_message_id = thread_msgs[-1].id
                modified = True
            linked_now = _backfill_artifact_links_for_messages(session, thread_msgs, deps)
            if linked_now:
                artifact_links += linked_now
                modified = True

            if modified:
                threads_backfilled += 1
                session.flush()
                if _write_v2_checkpoint_if_replayable(session, thread.id, thread_msgs, deps):
                    checkpoints_written += 1

        if dialect == "postgresql":
            session.execute(
                text(
                    "UPDATE teaching_agent_threads "
                    "SET search_tsv = to_tsvector('simple', coalesce(title, '')) "
                    "WHERE id IN :thread_ids AND search_tsv IS NULL"
                ).bindparams(bindparam("thread_ids", expanding=True)),
                {"thread_ids": batch_ids},
            )
            session.execute(
                text(
                    "UPDATE teaching_agent_messages "
                    "SET search_tsv = to_tsvector('simple', left(coalesce(content, ''), 32768)) "
                    "WHERE thread_id IN :thread_ids AND search_tsv IS NULL"
                ).bindparams(bindparam("thread_ids", expanding=True)),
                {"thread_ids": batch_ids},
            )

        if dry_run:
            session.rollback()
        else:
            session.commit()

    return {
        "linearThreadsBackfilled": threads_backfilled,
        "linearMessagesLinked": messages_linked,
        "artifactLinksBackfilled": artifact_links,
        "checkpointsWritten": checkpoints_written,
    }


def revive_superseded_edit_branches(session=None, *, dry_run: bool = False, deps: dict | None = None) -> dict:
    deps = deps or _runtime_imports()
    session = session or deps["db"].session
    TeachingAgentThreads = deps["TeachingAgentThreads"]
    TeachingAgentMessages = deps["TeachingAgentMessages"]

    archives = (
        session.query(TeachingAgentThreads)
        .filter(TeachingAgentThreads.status == "SUPERSEDED")
        .order_by(TeachingAgentThreads.created.asc(), TeachingAgentThreads.id.asc())
        .all()
    )

    threads_revived = 0
    messages_restored = 0
    checkpoints_written = 0
    touched_source_ids: set[str] = set()
    now_iso = datetime.datetime.utcnow().isoformat() + "Z"

    for archive in archives:
        ctx = dict(archive.context or {})
        if ctx.get("dagRevivedAt"):
            continue
        source_thread_id = ctx.get("sourceThreadId")
        replaced_msg_id = ctx.get("replacedMessageId")
        if not source_thread_id or replaced_msg_id is None:
            continue
        try:
            replaced_id_int = int(replaced_msg_id)
        except (TypeError, ValueError):
            continue

        source_thread = (
            session.query(TeachingAgentThreads)
            .filter(
                TeachingAgentThreads.id == str(source_thread_id),
                TeachingAgentThreads.status != "SUPERSEDED",
            )
            .first()
        )
        if source_thread is None:
            continue

        archive_msgs = (
            session.query(TeachingAgentMessages)
            .filter_by(thread_id=archive.id)
            .order_by(TeachingAgentMessages.id.asc())
            .all()
        )
        if not archive_msgs:
            archive.context = {**ctx, "dagRevivedAt": now_iso, "dagRevivedInto": source_thread.id}
            continue

        source_msgs = (
            session.query(TeachingAgentMessages)
            .filter_by(thread_id=source_thread.id)
            .order_by(TeachingAgentMessages.id.asc())
            .all()
        )
        predecessors = [m for m in source_msgs if m.id < replaced_id_int]
        attach_parent_id = predecessors[-1].id if predecessors else None

        active_leaf_before = source_thread.active_leaf_message_id or (
            source_msgs[-1].id if source_msgs else None
        )

        # Link the moved suffix chain internally before reparenting its root onto source_thread.
        for idx in range(1, len(archive_msgs)):
            if archive_msgs[idx].parent_message_id is None:
                archive_msgs[idx].parent_message_id = archive_msgs[idx - 1].id
                archive_msgs[idx].branch_index = 0

        root_moved = archive_msgs[0]
        root_moved.parent_message_id = attach_parent_id
        for msg in archive_msgs:
            msg.thread_id = source_thread.id
            messages_restored += 1
        session.flush()

        siblings_query = session.query(TeachingAgentMessages).filter(
            TeachingAgentMessages.thread_id == source_thread.id
        )
        if attach_parent_id is None:
            siblings_query = siblings_query.filter(
                TeachingAgentMessages.parent_message_id.is_(None)
            )
        else:
            siblings_query = siblings_query.filter(
                TeachingAgentMessages.parent_message_id == attach_parent_id
            )
        siblings = siblings_query.order_by(TeachingAgentMessages.id.asc()).all()
        for idx, sibling in enumerate(siblings):
            sibling.branch_index = idx

        if active_leaf_before is not None:
            source_thread.active_leaf_message_id = active_leaf_before
        archive.context = {
            **ctx,
            "dagRevivedAt": now_iso,
            "dagRevivedInto": source_thread.id,
            "dagAttachParentId": attach_parent_id,
        }
        threads_revived += 1
        touched_source_ids.add(source_thread.id)
        session.flush()

    for source_id in sorted(touched_source_ids):
        all_msgs = (
            session.query(TeachingAgentMessages)
            .filter_by(thread_id=source_id)
            .order_by(TeachingAgentMessages.id.asc())
            .all()
        )
        if _write_v2_checkpoint_if_replayable(session, source_id, all_msgs, deps):
            checkpoints_written += 1

    if dry_run:
        session.rollback()
    else:
        session.commit()

    return {
        "supersededThreadsRevived": threads_revived,
        "supersededMessagesRestored": messages_restored,
        "checkpointsWritten": checkpoints_written,
    }


def prewarm_course_projects(session=None, *, dry_run: bool = False, deps: dict | None = None) -> dict:
    deps = deps or _runtime_imports()
    session = session or deps["db"].session
    DojoAdmins = deps["DojoAdmins"]
    Dojos = deps["Dojos"]
    TeachingCourseProjects = deps["TeachingCourseProjects"]
    TeachingAgentThreads = deps["TeachingAgentThreads"]
    teaching_id = deps["teaching_id"]
    dialect = _dialect_name(session)

    admin_courses = (
        session.query(DojoAdmins.user_id, DojoAdmins.dojo_id, Dojos.name, Dojos.id)
        .join(Dojos, Dojos.dojo_id == DojoAdmins.dojo_id)
        .order_by(DojoAdmins.user_id.asc(), DojoAdmins.dojo_id.asc())
        .all()
    )

    projects_created = 0
    threads_linked = 0
    now = datetime.datetime.utcnow()

    for owner_id, dojo_id, dojo_name, dojo_slug in admin_courses:
        title = (str(dojo_name or dojo_slug or "课程项目").strip() or "课程项目")[:240]
        existing = (
            session.query(TeachingCourseProjects)
            .filter_by(owner_id=owner_id, dojo_id=dojo_id)
            .first()
        )
        if existing is None:
            if dialect == "postgresql":
                proj_id = teaching_id("proj")
                res = session.execute(
                    text(
                        "INSERT INTO teaching_course_projects "
                        "(id, owner_id, dojo_id, title, icon, icon_color, custom_instructions, "
                        "pinned_material_ids, pinned, metadata, created, updated) "
                        "VALUES (:id, :owner_id, :dojo_id, :title, 'graduation-cap', 'emerald', '', "
                        "'[]'::jsonb, FALSE, '{}'::jsonb, :now, :now) "
                        "ON CONFLICT (owner_id, dojo_id) DO NOTHING"
                    ),
                    {
                        "id": proj_id,
                        "owner_id": owner_id,
                        "dojo_id": dojo_id,
                        "title": title,
                        "now": now,
                    },
                )
                if getattr(res, "rowcount", 0):
                    projects_created += 1
                existing = (
                    session.query(TeachingCourseProjects)
                    .filter_by(owner_id=owner_id, dojo_id=dojo_id)
                    .first()
                )
            else:
                existing = TeachingCourseProjects(
                    owner_id=owner_id,
                    dojo_id=dojo_id,
                    title=title,
                    icon="graduation-cap",
                    icon_color="emerald",
                    custom_instructions="",
                    pinned_material_ids=[],
                )
                session.add(existing)
                session.flush()
                projects_created += 1

        if existing is not None:
            updated_rows = (
                session.query(TeachingAgentThreads)
                .filter(
                    TeachingAgentThreads.user_id == owner_id,
                    TeachingAgentThreads.dojo_id == dojo_id,
                    TeachingAgentThreads.project_id.is_(None),
                    TeachingAgentThreads.status != "SUPERSEDED",
                )
                .update(
                    {TeachingAgentThreads.project_id: existing.id},
                    synchronize_session=False,
                )
            )
            threads_linked += int(updated_rows or 0)

    if dry_run:
        session.rollback()
    else:
        session.commit()

    return {
        "projectsCreated": projects_created,
        "threadsLinkedToProjects": threads_linked,
    }


def run_all_backfills(session=None, *, batch_size: int = 500, dry_run: bool = False, deps: dict | None = None) -> dict:
    linear = backfill_linear_threads_dag(session=session, batch_size=batch_size, dry_run=dry_run, deps=deps)
    revived = revive_superseded_edit_branches(session=session, dry_run=dry_run, deps=deps)
    projects = prewarm_course_projects(session=session, dry_run=dry_run, deps=deps)
    return {
        **linear,
        **revived,
        **projects,
        "checkpointsWritten": linear["checkpointsWritten"] + revived["checkpointsWritten"],
        "dryRun": bool(dry_run),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill AISecEdu Workbench v4 DAG, SUPERSEDED branches, and Course Projects.")
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    from flask import has_app_context

    if has_app_context():
        summary = run_all_backfills(batch_size=args.batch_size, dry_run=args.dry_run)
    else:
        from CTFd import create_app

        app = create_app()
        with app.app_context():
            summary = run_all_backfills(batch_size=args.batch_size, dry_run=args.dry_run)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
