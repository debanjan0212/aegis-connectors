"""Tools for one Kubernetes cluster (and the Argo CD running on it).

Each tool is a plain function: it takes checked arguments, asks the Kubernetes API one question, and returns a few
lines of text a model can read. No tool here can read a Secret, run a command in a pod, or delete anything.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2 as httpx
from aegis_contracts import Tool

IN_CLUSTER = "https://kubernetes.default.svc"
SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
# A Kubernetes name: lower-case letters, digits, '-' and '.'. No '/', so an argument can never turn into a path.
NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")


class BadArguments(Exception):
    """The arguments are missing or are not what the tool takes. Nothing was sent to the cluster."""


class ClusterSaidNo(Exception):
    """Kubernetes answered with an error, or could not be reached."""


class Cluster:
    """One Kubernetes API. Inside a cluster it uses the pod's own service account. On a laptop, `kubectl proxy`."""

    def __init__(self, address: str = "", service_account: Path = SERVICE_ACCOUNT) -> None:
        self.address = (address or os.environ.get("K8S_API") or IN_CLUSTER).rstrip("/")
        self.token_file = service_account / "token"
        ca = service_account / "ca.crt"
        self.http = httpx.Client(timeout=10, follow_redirects=False, verify=str(ca) if ca.is_file() else True)

    def _headers(self) -> dict[str, str]:
        # The token is read every time because Kubernetes replaces it about once an hour. It only ever travels over TLS.
        if self.address.startswith("https://") and self.token_file.is_file():
            return {"Authorization": f"Bearer {self.token_file.read_text().strip()}"}
        return {}

    def _send(self, method: str, path: str, **more: Any) -> httpx.Response:
        try:
            answer = self.http.request(method, self.address + path, headers=self._headers() | more.pop("headers", {}), **more)
        except httpx.HTTPError as err:
            raise ClusterSaidNo(f"the cluster could not be reached ({type(err).__name__})") from err
        if answer.status_code >= 300:
            try:
                reason = str(answer.json().get("message", ""))[:300]
            except ValueError:
                reason = ""
            raise ClusterSaidNo(f"Kubernetes answered {answer.status_code}: {reason or 'no reason given'}")
        return answer

    def get(self, path: str, **params: Any) -> dict:
        return self._send("GET", path, params=params).json()

    def text(self, path: str, **params: Any) -> str:
        return self._send("GET", path, params=params).text

    def patch(self, path: str, body: dict) -> dict:
        kind = {"Content-Type": "application/strategic-merge-patch+json"}
        return self._send("PATCH", path, json=body, headers=kind).json()


def _name(arguments: dict, key: str) -> str:
    value = arguments.get(key)
    if not isinstance(value, str) or not NAME.match(value):
        raise BadArguments(f"'{key}' must be a Kubernetes name: lower-case letters, digits, '-' or '.'")
    return value


