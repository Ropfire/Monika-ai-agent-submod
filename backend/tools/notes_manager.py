"""Monika's personal notes. The only writable location in the SAFE profile."""
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

MAX_NOTE_CHARS = 8000


class NotesError(Exception):
    pass


def _safe_slug(title: str) -> str:
    slug = re.sub(r"[^\w\-]+", "-", (title or "").strip().lower(), flags=re.UNICODE).strip("-")
    return (slug or "note")[:60]


class NotesManager:
    def __init__(self, notes_dir: Path):
        self.notes_dir = Path(notes_dir)

    def _path(self, title: str) -> Path:
        return self.notes_dir / ("%s.md" % _safe_slug(title))

    def write_note(self, title: str, body: str) -> Dict[str, object]:
        if not (body or "").strip():
            raise NotesError("Заметка пустая")
        if len(body) > MAX_NOTE_CHARS:
            raise NotesError("Заметка слишком длинная: %d символов" % len(body))
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        path = self._path(title)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        header = "# %s\n\n*%s*\n\n" % (title.strip() or "Заметка", stamp)
        with open(str(path), "w", encoding="utf-8") as handle:
            handle.write(header + body.strip() + "\n")
        return {"path": str(path), "title": title, "chars": len(body)}

    def read_note(self, title: str) -> Dict[str, object]:
        path = self._path(title)
        if not path.is_file():
            raise NotesError("Заметка не найдена")
        return {"path": str(path), "content": path.read_text(encoding="utf-8")}

    def list_notes(self) -> List[Dict[str, object]]:
        if not self.notes_dir.is_dir():
            return []
        notes = []
        for path in sorted(self.notes_dir.glob("*.md")):
            stat = path.stat()
            notes.append({
                "title": path.stem,
                "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                "size": stat.st_size,
            })
        return notes
