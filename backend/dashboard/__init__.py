"""Web Dashboard v2 package for Monika AI Agent."""
from backend.dashboard.router import (
    dashboard_router,
    list_diary_files,
    render_dashboard_html,
    resolve_safe_diary_path,
    tail_audit_log,
)
from backend.dashboard.templates import (
    build_dynamic_relationship_badges,
    js_safe_json,
    render_dashboard_page,
)

__all__ = [
    "dashboard_router",
    "render_dashboard_html",
    "render_dashboard_page",
    "build_dynamic_relationship_badges",
    "js_safe_json",
    "resolve_safe_diary_path",
    "list_diary_files",
    "tail_audit_log",
]
