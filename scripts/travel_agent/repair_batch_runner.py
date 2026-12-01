"""Preflight and evidence for the R12 live gate."""
from datetime import datetime, timezone
import json
from uuid import uuid4

from scripts.travel_agent.repair_authorization_usage import reserve_authorized_run
from scripts.travel_agent.repair_batch_plan import PlanError, _read_object, build_batch_plan, load_live_limits
from scripts.travel_agent.repair_live_eval import TrialBlocked, blocked_batch, execute_authorized_pilot
from scripts.travel_agent.run_repair_gate import baseline


def _resume_pilot(path, plan):
    try:
        previous = json.loads(path.read_bytes())
        frozen = json.loads((path.parent / "plan.json").read_bytes())
        if ((previous["gate"], previous["mode"], previous["case_set"], previous["run_id"])
                != ("R12", "business_live", "smoke", path.parent.name)
                or frozen["case_fixture_sha256"] != plan["case_fixture_sha256"]
                or frozen["dates"] != plan["dates"]
                or frozen["scenarios"] != plan["scenarios"][:len(frozen["scenarios"])]
                or len(frozen["scenarios"]) != len(previous["results"])):
            raise ValueError("unexpected pilot scope")
        results = []
        for case, row in zip(frozen["scenarios"], previous["results"], strict=True):
            if case["scenario_id"] != row["scenario_id"]:
                raise ValueError("unexpected scenario")
            if row["status"] == "PASS":
                scored = row["goal_checks"]
                if set(scored) != set(case["expected_goals"]) or not all(value is True for value in scored.values()):
                    raise ValueError("prior pass has incomplete goal evidence")
                if row["goals_satisfied"] != len(scored):
                    raise ValueError("prior pass count disagrees with evidence")
                carried_from = row.get("carried_from", previous["run_id"])
                results.append({"scenario_id": row["scenario_id"], "status": "PASS",
                                "goals_satisfied": row["goals_satisfied"], "goal_checks": row["goal_checks"],
                                "carried_from": carried_from})
                continue
            break
    except (KeyError, TypeError, ValueError, OSError) as error:
        raise PlanError("invalid_or_different_dated_pilot") from error
    return results


def select_trials(plan, previous, authorization, selected):
    """Require a bounded subset of exactly the authorized expansion after the passed pilot."""
    completed = {row["scenario_id"] for row in previous}
    remainder = [row["scenario_id"] for row in plan["scenarios"] if row["scenario_id"] not in completed]
    if authorization.get("resume_from") and remainder != authorization.get("remaining_trials"):
        raise PlanError("authorization_resume_scope_mismatch")
    if authorization.get("requires_subbatch") is not True:
        if selected:
            raise PlanError("authorization_subbatch_required")
        return None
    ids = selected.split(",") if selected else []
    order = {key: i for i, key in enumerate(remainder)}
    if (not 1 <= len(ids) <= 6 or len(set(ids)) != len(ids) or any(key not in order for key in ids)
            or ids != sorted(ids, key=order.__getitem__)):
        raise PlanError("invalid_or_unapproved_subbatch")
    return ids


def run_business_gate(root, args):
    output = args.out / uuid4().hex
    output.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    try:
        plan = build_batch_plan(root, mode=args.mode, case_set=args.case_set or "all", now=now)
    except PlanError as error:
        plan = None
        result = {"status": "BLOCKED", "reason": error.code,
                  "model_http_requests": 0, "external_business_requests": 0}
    else:
        (output / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            limits = load_live_limits(args.budget_file, args.authorization_record, plan=plan, now=now)
            authorization = _read_object(args.authorization_record)
            authorized_resume = authorization.get("resume_from")
            if authorized_resume and (not args.resume_pilot_from or args.resume_pilot_from.parent.name != authorized_resume):
                raise PlanError("authorization_resume_scope_mismatch")
            previous = _resume_pilot(args.resume_pilot_from, plan) if args.resume_pilot_from else []
            selected = select_trials(plan, previous, authorization, args.trial_ids)
            if plan["case_set"] == "all" and args.resume_pilot_from and len(previous) != 5:
                raise PlanError("pilot_must_pass_before_expansion")
        except PlanError as error:
            result = blocked_batch(plan, error.code)
        else:
            try:
                with reserve_authorized_run(args.authorization_record, limits, output) as receipt:
                    result = execute_authorized_pilot(root, plan, limits, output=output, previous=previous,
                                                      selected=selected)
                    try:
                        receipt.finish(result)
                    except PlanError as error:
                        result.update(status="FAIL", reason=error.code)
            except (PlanError, TrialBlocked) as error:
                result = blocked_batch(plan, str(error))
    fingerprint = baseline(root, environ={}, include_local_config=False)
    code = {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[result["status"]]
    result.update(gate="R12", mode=args.mode, case_set=args.case_set or "all", run_id=output.name,
                  tested_commit=fingerprint["head"], worktree_diff_sha256=fingerprint["worktree_diff_sha256"],
                  runner_exit_code=code, plan="plan.json" if plan else None)
    (output / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{result['status']} {output}")
    return code
