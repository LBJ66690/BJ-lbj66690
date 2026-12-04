"""Frozen inputs, assignment blocks and local evidence storage."""
from collections import Counter
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import subprocess
from uuid import uuid4

from .source_validation import load_cases

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUNS = ROOT / ".phase2-local" / "benchmark" / "runs"
GROUPS = tuple(f"B{i}" for i in range(6))
CLOCK = "2026-12-03T12:00:00+08:00"
SOURCE = "32559cd752ce7e5a270af3786ce85043c2eeb85b"
MODEL = "deepseek-v4.1-flash-1017"
NATIVE_LIMITS = {"model": MODEL, "reasoning_effort": "max", "case_wall_seconds": 1920,
                 "provider_timeout_seconds": 85, "text_body_idle_seconds":75, "base_requested_output": 4096,
                 "provider_output_reserve": 4096, "generation_seed": None,
                 "temperature": None, "top_p": None, "b5_limits": "product-native; record actual"}
SUMMARY = {"cases": 100, "turns": 214, "layers": {"A": 68, "B": 22, "C": 10},
           "cells": 600, "applicable": 462, "not_applicable": 138, "critical": 15, "attempts": 570}


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return Path(path).read_text(encoding="utf-8-sig")


def load_matrix(root=HERE):
    frozen = json.loads(read(root / "source-lock.json"))
    if frozen["source_commit"] != SOURCE:
        raise ValueError("unexpected source commit")
    for path, expected in frozen["files"].items():
        if file_hash(root / path) != expected:
            raise ValueError(f"frozen file changed: {path}")
    cases = load_cases(root)
    entries = json.loads(read(root / "matrix" / "applicability.json"))
    with (root / "matrix" / "applicability.csv").open(encoding="utf-8-sig", newline="") as handle:
        sheet = list(csv.DictReader(handle))
    by_id = {row["id"]: row for row in cases}
    if len(by_id) != len(entries) or len(by_id) != len(sheet):
        raise ValueError("case and matrix lengths differ")
    actual = {}
    for path in sorted((root / "datasets").glob("*.jsonl")):
        for line, body in enumerate(read(path).splitlines(), 1):
            actual[json.loads(body)["id"]] = (path, line)
    for entry in entries:
        case = entry["original"]
        uid = case["id"]
        path, line = actual[uid]
        if (case != by_id[uid] or entry["case_sha256"] != digest(case)
                or entry["source_file"] != "agent_benchmark/datasets/" + path.name
                or entry["line"] != line
                or entry["file_sha256"] != frozen["files"]["datasets/" + path.name]):
            raise ValueError(f"matrix source differs: {uid}")
        supported = {"A": GROUPS, "B": GROUPS[4:], "C": GROUPS[5:]}[case["layer"]]
        expected = {g: "APPLICABLE" if g in supported else "NOT_APPLICABLE" for g in GROUPS}
        if entry["groups"] != expected:
            raise ValueError(f"invalid applicable groups: {uid}")
        if entry["repetitions"] not in (1, 3):
            raise ValueError(f"invalid repetitions: {uid}")
    lookup = {entry["original"]["id"]: entry for entry in entries}
    if len(lookup) != len(cases) or {row["ID"] for row in sheet} != set(lookup):
        raise ValueError("matrix IDs differ or repeat")
    for row in sheet:
        entry = lookup[row["ID"]]
        case = entry["original"]
        if (row["层"], row["类别"], row["场景"], row["重复次数"], row["专项"], row["适用依据"], row["原题期望行为"]) != (
                case["layer"], case["category"], case["scenario"], str(entry["repetitions"]),
                ",".join(entry["specialties"]), entry["reason"], " ".join(case["expected_behavior"]["should"])):
            raise ValueError(f"CSV metadata differs: {row['ID']}")
        if any(row[g] != entry["groups"][g] for g in GROUPS):
            raise ValueError(f"CSV groups differ: {row['ID']}")
    counts = matrix_summary(entries)
    if counts != SUMMARY:
        raise ValueError(f"invalid matrix totals: {counts}")
    tags = Counter(tag for entry in entries for tag in entry["specialties"])
    if tags != {"K": 30, "S": 58, "M": 32, "P": 32, "T": 22, "N": 4, "D": 10}:
        raise ValueError(f"invalid specialties: {tags}")
    return entries


def matrix_summary(entries):
    cells = len(entries) * len(GROUPS)
    active = [entry for entry in entries for g in GROUPS if entry["groups"][g] == "APPLICABLE"]
    return {"cases": len(entries), "turns": sum(len(e["original"]["conversation"]) for e in entries),
            "layers": dict(Counter(e["original"]["layer"] for e in entries)), "cells": cells,
            "applicable": len(active), "not_applicable": cells - len(active),
            "critical": sum(e["repetitions"] == 3 for e in entries),
            "attempts": sum(e["repetitions"] for e in active)}


