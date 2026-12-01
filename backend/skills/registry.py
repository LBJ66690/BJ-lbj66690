import ast
import hashlib
import json
from pathlib import Path
import re

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILL_IDS = (
    "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9",
    "E1", "E2", "E3", "E4", "E5", "E6", "E7",
)
REQUIRED_FIELDS = (
    "id", "name", "version", "description", "due_module", "interaction_mode",
    "trigger", "not_for", "doc", "input_schema", "output_schema",
    "handler", "entrypoint", "status", "binding_status",
    "allowed_capabilities", "missing_input_policy", "timeout_profile",
    "test_ids", "content_hash", "required_for_phase2", "gate_scope",
    "reusable_components", "gaps",
)
FORBIDDEN_BINDING_PARTS = frozenset({
    "fixture", "fixtures", "demo", "demos", "mock", "mocks", "tests", "samples-1124",
})
ENTRYPOINT_PATTERN = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
    r"(?::[A-Za-z_][A-Za-z0-9_]*|\.[A-Za-z_][A-Za-z0-9_]*)$"
)


class RegistryError(ValueError):
    def __init__(self, code, message, item="skills"):
        super().__init__(message)
        self.code = code
        self.item = item

    def as_dict(self):
        return {"code": self.code, "item": self.item, "impact": str(self)}


def _pairs_to_object(pairs, path):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RegistryError(
                "skills.json_duplicate_key",
                f"JSON 对象键重复：{key}",
                str(path),
            )
        result[key] = value
    return result


def _read_json(path, code):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise RegistryError(code, "JSON 文件缺失或无法按 UTF-8 读取", str(path)) from exc
    try:
        return json.loads(text, object_pairs_hook=lambda pairs: _pairs_to_object(pairs, path))
    except RegistryError:
        raise
    except json.JSONDecodeError as exc:
        raise RegistryError(code, f"JSON 解析失败：第 {exc.lineno} 行第 {exc.colno} 列", str(path)) from exc


def _forbidden_binding(value):
    normalized = value.replace("\\", "/").casefold()
    parts = set(re.split(r"[^a-z0-9]+", normalized))
    return "samples-1124" in normalized or bool(parts & FORBIDDEN_BINDING_PARTS)


def _validate_bound_handler(entrypoint, project_root, skill_id):
    item = f"{skill_id}.handler"
    if ":" in entrypoint:
        module_name, function_name = entrypoint.split(":", 1)
    else:
        module_name, function_name = entrypoint.rsplit(".", 1)
    root = Path(project_root).resolve()
    relative = Path(*module_name.split("."))
    module_path = None
    for candidate in (relative.with_suffix(".py"), relative / "__init__.py"):
        try:
            resolved = (root / candidate).resolve()
            resolved_relative = resolved.relative_to(root)
        except (OSError, ValueError) as exc:
            raise RegistryError("skills.handler_outside_root", "处理函数模块必须位于项目根目录内", item) from exc
        if _forbidden_binding(resolved_relative.as_posix()):
            raise RegistryError("skills.fixture_binding_forbidden", "处理函数模块不得指向 fixture、demo、mock、tests 或 samples-1124", item)
        if resolved.is_file():
            module_path = resolved
            break
    if module_path is None:
        raise RegistryError("skills.handler_module_missing", f"处理函数模块不存在：{module_name}", item)
    try:
        tree = ast.parse(module_path.read_text(encoding="utf-8-sig"), filename=str(module_path))
    except (OSError, UnicodeError, SyntaxError) as exc:
        raise RegistryError("skills.handler_module_invalid", f"处理函数模块无法解析：{module_name}", item) from exc
    if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name for node in tree.body):
        raise RegistryError("skills.handler_function_missing", f"处理函数不存在或不是顶层函数：{function_name}", item)


