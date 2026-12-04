"""Validate JSONL cases before running the benchmark. The phase-one IDs stay stable."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

# Each category keeps the first-phase cases. New, independently numbered cases may be added.
CORE = {
    "understanding": ("A", 12), "tool_decision": ("B", 12),
    "multi_turn": ("A", 12), "itinerary": ("A", 12), "ambiguity": ("A", 12),
    "complex_scenarios": ("A", 20), "execution_chain": ("B", 10), "business_acceptance": ("C", 10),
}


def _unique_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"重复的 JSON 键 {key}")
        out[key] = value
    return out


def load_cases(root: Path) -> list[dict]:
    root = Path(root)
    schema = json.loads((root / "schemas/test_case.schema.json").read_text("utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    cases, ids, scripts = [], set(), {}
    for path in sorted((root / "datasets").glob("*.jsonl")):
        category = path.stem
        if category not in CORE:
            raise ValueError(f"未知用例集 {path.name}")
        layer, _ = CORE[category]
        prefix = "GZ-" + category.replace("_", "-").upper() + "-"
        for line_no, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            label = f"{path.name}:{line_no}"
            try:
                row = json.loads(line, object_pairs_hook=_unique_keys)
            except ValueError as exc:
                raise ValueError(f"{label} JSON 无效：{exc}") from exc
            err = next(validator.iter_errors(row), None)
            if err:
                field = ".".join(map(str, err.absolute_path)) or "case"
                raise ValueError(f"{label} {field}: {err.message}")
            uid = row["id"]
            def require(ok, message):
                if not ok:
                    raise ValueError(f"{label} {uid} {message}")
            require(row["category"] == category and row["layer"] == layer and uid.startswith(prefix), "文件、ID、类别或层级不一致")
            require(int(uid[len(prefix):]) >= 1 and uid not in ids, "重复或无效 ID")
            turns = row["conversation"]
            script = tuple("".join(t["content"].split()).casefold() for t in turns)
            require(script not in scripts, f"对话与 {scripts.get(script)} 重复")
            exp, dims, fx = row["expected_behavior"], row["evaluation"], row["fixtures"]
            cp = [item["turn"] for item in exp.get("checkpoints", [])]
            require(all(1 <= t <= len(turns) for t in cp) and cp == sorted(set(cp)), "检查点轮次重复、越界或未排序")
            if category in ("complex_scenarios", "multi_turn"):
                require("memory" in dims and bool(exp["must_remember"]), "多轮题缺少记忆标准或记忆评分")
                require(len(cp) >= 2 and cp[-1] == len(turns), "多轮题必须涵盖中途修改和最后一轮")
            if layer == "B":
                require(bool(fx["required_calls"]) != fx.get("no_calls", False), "明确标记不应调用，或提供必要调用")
                require(not fx.get("no_calls") or "grounding" not in dims, "不应调用工具时，工具结果利用不计分")
                names = {r["tool"] for r in fx["required_calls"]}
                require(not fx.get("target_pois") or "catalog" in names, "地点查询目标没有对应目录调用")
                require(not fx.get("lookup_query") or "catalog" in names, "空目录查询没有对应目录调用")
                for g in fx.get("grounding", []):
                    name = {"catalog_id": "catalog", "catalog_names": "catalog", "route_time": "route", "rain_probability": "forecast"}
                    if g == "catalog_then_forecast":
                        require({"catalog", "forecast"} <= names, "地点与预报的依赖不完整")
                    elif g == "saved_trip_then_catalog":
                        require({"saved_trip", "catalog"} <= names, "缺少已保存行程和目录的依赖调用")
                    elif g in name:
                        require(name[g] in names, "断言缺少工具调用")
            if layer == "C":
                require(all(int(k) < len(turns) for k in fx["form_edits"]), "表单编辑轮次越界（0 为首轮）")
                require(dims == ["completion"], "单独核验业务结果，不评分未执行的模型维度")
            ids.add(uid)
            scripts[script] = uid
            cases.append(row)
    for category, (_, count) in CORE.items():
        missing = ["GZ-" + category.replace("_", "-").upper() + f"-{n:03d}" for n in range(1, count + 1)]
        missing = [uid for uid in missing if uid not in ids]
        if missing:
            raise ValueError(f"{category} 缺少第一阶段案例 {', '.join(missing)}")
    return cases