def assignments(matrix, seed):
    rng = random.Random(seed)
    blocks = [(entry, repeat) for entry in matrix for repeat in range(1, entry["repetitions"] + 1)]
    rng.shuffle(blocks)
    rows = []
    for number, (entry, repeat) in enumerate(blocks, 1):
        case = entry["original"]
        groups = [g for g in GROUPS if entry["groups"][g] == "APPLICABLE"]
        rng.shuffle(groups)
        for group in groups:
            uid = case["id"]
            rows.append({"key": f"{uid}.{group}.{repeat}", "id": uid, "group": group, "repeat": repeat,
                         "block": number, "order": len(rows) + 1, "case_sha256": entry["case_sha256"]})
    return rows


def write_json(path, data, *, new=False):
    path = Path(path)
    content = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if new:
        with path.open("x", encoding="utf-8") as f:
            f.write(content)
        return
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def new_run(parent=RUNS):
    parent.mkdir(parents=True, exist_ok=True)
    name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:12]
    path = parent / name
    path.mkdir(exist_ok=False)
    return path


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def provenance():
    paths = ("backend", "frontend", "prompts", "skills", "data", "contracts", "travel_*.py")
    tracked = git("diff", "--binary", "HEAD", "--", *paths)
    untracked = git("ls-files", "--others", "--exclude-standard", "-z", "--", *paths).decode().split("\0")
    files = {p: file_hash(ROOT / p) for p in untracked if p}
    return {"sha": git("rev-parse", "HEAD").decode().strip(), "branch": git("branch", "--show-current").decode().strip(),
            "product_dirty": bool(tracked or files),
            "product_dirty_sha256": digest([sha256(tracked).hexdigest(), files]),
            "benchmark_sha256": digest({p.name: file_hash(p) for p in HERE.glob("*.py") if not p.name.startswith("test_")})}


def manifest(matrix, seed, selection, budget, materials, *, text_turn_seconds=None, text_output_tokens=None):
    limits = dict(NATIVE_LIMITS)
    if text_turn_seconds is not None:
        if type(text_turn_seconds) is not int or not 0 < text_turn_seconds <= limits["case_wall_seconds"]:
            raise ValueError("invalid text turn deadline")
        limits["provider_timeout_seconds"] = text_turn_seconds
    if text_output_tokens is not None:
        reserve = limits["provider_output_reserve"]
        if type(text_output_tokens) is not int or not reserve < text_output_tokens <= reserve + 1_000_000:
            raise ValueError("invalid text output token limit")
        limits["base_requested_output"] = text_output_tokens - reserve
    if type(seed) is not int or type(budget) is not int or budget < 0:
        raise ValueError("invalid seed/budget")
    chosen = set(selection)
    all_rows = assignments(matrix, seed)
    if not chosen or not chosen <= {row["key"] for row in all_rows}:
        raise ValueError("empty or unknown assignment selection")
    frozen = json.loads(read(HERE / "source-lock.json"))
    plan = {"version": 1, "protocol_files": frozen["files"], "protocol": protocol_digest(frozen),
            "matrix": matrix_summary(matrix), "seed": seed, "product": provenance(),
            "clock": CLOCK, "model": limits, "materials": materials,
            "assignment": all_rows, "selected": sorted(chosen), "max_model_requests": budget,
            "unsupported": [{"id": e["original"]["id"], "group": g, "reason": e["reason"]}
                            for e in matrix for g in GROUPS if e["groups"][g] == "NOT_APPLICABLE"],
            "pricing": {"amount": None, "currency": None, "basis": "billing or verified active tariff required"},
            "supplier_mode": "controlled", "review_mode": "independent"}
    return {**plan, "sha256": digest(plan)}


def protocol_digest(frozen):
    names = ("core.py", "materials.py", "product.py", "readonly.py", "oracle.py", "results.py", "cli.py", "evidence.py", "business.py", "browser_worker.py", "assertion-map.md")
    return digest({"frozen": frozen, "rules": {n: file_hash(HERE / n) for n in names}})


def verify_plan(plan, matrix, materials):
    model = plan["model"]
    expected = manifest(matrix, plan["seed"], plan["selected"], plan["max_model_requests"], materials,
                        text_turn_seconds=model["provider_timeout_seconds"],
                        text_output_tokens=model["base_requested_output"] + NATIVE_LIMITS["provider_output_reserve"])
    if expected != plan:
        raise ValueError("plan seal or current execution environment differs")
