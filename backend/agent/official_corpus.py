"""Read immutable captures of public official originals from local disk."""
import json
from urllib.parse import urlsplit

from travel_evidence import Material, ToolResult, digest


class OfficialCorpus:
    def __init__(self, path):
        raw = path.read_bytes() if path is not None else b"[]"
        self.version = digest(raw.decode("utf-8"))[:16]
        self.originals = {}
        for row in json.loads(raw):
            blocks = tuple({key: value for key, value in block.items() if key != "effective_start"}
                           for block in row["blocks"])
            material = Material(row["url"], row["text"], row["read_at"], "snapshot",
                                published_at=row.get("published_at"), blocks=blocks,
                                file_sha256=row.get("file_hash"))
            if material.content_hash != row["hash"] or material.url in self.originals:
                raise ValueError("Invalid official corpus capture")
            self.originals[material.url] = material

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
