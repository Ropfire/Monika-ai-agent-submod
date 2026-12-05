"""Graphiti-ready bundle exporter (Stage B migration bridge from SQLiteMemoryStore v3)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Dict, List


async def export_sqlite_to_graphiti_bundle(store: Any) -> Dict[str, Any]:
    """
    Export active and historical bi-temporal facts, episodes, entities, and entity_edges
    from SQLiteMemoryStore into a Graphiti-compatible JSON-serializable bundle.
    """
    if getattr(store, "_db", None) is None and hasattr(store, "initialize"):
        await store.initialize()

    db = getattr(store, "_db", None)
    if db is None:
        return {
            "version": "graphiti-bundle-v1",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "episodes": [],
            "facts": [],
            "entities": [],
            "edges": [],
        }

    facts_out: List[Dict[str, Any]] = []
    cur = await db.execute("SELECT * FROM facts ORDER BY created_at ASC")
    for r in await cur.fetchall():
        d = dict(r)
        facts_out.append({
            "id": d.get("id"),
            "content": d.get("content"),
            "category": d.get("category"),
            "kind": d.get("kind"),
            "scope": d.get("scope", "user"),
            "status": d.get("status"),
            "superseded_by": d.get("superseded_by"),
            "retract_reason": d.get("retract_reason"),
            "valid_from": d.get("valid_from") or d.get("created_at"),
            "valid_to": d.get("valid_to"),
            "invalidated_at": d.get("invalidated_at"),
            "entities": json.loads(d.get("entities_json") or "[]"),
            "tags": json.loads(d.get("tags_json") or "[]"),
            "source": d.get("source"),
            "created_at": d.get("created_at"),
        })

    episodes_out: List[Dict[str, Any]] = []
    cur = await db.execute("SELECT * FROM episodes ORDER BY timestamp ASC LIMIT 2000")
    for r in await cur.fetchall():
        d = dict(r)
        episodes_out.append({
            "id": d.get("id"),
            "timestamp": d.get("timestamp"),
            "summary": d.get("summary"),
            "user_input_raw": d.get("user_input_raw"),
            "agent_response_raw": d.get("agent_response_raw"),
            "location": d.get("location"),
        })

    entities_out: List[Dict[str, Any]] = []
    edges_out: List[Dict[str, Any]] = []
    try:
        cur = await db.execute("SELECT * FROM entities ORDER BY created_at ASC")
        for r in await cur.fetchall():
            d = dict(r)
            entities_out.append({
                "id": d.get("id"),
                "canonical_name": d.get("canonical_name"),
                "display_name": d.get("display_name"),
                "entity_type": d.get("entity_type"),
                "aliases": json.loads(d.get("aliases_json") or "[]"),
                "created_at": d.get("created_at"),
            })
        cur = await db.execute("SELECT * FROM entity_edges ORDER BY valid_from ASC")
        for r in await cur.fetchall():
            edges_out.append(dict(r))
    except Exception:
        pass

    return {
        "version": "graphiti-bundle-v1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "facts": len(facts_out),
            "episodes": len(episodes_out),
            "entities": len(entities_out),
            "edges": len(edges_out),
        },
        "episodes": episodes_out,
        "facts": facts_out,
        "entities": entities_out,
        "edges": edges_out,
    }