def _age(stamp: str | None) -> str:
    if not stamp:
        return "?"
    seconds = int((datetime.now(UTC) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds())
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{max(seconds, 0)}s"


def list_pods(cluster: Cluster, arguments: dict) -> str:
    namespace = _name(arguments, "namespace")
    pods = cluster.get(f"/api/v1/namespaces/{namespace}/pods", limit=200).get("items", [])
    lines = []
    for pod in pods:
        states = pod.get("status", {}).get("containerStatuses", [])
        ready = sum(1 for state in states if state.get("ready"))
        restarts = sum(state.get("restartCount", 0) for state in states)
        waiting = [state["state"]["waiting"].get("reason", "") for state in states if "waiting" in state.get("state", {})]
        why = f" ({', '.join(filter(None, waiting))})" if any(waiting) else ""
        phase = pod.get("status", {}).get("phase", "Unknown")
        name, started = pod["metadata"]["name"], pod["metadata"].get("creationTimestamp")
        lines.append(f"{name}  {phase}{why}  ready {ready}/{len(states)}  restarts {restarts}  age {_age(started)}")
    return "\n".join(lines) or f"no pods in namespace {namespace}"


def pod_logs(cluster: Cluster, arguments: dict) -> str:
    namespace, pod = _name(arguments, "namespace"), _name(arguments, "pod")
    lines = arguments.get("lines", 100)
    if isinstance(lines, bool) or not isinstance(lines, int):
        raise BadArguments("'lines' must be a whole number")
    params: dict[str, Any] = {"tailLines": max(1, min(lines, 200)), "limitBytes": 65536}
    if arguments.get("container"):
        params["container"] = _name(arguments, "container")
    if arguments.get("previous") is True:
        params["previous"] = "true"  # the container that crashed, not the one that replaced it
    return cluster.text(f"/api/v1/namespaces/{namespace}/pods/{pod}/log", **params) or "the log is empty"


def list_events(cluster: Cluster, arguments: dict) -> str:
    namespace = _name(arguments, "namespace")
    events = cluster.get(f"/api/v1/namespaces/{namespace}/events", limit=300).get("items", [])
    events.sort(key=lambda event: event.get("lastTimestamp") or event.get("eventTime") or "", reverse=True)
    events.sort(key=lambda event: event.get("type") != "Warning")  # warnings first, newest first within each kind
    lines = []
    for event in events[:50]:
        about = event.get("involvedObject", {})
        seen = _age(event.get("lastTimestamp") or event.get("eventTime"))
        lines.append(
            f"{event.get('type', '?')}  {event.get('reason', '?')}  {about.get('kind', '?')}/{about.get('name', '?')}"
            f"  x{event.get('count', 1)}  {seen} ago: {event.get('message', '')}"
        )
    return "\n".join(lines) or f"no events in namespace {namespace}"


def list_deployments(cluster: Cluster, arguments: dict) -> str:
    namespace = _name(arguments, "namespace")
    deployments = cluster.get(f"/apis/apps/v1/namespaces/{namespace}/deployments", limit=200).get("items", [])
    lines = []
    for deployment in deployments:
        images = [c.get("image", "?") for c in deployment["spec"]["template"]["spec"].get("containers", [])]
        ready, wanted = deployment.get("status", {}).get("readyReplicas", 0), deployment["spec"].get("replicas", 1)
        lines.append(f"{deployment['metadata']['name']}  ready {ready}/{wanted}  images {', '.join(images)}")
    return "\n".join(lines) or f"no deployments in namespace {namespace}"


def list_applications(cluster: Cluster, arguments: dict) -> str:
    namespace = os.environ.get("ARGOCD_NAMESPACE", "argocd")
    apps = cluster.get(f"/apis/argoproj.io/v1alpha1/namespaces/{namespace}/applications", limit=200).get("items", [])
    lines = []
    for app in apps:
        status = app.get("status", {})
        sync, health = status.get("sync", {}), status.get("health", {})
        revision = str(sync.get("revision", ""))[:7] or "?"
        lines.append(
            f"{app['metadata']['name']}  {sync.get('status', 'Unknown')}  {health.get('status', 'Unknown')}  at {revision}"
        )
    return "\n".join(lines) or "Argo CD has no applications"


def restart_deployment(cluster: Cluster, arguments: dict) -> str:
    namespace, name = _name(arguments, "namespace"), _name(arguments, "name")
    # The same thing `kubectl rollout restart` does: a new timestamp on the pod template, so pods are replaced one by one.
    stamp = {"kubectl.kubernetes.io/restartedAt": datetime.now(UTC).isoformat(timespec="seconds")}
    cluster.patch(
        f"/apis/apps/v1/namespaces/{namespace}/deployments/{name}",
        {"spec": {"template": {"metadata": {"annotations": stamp}}}},
    )
    return f"restart of deployment {name} in namespace {namespace} has started. Its pods are being replaced one by one."


@dataclass(frozen=True)
class Registered:
    tool: Tool
    run: Callable[[Cluster, dict], str]


def _takes(required: list[str], **properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


_NAMESPACE = {"type": "string", "description": "The Kubernetes namespace"}
TOOLS: dict[str, Registered] = {
    registered.tool.name: registered
    for registered in [
        Registered(
            Tool(
                name="kubernetes.list_pods",
                effect="read",
                description="List the pods in a namespace: phase, why a container is waiting, restarts and age.",
                parameters=_takes(["namespace"], namespace=_NAMESPACE),
            ),
            list_pods,
        ),
        Registered(
            Tool(
                name="kubernetes.pod_logs",
                effect="read",
                description="The last lines of a pod's log. Set previous to true to read the container that crashed.",
                parameters=_takes(
                    ["namespace", "pod"],
                    namespace=_NAMESPACE,
                    pod={"type": "string", "description": "The pod's name"},
                    container={"type": "string", "description": "Only needed when the pod has several containers"},
                    lines={"type": "integer", "description": "How many lines, 200 at most. Default 100"},
                    previous={"type": "boolean", "description": "Read the previous, crashed container"},
                ),
            ),
            pod_logs,
        ),
        Registered(
            Tool(
                name="kubernetes.list_events",
                effect="read",
                description="Recent events in a namespace, warnings first. Shows failed pulls, failed probes, evictions.",
                parameters=_takes(["namespace"], namespace=_NAMESPACE),
            ),
            list_events,
        ),
        Registered(
            Tool(
                name="kubernetes.list_deployments",
                effect="read",
                description="List the deployments in a namespace: ready and wanted replicas, and the images they run.",
                parameters=_takes(["namespace"], namespace=_NAMESPACE),
            ),
            list_deployments,
        ),
        Registered(
            Tool(
                name="argocd.list_applications",
                effect="read",
                description="List Argo CD applications: in sync or not, healthy or not, and the commit they are at.",
                parameters=_takes([]),
            ),
            list_applications,
        ),
        Registered(
            Tool(
                name="kubernetes.restart_deployment",
                effect="change",
                description="Restart a deployment by replacing its pods one by one. Needs a person's approval.",
                parameters=_takes(
                    ["namespace", "name"], namespace=_NAMESPACE, name={"type": "string", "description": "The deployment's name"}
                ),
            ),
            restart_deployment,
        ),
    ]
}
