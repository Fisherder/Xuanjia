"""Modular route package for dojo_plugin.api.v1.teaching."""

from . import (
    _namespace,
    helpers_attachments,
    helpers_core,
    helpers_context,
    helpers_dashboard,
    dashboard,
    courses,
    skills_and_threads,
    thread_options,
    teacher_tools,
    thread_messages,
    candidates,
    artifacts,
    jobs_and_actions,
    materials,
    insights_and_self_learning,
    cohort_analytics,
    runtime_host,
    runtime_client,
    grading,
    grading_speedgrader,
    grading_batch,
    grading_gradebook,
)

_namespace.mount_workbench_v4_routes(_namespace.teaching_namespace)