def _resolve_reference(skills_dir, raw, skill_id, field):
    item = f"{skill_id}.{field}"
    if not isinstance(raw, str) or not raw.strip():
        raise RegistryError("skills.reference_invalid", "引用必须是非空相对路径", item)
    if _forbidden_binding(raw):
        raise RegistryError("skills.forbidden_reference", "引用不得指向 fixture、demo、mock、tests 或 samples-1124", item)
    candidate = Path(raw)
    if candidate.is_absolute() or raw.startswith(("~", "/")) or ".." in candidate.parts:
        raise RegistryError("skills.reference_outside_root", "引用必须位于 skills 目录内", item)
    try:
        resolved = (skills_dir / candidate).resolve()
        resolved.relative_to(skills_dir)
    except (OSError, ValueError) as exc:
        raise RegistryError("skills.reference_outside_root", "引用必须位于 skills 目录内", item) from exc
    if not resolved.is_file():
        raise RegistryError("skills.referenced_file_missing", "引用的文件不存在或不是普通文件", item)
    return resolved


def _read_document(path, skill_id):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise RegistryError("skills.document_unreadable", "Skill 正文无法按 UTF-8 读取", skill_id) from exc
    if not text.strip():
        raise RegistryError("skills.document_empty", "Skill 正文不能为空", skill_id)
    return text


def _validate_schema(schema, skill_id, field):
    item = f"{skill_id}.{field}"
    if not isinstance(schema, dict):
        raise RegistryError("skills.schema_not_object", "JSON Schema 顶层必须是对象", item)
    if schema.get("type") != "object":
        raise RegistryError("skills.schema_root_not_object", "输入输出 JSON Schema 的 type 必须为 object", item)
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        raise RegistryError("skills.schema_properties_missing", "JSON Schema 必须包含 properties 对象", item)
    if schema.get("additionalProperties") is not False:
        raise RegistryError("skills.schema_not_closed", "输入输出 JSON Schema 必须设置 additionalProperties=false", item)
    required = schema.get("required", [])
    if not isinstance(required, list) or any(not isinstance(name, str) or not name for name in required):
        raise RegistryError("skills.schema_required_invalid", "JSON Schema required 必须是非空字符串数组", item)
    if len(set(required)) != len(required):
        raise RegistryError("skills.schema_required_duplicate", "JSON Schema required 不得重复", item)
    unknown = [name for name in required if name not in properties]
    if unknown:
        raise RegistryError("skills.schema_required_unknown", f"required 包含未定义属性：{', '.join(unknown)}", item)
    for name, definition in properties.items():
        if not isinstance(name, str) or not name or not isinstance(definition, dict):
            raise RegistryError("skills.schema_property_invalid", "每个属性必须有对象形式的 Schema 定义", item)


def _validate_entrypoint(entry, skill_id):
    status = entry["status"]
    binding = entry["binding_status"]
    handler = entry["handler"]
    entrypoint = entry["entrypoint"]
    if status not in {"pending", "bound", "disabled"}:
        raise RegistryError("skills.status_invalid", "status 仅允许 pending、bound 或 disabled", skill_id)
    if binding not in {"unbound", "bound", "disabled"}:
        raise RegistryError("skills.binding_status_invalid", "binding_status 仅允许 unbound、bound 或 disabled", skill_id)
    for field, value in (("handler", handler), ("entrypoint", entrypoint)):
        if isinstance(value, str) and _forbidden_binding(value):
            raise RegistryError("skills.fixture_binding_forbidden", "生产入口不得绑定 fixture、demo、mock、tests 或 samples-1124", f"{skill_id}.{field}")
    if status == "pending" and binding != "unbound":
        raise RegistryError("skills.pending_binding_invalid", "pending 状态必须使用 binding_status=unbound", skill_id)
    if status == "bound" and binding != "bound":
        raise RegistryError("skills.bound_status_invalid", "bound 状态必须使用 binding_status=bound", skill_id)
    if status == "disabled" and binding != "disabled":
        raise RegistryError("skills.disabled_status_invalid", "disabled 状态必须使用 binding_status=disabled", skill_id)
    if binding in {"unbound", "disabled"}:
        if handler is not None or entrypoint is not None:
            raise RegistryError("skills.unexpected_entrypoint", "pending/unbound 或 disabled 条目必须将 handler 和 entrypoint 设为 null", skill_id)
        return
    if not isinstance(handler, str) or not handler or not isinstance(entrypoint, str) or not entrypoint:
        raise RegistryError("skills.entrypoint_missing", "bound 条目必须有 handler 和 entrypoint", skill_id)
    if handler != entrypoint:
        raise RegistryError("skills.entrypoint_mismatch", "handler 与 entrypoint 必须一致", skill_id)
    if not ENTRYPOINT_PATTERN.fullmatch(entrypoint):
        raise RegistryError("skills.entrypoint_invalid", "入口必须使用可审计的模块.函数或模块:函数格式", skill_id)
    _validate_bound_handler(entrypoint, PROJECT_ROOT, skill_id)


