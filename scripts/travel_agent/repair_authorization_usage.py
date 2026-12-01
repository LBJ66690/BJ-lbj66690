"""Track cumulative R12 execution against each local authorization record."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path

from scripts.travel_agent.repair_batch_plan import PlanError, _limits, _read_object


def _store(path, data):
    temporary = path.with_suffix(".pending")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")
    temporary.replace(path)


class Receipt:
    def __init__(self, path, state, entry):
        self.path, self.state, self.entry = path, state, entry

    def finish(self, result):
        usage = result.get("usage")
        if usage is None and result.get("executed", 0) == 0:
            usage = {}
        model = result.get("model_http_requests")
        external = result.get("observable_external_requests", result.get("external_business_requests"))
        elapsed = result.get("elapsed_ms", 0 if not usage else None)
        measured = {
            "max_model_requests": model,
            "max_external_requests": external,
            "max_output_token_allowance": usage.get("reserved_output_tokens", 0) if usage is not None else None,
            "max_seconds": (elapsed + 999) // 1000 if type(elapsed) is int and elapsed >= 0 else None,
        }
        if any(type(n) is not int or not 0 <= n <= self.entry["reserved"][key] for key, n in measured.items()):
            raise PlanError("authorization_usage_unreconciled")
        self.entry["consumed"] = measured
        _store(self.path, self.state)


@contextmanager
def reserve_authorized_run(authorization_record, limits, output, *, require_previous=False, previous_output=None):
    record = Path(authorization_record)
    journal = record.with_name(record.name + ".usage.json")
    lock = record.with_name(record.name + ".lock")
    try:
        handle = lock.open("x", encoding="utf-8")
    except FileExistsError as error:
        raise PlanError("authorization_in_use") from error
    try:
        digest = sha256(record.read_bytes()).hexdigest()
        cap = _limits(_read_object(record)["limits"])
        state = _read_object(journal) if journal.exists() else {"authorization_sha256": digest, "runs": []}
        if state["authorization_sha256"] != digest:
            raise PlanError("authorization_record_changed")
        if require_previous:
            last = state["runs"][-1] if state["runs"] else None
            if ((last is None) != (previous_output is None) or
                    (last is not None and ("consumed" not in last or
                     Path(last["output"]).resolve() != Path(previous_output).resolve()))):
                raise PlanError("authorization_previous_receipt_mismatch")
        used = dict.fromkeys(cap, 0)
        for item in state["runs"]:
            for key in used:
                used[key] += item.get("consumed", item["reserved"])[key]
        if any(used[key] + limits[key] > cap[key] for key in used):
            raise PlanError("authorization_budget_spent")
        entry = {"output": str(Path(output).resolve()), "reserved": dict(limits)}
        state["runs"].append(entry)
        _store(journal, state)
        yield Receipt(journal, state, entry)
    finally:
        handle.close()
        lock.unlink()
