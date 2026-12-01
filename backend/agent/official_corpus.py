"""Read immutable captures of public official originals from local disk."""
import json
from pathlib import Path
from urllib.parse import urlsplit

from travel_evidence import Material, ToolResult, digest


def _valid_block(block):
    if (not isinstance(block, dict) or type(block.get("block")) is not int
            or not isinstance(block.get("kind"), str) or not isinstance(block.get("text"), str)):
        return False
    if block["kind"] == "heading" and type(block.get("level")) is not int:
        return False
    cells = block.get("cells", [])
    return isinstance(cells, list) and all(isinstance(cell, str) for cell in cells)


class OfficialCorpus:
    def __init__(self, path):
        raw = path.read_bytes() if path is not None else b"[]"
        self.version = digest(raw.decode("utf-8"))[:16]
        self.originals = {}
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise ValueError("invalid_corpus")
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("blocks"), list)
                    or not all(_valid_block(block) for block in row["blocks"])):
                raise ValueError("invalid_capture")
            blocks = tuple({key: value for key, value in block.items() if key != "effective_start"}
                           for block in row["blocks"])
            material = Material(row["url"], row["text"], row["read_at"], "snapshot",
                                published_at=row.get("published_at"), blocks=blocks,
                                file_sha256=row.get("file_hash"))
            if material.content_hash != row["hash"] or material.url in self.originals:
                raise ValueError("Invalid official corpus capture")
            self.originals[material.url] = material

    @classmethod
    def load_configured(cls, project, configured):
        if configured == "off":
            return None, "disabled"
        if configured:
            source = project / Path(configured)
        else:
            names = ("m18c-official-corpus.json", "m18c-official-corpus-pilot.json")
            source = next((path for name in names if (path := project / ".phase2-local" / name).is_file()), None)
            if source is None:
                return None, "not_configured"
        try:
            corpus = cls(source)
        except FileNotFoundError:
            return None, "missing_file"
        except json.JSONDecodeError as error:
            return None, "empty_file" if not error.doc.strip() else "invalid_file"
        except (OSError, UnicodeError, ValueError, TypeError, AttributeError, KeyError):
            return None, "invalid_file"
        return (corpus, "ready") if corpus.originals else (None, "empty_array")

    def documents(self, entity, urls=()):
        hosts = frozenset(entity.authority_hosts)
        names = (entity.label, *entity.aliases)
        return [doc for doc in self.originals.values()
                if urlsplit(doc.url).hostname in hosts
                and (doc.url in urls if urls else any(name in doc.text for name in names))]

    def read(self, entity, url):
        matches = self.documents(entity, (url,))
        return ToolResult("success", matches[0], provider="official_corpus") if matches else ToolResult(
            "empty", reason="not_in_official_corpus", provider="official_corpus")
