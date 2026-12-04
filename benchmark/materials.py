"""Deterministic, independent and bounded passive material selection."""
from dataclasses import dataclass
import json
import re
import unicodedata

from .core import CLOCK, digest, file_hash, read

NEUTRAL = "请根据当前对话回答用户。明确区分已知、推断和待核实事项，不承诺未完成的操作。"
SOURCE_ORDER = ("knowledge", "skills")
POLICY = {"top_k": 3, "threshold": 1, "ties": "source id ascending", "size_limit": 1200,
          "count": "UTF-8 bytes as conservative token proxy; per source including label",
          "ranking": "unique shared normalized Han bigrams and Latin words",
          "history_limit_bytes": 48000}


def terms(value):
    normalized = unicodedata.normalize("NFKC", value).lower()
    words = set(re.findall(r"[a-z0-9]+", normalized))
    for characters in re.findall(r"[\u3400-\u9fff]+", normalized):
        words.update(characters[i:i+2] for i in range(len(characters) - 1))
    return words


@dataclass(frozen=True)
class Doc:
    id: str
    title: str
    source: str
    version: str
    body: str
    boundary: str


class Materials:
    def __init__(self, root):
        knowledge = root / "data" / "guizhou_kb_snapshot.json"
        skills = root / "skills"
        paths = [knowledge, skills / "manifest.json", *sorted(skills.glob("*/SKILL.md"))]
        corpus = json.loads(read(knowledge))
        self.documents = {
            "knowledge": [Doc(row["chunk_id"], row["title"], row["source_url"], corpus["corpus_version"],
                              row["excerpt"], f'{row.get("source_type")}；{row.get("published_at") or "发布日期未载"}；'
                                              f'{row.get("observed_display") or "观察日期未载"}；核实实时变化')
                          for row in corpus["chunks"]],
            "skills": [Doc(path.parent.name, path.parent.name, path.relative_to(root).as_posix(),
                           file_hash(path), read(path), "仅作为文字规程") for path in paths[2:]],
        }
        self.files = {path.relative_to(root).as_posix(): file_hash(path) for path in paths}
        self.index = {kind: [(doc, terms(doc.title + "\n" + doc.body)) for doc in rows]
                      for kind, rows in self.documents.items()}

    def inventory(self):
        return {"policy": POLICY, "sources": self.files,
                "counts": {k: len(v) for k, v in self.documents.items()}}

    def pack(self, kind, question):
        query = terms(question)
        ranked = sorted(((len(query & index), doc) for doc, index in self.index[kind]),
                        key=lambda item: (-item[0], item[1].id))
        label = {"knowledge": "本地参考资料", "skills": "正式规程摘录"}[kind]
        text = label + "\n"
        matches = []
        for score, doc in ranked[:POLICY["top_k"]]:
            if score < POLICY["threshold"]:
                break
            header = f"{doc.id} | {doc.title}\n{doc.source}\n{doc.boundary}\n"
            room = POLICY["size_limit"] - len((text + header + "\n").encode())
            if room <= 0:
                break
            snippet = doc.body.encode()[:room].decode("utf-8", errors="ignore")
            text += header + snippet + "\n"
            matches.append({"id": doc.id, "version": doc.version, "source": doc.source,
                            "score": score, "snippet_sha256": digest(snippet), "truncated": snippet != doc.body})
        if not matches:
            text += "无命中。"
        return {"text": text, "sha256": digest(text), "bytes": len(text.encode()),
                "matches": matches, "query_sha256": digest(question)}


def compose(group, question, history, materials):
    enabled = {"B0": (), "B1": ("knowledge",), "B2": ("skills",), "B3": SOURCE_ORDER}[group]
    packs = {kind: materials.pack(kind, question) for kind in enabled}
    system = NEUTRAL + f"\n实验业务时间 {CLOCK}，时区 Asia/Shanghai，使用简体中文。"
    messages = [{"role": "system", "content": system}]
    messages.extend({"role": "system", "content": pack["text"]} for pack in packs.values())
    if any(set(item) != {"role", "content"} or item["role"] not in {"user", "assistant"} for item in history):
        raise ValueError("invalid conversation history")
    shared = [*history, {"role": "user", "content": question}]
    if len(json.dumps(shared, ensure_ascii=False).encode()) > POLICY["history_limit_bytes"]:
        raise ValueError("shared history exceeds frozen input limit")
    return [*messages, *shared], packs
