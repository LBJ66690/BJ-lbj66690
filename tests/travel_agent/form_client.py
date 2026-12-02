"""Use the real form authorization handshake in injected execution regressions."""
from starlette.testclient import TestClient

from backend.structured_tasks import TASK_SCHEMAS


class FormTestClient(TestClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.form_contexts = {}

    def post(self, url, **kwargs):
        body = kwargs.get("json")
        task = body.get("task_request") if isinstance(body, dict) else None
        if isinstance(task, dict) and task.get("task_type") in TASK_SCHEMAS and str(url).endswith("/messages"):
            headers = dict(kwargs.pop("headers", {}) or {})
            if "X-Task-Form" not in headers:
                kind, sid = task["task_type"], headers.get("X-Task-Suggestion")
                request_key = (url, kind, sid, "request", body.get("client_request_id"))
                version_key = (url, kind, sid, "version", headers.get("If-Match"))
                context = self.form_contexts.get(request_key)
                if context and "If-Match" in headers:
                    headers["If-Match"] = '"%d"' % context["version"]
                if context is None and headers.get("If-Match"):
                    context = self.form_contexts.get(version_key)
                if context is None:
                    query = {"form_type": kind}
                    if sid:
                        query["suggestion_id"] = sid
                    response = self.get(str(url).removesuffix("/messages") + "/state", params=query)
                    if response.status_code == 409:
                        return response
                    if response.status_code == 200:
                        context = response.json()["form_context"]
                if context:
                    self.form_contexts[request_key] = context
                    if headers.get("If-Match"):
                        self.form_contexts[version_key] = context
                    headers["X-Task-Form"] = context["token"]
            kwargs["headers"] = headers
        return super().post(url, **kwargs)
