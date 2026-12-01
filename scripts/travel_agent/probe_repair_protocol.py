"""Real-model R02 acceptance with local tools and no business suppliers."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sys
from time import monotonic
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.config import RuntimeSettings
from backend.providers.modelarts_runtime import ModelArtsRuntime
from backend.providers.radeon import RadeonError

CAPS = {"max_model_requests": 40, "max_output_token_allowance": 200000, "max_seconds": 900,
        "max_external_requests": 0}
SCENARIOS = {
    "marker": "调用工具获取本轮标记。最终只回复工具返回的 marker 值。",
    "sum": "调用工具读出两个整数和 scope，再调用加法。最终只回复加法工具返回的 result 数字。",
    "repair": "先查本轮数值与 scope，再调用加法。工具反馈错误时按反馈修正；最终只回复工具返回的 result 数字。",
}


class LimitReached(RuntimeError):
    pass


class Budget:
    def __init__(self, limits, log):
        self.limits = limits
        self.log = log
        self.deadline = monotonic() + limits["max_seconds"]
        self.requests = self.tokens = self.retries = 0

    def reserve(self, tokens, retry):
        if (monotonic() >= self.deadline or self.requests >= self.limits["max_model_requests"]
                or self.tokens + tokens > self.limits["max_output_token_allowance"]):
            raise LimitReached("model budget exhausted")
        self.requests += 1
        self.tokens += tokens
        self.retries += int(retry)
        self.log({"event":"dispatch", "request":self.requests, "max_tokens":tokens, "retry":retry})


def spec(name, description, fields):
    return {"type":"function", "function":{"name":name,"description":description,"parameters":{
        "type":"object","properties":fields,"required":list(fields),"additionalProperties":False}}}


LOOKUP = "test_lookup_marker"
ADD = "test_add"
TOOLS = [spec(LOOKUP, "查本轮随机标记或计算所需输入。", {}),
         spec(ADD, "使用查询所得的两个数和 scope 相加。",
              {"a":{"type":"integer"}, "b":{"type":"integer"}, "scope":{"type":"string"}})]


async def trial(runtime, budget, scenario, number, log):
    marker = "MARK-" + secrets.token_hex(6)
    a, b = 13 + secrets.randbelow(90), 13 + secrets.randbelow(90)
    scope, corrected = "scope-" + secrets.token_hex(5), "scope-" + secrets.token_hex(5)
    expected = marker if scenario == "marker" else str(a+b)
    steps = [LOOKUP] if scenario == "marker" else [LOOKUP, ADD] if scenario == "sum" else [LOOKUP, ADD, ADD]
    messages = [{"role":"system","content":"使用本轮提供的只读工具，工具回包是本轮唯一数据。"},
                {"role":"user","content":SCENARIOS[scenario]}]
    observations, read = [], set()
    tools = TOOLS[:1] if scenario == "marker" else TOOLS
    record = {"scenario":scenario, "trial":number, "expected":expected, "observations":observations,
              "tool_mode":"fault_injected" if scenario == "repair" else "local_tool"}

    def done(status, reason=None):
        return {**record,"status":status,"reason":reason,"readback_ids":sorted(read)}

    for turn in range(len(steps)+1):
        ids = [m["tool_call_id"] for m in messages if m["role"]=="tool"]
        read.update(ids)
        try:
            status, payload = await asyncio.wait_for(runtime.turn(
                messages, max_tokens=640, tools=tools, tool_choice="auto"),
                timeout=max(0.001, budget.deadline-monotonic()))
        except (LimitReached, TimeoutError, RadeonError) as error:
            return done("BLOCKED", getattr(error,"code",type(error).__name__))
        log({"event":"response","scenario":scenario,"trial":number,"turn":turn+1,
             "status":status,"usage":payload.get("usage"),"readback_ids":ids})
        if status != 200:
            return done("BLOCKED" if status in {401,403,429} or status>=500 else "FAIL",
                        payload.get("error",{}).get("code","model_http"))
        try:
            choice = payload["choices"][0]
            message = choice["message"]
            calls = message.get("tool_calls") or []
            if turn == len(steps):
                record["observed_answer_matches"] = (message.get("content") or "").strip() == expected
                passed = (not calls and choice["finish_reason"]=="stop" and record["observed_answer_matches"]
                          and {row["call_id"] for row in observations}==read)
                return done("PASS" if passed else "FAIL", None if passed else "wrong_final_answer")
            call, = calls
            function, identifier = call["function"], call["id"]
            name, args = function["name"], json.loads(function["arguments"])
            if (choice["finish_reason"]!="tool_calls" or call.get("type")!="function"
                    or name != steps[turn] or not isinstance(identifier,str) or not identifier or identifier in read):
                return done("FAIL","unexpected_tool_call")
            if name == LOOKUP:
                if args != {}:
                    return done("FAIL","invalid_lookup_arguments")
                data = {"marker":marker} if scenario=="marker" else {"a":a,"b":b,"scope":scope}
            else:
                if not isinstance(args,dict) or any(type(args.get(k)) is not int for k in ("a","b")):
                    return done("FAIL","invalid_add_arguments")
                if args != {"a":a,"b":b,"scope":corrected if turn==2 else scope}:
                    return done("FAIL","wrong_add_arguments")
                data = ({"status":"error","code":"scope_mismatch","field":"scope","expected":corrected,
                         "action":"保留两个整数，使用 expected 作为 scope 重试。"}
                        if scenario=="repair" and turn==1 else {"result":args["a"]+args["b"]})
            assistant = {"role":"assistant","content":message.get("content") or "","tool_calls":calls}
            if isinstance(message.get("reasoning_content"),str):
                assistant["reasoning_content"] = message["reasoning_content"]
            messages.extend([assistant, {"role":"tool","tool_call_id":identifier,"name":name,
                                         "content":json.dumps(data,ensure_ascii=False)}])
            observations.append({"call_id":identifier,"name":name,"arguments":args,"data":data})
        except (KeyError, ValueError, TypeError, IndexError):
            return done("FAIL","invalid_model_response")


async def run_probe(output, limits):
    settings = RuntimeSettings.load(ROOT)
    key = settings.get("MAAS_API_KEY")
    if settings.provider != "modelarts" or not key:
        return {"status":"BLOCKED","reason":"default ModelArts credential unavailable","planned":9,"results":[]}
    events, usage, results = [], [], []
    def log(row):
        events.append(row)
        with (output/"events.jsonl").open("a",encoding="utf-8") as stream:
            stream.write(json.dumps(row,ensure_ascii=False)+"\n")
        if isinstance(row.get("usage"),dict):
            usage.append(row["usage"])
    start = monotonic()
    budget = Budget(limits, log)
    async with ModelArtsRuntime(key, max_attempts=2, max_concurrency=1, reasoning_effort="max",
                                total_timeout=85, reserve_request=budget.reserve) as runtime:
        for scenario in SCENARIOS:
            for number in range(1,4):
                row = await trial(runtime,budget,scenario,number,log)
                results.append(row)
                if row["status"] == "BLOCKED":
                    break
            if results[-1]["status"] == "BLOCKED":
                break
    counts = {status:sum(row["status"]==status for row in results) for status in ("PASS","FAIL","BLOCKED")}
    return {"status":"PASS" if counts["PASS"]==9 else "FAIL" if counts["FAIL"] else "BLOCKED",
            "results":results,"counts":counts,"planned":9,"unexecuted":9-len(results),
            "provider":"modelarts","model_id":ModelArtsRuntime.model_id,"reasoning_effort":"max",
            "model_http_requests":budget.requests,"observable_external_requests":0,
            "remote_internal_requests":None,"retry_requests":budget.retries,"cache_hits":0,
            "logical_tool_calls":sum(len(row["observations"]) for row in results),
            "reserved_output_tokens":budget.tokens,"usage_reports":len(usage),
            "input_tokens":sum(row.get("prompt_tokens",0) for row in usage) if usage else None,
            "output_tokens":sum(row.get("completion_tokens",0) for row in usage) if usage else None,
            "elapsed_ms":round((monotonic()-start)*1000),"cost_amount":None}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--budget-file",required=True,type=Path)
    parser.add_argument("--authorization-record",required=True,type=Path)
    args = parser.parse_args(argv)
    output = args.out/uuid4().hex
    output.mkdir(parents=True)
    try:
        limits = json.loads(args.budget_file.read_text(encoding="utf-8"))
        auth = json.loads(args.authorization_record.read_text(encoding="utf-8"))
        if (auth["gate"]!="R02" or auth["mode"]!="protocol_live" or auth["limits"]!=CAPS
                or datetime.fromisoformat(auth["expires_at"]) <= datetime.now(timezone.utc)
                or not all(type(limits.get(k)) is int and (0<limits[k]<=v if v else limits[k]==0)
                           for k,v in CAPS.items())):
            raise ValueError("budget and authorization do not match")
    except (OSError,ValueError,TypeError,KeyError) as error:
        summary = {"status":"BLOCKED","reason":"invalid or missing R02 budget or authorization",
                   "error_type":type(error).__name__,"planned":9,"results":[]}
    else:
        summary = asyncio.run(run_probe(output,limits))
    from scripts.travel_agent.run_repair_gate import baseline
    fingerprint = baseline(ROOT)
    code = {"PASS":0,"FAIL":1,"BLOCKED":2}[summary["status"]]
    summary.update(run_id=output.name, tested_commit=fingerprint["head"],
                   worktree_diff_sha256=fingerprint["worktree_diff_sha256"], runner_exit_code=code,
                   argv=sys.argv, mode="protocol_live")
    (output/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(f"{summary['status']} {output}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
