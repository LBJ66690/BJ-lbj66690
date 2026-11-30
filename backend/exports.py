"""Revision-pinned HTML/PDF exports with owner-scoped, restart-safe downloads."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import threading
from uuid import uuid4

from travel_guidebook import ChromePdf, ExportError, HTML, MAX_BYTES, PDF, render_book
from travel_rules import format_time
from travel_state_app import NotFound

EXPIRY = timedelta(minutes=30)
IDENTIFIER = re.compile(r"^[0-9a-f]{32}$")


def _browser_path():
    configured = os.getenv("TRAVEL_M11_PDF_BROWSER")
    if configured:
        return configured
    candidates = []
    for base in (os.getenv("ProgramFiles"), os.getenv("ProgramFiles(x86)"), os.getenv("LOCALAPPDATA")):
        if base:
            candidates.append(Path(base) / "Google/Chrome/Application/chrome.exe")
    return str(next((path for path in candidates if path.is_file()), "")) or None


class ExportStore:
    """Persists generated guides so a download survives a local service restart."""

    def __init__(self, application, directory):
        self.application = application
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def _now(self):
        return datetime.now(timezone.utc)

    def _meta_path(self, ref):
        return self.directory / f"{ref}.json"

    def _body_path(self, ref):
        return self.directory / f"{ref}.bin"

    def _cleanup(self):
        now = self._now()
        for path in self.directory.glob("*.json"):
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
                expired = datetime.fromisoformat(meta["expires_at"]) <= now
            except (OSError, ValueError, KeyError, TypeError):
                expired = True
            if not expired:
                continue
            ref = path.stem
            for target in (path, self._body_path(ref)):
                try:
                    target.unlink()
                except OSError:
                    pass

    def _write(self, ref, body, meta):
        temporary = self._body_path(ref).with_name(f"{ref}.tmp")
        try:
            temporary.write_bytes(body)
            os.replace(temporary, self._body_path(ref))
            temporary = self._meta_path(ref).with_name(f"{ref}.json.tmp")
            temporary.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self._meta_path(ref))
        except OSError:
            for path in (temporary, self._body_path(ref), self._meta_path(ref)):
                try:
                    path.unlink()
                except OSError:
                    pass
            raise ExportError("storage_unavailable") from None

    def create(self, token, trip_id, revision, format):
        if format not in {"html", "pdf"}:
            raise ValueError("invalid export format")
        if type(revision) is not int or revision < 1:
            raise ValueError("invalid export revision")
        application = self.application
        with application.repository.connection() as db:
            owner = application._owner(db, token)
            version = application.repository.version(db, owner, trip_id, revision)
        html = render_book(version)
        body, kind, reason = html, HTML, None
        if format == "pdf":
            try:
                browser = _browser_path()
                if not browser:
                    raise ExportError("pdf_disabled")
                body, kind = ChromePdf(browser)(html), PDF
            except ExportError as exc:
                reason = exc.code
        if len(body) > MAX_BYTES:
            raise ExportError("output_too_large")
        now = self._now()
        ref = uuid4().hex
        meta = {
            "owner": owner,
            "trip_id": trip_id,
            "revision": revision,
            "content_type": kind,
            "format": format,
            "created_at": now.isoformat(),
            "expires_at": (now + EXPIRY).isoformat(),
        }
        with self.lock:
            self._cleanup()
            self._write(ref, body, meta)
        mode = version.timeline["result"].get("data_mode", "snapshot")
        card = {
            "kind": "export_result",
            "data_mode": mode,
            "evidence_ids": [],
            "trip_id": trip_id,
            "revision": revision,
            "format": format,
            "status": "fallback_available" if reason else "ready",
            "reason": reason,
            "download_url": None,
            "artifact_id": ref,
            "expires_at": format_time(now + EXPIRY),
            "content_type": kind,
            "pdf_status": ("failed" if reason else "ready") if format == "pdf" else None,
            "action": ("PDF 生成失败，可以下载同版本 HTML，或在浏览器打开后打印。"
                       if reason else f"路书 r{revision} 已生成。"),
        }
        return card

    def download(self, token, ref):
        if not isinstance(ref, str) or not IDENTIFIER.fullmatch(ref):
            raise NotFound()
        application = self.application
        with application.repository.connection() as db:
            owner = application._owner(db, token)
        with self.lock:
            self._cleanup()
            try:
                meta = json.loads(self._meta_path(ref).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise NotFound() from None
            if meta.get("owner") != owner:
                raise NotFound()
            try:
                expires = datetime.fromisoformat(meta["expires_at"])
            except (ValueError, KeyError, TypeError):
                raise NotFound() from None
            if expires <= self._now():
                raise NotFound()
            try:
                body = self._body_path(ref).read_bytes()
            except OSError:
                raise NotFound() from None
        return meta, body


def trip_summary(application, owner, trip_id, revision):
    with application.repository.connection() as db:
        version = application.repository.version(db, owner, trip_id, revision)
    timeline = version.timeline or {}
    result = timeline.get("result") or {}
    budget = result.get("budget") or {}
    return {
        "trip_id": version.trip_id,
        "revision": version.revision,
        "destination": version.fields.get("destination"),
        "start_date": version.fields.get("start_date"),
        "end_date": version.fields.get("end_date"),
        "feasibility": result.get("feasibility"),
        "data_mode": result.get("data_mode"),
        "days": len(result.get("days") or []),
        "pending_count": len(result.get("pending") or []),
        "budget_total_fen": budget.get("total_fen"),
        "known_lower_fen": budget.get("known_lower_fen"),
        "has_timeline": bool(timeline),
        "generated_at": timeline.get("generated_at"),
    }


def list_trips(application, owner, limit=20):
    with application.repository.connection() as db:
        rows = db.execute(
            """
            SELECT t.trip_id, MAX(v.revision) AS revision, MAX(v.rowid) AS latest
            FROM trips AS t JOIN trip_versions AS v USING (trip_id)
            WHERE t.owner_id = ?
            GROUP BY t.trip_id
            ORDER BY latest DESC
            LIMIT ?
            """,
            (owner, limit),
        ).fetchall()
    return [trip_summary(application, owner, row["trip_id"], row["revision"]) for row in rows]
