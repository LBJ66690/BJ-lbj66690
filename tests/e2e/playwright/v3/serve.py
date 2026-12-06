"""Launch the V3 app in a private P0 acceptance workspace."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[4]
MAX_REQUESTS = 90
MAX_OUTPUT_PER_REQUEST = 5696


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "live"), required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--credential-file", type=Path)
    parser.add_argument("--authorization-reference")
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS)
    result = parser.parse_args()
    if not 1024 <= result.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    if not 1 <= result.max_requests <= MAX_REQUESTS:
        parser.error(f"max requests must be in 1..{MAX_REQUESTS}")
    if result.mode == "live" and not (result.authorization_reference or "").strip():
        parser.error("live mode requires the user's authorization reference")
    return result


def local_key(credentials):
    if key := os.environ.get("MAAS_API_KEY", "").strip():
        return key
    if credentials is not None:
        from scripts.phase2.doctor import parse_config

        value = parse_config(credentials)["values"].get("MAAS_API_KEY", "")
        if value.strip():
            return value.strip()
    raise SystemExit("BLOCKED: No existing ModelArts credential configured.")


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def serve(options):
    sys.path.insert(0, str(ROOT))
    import httpx2
    import uvicorn

    from backend.agent_service import ChatService
    from backend.app import create_service
    from backend.config import RuntimeSettings
    from backend.dispatch_budget import use_batch_budget
    from backend.providers.modelarts_runtime import ModelArtsRuntime
    from backend.tools.registry import MCPRegistry, MCPRegistryError

    private = options.output_dir.resolve()
    private.mkdir(parents=True, exist_ok=True)
    data_dir = private / "data"
    data_dir.mkdir(exist_ok=False)
    live = options.mode == "live"
    key = local_key(options.credential_file) if live else "offline-acceptance-fixture"
    ledger = None
    if live:
        from model_http import ModelHttpLedger

        ledger = ModelHttpLedger(private / "model-requests.jsonl", max_requests=options.max_requests,
                                 authorization_reference=options.authorization_reference)
    limits = {"max_model_requests": options.max_requests, "max_external_requests": 0,
              "max_output_token_allowance": options.max_requests * MAX_OUTPUT_PER_REQUEST, "max_seconds": 2400}
    blocked_supplier_attempts = 0
    last_run_id = None

    def settings(cls, project, *, environ=None):
        values = {"MAAS_API_KEY": key, "TRAVEL_MODEL_PROVIDER": "modelarts",
                  "TRAVEL_MODEL_REASONING_EFFORT": "max", "TRAVEL_EVIDENCE_MODE": "offline"}
        return cls(values, {name: "acceptance_harness" for name in values}, project)

    async def deny_supplier(*args, **kwargs):
        nonlocal blocked_supplier_attempts
        blocked_supplier_attempts += 1
        raise MCPRegistryError("authorization")

    original_run = ChatService._run
    original_model_init = ModelArtsRuntime.__init__

    def report(batch, completed_run=None):
        nonlocal last_run_id
        if completed_run is not None:
            last_run_id = completed_run
        write_json(private / "server-summary.json", {
            "mode": options.mode, "request_limit": options.max_requests, "supplier_limit": 0,
            "blocked_supplier_attempts": blocked_supplier_attempts, "last_run_id": last_run_id,
            "dispatch": batch.summary(),
            "model_http": ledger.summary() if ledger is not None else {"physical_requests": 0},
        })

    def offline_model_init(runtime, *args, **kwargs):
        reply = json.dumps({"kind": "answer", "text": "这是离线验收流程使用的受控答复。",
                            "uncertainties": [], "evidence_ids": []}, ensure_ascii=False)
        kwargs["transport"] = httpx2.MockTransport(lambda request: httpx2.Response(200, json={
            "choices": [{"message": {"content": reply}, "finish_reason": "stop"}],
        }))
        original_model_init(runtime, *args, **kwargs)

    with ExitStack() as stack:
        batch = stack.enter_context(use_batch_budget(limits))

        async def observed_run(chat, owner, run_id, question, snapshot, conversation, *args, **kwargs):
            try:
                if ledger is None:
                    return await original_run(chat, owner, run_id, question, snapshot, conversation, *args, **kwargs)
                with ledger.run_scope(run_id, conversation):
                    return await original_run(chat, owner, run_id, question, snapshot, conversation, *args, **kwargs)
            finally:
                report(batch, run_id)

        stack.enter_context(patch.object(RuntimeSettings, "load", classmethod(settings)))
        stack.enter_context(patch.object(ChatService, "load_mcp_config", return_value={}))
        stack.enter_context(patch.object(MCPRegistry, "_call_once", deny_supplier))
        stack.enter_context(patch.object(ChatService, "_run", observed_run))
        if ledger is None:
            stack.enter_context(patch.object(ModelArtsRuntime, "__init__", offline_model_init))
        else:
            stack.enter_context(ledger.install())
        report(batch)
        app = create_service(data_dir, options.port)
        try:
            uvicorn.run(app, host="127.0.0.1", port=options.port, log_level="warning", access_log=False)
        finally:
            report(batch)


if __name__ == "__main__":
    serve(arguments())
