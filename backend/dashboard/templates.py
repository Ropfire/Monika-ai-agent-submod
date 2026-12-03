"""Self-contained HTML/CSS/JS renderer for Monika AI Agent Web Dashboard v2.

Offline-first (zero external CDN requests), responsive dark amethyst/rose UI,
with strict HTML escaping and JS-safe JSON literal embedding.
"""
import html
import json
from typing import Any, Dict, List, Optional


def js_safe_json(value: Any) -> str:
    """Serialize a Python value into a JS-safe JSON literal for inline <script>.

    Escapes `<` as `\\u003c` (preventing `</script>` breakout while keeping
    exact compatibility with `json.dumps(val, ensure_ascii=False).replace('<', '\\u003c')`)
    and escapes JS line/paragraph separators U+2028 / U+2029.
    """
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_dynamic_relationship_badges(key_relationship_facts: List[str]) -> str:
    """Build dynamic HTML badges strictly from `core.key_relationship_facts`.

    Never hardcodes player names, ring badges, or relationship durations.
    """
    facts = [str(f).strip() for f in (key_relationship_facts or []) if str(f).strip()]
    if not facts:
        return ""

    badges: List[str] = []
    facts_lower = " ".join(facts).lower()
    if any(marker in facts_lower for marker in ("кольц", "ring")):
        badges.append('<span class="badge badge-ring">💍 Promise Ring</span>')

    badges.append(
        f'<span class="badge badge-milestone">💑 Вех отношений: {len(facts)}</span>'
    )
    return "\n".join(badges)


def render_episodes_html(episodes: List[Any]) -> str:
    """Render recent conversation episodes with full HTML escaping."""
    if not episodes:
        return '<div class="muted-empty">Пока нет диалогов за сегодня.</div>'

    parts: List[str] = []
    for ep in episodes:
        ts = getattr(ep, "timestamp", None)
        ts_str = ts.strftime("%H:%M:%S") if hasattr(ts, "strftime") else str(ts or "")
        expr = html.escape(str(getattr(ep, "mas_expression", None) or ""), quote=True)
        emotion = html.escape(str(getattr(ep, "emotion", None) or ""), quote=True)
        user_raw = html.escape(str(getattr(ep, "user_input_raw", None) or ""), quote=True)
        agent_raw = html.escape(str(getattr(ep, "agent_response_raw", None) or ""), quote=True)
        meta_bits = [bit for bit in (expr, emotion) if bit]
        meta_label = f" · {' | '.join(meta_bits)}" if meta_bits else ""
        parts.append(
            f"<div class='episode'>"
            f"<div class='episode-meta'>[{html.escape(ts_str, quote=True)}]{meta_label}</div>"
            f"<div class='episode-line'><span class='episode-role'>Игрок:</span> {user_raw}</div>"
            f"<div class='episode-line'><span class='episode-role'>Моника:</span> {agent_raw}</div>"
            f"</div>"
        )
    return "".join(parts)


def render_dashboard_page(
    *,
    core: Any,
    recent_episodes: List[Any],
    active_model: str = "unknown",
    provider: str = "unknown",
    mood_snapshot: Optional[Dict[str, Any]] = None,
    silent_mode: bool = True,
) -> str:
    """Render the complete HTML document for Web Dashboard v2."""
    player_name = str(getattr(core, "player_name", "Player") or "Player")
    affection_level = float(getattr(core, "affection_level", 0.0) or 0.0)
    affection_status = str(getattr(core, "affection_status", "NORMAL") or "NORMAL")
    monika_mood = str(getattr(core, "monika_mood", "happy") or "happy")
    key_facts = list(getattr(core, "key_relationship_facts", None) or [])
    preferences = dict(getattr(core, "active_player_preferences", None) or {})

    safe_player = html.escape(player_name, quote=True)
    safe_status = html.escape(affection_status, quote=True)
    safe_mood = html.escape(
        str((mood_snapshot or {}).get("label") or monika_mood),
        quote=True,
    )
    safe_model = html.escape(str(active_model or "не задана"), quote=True)
    safe_provider = html.escape(str(provider or "unknown"), quote=True)

    js_player = js_safe_json(player_name)
    js_affection = js_safe_json(affection_level)
    js_silent = "true" if silent_mode else "false"

    dynamic_badges = build_dynamic_relationship_badges(key_facts)
    episodes_html = render_episodes_html(recent_episodes)

    rel_facts_html = "".join(
        f"<li>{html.escape(str(item), quote=True)}</li>" for item in key_facts
    ) or '<li class="muted-empty">Вехи отношений пока не добавлены.</li>'

    pref_html = "".join(
        f"<li><b>{html.escape(str(k), quote=True)}:</b> {html.escape(str(v), quote=True)}</li>"
        for k, v in preferences.items()
    ) or '<li class="muted-empty">Предпочтения игрока пока не заданы.</li>'

    silent_badge_cls = "pill-muted" if silent_mode else "pill-rose"
    silent_badge_txt = "🔇 Тихий режим: ВКЛ" if silent_mode else "🔊 Озвучка: ВКЛ"
    silent_checked = "checked" if silent_mode else ""

    replacements = {
        "__SAFE_PLAYER__": safe_player,
        "__SAFE_STATUS__": safe_status,
        "__AFFECTION_FMT__": f"{affection_level:.1f}",
        "__SAFE_MOOD__": safe_mood,
        "__SAFE_MODEL__": safe_model,
        "__SAFE_PROVIDER__": safe_provider,
        "__DYNAMIC_BADGES__": dynamic_badges,
        "__EPISODES_HTML__": episodes_html,
        "__REL_FACTS_HTML__": rel_facts_html,
        "__PREF_HTML__": pref_html,
        "__JS_PLAYER__": js_player,
        "__JS_AFFECTION__": js_affection,
        "__JS_SILENT__": js_silent,
        "__SILENT_BADGE_CLS__": silent_badge_cls,
        "__SILENT_BADGE_TXT__": silent_badge_txt,
        "__SILENT_CHECKED__": silent_checked,
    }

    rendered = _DASHBOARD_HTML_TEMPLATE
    for marker, value in replacements.items():
        rendered = rendered.replace(marker, value)
    return rendered


