"""The tool service. The agent service asks it to run a tool; it checks everything again before it does.

  GET  /v1/tools          the tools this copy offers and the policy has switched on
  POST /v1/tools/{name}   run one tool                                        (the agent service only)

It runs in one of two modes, as two separate copies with separate Kubernetes accounts:
  read     only tools that read. Its account can read and nothing else.
  change   only tools that change something. Every call must carry a person's approval token for exactly that call.

Whatever a tool returns is cleaned before it leaves: secrets are dropped, and lines that read like an order to the
model are set aside (shown to people, kept from the model).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Literal

from aegis_contracts import Caller, ToolCall, ToolResult
from aegis_contracts.identity import Door, NotAllowed
from aegis_guard import approval, injection, policy
from aegis_guard.redact import redact_text
from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from .kubernetes import TOOLS, BadArguments, Cluster, ClusterSaidNo

log = logging.getLogger("connectors")
MAX_REQUEST_BYTES = 64_000
MAX_RESULT_CHARACTERS = 20_000
Mode = Literal["read", "change"]


class Asked(BaseModel):
    call: ToolCall
    run_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str, checks: list | None = None) -> None:
        self.status, self.code, self.message, self.checks = status, code, message, checks or []


def create_app(
    mode: Mode | None = None,
    cluster: Cluster | None = None,
    rules: policy.Policy | None = None,
    door: Door | None = None,
    approval_public_key: str | None = None,
) -> FastAPI:
    mode = mode or os.environ.get("CONNECTORS_MODE", "read")  # type: ignore[assignment]
    if mode not in ("read", "change"):
        raise ValueError("CONNECTORS_MODE must be 'read' or 'change'")
    door = door or Door.from_environment()
    rules = rules or policy.load(os.environ.get("AEGIS_POLICY"))
    cluster = cluster or Cluster()
    offered = {name: registered for name, registered in TOOLS.items() if registered.tool.effect == mode}
    used = approval.UsedOnce()
    if mode == "change" and approval_public_key is None:
        key_file = os.environ.get("AEGIS_APPROVAL_PUBLIC_KEY_FILE", "")
        if not key_file or not Path(key_file).is_file():
            raise ValueError("change mode needs AEGIS_APPROVAL_PUBLIC_KEY_FILE: without it no approval could be checked")
        approval_public_key = Path(key_file).read_text()

    app = FastAPI(title=f"aegis-connectors ({mode})", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(Refused)
    async def refused(_: Request, why: Refused) -> JSONResponse:
        body = {"error": {"code": why.code, "message": why.message, "checks": why.checks}}
        return JSONResponse(body, status_code=why.status)

    def caller_of(request: Request) -> Caller:
        try:
            return door.caller(request.headers.get("authorization"), request.client.host if request.client else None)
        except NotAllowed as why:
            log.warning("refused a caller: %s", why)
            raise Refused(401, "not_signed_in", "a valid sign-in token is required") from why

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "mode": mode}

    @app.get("/v1/tools")
    def tools(_: Caller = Depends(caller_of)) -> dict:  # noqa: B008 - FastAPI's way
        on = [r.tool for name, r in offered.items() if name in rules.tools and rules.tools[name].enabled]
        return {"mode": mode, "tools": [tool.model_dump(mode="json") for tool in on]}

    def run(name: str, asked: Asked, tenant: str, token: str | None) -> ToolResult:
        started = time.monotonic()
        registered = offered.get(name)
        if registered is None:
            raise Refused(404, "no_such_tool", f"this copy runs in {mode} mode and has no tool called that")
        if asked.call.tool != name:
            raise Refused(400, "bad_request", "the call names a different tool from the address")
        # The agent service already asked the guard. Ask again here: this is the last moment before something happens.
        answer = policy.verdict(rules, registered.tool, asked.call)
        if answer.outcome == "refuse":
            failed = [check.model_dump() for check in answer.checks if not check.ok]
            raise Refused(403, "refused_by_policy", "the policy does not allow this call", failed)
        approver = ""
        if registered.tool.effect == "change":
            try:
                granted = approval.verify(
                    approval_public_key or "", token or "", fingerprint=answer.fingerprint, run_id=asked.run_id, tenant=tenant
                )
                used.use(granted)
            except approval.NotApproved as why:
                raise Refused(403, "not_approved", str(why)) from why
            approver = granted.approver
        try:
            text, ok = registered.run(cluster, asked.call.arguments), True
        except BadArguments as why:
            raise Refused(400, "bad_arguments", str(why)) from why
        except ClusterSaidNo as why:
            text, ok = str(why), False
        clean, quarantined = injection.quarantine(redact_text(text).splitlines())
        content = "\n".join(clean)[:MAX_RESULT_CHARACTERS]
        if quarantined:
            content += f"\n[{len(quarantined)} line(s) were set aside because they read like instructions, not data]"
        took = int((time.monotonic() - started) * 1000)
        target = "/".join(
            str(asked.call.arguments.get(key, "")) for key in ("namespace", "name", "pod") if asked.call.arguments.get(key)
        )
        log.info(
            "tenant=%s run=%s tool=%s target=%s ok=%s approver=%s ms=%s",
            tenant,
            asked.run_id,
            name,
            target,
            ok,
            approver or "-",
            took,
        )
        return ToolResult(call_id=asked.call.id, ok=ok, content=content, quarantined=quarantined[:20])

    @app.post("/v1/tools/{name}")
    async def call_tool(name: str, request: Request, caller: Caller = Depends(caller_of)) -> dict:  # noqa: B008
        if caller.role != "service":
            raise Refused(403, "services_only", "only the agent service runs tools")
        try:
            tenant = door.tenant(caller, request.headers.get("x-aegis-tenant"))
        except NotAllowed as why:
            raise Refused(400, "bad_tenant", str(why)) from why
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > MAX_REQUEST_BYTES:
                raise Refused(413, "request_too_large", f"a request may be at most {MAX_REQUEST_BYTES} bytes")
        try:
            asked = Asked.model_validate(json.loads(raw))
        except (ValueError, ValidationError) as why:
            raise Refused(400, "bad_request", 'the body must be {"call": a tool call, "run_id": the run}') from why
        if not re.match(r"^[a-z0-9_.]{1,80}$", name):
            raise Refused(404, "no_such_tool", "no tool called that")
        result = await run_in_threadpool(run, name, asked, tenant, request.headers.get("x-aegis-approval"))
        return result.model_dump(mode="json")

    return app