def _validate_common_fields(entry, skill_id):
    missing = [field for field in REQUIRED_FIELDS if field not in entry]
    if missing:
        raise RegistryError("skills.field_missing", f"缺少必需字段：{', '.join(missing)}", skill_id)
    for field in ("id", "name", "version", "description", "due_module", "doc", "input_schema", "output_schema", "missing_input_policy", "timeout_profile", "gate_scope"):
        if not isinstance(entry[field], str) or not entry[field].strip():
            raise RegistryError("skills.field_invalid", f"{field} 必须是非空字符串", f"{skill_id}.{field}")
    if entry["id"] != skill_id:
        raise RegistryError("skills.id_mismatch", "条目 ID 与清单顺序不一致", skill_id)
    if not re.fullmatch(r"M(?:1[3-9]|2[0-4])", entry["due_module"]):
        raise RegistryError("skills.due_module_invalid", "due_module 必须是 M13 至 M24", skill_id)
    if entry["interaction_mode"] not in ("conversation_guidance", "natural_readonly", "structured_task", "controlled_execution"):
        raise RegistryError("skills.interaction_mode_invalid", "未知交互方式", skill_id)
    for field in ("trigger", "not_for", "allowed_capabilities", "test_ids", "reusable_components", "gaps"):
        value = entry[field]
        if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
            raise RegistryError("skills.field_invalid", f"{field} 必须是字符串数组", f"{skill_id}.{field}")
    if not entry["trigger"] or not entry["not_for"] or not entry["test_ids"]:
        raise RegistryError("skills.field_empty", "trigger、not_for 和 test_ids 不得为空", skill_id)
    if not isinstance(entry["required_for_phase2"], bool):
        raise RegistryError("skills.field_invalid", "required_for_phase2 必须是布尔值", f"{skill_id}.required_for_phase2")
    if entry["content_hash"] is not None and not isinstance(entry["content_hash"], str):
        raise RegistryError("skills.content_hash_invalid", "content_hash 必须为 null 或字符串", skill_id)
    if entry["content_hash"] not in (None, ""):
        raise RegistryError("skills.content_hash_stale", "静态清单不得预写正文 hash；加载器负责计算当前 hash", skill_id)


def _skills_directory(root):
    base = PROJECT_ROOT if root is None else Path(root).resolve()
    if base.name == "skills" or (base / "manifest.json").is_file():
        return base.resolve()
    return (base / "skills").resolve()