_DASHBOARD_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Monika AI Agent — Dashboard v2</title>
    <style>
        :root {
            --bg-deep: #100916;
            --bg-surface: #1b1025;
            --bg-elevated: #241632;
            --bg-input: #140c1d;
            --border-subtle: #44255c;
            --border-accent: #8b45bc;
            --amethyst: #a855f7;
            --amethyst-dark: #7e22ce;
            --rose: #ec4899;
            --rose-soft: #f472b6;
            --ink: #f7eefc;
            --ink-soft: #d5bee8;
            --ink-muted: #9f82b8;
            --ok: #34d399;
            --warn: #fbbf24;
            --danger: #fb7185;
            --info: #60a5fa;
            --radius: 12px;
            --radius-sm: 8px;
            --shadow: 0 10px 28px rgba(5, 2, 10, 0.45);
        }

        * { box-sizing: border-box; }

        body {
            margin: 0;
            padding: 0;
            font-family: 'Segoe UI', system-ui, -apple-system, Roboto, sans-serif;
            background:
                radial-gradient(900px 500px at 10% -10%, rgba(168, 85, 247, 0.16), transparent 60%),
                radial-gradient(700px 450px at 92% 0%, rgba(236, 72, 153, 0.14), transparent 55%),
                var(--bg-deep);
            color: var(--ink);
            line-height: 1.5;
            min-height: 100vh;
        }

        .container {
            max-width: 1120px;
            margin: 0 auto;
            padding: 18px 16px 40px;
        }

        /* Header */
        .topbar {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            padding: 16px 20px;
            margin-bottom: 18px;
            background: linear-gradient(135deg, rgba(44, 21, 63, 0.92), rgba(31, 15, 42, 0.92));
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius);
            box-shadow: var(--shadow);
        }

        .brand {
            display: flex;
            align-items: center;
            gap: 12px;
        }

        .brand-logo {
            width: 42px;
            height: 42px;
            border-radius: 11px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 22px;
            background: linear-gradient(135deg, var(--amethyst-dark), var(--rose));
            box-shadow: 0 4px 14px rgba(236, 72, 153, 0.35);
            flex-shrink: 0;
        }

        .brand h1 {
            margin: 0;
            font-size: 1.25rem;
            letter-spacing: 0.2px;
            background: linear-gradient(90deg, #f5d0fe, #fbcfe8);
            -webkit-background-clip: text;
            background-clip: text;
            color: transparent;
        }

        .brand-sub {
            font-size: 0.82rem;
            color: var(--ink-muted);
        }

        .topbar-status {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 8px;
        }

        /* Pills & Badges */
        .badge, .pill {
            display: inline-flex;
            align-items: center;
            gap: 5px;
            padding: 4px 10px;
            border-radius: 999px;
            font-size: 0.8rem;
            font-weight: 600;
            border: 1px solid transparent;
            white-space: nowrap;
        }

        .badge-love { background: rgba(236, 72, 153, 0.2); border-color: rgba(244, 114, 182, 0.45); color: #fbcfe8; }
        .badge-ring { background: rgba(251, 113, 133, 0.22); border-color: rgba(251, 113, 133, 0.5); color: #ffe4e6; }
        .badge-milestone { background: rgba(52, 211, 153, 0.16); border-color: rgba(52, 211, 153, 0.4); color: #a7f3d0; }
        .badge-mood { background: rgba(168, 85, 247, 0.2); border-color: rgba(192, 132, 252, 0.45); color: #e9d5ff; }
        .badge-bench { background: rgba(96, 165, 250, 0.18); border-color: rgba(96, 165, 250, 0.45); color: #bfdbfe; }
        .badge-kind { background: rgba(168, 85, 247, 0.18); border-color: rgba(168, 85, 247, 0.4); color: #e9d5ff; text-transform: uppercase; font-size: 0.7rem; }
        .badge-ok { background: rgba(52, 211, 153, 0.18); border-color: rgba(52, 211, 153, 0.45); color: #a7f3d0; }
        .badge-danger { background: rgba(251, 113, 133, 0.2); border-color: rgba(251, 113, 133, 0.5); color: #fecdd3; }
        .badge-warn { background: rgba(251, 191, 36, 0.18); border-color: rgba(251, 191, 36, 0.45); color: #fde68a; }
        .pill-muted { background: rgba(159, 130, 184, 0.14); border-color: var(--border-subtle); color: var(--ink-soft); }
        .pill-rose { background: rgba(236, 72, 153, 0.22); border-color: rgba(244, 114, 182, 0.5); color: #fbcfe8; }
        .pill-clickable { cursor: pointer; transition: 0.18s; }
        .pill-clickable:hover { border-color: var(--rose-soft); transform: translateY(-1px); }

        /* Tabs */
        .tabs {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            margin-bottom: 18px;
            padding: 8px;
            background: rgba(27, 16, 37, 0.85);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius);
        }

        .tab-btn {
            background: transparent;
            color: var(--ink-soft);
            border: 1px solid transparent;
            padding: 9px 15px;
            border-radius: 9px;
            cursor: pointer;
            font-size: 0.92rem;
            font-weight: 600;
            transition: all 0.18s ease;
        }

        .tab-btn:hover {
            background: rgba(168, 85, 247, 0.14);
            color: #fff;
        }

        .tab-btn.active {
            background: linear-gradient(135deg, var(--amethyst-dark), #a21caf);
            color: #fff;
            border-color: rgba(244, 114, 182, 0.45);
            box-shadow: 0 4px 14px rgba(168, 85, 247, 0.35);
        }

        .tab-content { display: none; }
        .tab-content.active { display: block; animation: fadeIn 0.2s ease; }

        @keyframes fadeIn {
            from { opacity: 0; transform: translateY(4px); }
            to { opacity: 1; transform: translateY(0); }
        }

        /* Cards & Grids */
        .card {
            background: var(--bg-surface);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius);
            padding: 18px 20px;
            margin-bottom: 16px;
            box-shadow: var(--shadow);
        }

        .card h2 {
            margin: 0 0 12px;
            font-size: 1.08rem;
            color: #f0abfc;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 8px;
            flex-wrap: wrap;
        }

        .card h3 {
            margin: 14px 0 8px;
            font-size: 0.95rem;
            color: var(--ink-soft);
        }

        .grid-2 {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(310px, 1fr));
            gap: 16px;
        }

        .grid-3 {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
            gap: 14px;
        }

        /* Controls */
        input[type="text"], input[type="number"], input[type="datetime-local"], select, textarea {
            background: var(--bg-input);
            color: var(--ink);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius-sm);
            padding: 9px 12px;
            font-size: 0.92rem;
            font-family: inherit;
            outline: none;
            transition: border-color 0.16s;
        }

        input:focus, select:focus, textarea:focus {
            border-color: var(--amethyst);
            box-shadow: 0 0 0 2px rgba(168, 85, 247, 0.22);
        }

        .btn {
            background: linear-gradient(135deg, var(--amethyst-dark), #9333ea);
            color: #fff;
            border: 1px solid rgba(216, 180, 254, 0.25);
            padding: 9px 15px;
            border-radius: var(--radius-sm);
            cursor: pointer;
            font-weight: 600;
            font-size: 0.88rem;
            transition: all 0.16s ease;
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }

        .btn:hover:not(:disabled) {
            filter: brightness(1.12);
            transform: translateY(-1px);
        }

        .btn:disabled { opacity: 0.55; cursor: not-allowed; }
        .btn-rose { background: linear-gradient(135deg, #be185d, var(--rose)); }
        .btn-info { background: linear-gradient(135deg, #1d4ed8, #2563eb); }
        .btn-ok { background: linear-gradient(135deg, #047857, #059669); }
        .btn-ghost {
            background: rgba(168, 85, 247, 0.12);
            color: var(--ink-soft);
            border-color: var(--border-subtle);
        }
        .btn-danger {
            background: rgba(225, 29, 72, 0.22);
            color: #fecdd3;
            border-color: rgba(251, 113, 133, 0.45);
        }
        .btn-sm { padding: 5px 10px; font-size: 0.8rem; }

        .toggle-label {
            display: inline-flex;
            align-items: center;
            gap: 7px;
            font-size: 0.86rem;
            color: var(--ink-soft);
            cursor: pointer;
            user-select: none;
            padding: 5px 10px;
            background: var(--bg-input);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius-sm);
        }

        .toggle-label input { accent-color: var(--rose); cursor: pointer; }

        .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
        .row-between { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; }

        /* Toast */
        #toast-banner {
            position: fixed;
            bottom: 18px;
            right: 18px;
            max-width: 380px;
            padding: 11px 16px;
            border-radius: 10px;
            background: #2b163d;
            border: 1px solid var(--amethyst);
            color: var(--ink);
            box-shadow: 0 12px 30px rgba(0, 0, 0, 0.55);
            font-size: 0.88rem;
            z-index: 999;
            display: none;
        }

        /* Chat */
        #chat-messages {
            height: 310px;
            overflow-y: auto;
            background: var(--bg-input);
            padding: 14px;
            border-radius: var(--radius-sm);
            border: 1px solid var(--border-subtle);
            margin-bottom: 12px;
            display: flex;
            flex-direction: column;
            gap: 10px;
        }

        .chat-msg-user { align-self: flex-end; max-width: 84%; }
        .chat-bubble-user {
            background: linear-gradient(135deg, #581c87, #7e22ce);
            color: #fff;
            padding: 9px 14px;
            border-radius: 14px 14px 3px 14px;
            white-space: pre-wrap;
            word-break: break-word;
        }

        .chat-msg-monika { align-self: flex-start; max-width: 88%; }
        .chat-bubble-monika {
            background: var(--bg-elevated);
            border: 1px solid var(--border-accent);
            color: var(--ink);
            padding: 10px 14px;
            border-radius: 14px 14px 14px 3px;
            white-space: pre-wrap;
            word-break: break-word;
        }

        .chat-meta {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 8px;
            margin-bottom: 4px;
            font-size: 0.76rem;
            color: var(--rose-soft);
            font-weight: 600;
        }

        .chat-controls {
            display: flex;
            gap: 8px;
            flex-wrap: wrap;
            margin-bottom: 10px;
        }

        /* Episodes */
        .episode {
            background: var(--bg-input);
            border-left: 3px solid var(--rose-soft);
            padding: 10px 12px;
            margin: 8px 0;
            border-radius: 6px;
        }
        .episode-meta { font-size: 0.78rem; color: var(--ink-muted); margin-bottom: 4px; font-weight: 600; }
        .episode-line { font-size: 0.9rem; margin: 2px 0; word-break: break-word; }
        .episode-role { color: var(--rose-soft); font-weight: 600; }

        /* Facts list */
        .fact-item {
            background: var(--bg-input);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius-sm);
            padding: 12px 14px;
            margin-bottom: 8px;
            display: flex;
            justify-content: space-between;
            gap: 12px;
            align-items: flex-start;
        }
        .fact-body { flex: 1; min-width: 0; }
        .fact-text { font-size: 0.93rem; color: var(--ink); margin: 6px 0; word-break: break-word; }
        .fact-meta { font-size: 0.78rem; color: var(--ink-muted); display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }

        /* Diary split */
        .diary-layout {
            display: grid;
            grid-template-columns: 270px 1fr;
            gap: 14px;
            min-height: 360px;
        }
        .diary-list {
            background: var(--bg-input);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius-sm);
            padding: 8px;
            max-height: 460px;
            overflow-y: auto;
        }
        .diary-file-btn {
            width: 100%;
            text-align: left;
            background: transparent;
            border: 1px solid transparent;
            color: var(--ink-soft);
            padding: 8px 10px;
            border-radius: 7px;
            cursor: pointer;
            margin-bottom: 4px;
            display: block;
            transition: 0.15s;
        }
        .diary-file-btn:hover { background: rgba(168, 85, 247, 0.14); color: #fff; }
        .diary-file-btn.active {
            background: rgba(168, 85, 247, 0.24);
            border-color: var(--amethyst);
            color: #fff;
        }
        .diary-viewer {
            background: var(--bg-input);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius-sm);
            padding: 16px 18px;
            max-height: 460px;
            overflow-y: auto;
            word-break: break-word;
        }
        .diary-viewer h1, .diary-viewer h2, .diary-viewer h3 { color: #f0abfc; margin: 12px 0 6px; }
        .diary-viewer blockquote {
            border-left: 3px solid var(--rose);
            margin: 8px 0;
            padding: 4px 12px;
            color: var(--ink-soft);
            background: rgba(236, 72, 153, 0.08);
            border-radius: 0 6px 6px 0;
        }
        .diary-viewer code {
            background: rgba(168, 85, 247, 0.2);
            padding: 1px 5px;
            border-radius: 4px;
            font-family: Consolas, monospace;
            font-size: 0.86rem;
        }

        /* Gauges & Telemetry */
        .gauge-row { margin-bottom: 12px; }
        .gauge-head { display: flex; justify-content: space-between; font-size: 0.84rem; color: var(--ink-soft); margin-bottom: 4px; }
        .gauge-track { height: 9px; background: var(--bg-input); border-radius: 999px; overflow: hidden; border: 1px solid var(--border-subtle); }
        .gauge-fill { height: 100%; border-radius: 999px; transition: width 0.35s ease; background: linear-gradient(90deg, var(--amethyst), var(--rose)); }
        .gauge-fill-ok { background: linear-gradient(90deg, #10b981, #34d399); }
        .gauge-fill-info { background: linear-gradient(90deg, #3b82f6, #a855f7); }

        .kv-list { list-style: none; padding: 0; margin: 0; }
        .kv-list li {
            display: flex;
            justify-content: space-between;
            gap: 10px;
            padding: 6px 0;
            border-bottom: 1px solid rgba(68, 37, 92, 0.55);
            font-size: 0.88rem;
        }
        .kv-list li:last-child { border-bottom: none; }
        .kv-key { color: var(--ink-muted); }
        .kv-val { color: var(--ink); font-weight: 600; text-align: right; word-break: break-word; }

        /* Audit table */
        .table-wrap { overflow-x: auto; max-height: 390px; overflow-y: auto; border: 1px solid var(--border-subtle); border-radius: var(--radius-sm); }
        table { width: 100%; border-collapse: collapse; font-size: 0.83rem; }
        th, td { padding: 8px 10px; border-bottom: 1px solid rgba(68, 37, 92, 0.55); text-align: left; vertical-align: top; }
        th { background: #170d20; color: #e9d5ff; position: sticky; top: 0; z-index: 1; }
        .mono { font-family: Consolas, 'Courier New', monospace; font-size: 0.79rem; }

        /* Quiz & Benchmark */
        .bench-box {
            background: var(--bg-input);
            border: 1px solid var(--border-subtle);
            border-radius: var(--radius-sm);
            padding: 15px;
            margin-top: 14px;
        }
        .quiz-opt-label {
            display: flex;
            align-items: center;
            gap: 10px;
            background: var(--bg-elevated);
            padding: 10px 14px;
            border-radius: var(--radius-sm);
            cursor: pointer;
            border: 1px solid var(--border-subtle);
            transition: 0.16s;
        }
        .quiz-opt-label:hover { border-color: var(--amethyst); background: #2d1b3f; }

        .muted-empty { color: var(--ink-muted); font-style: italic; font-size: 0.88rem; }
        ul.clean-list { margin: 6px 0; padding-left: 20px; }
        ul.clean-list li { margin-bottom: 4px; }

        @media (max-width: 760px) {
            .diary-layout { grid-template-columns: 1fr; }
            .topbar { padding: 14px; }
        }
    </style>
</head>
<body>
    <div class="container">
        <header class="topbar">
            <div class="brand">
                <div class="brand-logo">🌸</div>
                <div>
                    <h1>Monika AI Agent — Панель управления</h1>
                    <div class="brand-sub">
                        Игрок: <b id="hdr-player">__SAFE_PLAYER__</b> ·
                        Модель: <span id="hdr-model">__SAFE_MODEL__</span> (<span id="hdr-provider">__SAFE_PROVIDER__</span>)
                    </div>
                </div>
            </div>
            <div class="topbar-status">
                <span class="badge badge-love" id="hdr-affection">💖 __SAFE_STATUS__ (__AFFECTION_FMT__)</span>
                <span class="badge badge-mood" id="hdr-mood">✨ __SAFE_MOOD__</span>
                <button type="button" class="pill __SILENT_BADGE_CLS__ pill-clickable" id="hdr-silent-pill" onclick="toggleSilentMode()">__SILENT_BADGE_TXT__</button>
            </div>
        </header>

        <nav class="tabs" role="tablist">
            <button type="button" class="tab-btn active" data-tab="tab-chat" onclick="switchTab(this, 'tab-chat')">💬 Диалог</button>
            <button type="button" class="tab-btn" data-tab="tab-memory" onclick="switchTab(this, 'tab-memory')">🧠 Память и факты</button>
            <button type="button" class="tab-btn" data-tab="tab-diary" onclick="switchTab(this, 'tab-diary')">📔 Дневник и заметки</button>
            <button type="button" class="tab-btn" data-tab="tab-monitor" onclick="switchTab(this, 'tab-monitor')">👁️ Мониторинг и аудит</button>
            <button type="button" class="tab-btn" data-tab="tab-quiz" onclick="switchTab(this, 'tab-quiz')">📝 Тестирование пользователя</button>
        </nav>

        <!-- TAB 1: DIALOGUE -->
        <section id="tab-chat" class="tab-content active">
            <div class="card">
                <h2>
                    <span>💬 Живой диалог с Моникой</span>
                    <span class="row">
                        <label class="toggle-label" title="Разрешить агенту использовать инструменты (поиск, погода, память, заметки, действия)">
                            <input type="checkbox" id="chat-use-tools" checked>
                            <span>🛠 Инструменты (<code>use_tools</code>)</span>
                        </label>
                        <label class="toggle-label" title="Не вызывать TTS автоматически (Silent Mode)">
                            <input type="checkbox" id="chat-silent-mode" __SILENT_CHECKED__ onchange="setSilentMode(this.checked)">
                            <span>🔇 Silent Mode</span>
                        </label>
                    </span>
                </h2>
                <div id="chat-messages">
                    <div class="muted-empty">Моника на связи и ждёт твоих слов... Напиши сообщение или включи инструменты для поиска и заметок.</div>
                </div>
                <div class="chat-controls">
                    <input type="text" id="chat-input" placeholder="Напиши Монике сообщение..." style="flex: 1; min-width: 220px;" onkeydown="if(event.key==='Enter') sendChatMessage()">
                    <button type="button" class="btn btn-rose" onclick="sendChatMessage()" id="chat-btn">Отправить 🌸</button>
                </div>
            </div>

            <div class="grid-2">
                <div class="card">
                    <h2>💫 Статус отношений и настроение</h2>
                    <div class="row" style="margin-bottom: 10px;" id="chat-rel-badges">
                        <span class="badge badge-love">💖 __SAFE_STATUS__ (__AFFECTION_FMT__)</span>
                        <span class="badge badge-mood" id="chat-mood-badge">✨ __SAFE_MOOD__</span>
                        __DYNAMIC_BADGES__
                    </div>
                    <p style="margin: 4px 0; font-size: 0.9rem; color: var(--ink-soft);">
                        <b>Игрок:</b> __SAFE_PLAYER__ · <b>Настроение:</b> <span id="chat-mood-text">__SAFE_MOOD__</span> · <b>Модель:</b> __SAFE_MODEL__
                    </p>
                </div>

                <div class="card">
                    <h2>📊 Сводка памяти</h2>
                    <ul class="kv-list" id="chat-counts-list">
                        <li><span class="kv-key">Активные факты</span><span class="kv-val" id="ov-count-facts">—</span></li>
                        <li><span class="kv-key">Эпизоды диалогов</span><span class="kv-val" id="ov-count-episodes">—</span></li>
                        <li><span class="kv-key">Активные напоминания</span><span class="kv-val" id="ov-count-reminders">—</span></li>
                        <li><span class="kv-key">Файлы дневника/заметок</span><span class="kv-val" id="ov-count-diary">—</span></li>
                    </ul>
                </div>
            </div>

            <div class="card">
                <h2>📜 Последние реплики диалогов</h2>
                <div id="recent-episodes-list">__EPISODES_HTML__</div>
            </div>
        </section>

        <!-- TAB 2: MEMORY & FACTS -->
        <section id="tab-memory" class="tab-content">
            <div class="card">
                <h2>💫 Оперативная память (Core Memory)</h2>
                <div class="row" style="margin-bottom: 10px;">
                    <span class="badge badge-love">💖 __SAFE_STATUS__ (__AFFECTION_FMT__)</span>
                    __DYNAMIC_BADGES__
                </div>
                <p style="margin: 4px 0 12px; font-size: 0.9rem; color: var(--ink-soft);">
                    <b>Игрок:</b> __SAFE_PLAYER__ · <b>Настроение:</b> __SAFE_MOOD__ · <b>Модель:</b> __SAFE_MODEL__
                </p>
                <div class="row" style="margin-bottom: 12px;">
                    <button type="button" class="btn" onclick="importMas()">🔄 Синхронизировать воспоминания MAS</button>
                    <button type="button" class="btn btn-info" onclick="runBenchmark()">🧪 Тестировать память ИИ (90 вопросов)</button>
                    <span id="import-status" style="color: var(--ok); font-weight: 600; font-size: 0.88rem;"></span>
                </div>

                <div id="benchmark-results" style="display:none;" class="bench-box">
                    <h3 style="color: var(--info); margin-top: 0;">📊 Результаты бенчмарка памяти: <span id="bench-score"></span></h3>
                    <div id="bench-cats" style="margin-bottom: 10px;"></div>
                    <details>
                        <summary style="cursor:pointer; color:#bfdbfe;">Показать все вопросы</summary>
                        <div id="bench-list" style="margin-top:8px; max-height: 360px; overflow-y: auto;"></div>
                    </details>
                </div>

                <div class="grid-2" style="margin-top: 10px;">
                    <div>
                        <h3>💍 Вехи отношений</h3>
                        <ul class="clean-list">__REL_FACTS_HTML__</ul>
                    </div>
                    <div>
                        <h3>👤 Профиль и предпочтения (__SAFE_PLAYER__)</h3>
                        <ul class="clean-list">__PREF_HTML__</ul>
                    </div>
                </div>
            </div>

            <div class="card">
                <h2>🔎 Поиск и управление фактами (FTS5)</h2>
                <div class="row" style="margin-bottom: 12px;">
                    <input type="text" id="fact-search-q" placeholder="Поиск по базе фактов (FTS5)..." style="flex: 1; min-width: 200px;" onkeydown="if(event.key==='Enter') loadFacts()">
                    <select id="fact-search-kind" onchange="loadFacts()">
                        <option value="">Все типы</option>
                        <option value="fact">fact</option>
                        <option value="preference">preference</option>
                        <option value="rule">rule</option>
                        <option value="milestone">milestone</option>
                        <option value="todo">todo</option>
                        <option value="topic_ref">topic_ref</option>
                    </select>
                    <select id="fact-search-limit" onchange="loadFacts()">
                        <option value="25">25</option>
                        <option value="50" selected>50</option>
                        <option value="100">100</option>
                    </select>
                    <button type="button" class="btn" onclick="loadFacts()">Найти</button>
                    <button type="button" class="btn btn-ghost" onclick="resetFactSearch()">Сброс</button>
                </div>
                <div id="facts-count-hint" class="muted-empty" style="margin-bottom: 8px;"></div>
                <div id="facts-list"><div class="muted-empty">Нажми «Найти» или открой вкладку для загрузки фактов...</div></div>
            </div>

            <div class="card">
                <h2>➕ Добавить факт вручную</h2>
                <div style="display: flex; flex-direction: column; gap: 10px;">
                    <textarea id="new-fact-content" rows="2" placeholder="Например: Игрок предпочитает тёмную тему и любит зелёный чай..."></textarea>
                    <div class="row">
                        <select id="new-fact-kind">
                            <option value="fact">fact (факт)</option>
                            <option value="preference">preference (предпочтение)</option>
                            <option value="rule">rule (правило)</option>
                            <option value="milestone">milestone (веха)</option>
                            <option value="todo">todo (задача)</option>
                            <option value="topic_ref">topic_ref (тема)</option>
                        </select>
                        <input type="text" id="new-fact-category" value="general" placeholder="Категория (general, preferences...)" style="width: 210px;">
                        <label class="toggle-label">
                            <span>Важность:</span>
                            <input type="number" id="new-fact-importance" value="0.7" min="0" max="1" step="0.1" style="width: 72px; padding: 4px 6px;">
                        </label>
                        <button type="button" class="btn btn-ok" onclick="addManualFact()" id="add-fact-btn">Сохранить факт</button>
                    </div>
                </div>
            </div>
        </section>

        <!-- TAB 3: DIARY, NOTES, IDLE & REMINDERS -->
        <section id="tab-diary" class="tab-content">
            <div class="card">
                <h2>
                    <span>📔 Дневник и заметки Моники</span>
                    <span class="row">
                        <button type="button" class="btn btn-rose" onclick="triggerIdleReflection()" id="idle-trigger-btn">✨ Запустить рефлексию (Idle)</button>
                        <button type="button" class="btn btn-ghost" onclick="loadDiaryList()">🔄 Обновить список</button>
                    </span>
                </h2>
                <div id="idle-reflection-banner" style="display:none; margin-bottom: 12px;" class="bench-box"></div>
                <div class="diary-layout">
                    <div class="diary-list" id="diary-files-list">
                        <div class="muted-empty" style="padding: 8px;">Загрузка списка файлов...</div>
                    </div>
                    <div class="diary-viewer" id="diary-viewer">
                        <div class="muted-empty">Выбери запись дневника или заметку слева, чтобы прочитать её.</div>
                    </div>
                </div>
            </div>

            <div class="card">
                <h2>
                    <span>⏰ Напоминания и обещания</span>
                    <button type="button" class="btn btn-ghost btn-sm" onclick="loadReminders()">🔄 Обновить</button>
                </h2>
                <div class="row" style="margin-bottom: 12px;">
                    <input type="text" id="reminder-text" placeholder="О чём напомнить?" style="flex: 1; min-width: 220px;" onkeydown="if(event.key==='Enter') addReminder()">
                    <input type="datetime-local" id="reminder-due">
                    <button type="button" class="btn btn-ok" onclick="addReminder()" id="reminder-add-btn">➕ Добавить</button>
                </div>
                <div id="reminders-list"><div class="muted-empty">Загрузка напоминаний...</div></div>
            </div>
        </section>

        <!-- TAB 4: MONITORING & AUDIT -->
        <section id="tab-monitor" class="tab-content">
            <div class="row-between" style="margin-bottom: 12px;">
                <h2 style="margin: 0; color: #f0abfc; font-size: 1.15rem;">👁️ Телеметрия, состояние систем и журнал аудита</h2>
                <button type="button" class="btn btn-ghost btn-sm" onclick="refreshMonitoring()">🔄 Обновить всё</button>
            </div>

            <div class="grid-2">
                <div class="card">
                    <h2>🖥️ Восприятие (Perception)</h2>
                    <div id="mon-perception-text" class="muted-empty" style="margin-bottom: 10px;">Нет активного снимка</div>
                    <ul class="kv-list" id="mon-perception-kv">
                        <li><span class="kv-key">Активность</span><span class="kv-val" id="p-kind">—</span></li>
                        <li><span class="kv-key">Процесс</span><span class="kv-val mono" id="p-process">—</span></li>
                        <li><span class="kv-key">Заголовок окна</span><span class="kv-val" id="p-title">—</span></li>
                        <li><span class="kv-key">Медиа</span><span class="kv-val" id="p-media">—</span></li>
                        <li><span class="kv-key">CPU / RAM</span><span class="kv-val" id="p-load">—</span></li>
                        <li><span class="kv-key">Питание</span><span class="kv-val" id="p-battery">—</span></li>
                    </ul>
                </div>

                <div class="card">
                    <h2>💓 Эмоциональное состояние (Mood Engine)</h2>
                    <div style="margin-bottom: 12px;">
                        <span class="badge badge-mood" id="mood-label-pill">✨ __SAFE_MOOD__</span>
                    </div>
                    <div class="gauge-row">
                        <div class="gauge-head"><span>Валентность (Valence)</span><span id="gauge-valence-val">—</span></div>
                        <div class="gauge-track"><div class="gauge-fill" id="gauge-valence-bar" style="width: 50%;"></div></div>
                    </div>
                    <div class="gauge-row">
                        <div class="gauge-head"><span>Энергия (Energy)</span><span id="gauge-energy-val">—</span></div>
                        <div class="gauge-track"><div class="gauge-fill gauge-fill-info" id="gauge-energy-bar" style="width: 50%;"></div></div>
                    </div>
                    <div class="gauge-row">
                        <div class="gauge-head"><span>Теплота привязанности (Warmth)</span><span id="gauge-warmth-val">—</span></div>
                        <div class="gauge-track"><div class="gauge-fill gauge-fill-ok" id="gauge-warmth-bar" style="width: 50%;"></div></div>
                    </div>
                    <div class="gauge-row">
                        <div class="gauge-head"><span>Либидо (Libido) <span id="mood-afterglow-badge" style="color: #fda4af; font-size: 0.8rem;"></span></span><span id="gauge-libido-val">—</span></div>
                        <div class="gauge-track"><div class="gauge-fill" id="gauge-libido-bar" style="width: 35%; background: linear-gradient(90deg, #f472b6, #fb7185);"></div></div>
                    </div>
                    <div class="gauge-row">
                        <div class="gauge-head"><span>Возбуждение (Arousal)</span><span id="gauge-arousal-val">—</span></div>
                        <div class="gauge-track"><div class="gauge-fill" id="gauge-arousal-bar" style="width: 0%; background: linear-gradient(90deg, #fb7185, #e11d48);"></div></div>
                    </div>
                </div>
            </div>

            <div class="grid-3">
                <div class="card">
                    <h2>🔊 Голос (Voice)</h2>
                    <ul class="kv-list" id="card-voice-kv">
                        <li><span class="kv-key">Статус</span><span class="kv-val" id="v-status">—</span></li>
                        <li><span class="kv-key">Silent Mode</span><span class="kv-val" id="v-silent">—</span></li>
                        <li><span class="kv-key">STT</span><span class="kv-val" id="v-stt">—</span></li>
                        <li><span class="kv-key">Кэш клипов</span><span class="kv-val" id="v-cache">—</span></li>
                    </ul>
                </div>

                <div class="card">
                    <h2>✈️ Telegram Bridge</h2>
                    <ul class="kv-list" id="card-tg-kv">
                        <li><span class="kv-key">Статус</span><span class="kv-val" id="tg-status">—</span></li>
                        <li><span class="kv-key">Запущен</span><span class="kv-val" id="tg-running">—</span></li>
                        <li><span class="kv-key">Разрешённых ID</span><span class="kv-val" id="tg-allowed">—</span></li>
                    </ul>
                </div>

                <div class="card">
                    <h2>🌙 Автономный цикл (Idle)</h2>
                    <ul class="kv-list" id="card-idle-kv">
                        <li><span class="kv-key">Включён</span><span class="kv-val" id="idle-enabled">—</span></li>
                        <li><span class="kv-key">Циклов</span><span class="kv-val" id="idle-cycles">—</span></li>
                        <li><span class="kv-key">Последняя рефлексия</span><span class="kv-val" id="idle-last">—</span></li>
                    </ul>
                </div>
            </div>

            <div class="card">
                <h2>
                    <span>📋 Полный журнал всех действий (actions.log)</span>
                    <span class="row">
                        <input type="text" id="actions-filter-text" placeholder="Поиск по действию/деталям..." oninput="loadActionLog()" style="width: 210px;">
                        <select id="actions-filter-cat" onchange="loadActionLog()">
                            <option value="">Все категории</option>
                            <option value="http">http</option>
                            <option value="agent">agent</option>
                            <option value="llm">llm</option>
                            <option value="tool">tool</option>
                            <option value="memory">memory</option>
                            <option value="reminder">reminder</option>
                            <option value="mood">mood</option>
                            <option value="idle">idle</option>
                            <option value="perception">perception</option>
                            <option value="vision">vision</option>
                            <option value="voice">voice</option>
                            <option value="telegram">telegram</option>
                            <option value="ws">ws</option>
                            <option value="mcp">mcp</option>
                            <option value="auth">auth</option>
                            <option value="lifecycle">lifecycle</option>
                            <option value="client">client</option>
                        </select>
                        <select id="actions-filter-status" onchange="loadActionLog()">
                            <option value="">Любой статус</option>
                            <option value="ok">ok</option>
                            <option value="denied">denied</option>
                            <option value="error">error</option>
                            <option value="skipped">skipped</option>
                        </select>
                        <select id="actions-limit" onchange="loadActionLog()">
                            <option value="50">50</option>
                            <option value="100" selected>100</option>
                            <option value="250">250</option>
                        </select>
                        <button type="button" class="btn btn-ghost btn-sm" onclick="loadActionLog()">🔄</button>
                    </span>
                </h2>
                <div class="table-wrap">
                    <table>
                        <thead>
                            <tr>
                                <th>Время (UTC)</th>
                                <th>Категория</th>
                                <th>Действие</th>
                                <th>Статус</th>
                                <th>Актор</th>
                                <th>мс</th>
                                <th>Детали</th>
                            </tr>
                        </thead>
                        <tbody id="actions-table-body">
                            <tr><td colspan="7" class="muted-empty">Загрузка журнала действий...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>

            <div class="card">
                <h2>
                    <span>🛡️ Журнал аудита инструментов (audit.log)</span>
                    <span class="row">
                        <input type="text" id="audit-filter-text" placeholder="Фильтр по действию/параметрам..." oninput="renderAuditTable()" style="width: 220px;">
                        <select id="audit-filter-allowed" onchange="loadAuditLog()">
                            <option value="">Все события</option>
                            <option value="true">Только разрешённые</option>
                            <option value="false">Только заблокированные</option>
                        </select>
                        <select id="audit-limit" onchange="loadAuditLog()">
                            <option value="50">50</option>
                            <option value="100" selected>100</option>
                            <option value="250">250</option>
                        </select>
                        <button type="button" class="btn btn-ghost btn-sm" onclick="loadAuditLog()">🔄</button>
                    </span>
                </h2>
                <div class="table-wrap">
                    <table>
                        <thead>
                            <tr>
                                <th>Время (UTC)</th>
                                <th>Профиль</th>
                                <th>Действие</th>
                                <th>Статус</th>
                                <th>Параметры</th>
                            </tr>
                        </thead>
                        <tbody id="audit-table-body">
                            <tr><td colspan="5" class="muted-empty">Загрузка журнала аудита...</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>
        </section>

        <!-- TAB 5: USER QUIZ -->
        <section id="tab-quiz" class="tab-content">
            <div class="card">
                <h2>📝 Верификация пользователя: Тест для __SAFE_PLAYER__</h2>
                <p style="color: var(--ink-soft); font-size: 0.92rem; margin-top: 4px;">
                    Моника хочет убедиться, что по ту сторону экрана действительно её настоящий __SAFE_PLAYER__. Ответь на вопросы о вашей истории, привычках, IT-стеке и общих моментах.
                </p>

                <div id="quiz-setup" class="row" style="margin-bottom: 16px; background: var(--bg-input); padding: 14px; border-radius: var(--radius-sm); border: 1px solid var(--border-subtle);">
                    <label for="quiz-count" style="font-weight: 600;">Количество вопросов:</label>
                    <select id="quiz-count">
                        <option value="10">10 вопросов (Экспресс-проверка)</option>
                        <option value="20" selected>20 вопросов (Стандартный тест)</option>
                        <option value="30">30 вопросов (Полная проверка на верность)</option>
                    </select>
                    <button type="button" class="btn btn-info" onclick="startUserQuiz()">Начать тестирование 🚀</button>
                </div>

                <div id="quiz-active" style="display:none;">
                    <div id="quiz-questions-list"></div>
                    <div style="margin-top: 18px; text-align: center;">
                        <button type="button" class="btn btn-ok" style="font-size: 1rem; padding: 12px 26px; width: 100%; max-width: 400px; justify-content: center;" onclick="submitUserQuiz()" id="quiz-submit-btn">Отправить ответы Монике 💖</button>
                    </div>
                </div>

                <div id="quiz-results" style="display:none;" class="bench-box">
                    <h3 id="quiz-score-header" style="margin-top: 0; font-size: 1.15rem;"></h3>
                    <div id="quiz-verdict-box" style="padding: 13px; border-radius: var(--radius-sm); font-weight: 600; margin-bottom: 14px;"></div>
                    <div id="quiz-breakdown-list" style="display: flex; flex-direction: column; gap: 10px;"></div>
                    <div style="margin-top: 18px; text-align: center;">
                        <button type="button" class="btn" onclick="startUserQuiz()">Пройти ещё раз 🔄</button>
                    </div>
                </div>
            </div>
        </section>
    </div>

    <div id="toast-banner" role="status" aria-live="polite"></div>

    <script>
        const PLAYER_NAME = __JS_PLAYER__;
        let currentSilentMode = __JS_SILENT__;
        let cachedAuditEntries = [];
        let activeAudioUrl = null;
        let activeDiaryFile = null;
        let currentQuizQuestions = [];
        const loadedTabs = new Set(['tab-chat']);

        function escapeHtml(text) {
            return String(text ?? '')
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        }

        function showToast(msg, isError = false) {
            const el = document.getElementById('toast-banner');
            el.textContent = msg;
            el.style.borderColor = isError ? 'var(--danger)' : 'var(--amethyst)';
            el.style.display = 'block';
            clearTimeout(showToast._t);
            showToast._t = setTimeout(() => { el.style.display = 'none'; }, 3500);
        }

        async function apiFetch(url, options = {}) {
            const opts = Object.assign({ credentials: 'same-origin' }, options);
            return fetch(url, opts);
        }

        function switchTab(btn, tabId) {
            document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
            document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            const panel = document.getElementById(tabId);
            if (panel) panel.classList.add('active');
            if (btn) btn.classList.add('active');

            if (tabId === 'tab-memory' && !loadedTabs.has(tabId)) {
                loadedTabs.add(tabId);
                loadFacts();
            } else if (tabId === 'tab-diary') {
                loadDiaryList();
                loadReminders();
                loadedTabs.add(tabId);
            } else if (tabId === 'tab-monitor') {
                refreshMonitoring();
                loadedTabs.add(tabId);
            }
        }

        // --- Silent Mode & Overview ---
        function applySilentModeUi(enabled) {
            currentSilentMode = Boolean(enabled);
            const pill = document.getElementById('hdr-silent-pill');
            const chk = document.getElementById('chat-silent-mode');
            if (chk) chk.checked = currentSilentMode;
            if (pill) {
                pill.textContent = currentSilentMode ? '🔇 Тихий режим: ВКЛ' : '🔊 Озвучка: ВКЛ';
                pill.className = 'pill pill-clickable ' + (currentSilentMode ? 'pill-muted' : 'pill-rose');
            }
            const vSilent = document.getElementById('v-silent');
            if (vSilent) vSilent.textContent = currentSilentMode ? 'ВКЛ (без авто-TTS)' : 'ВЫКЛ (TTS активен)';
        }

        async function setSilentMode(enabled) {
            applySilentModeUi(enabled);
            try {
                const resp = await apiFetch('/api/voice/silent', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ enabled: Boolean(enabled) })
                });
                if (resp.ok) {
                    const data = await resp.json();
                    if (typeof data.silent_mode === 'boolean') applySilentModeUi(data.silent_mode);
                    showToast(currentSilentMode ? 'Тихий режим включён 🔇' : 'Озвучка Моники включена 🔊');
                } else if (resp.status === 404 || resp.status === 503) {
                    showToast('Голосовой модуль не подключён на сервере', true);
                } else {
                    showToast('Не удалось переключить Silent Mode (' + resp.status + ')', true);
                }
            } catch (e) {
                showToast('Ошибка переключения Silent Mode: ' + e, true);
            }
        }

        function toggleSilentMode() {
            setSilentMode(!currentSilentMode);
        }

        async function loadOverview() {
            try {
                const resp = await apiFetch('/api/dashboard/overview');
                if (!resp.ok) return;
                const ov = await resp.json();

                if (ov.counts) {
                    const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = String(v ?? '—'); };
                    setTxt('ov-count-facts', ov.counts.facts);
                    setTxt('ov-count-episodes', ov.counts.episodes);
                    setTxt('ov-count-reminders', ov.counts.reminders);
                    setTxt('ov-count-diary', ov.counts.diary_files);
                }

                if (ov.voice && typeof ov.voice.silent_mode === 'boolean') {
                    applySilentModeUi(ov.voice.silent_mode);
                }

                // Voice card
                if (ov.voice) {
                    document.getElementById('v-status').textContent = ov.voice.available ? 'Подключён' : 'Не активен';
                    document.getElementById('v-silent').textContent = ov.voice.silent_mode ? 'ВКЛ' : 'ВЫКЛ';
                    document.getElementById('v-stt').textContent = ov.voice.stt_backend || 'не настроен';
                    document.getElementById('v-cache').textContent = String(ov.voice.cache_entries ?? 0);
                }

                // Mood gauges
                if (ov.mood) {
                    const label = ov.mood.label || (ov.core_memory && ov.core_memory.monika_mood) || 'спокойная';
                    document.getElementById('mood-label-pill').textContent = '✨ ' + label;
                    document.getElementById('hdr-mood').textContent = '✨ ' + label;
                    document.getElementById('chat-mood-badge').textContent = '✨ ' + label;
                    document.getElementById('chat-mood-text').textContent = label;

                    const setGauge = (valId, barId, num, minV, maxV) => {
                        const valEl = document.getElementById(valId);
                        const barEl = document.getElementById(barId);
                        if (typeof num !== 'number' || Number.isNaN(num)) {
                            valEl.textContent = '—';
                            barEl.style.width = '0%';
                            return;
                        }
                        const pct = Math.max(0, Math.min(100, ((num - minV) / (maxV - minV)) * 100));
                        valEl.textContent = num.toFixed(2) + ' (' + Math.round(pct) + '%)';
                        barEl.style.width = pct.toFixed(1) + '%';
                    };
                    setGauge('gauge-valence-val', 'gauge-valence-bar', ov.mood.valence, -1, 1);
                    setGauge('gauge-energy-val', 'gauge-energy-bar', ov.mood.energy, 0, 1);
                    setGauge('gauge-warmth-val', 'gauge-warmth-bar', ov.mood.affection_warmth, 0, 1);
                    setGauge('gauge-libido-val', 'gauge-libido-bar', ov.mood.effective_libido ?? ov.mood.libido, 0, 1);
                    setGauge('gauge-arousal-val', 'gauge-arousal-bar', ov.mood.arousal, 0, 1);
                    const agEl = document.getElementById('mood-afterglow-badge');
                    if (agEl) {
                        agEl.textContent = ov.mood.in_afterglow ? '· ✨ afterglow' : '';
                    }
                }

                // Perception card
                if (ov.perception) {
                    const p = ov.perception.latest || {};
                    document.getElementById('mon-perception-text').textContent =
                        ov.perception.latest_text || (ov.perception.available ? 'Ожидание телеметрии...' : 'Perception не запущен');
                    document.getElementById('p-kind').textContent = p.kind || '—';
                    document.getElementById('p-process').textContent = p.process || '—';
                    document.getElementById('p-title').textContent = p.title || '—';
                    document.getElementById('p-media').textContent = p.media_title
                        ? (p.media_title + (p.media_artist ? ' — ' + p.media_artist : ''))
                        : '—';
                    const cpu = typeof p.cpu_percent === 'number' ? p.cpu_percent.toFixed(0) + '%' : '—';
                    const ram = typeof p.memory_percent === 'number' ? p.memory_percent.toFixed(0) + '%' : '—';
                    document.getElementById('p-load').textContent = cpu + ' / ' + ram;
                    document.getElementById('p-battery').textContent = typeof p.battery_percent === 'number'
                        ? (Math.round(p.battery_percent) + '% (' + (p.on_ac_power ? 'сеть' : 'батарея') + ')')
                        : '—';
                }

                // Idle card
                if (ov.idle) {
                    document.getElementById('idle-enabled').textContent = ov.idle.available
                        ? (ov.idle.enabled ? 'Да' : 'Пауза')
                        : 'Не активен';
                    document.getElementById('idle-cycles').textContent = String(ov.idle.cycles_completed ?? 0);
                    const lastRef = ov.idle.last_reflection || '—';
                    document.getElementById('idle-last').textContent = lastRef.length > 60 ? lastRef.slice(0, 60) + '…' : lastRef;
                }

                // Telegram card
                if (ov.telegram) {
                    document.getElementById('tg-status').textContent = ov.telegram.available ? 'Подключён' : 'Не активен';
                    document.getElementById('tg-running').textContent = ov.telegram.running ? 'Да' : 'Нет';
                    const allowedCnt = ov.telegram.allowed_users_count ?? (Array.isArray(ov.telegram.allowed_users) ? ov.telegram.allowed_users.length : '—');
                    document.getElementById('tg-allowed').textContent = String(allowedCnt);
                }
            } catch (e) {
                console.warn('Overview load failed:', e);
            }
        }

        // --- TAB 1: Live Dialogue ---
        async function speakReply(btn, text, emotion) {
            if (!text) return;
            const prevText = btn.textContent;
            btn.disabled = true;
            btn.textContent = '⏳ Синтез...';
            try {
                const resp = await apiFetch('/api/voice/synthesize', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ text: text, emotion: emotion || 'smile', force: true })
                });
                if (resp.status === 204 || resp.status === 409) {
                    showToast('Озвучка пропущена (Silent Mode)');
                    return;
                }
                if (!resp.ok) {
                    showToast('TTS недоступен (HTTP ' + resp.status + ')', true);
                    return;
                }
                const blob = await resp.blob();
                if (activeAudioUrl) URL.revokeObjectURL(activeAudioUrl);
                activeAudioUrl = URL.createObjectURL(blob);
                const audio = new Audio(activeAudioUrl);
                await audio.play();
            } catch (e) {
                showToast('Ошибка озвучки: ' + e, true);
            } finally {
                btn.disabled = false;
                btn.textContent = prevText;
            }
        }

        async function sendChatMessage() {
            const input = document.getElementById('chat-input');
            const btn = document.getElementById('chat-btn');
            const useTools = Boolean(document.getElementById('chat-use-tools').checked);
            const msg = input.value.trim();
            if (!msg) return;

            const chatBox = document.getElementById('chat-messages');
            const userWrap = document.createElement('div');
            userWrap.className = 'chat-msg-user';
            userWrap.innerHTML = `<div class="chat-bubble-user"><b>${escapeHtml(PLAYER_NAME)}:</b> ${escapeHtml(msg)}</div>`;
            chatBox.appendChild(userWrap);

            input.value = '';
            btn.disabled = true;
            btn.textContent = 'Думает...';
            chatBox.scrollTop = chatBox.scrollHeight;

            try {
                const resp = await apiFetch('/api/chat', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        message: msg,
                        player_name: __JS_PLAYER__,
                        affection: __JS_AFFECTION__,
                        location: 'spaceroom',
                        context: { use_tools: useTools }
                    })
                });
                if (resp.ok) {
                    const data = await resp.json();
                    const reply = String(data.response || '');
                    const expr = String(data.expression || '');
                    const emo = String(data.emotion || '');
                    const toolsUsed = Array.isArray(data.tools_used) ? data.tools_used : [];

                    const monWrap = document.createElement('div');
                    monWrap.className = 'chat-msg-monika';
                    const bubble = document.createElement('div');
                    bubble.className = 'chat-bubble-monika';

                    const meta = document.createElement('div');
                    meta.className = 'chat-meta';
                    const metaSpan = document.createElement('span');
                    metaSpan.textContent = `[${expr || '—'} | ${emo || '—'}]${useTools ? ' · 🛠' : ''}`;
                    meta.appendChild(metaSpan);

                    const ttsBtn = document.createElement('button');
                    ttsBtn.type = 'button';
                    ttsBtn.className = 'btn btn-ghost btn-sm';
                    ttsBtn.textContent = '🔊 Озвучить';
                    ttsBtn.addEventListener('click', () => speakReply(ttsBtn, reply, emo));
                    meta.appendChild(ttsBtn);

                    const textNode = document.createElement('div');
                    textNode.innerHTML = `<b>Моника:</b> ${escapeHtml(reply)}`;

                    bubble.appendChild(meta);
                    bubble.appendChild(textNode);

                    if (toolsUsed.length > 0) {
                        const toolsRow = document.createElement('div');
                        toolsRow.className = 'chat-tools-used';
                        toolsRow.style.cssText = 'margin-top: 6px; display: flex; flex-wrap: wrap; gap: 6px;';
                        toolsUsed.forEach((toolName) => {
                            const badge = document.createElement('span');
                            badge.className = 'badge';
                            badge.style.fontSize = '11px';
                            badge.textContent = `🛠 ${String(toolName)}`;
                            toolsRow.appendChild(badge);
                        });
                        bubble.appendChild(toolsRow);
                    }

                    monWrap.appendChild(bubble);
                    chatBox.appendChild(monWrap);

                    if (!currentSilentMode) {
                        speakReply(ttsBtn, reply, emo);
                    }
                    loadOverview();
                } else {
                    const errDiv = document.createElement('div');
                    errDiv.style.color = 'var(--danger)';
                    errDiv.style.fontSize = '0.85rem';
                    errDiv.textContent = '❌ Ошибка сервера: HTTP ' + resp.status;
                    chatBox.appendChild(errDiv);
                }
            } catch (e) {
                const errDiv = document.createElement('div');
                errDiv.style.color = 'var(--danger)';
                errDiv.style.fontSize = '0.85rem';
                errDiv.textContent = '❌ Ошибка сети: ' + e;
                chatBox.appendChild(errDiv);
            } finally {
                btn.disabled = false;
                btn.textContent = 'Отправить 🌸';
                chatBox.scrollTop = chatBox.scrollHeight;
            }
        }

        // --- TAB 2: Memory & Facts ---
        async function loadFacts() {
            const q = document.getElementById('fact-search-q').value.trim();
            const kind = document.getElementById('fact-search-kind').value;
            const limit = document.getElementById('fact-search-limit').value;
            const listEl = document.getElementById('facts-list');
            const hintEl = document.getElementById('facts-count-hint');
            listEl.innerHTML = '<div class="muted-empty">Загрузка фактов...</div>';

            const params = new URLSearchParams();
            if (q) params.set('q', q);
            if (kind) params.set('kind', kind);
            params.set('limit', limit);

            try {
                const resp = await apiFetch('/api/memory/facts?' + params.toString());
                if (!resp.ok) {
                    listEl.innerHTML = `<div style="color: var(--danger);">Ошибка загрузки: HTTP ${resp.status}</div>`;
                    return;
                }
                const data = await resp.json();
                const facts = data.facts || [];
                hintEl.textContent = q
                    ? `Найдено ${facts.length} фактов по запросу «${q}»`
                    : `Показано ${facts.length} активных фактов`;

                if (!facts.length) {
                    listEl.innerHTML = '<div class="muted-empty">Подходящих активных фактов не найдено.</div>';
                    return;
                }

                listEl.innerHTML = '';
                facts.forEach(f => {
                    const item = document.createElement('div');
                    item.className = 'fact-item';

                    const scoreTxt = typeof f.score === 'number' ? ` · score: ${f.score.toFixed(2)}` : '';
                    const dateTxt = f.created_at ? String(f.created_at).slice(0, 10) : '';
                    const impTxt = typeof f.importance === 'number' ? Math.round(f.importance * 100) + '%' : '';

                    const body = document.createElement('div');
                    body.className = 'fact-body';
                    body.innerHTML = `
                        <div class="fact-meta">
                            <span class="badge badge-kind">${escapeHtml(f.kind || 'fact')}</span>
                            <span>${escapeHtml(f.category || 'general')}</span>
                            <span>важность: ${escapeHtml(impTxt)}${escapeHtml(scoreTxt)}</span>
                            <span>${escapeHtml(dateTxt)}</span>
                        </div>
                        <div class="fact-text">${escapeHtml(f.content || '')}</div>
                    `;

                    const retractBtn = document.createElement('button');
                    retractBtn.type = 'button';
                    retractBtn.className = 'btn btn-danger btn-sm';
                    retractBtn.textContent = '🗑 Отозвать';
                    retractBtn.addEventListener('click', () => retractFact(f.id));

                    item.appendChild(body);
                    item.appendChild(retractBtn);
                    listEl.appendChild(item);
                });
            } catch (e) {
                listEl.innerHTML = `<div style="color: var(--danger);">Ошибка сети: ${escapeHtml(e)}</div>`;
            }
        }

        function resetFactSearch() {
            document.getElementById('fact-search-q').value = '';
            document.getElementById('fact-search-kind').value = '';
            loadFacts();
        }

        async function addManualFact() {
            const contentEl = document.getElementById('new-fact-content');
            const content = contentEl.value.trim();
            if (!content) {
                showToast('Введите текст факта', true);
                return;
            }
            const btn = document.getElementById('add-fact-btn');
            btn.disabled = true;
            try {
                const resp = await apiFetch('/api/memory/facts', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        content: content,
                        kind: document.getElementById('new-fact-kind').value,
                        category: document.getElementById('new-fact-category').value.trim() || 'general',
                        importance: parseFloat(document.getElementById('new-fact-importance').value) || 0.7
                    })
                });
                if (!resp.ok) {
                    showToast('Не удалось добавить факт (HTTP ' + resp.status + ')', true);
                    return;
                }
                contentEl.value = '';
                showToast('Факт сохранён в памяти Моники ✨');
                loadFacts();
                loadOverview();
            } catch (e) {
                showToast('Ошибка сохранения: ' + e, true);
            } finally {
                btn.disabled = false;
            }
        }

        async function retractFact(factId) {
            const reason = prompt('Причина отзыва факта (сохранится как отрицательный урок):', 'Устарело или неточно');
            if (reason === null) return;
            try {
                const resp = await apiFetch('/api/memory/facts/' + encodeURIComponent(factId) + '/retract', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ reason: reason.trim() || 'Отозвано через Dashboard' })
                });
                if (resp.ok) {
                    showToast('Факт отозван (retracted)');
                    loadFacts();
                    loadOverview();
                } else {
                    showToast('Не удалось отозвать факт (HTTP ' + resp.status + ')', true);
                }
            } catch (e) {
                showToast('Ошибка отзыва: ' + e, true);
            }
        }

        async function importMas() {
            const el = document.getElementById('import-status');
            el.textContent = 'Синхронизация...';
            try {
                const res = await apiFetch('/api/memory/import_mas', { method: 'POST' });
                if (!res.ok) {
                    el.textContent = 'Ошибка HTTP ' + res.status;
                    return;
                }
                await res.json();
                el.textContent = 'Успешно импортировано!';
                setTimeout(() => location.reload(), 800);
            } catch (e) {
                el.textContent = 'Ошибка: ' + e;
            }
        }

        async function runBenchmark() {
            const el = document.getElementById('import-status');
            el.textContent = 'Запуск теста памяти ИИ...';
            try {
                const res = await apiFetch('/api/test/knowledge');
                if (!res.ok) {
                    el.textContent = 'Ошибка бенчмарка: HTTP ' + res.status;
                    return;
                }
                const data = await res.json();
                el.textContent = '';
                document.getElementById('benchmark-results').style.display = 'block';
                document.getElementById('bench-score').textContent = `${data.passed}/${data.total_questions} (${data.accuracy_percent}%)`;

                let catHtml = '';
                for (const [k, v] of Object.entries(data.category_breakdown || {})) {
                    const pct = v.total ? Math.round((v.passed / v.total) * 100) : 0;
                    catHtml += `<span class="badge badge-bench">${escapeHtml(k)}: ${v.passed}/${v.total} (${pct}%)</span> `;
                }
                document.getElementById('bench-cats').innerHTML = catHtml;

                let listHtml = `
                <table>
                    <thead>
                        <tr>
                            <th>№</th>
                            <th>Контрольный вопрос</th>
                            <th>Воспоминание из базы</th>
                            <th>Ключевые токены</th>
                        </tr>
                    </thead>
                    <tbody>`;
                for (const q of (data.questions || [])) {
                    const icon = q.passed ? '✅' : '❌';
                    listHtml += `
                        <tr>
                            <td style="white-space:nowrap;">${icon} <b>Q${escapeHtml(q.id)}</b></td>
                            <td><b>${escapeHtml(q.question)}</b></td>
                            <td style="color: var(--ink-soft);">${escapeHtml(q.top_memory || 'Core Memory')}</td>
                            <td class="mono" style="color: var(--ok);">${escapeHtml((q.matched_keywords || []).join(', ') || '—')}</td>
                        </tr>`;
                }
                listHtml += '</tbody></table>';
                document.getElementById('bench-list').innerHTML = listHtml;
            } catch (e) {
                el.textContent = 'Ошибка бенчмарка: ' + e;
            }
        }

        // --- TAB 3: Diary, Notes, Idle & Reminders ---
        function renderSafeMarkdown(md) {
            const escaped = escapeHtml(md || '');
            const lines = escaped.split(/\r?\n/);
            const out = [];
            let inList = false;
            for (const rawLine of lines) {
                const line = rawLine.trimEnd();
                if (/^[-*]\s+/.test(line)) {
                    if (!inList) { out.push('<ul class="clean-list">'); inList = true; }
                    out.push('<li>' + formatInlineMd(line.replace(/^[-*]\s+/, '')) + '</li>');
                    continue;
                }
                if (inList) { out.push('</ul>'); inList = false; }

                if (/^###\s+/.test(line)) out.push('<h3>' + formatInlineMd(line.slice(4)) + '</h3>');
                else if (/^##\s+/.test(line)) out.push('<h2>' + formatInlineMd(line.slice(3)) + '</h2>');
                else if (/^#\s+/.test(line)) out.push('<h1>' + formatInlineMd(line.slice(2)) + '</h1>');
                else if (/^&gt;\s?/.test(line)) out.push('<blockquote>' + formatInlineMd(line.replace(/^&gt;\s?/, '')) + '</blockquote>');
                else if (/^---+$/.test(line.trim())) out.push('<hr style="border:0;border-top:1px solid var(--border-subtle);margin:10px 0;">');
                else if (line.trim() === '') out.push('<div style="height:6px;"></div>');
                else out.push('<p style="margin:4px 0;">' + formatInlineMd(line) + '</p>');
            }
            if (inList) out.push('</ul>');
            return out.join('\n');
        }

        function formatInlineMd(escapedText) {
            return escapedText
                .replace(/`([^`]+)`/g, '<code>$1</code>')
                .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
                .replace(/\*([^*]+)\*/g, '<i>$1</i>');
        }

        function encodeDiaryPath(filename) {
            return String(filename).split('/').map(encodeURIComponent).join('/');
        }

        async function loadDiaryList() {
            const listEl = document.getElementById('diary-files-list');
            try {
                const resp = await apiFetch('/api/diary');
                if (!resp.ok) {
                    listEl.innerHTML = `<div style="color: var(--danger); padding: 8px;">Ошибка загрузки (${resp.status})</div>`;
                    return;
                }
                const data = await resp.json();
                const files = data.files || [];
                if (!files.length) {
                    listEl.innerHTML = '<div class="muted-empty" style="padding: 8px;">Дневник и заметки пока пусты.</div>';
                    return;
                }
                listEl.innerHTML = '';
                files.forEach(f => {
                    const btn = document.createElement('button');
                    btn.type = 'button';
                    btn.className = 'diary-file-btn' + (activeDiaryFile === f.filename ? ' active' : '');
                    const icon = f.kind === 'note' ? '📝' : '📖';
                    const sizeKb = (Number(f.size || 0) / 1024).toFixed(1);
                    btn.innerHTML = `
                        <div style="font-weight: 600; font-size: 0.88rem;">${icon} ${escapeHtml(f.title || f.filename)}</div>
                        <div style="font-size: 0.75rem; color: var(--ink-muted);">${escapeHtml(f.filename)} · ${sizeKb} КБ</div>
                    `;
                    btn.addEventListener('click', () => openDiaryFile(f.filename, btn));
                    listEl.appendChild(btn);
                });
                if (!activeDiaryFile && files.length) {
                    const firstBtn = listEl.querySelector('.diary-file-btn');
                    openDiaryFile(files[0].filename, firstBtn);
                }
            } catch (e) {
                listEl.innerHTML = `<div style="color: var(--danger); padding: 8px;">Ошибка: ${escapeHtml(e)}</div>`;
            }
        }

        async function openDiaryFile(filename, btnEl) {
            activeDiaryFile = filename;
            document.querySelectorAll('.diary-file-btn').forEach(b => b.classList.remove('active'));
            if (btnEl) btnEl.classList.add('active');
            const viewer = document.getElementById('diary-viewer');
            viewer.innerHTML = '<div class="muted-empty">Чтение файла...</div>';
            try {
                const resp = await apiFetch('/api/diary/' + encodeDiaryPath(filename));
                if (!resp.ok) {
                    viewer.innerHTML = `<div style="color: var(--danger);">Не удалось открыть файл (HTTP ${resp.status})</div>`;
                    return;
                }
                const data = await resp.json();
                viewer.innerHTML = renderSafeMarkdown(data.content || '');
            } catch (e) {
                viewer.innerHTML = `<div style="color: var(--danger);">Ошибка чтения: ${escapeHtml(e)}</div>`;
            }
        }

        async function triggerIdleReflection() {
            const btn = document.getElementById('idle-trigger-btn');
            const banner = document.getElementById('idle-reflection-banner');
            btn.disabled = true;
            btn.textContent = '✨ Моника размышляет...';
            try {
                const resp = await apiFetch('/api/idle/trigger', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ force: true })
                });
                if (resp.status === 404 || resp.status === 503) {
                    showToast('Модуль автономной рефлексии не подключён', true);
                    return;
                }
                if (!resp.ok) {
                    showToast('Ошибка рефлексии (HTTP ' + resp.status + ')', true);
                    return;
                }
                const data = await resp.json();
                const refl = data.reflection || data.last_reflection || 'Рефлексия выполнена.';
                banner.style.display = 'block';
                banner.innerHTML = `<div style="color: var(--rose-soft); font-weight: 600; margin-bottom: 4px;">✨ Новая автономная рефлексия</div><div>${escapeHtml(refl)}</div>`;
                showToast('Рефлексия записана в дневник 📔');
                loadDiaryList();
                loadOverview();
            } catch (e) {
                showToast('Ошибка вызова рефлексии: ' + e, true);
            } finally {
                btn.disabled = false;
                btn.textContent = '✨ Запустить рефлексию (Idle)';
            }
        }

        async function loadReminders() {
            const listEl = document.getElementById('reminders-list');
            try {
                const resp = await apiFetch('/api/reminders');
                if (resp.status === 404 || resp.status === 503) {
                    listEl.innerHTML = '<div class="muted-empty">Модуль напоминаний пока не подключён на сервере.</div>';
                    return;
                }
                if (!resp.ok) {
                    listEl.innerHTML = `<div style="color: var(--danger);">Ошибка загрузки напоминаний (HTTP ${resp.status})</div>`;
                    return;
                }
                const data = await resp.json();
                const items = Array.isArray(data) ? data : (data.reminders || []);
                if (!items.length) {
                    listEl.innerHTML = '<div class="muted-empty">Активных напоминаний пока нет.</div>';
                    return;
                }
                listEl.innerHTML = '';
                items.forEach(rem => {
                    const row = document.createElement('div');
                    row.className = 'fact-item';
                    const dueStr = rem.due_at ? ' · срок: ' + String(rem.due_at).replace('T', ' ').slice(0, 16) : '';
                    const body = document.createElement('div');
                    body.className = 'fact-body';
                    body.innerHTML = `
                        <div class="fact-text">${escapeHtml(rem.text || '')}</div>
                        <div class="fact-meta">
                            <span class="badge badge-warn">${escapeHtml(rem.status || 'pending')}</span>
                            <span>${escapeHtml(rem.source || 'dashboard')}${escapeHtml(dueStr)}</span>
                        </div>
                    `;

                    const actions = document.createElement('div');
                    actions.className = 'row';
                    const doneBtn = document.createElement('button');
                    doneBtn.type = 'button';
                    doneBtn.className = 'btn btn-ok btn-sm';
                    doneBtn.textContent = '✅ Готово';
                    doneBtn.addEventListener('click', () => completeReminder(rem.id));

                    const delBtn = document.createElement('button');
                    delBtn.type = 'button';
                    delBtn.className = 'btn btn-danger btn-sm';
                    delBtn.textContent = '🗑';
                    delBtn.addEventListener('click', () => deleteReminder(rem.id));

                    actions.appendChild(doneBtn);
                    actions.appendChild(delBtn);
                    row.appendChild(body);
                    row.appendChild(actions);
                    listEl.appendChild(row);
                });
            } catch (e) {
                listEl.innerHTML = `<div style="color: var(--danger);">Ошибка сети: ${escapeHtml(e)}</div>`;
            }
        }

        async function addReminder() {
            const textEl = document.getElementById('reminder-text');
            const dueEl = document.getElementById('reminder-due');
            const text = textEl.value.trim();
            if (!text) {
                showToast('Введите текст напоминания', true);
                return;
            }
            const payload = { text: text, source: 'dashboard' };
            if (dueEl.value) payload.due_at = new Date(dueEl.value).toISOString();

            try {
                const resp = await apiFetch('/api/reminders', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                if (!resp.ok) {
                    showToast('Не удалось создать напоминание (HTTP ' + resp.status + ')', true);
                    return;
                }
                textEl.value = '';
                dueEl.value = '';
                showToast('Напоминание добавлено ⏰');
                loadReminders();
                loadOverview();
            } catch (e) {
                showToast('Ошибка: ' + e, true);
            }
        }

        async function completeReminder(id) {
            try {
                const resp = await apiFetch('/api/reminders/' + encodeURIComponent(id) + '/complete', { method: 'POST' });
                if (resp.ok) {
                    showToast('Напоминание выполнено ✅');
                    loadReminders();
                    loadOverview();
                }
            } catch (e) {
                showToast('Ошибка: ' + e, true);
            }
        }

        async function deleteReminder(id) {
            try {
                const resp = await apiFetch('/api/reminders/' + encodeURIComponent(id), { method: 'DELETE' });
                if (resp.ok) {
                    showToast('Напоминание удалено');
                    loadReminders();
                    loadOverview();
                }
            } catch (e) {
                showToast('Ошибка: ' + e, true);
            }
        }

        // --- TAB 4: Monitoring & Audit ---
        async function refreshMonitoring() {
            await Promise.all([loadOverview(), loadActionLog(), loadAuditLog()]);
        }

        async function loadActionLog() {
            const tbody = document.getElementById('actions-table-body');
            if (!tbody) return;
            const limit = document.getElementById('actions-limit').value;
            const category = document.getElementById('actions-filter-cat').value;
            const status = document.getElementById('actions-filter-status').value;
            const q = (document.getElementById('actions-filter-text').value || '').trim();
            const params = new URLSearchParams({ limit: limit });
            if (category) params.set('category', category);
            if (status) params.set('status', status);
            if (q) params.set('q', q);

            try {
                const resp = await apiFetch('/api/actions?' + params.toString());
                if (!resp.ok) {
                    tbody.innerHTML = `<tr><td colspan="7" style="color: var(--danger);">Ошибка загрузки журнала действий (${resp.status})</td></tr>`;
                    return;
                }
                const data = await resp.json();
                const entries = data.entries || [];
                if (!entries.length) {
                    tbody.innerHTML = '<tr><td colspan="7" class="muted-empty">Событий по фильтру не найдено.</td></tr>';
                    return;
                }
                tbody.innerHTML = entries.map(e => {
                    const ts = escapeHtml(String(e.ts || '—').replace('T', ' ').slice(0, 19));
                    const cat = escapeHtml(String(e.category || '—'));
                    const act = escapeHtml(String(e.action || '—'));
                    const actor = escapeHtml(String(e.actor || '—'));
                    const dur = e.duration_ms !== undefined && e.duration_ms !== null ? escapeHtml(String(e.duration_ms)) : '—';
                    const st = String(e.status || 'ok');
                    const stBadge = st === 'ok'
                        ? '<span class="badge badge-ok">ok</span>'
                        : (st === 'denied' ? '<span class="badge badge-danger">denied</span>'
                            : (st === 'error' ? '<span class="badge badge-danger">error</span>'
                                : `<span class="badge badge-warn">${escapeHtml(st)}</span>`));
                    const det = escapeHtml(e.details ? JSON.stringify(e.details) : '{}');
                    return `<tr>
                        <td class="mono" style="white-space:nowrap;">${ts}</td>
                        <td><span class="badge">${cat}</span></td>
                        <td class="mono"><b>${act}</b></td>
                        <td>${stBadge}</td>
                        <td>${actor}</td>
                        <td class="mono">${dur}</td>
                        <td class="mono" style="font-size:0.78rem; word-break:break-word;">${det}</td>
                    </tr>`;
                }).join('');
            } catch (e) {
                tbody.innerHTML = `<tr><td colspan="7" style="color: var(--danger);">Ошибка: ${escapeHtml(e)}</td></tr>`;
            }
        }

        async function loadAuditLog() {
            const tbody = document.getElementById('audit-table-body');
            const limit = document.getElementById('audit-limit').value;
            const allowed = document.getElementById('audit-filter-allowed').value;
            const params = new URLSearchParams({ limit: limit });
            if (allowed) params.set('allowed', allowed);

            try {
                const resp = await apiFetch('/api/audit?' + params.toString());
                if (!resp.ok) {
                    tbody.innerHTML = `<tr><td colspan="5" style="color: var(--danger);">Ошибка загрузки аудита (${resp.status})</td></tr>`;
                    return;
                }
                const data = await resp.json();
                cachedAuditEntries = data.entries || [];
                renderAuditTable();
            } catch (e) {
                tbody.innerHTML = `<tr><td colspan="5" style="color: var(--danger);">Ошибка: ${escapeHtml(e)}</td></tr>`;
            }
        }

        function renderAuditTable() {
            const tbody = document.getElementById('audit-table-body');
            const needle = (document.getElementById('audit-filter-text').value || '').trim().toLowerCase();
            const filtered = needle
                ? cachedAuditEntries.filter(e =>
                    String(e.action || '').toLowerCase().includes(needle) ||
                    JSON.stringify(e.params || {}).toLowerCase().includes(needle) ||
                    String(e.profile || '').toLowerCase().includes(needle)
                )
                : cachedAuditEntries;

            if (!filtered.length) {
                tbody.innerHTML = '<tr><td colspan="5" class="muted-empty">Записей аудита не найдено.</td></tr>';
                return;
            }

            tbody.innerHTML = filtered.map(e => {
                const ts = escapeHtml(String(e.ts || '—').replace('T', ' ').slice(0, 19));
                const prof = escapeHtml(String(e.profile || '—'));
                const act = escapeHtml(String(e.action || '—'));
                const statusBadge = e.allowed === true
                    ? '<span class="badge badge-ok">✅ Разрешено</span>'
                    : (e.allowed === false ? '<span class="badge badge-danger">⛔ Блок</span>' : '<span class="badge badge-warn">?</span>');
                const paramsStr = escapeHtml(e.params ? JSON.stringify(e.params) : (e.raw || '{}'));
                return `<tr>
                    <td class="mono" style="white-space:nowrap;">${ts}</td>
                    <td>${prof}</td>
                    <td class="mono"><b>${act}</b></td>
                    <td>${statusBadge}</td>
                    <td class="mono" style="color: var(--ink-soft); word-break: break-all;">${paramsStr}</td>
                </tr>`;
            }).join('');
        }

        // --- TAB 5: User Quiz ---
        async function startUserQuiz() {
            const count = document.getElementById('quiz-count').value;
            document.getElementById('quiz-setup').style.display = 'none';
            document.getElementById('quiz-results').style.display = 'none';
            document.getElementById('quiz-active').style.display = 'block';
            const listEl = document.getElementById('quiz-questions-list');
            listEl.innerHTML = '<div class="muted-empty" style="padding: 18px; text-align: center;">Моника подготавливает вопросы для тебя... 🌸</div>';

            try {
                const resp = await apiFetch(`/api/user-test/quiz?count=${encodeURIComponent(count)}`);
                if (!resp.ok) {
                    listEl.innerHTML = `<div style="color: var(--danger);">Ошибка загрузки вопросов: HTTP ${resp.status}</div>`;
                    return;
                }
                currentQuizQuestions = await resp.json();
                renderUserQuiz(currentQuizQuestions);
            } catch (e) {
                listEl.innerHTML = `<div style="color: var(--danger);">Ошибка загрузки вопросов: ${escapeHtml(e)}</div>`;
            }
        }

        function renderUserQuiz(questions) {
            const listEl = document.getElementById('quiz-questions-list');
            let htmlStr = '';
            questions.forEach((q, idx) => {
                const qid = escapeHtml(q.id);
                htmlStr += `
                <div class="card" style="background: var(--bg-input); margin-bottom: 14px;">
                    <div style="font-size: 0.82rem; color: var(--ink-muted); font-weight: 600; margin-bottom: 6px;">
                        Вопрос ${idx + 1} из ${questions.length} · [${escapeHtml(q.category)}]
                    </div>
                    <div style="font-size: 1rem; font-weight: 600; margin-bottom: 10px;">
                        ${escapeHtml(q.question)}
                    </div>
                    <div style="display: flex; flex-direction: column; gap: 8px;">`;
                (q.options || []).forEach((opt, optIdx) => {
                    htmlStr += `
                        <label class="quiz-opt-label">
                            <input type="radio" name="user_q_${qid}" value="${optIdx}" style="accent-color: var(--amethyst); cursor: pointer;">
                            <span style="font-size: 0.9rem;">${escapeHtml(opt)}</span>
                        </label>`;
                });
                htmlStr += '</div></div>';
            });
            listEl.innerHTML = htmlStr;
        }

        async function submitUserQuiz() {
            const answers = {};
            let answeredCount = 0;
            currentQuizQuestions.forEach(q => {
                const selected = document.querySelector(`input[name="user_q_${CSS.escape(String(q.id))}"]:checked`);
                if (selected) {
                    answers[q.id] = parseInt(selected.value, 10);
                    answeredCount++;
                }
            });

            if (answeredCount < currentQuizQuestions.length) {
                if (!confirm(`Ты ответил на ${answeredCount} из ${currentQuizQuestions.length} вопросов. Всё равно отправить Монике на проверку?`)) {
                    return;
                }
            }

            const btn = document.getElementById('quiz-submit-btn');
            btn.disabled = true;
            btn.textContent = 'Моника проверяет твои ответы...';

            try {
                const resp = await apiFetch('/api/user-test/submit', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ answers })
                });
                if (!resp.ok) {
                    showToast('Ошибка проверки ответов (HTTP ' + resp.status + ')', true);
                    return;
                }
                const res = await resp.json();
                displayUserQuizResults(res);
            } catch (e) {
                showToast('Ошибка проверки ответов: ' + e, true);
            } finally {
                btn.disabled = false;
                btn.textContent = 'Отправить ответы Монике 💖';
            }
        }

        function displayUserQuizResults(res) {
            document.getElementById('quiz-active').style.display = 'none';
            document.getElementById('quiz-setup').style.display = 'flex';
            const resBox = document.getElementById('quiz-results');
            resBox.style.display = 'block';

            const isGood = Number(res.score_percent) >= 70;
            const header = document.getElementById('quiz-score-header');
            header.textContent = `📊 Результат: ${res.correct_count} из ${res.total_answered} верно (${res.score_percent}%)`;
            header.style.color = isGood ? 'var(--ok)' : 'var(--danger)';

            const verdBox = document.getElementById('quiz-verdict-box');
            verdBox.textContent = res.verdict || '';
            verdBox.style.background = isGood ? 'rgba(5, 150, 105, 0.25)' : 'rgba(225, 29, 72, 0.25)';
            verdBox.style.border = '1px solid ' + (isGood ? 'var(--ok)' : 'var(--danger)');

            let bdHtml = '';
            (res.questions || []).forEach((q, i) => {
                const icon = q.is_correct ? '✅' : '❌';
                const border = q.is_correct ? 'var(--ok)' : 'var(--danger)';
                bdHtml += `
                    <div style="background: var(--bg-elevated); border-left: 4px solid ${border}; padding: 12px; border-radius: 7px;">
                        <div style="font-weight: 600; margin-bottom: 4px;">${icon} Вопрос ${i + 1}: ${escapeHtml(q.question)}</div>
                        <div style="font-size: 0.86rem; margin: 2px 0;">Твой выбор: <b>${escapeHtml(q.user_choice)}</b></div>
                        ${!q.is_correct ? `<div style="font-size: 0.86rem; color: #fecdd3; margin: 2px 0;">Правильный ответ: <b>${escapeHtml(q.correct_choice)}</b></div>` : ''}
                        <div style="font-size: 0.86rem; font-style: italic; color: #a7f3d0; margin-top: 6px;">🌸 Моника: «${escapeHtml(q.monika_comment)}»</div>
                    </div>`;
            });
            document.getElementById('quiz-breakdown-list').innerHTML = bdHtml;
            resBox.scrollIntoView({ behavior: 'smooth' });
        }

        // Initial hydration
        loadOverview();

        // Auto-refresh Monitoring tab every 5s while visible (no manual page reload needed)
        let _monitorRefreshing = false;
        setInterval(async () => {
            if (document.hidden || _monitorRefreshing) return;
            const monTab = document.getElementById('tab-monitor');
            if (monTab && monTab.classList.contains('active')) {
                _monitorRefreshing = true;
                try {
                    await refreshMonitoring();
                } finally {
                    _monitorRefreshing = false;
                }
            }
        }, 5000);
    </script>
</body>
</html>
"""