def _manifest_entries(skills_dir):
    manifest_path = skills_dir / "manifest.json"
    if not manifest_path.is_file():
        raise RegistryError("skills.manifest_missing", "Skill 清单不存在或不是普通文件", str(manifest_path))
    manifest = _read_json(manifest_path, "skills.manifest_invalid")
    if not isinstance(manifest, dict) or not isinstance(manifest.get("skills"), list):
        raise RegistryError("skills.manifest_shape_invalid", "清单顶层必须是包含 skills 数组的对象", str(manifest_path))
    entries = manifest["skills"]
    ids = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry.get("id"):
            raise RegistryError("skills.id_missing", "每个 Skill 条目必须有非空字符串 ID", f"skills[{index}]")
        ids.append(entry["id"])
    duplicates = sorted({skill_id for skill_id in ids if ids.count(skill_id) > 1})
    if duplicates:
        raise RegistryError("skills.duplicate_id", f"Skill ID 重复：{', '.join(duplicates)}", str(manifest_path))
    missing = [skill_id for skill_id in SKILL_IDS if skill_id not in ids]
    unknown = [skill_id for skill_id in ids if skill_id not in SKILL_IDS]
    if len(entries) != len(SKILL_IDS) or missing or unknown:
        details = []
        if missing:
            details.append(f"缺少 {', '.join(missing)}")
        if unknown:
            details.append(f"未知 {', '.join(unknown)}")
        details.append(f"实际 {len(entries)} 项")
        raise RegistryError("skills.id_set_invalid", "；".join(details), str(manifest_path))
    if tuple(ids) != SKILL_IDS:
        raise RegistryError("skills.order_invalid", "Skill 顺序必须为 S1–S9、E1–E7", str(manifest_path))
    return entries


def _load_entry(entry, skills_dir, include_documents):
    skill_id = entry["id"]
    item = dict(entry)
    _validate_common_fields(item, skill_id)
    _validate_entrypoint(item, skill_id)
    doc_path = _resolve_reference(skills_dir, item["doc"], skill_id, "doc")
    input_path = _resolve_reference(skills_dir, item["input_schema"], skill_id, "input_schema")
    output_path = _resolve_reference(skills_dir, item["output_schema"], skill_id, "output_schema")
    if not include_documents:
        try:
            if doc_path.stat().st_size == 0:
                raise RegistryError("skills.document_empty", "Skill 正文不能为空", skill_id)
        except OSError as exc:
            raise RegistryError("skills.document_unreadable", "Skill 正文不可访问", skill_id) from exc
    document = _read_document(doc_path, skill_id) if include_documents else None
    input_schema = _read_json(input_path, "skills.input_schema_invalid")
    output_schema = _read_json(output_path, "skills.output_schema_invalid")
    _validate_schema(input_schema, skill_id, "input_schema")
    _validate_schema(output_schema, skill_id, "output_schema")
    item["skills_root"] = str(skills_dir)
    item["doc_path"] = str(doc_path)
    item["input_schema_path"] = str(input_path)
    item["output_schema_path"] = str(output_path)
    item["readable"] = True if include_documents else None
    item["document"] = document
    item["body"] = document
    item["input_schema"] = input_schema
    item["output_schema"] = output_schema
    item["content_hash"] = hashlib.sha256(document.encode("utf-8")).hexdigest() if document is not None else None
    item["content_hash_algorithm"] = "sha256"
    item["executable"] = item["binding_status"] == "bound"
    return item


def load_registry(root=None, *, include_documents=True):
    skills_dir = _skills_directory(root)
    return {entry["id"]: _load_entry(entry, skills_dir, include_documents)
            for entry in _manifest_entries(skills_dir)}


def load_runtime_registry(root=None, *, include_documents=False):
    """Preserve independent chat tools when a registered procedure is unavailable."""
    skills_dir = _skills_directory(root)
    try:
        entries = _manifest_entries(skills_dir)
    except RegistryError:
        return {}
    registry = {}
    for entry in entries:
        skill_id = entry["id"]
        try:
            registry[skill_id] = _load_entry(entry, skills_dir, include_documents)
        except RegistryError as error:
            registry[skill_id] = {
                "id": skill_id, "name": entry.get("name") if isinstance(entry.get("name"), str) else skill_id,
                "binding_status": "disabled", "readable": False, "executable": False,
                "description": "", "trigger": [], "allowed_capabilities": [],
                "content_hash": None, "failure_code": error.code,
            }
    return registry


__all__ = ["RegistryError", "SKILL_IDS", "load_registry", "load_runtime_registry"]
