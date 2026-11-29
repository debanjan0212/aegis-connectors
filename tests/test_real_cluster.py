"""The same tools against a real Kubernetes. Skipped unless AEGIS_E2E_K8S_API names one.

CI makes a kind cluster with a namespace `aegis-e2e` holding one deployment, `hello`, and points this at
`kubectl proxy`. To run it yourself, see "Try it against a real cluster" in the README.
"""

import os
import time

import pytest
from aegis_contracts import ToolCall
from aegis_contracts.identity import Door
from aegis_guard import approval
from aegis_guard.policy import Policy, fingerprint
from fastapi.testclient import TestClient

from aegis_connectors.app import create_app
from aegis_connectors.kubernetes import Cluster

API = os.environ.get("AEGIS_E2E_K8S_API", "")
pytestmark = pytest.mark.skipif(not API, reason="needs a real cluster: set AEGIS_E2E_K8S_API")
NAMESPACE, RESTART = "aegis-e2e", "kubernetes.restart_deployment"
RULES = Policy.model_validate(
    {
        "tools": {
            "kubernetes.list_pods": {"enabled": True},
            "kubernetes.pod_logs": {"enabled": True},
            "kubernetes.list_events": {"enabled": True},
            "kubernetes.list_deployments": {"enabled": True},
            "argocd.list_applications": {"enabled": True},
            RESTART: {"enabled": True, "risk": "medium", "allow": {"namespace": [NAMESPACE]}},
        },
        "protected": ["kube-system"],
    }
)


def tool(client, which, /, headers=None, **arguments):
    # `which` is positional-only because a tool's own arguments may be called `name`.
    body = {"call": {"id": "c-1", "tool": which, "arguments": arguments}, "run_id": "r-e2e"}
    return client.post(f"/v1/tools/{which}", json=body, headers=headers or {})


def start(mode, public_key):
    # No identity provider here, so the door answers this machine only: the same as running it on a laptop.
    return TestClient(create_app(mode, Cluster(API), RULES, Door(), public_key), client=("127.0.0.1", 50000))


def hello_pods(client):
    lines = tool(client, "kubernetes.list_pods", namespace=NAMESPACE).json()["content"].splitlines()
    return [line for line in lines if line.startswith("hello-")]


def test_reading_a_real_cluster(approval_keys):
    with start("read", approval_keys[1]) as client:
        pods = hello_pods(client)
        assert len(pods) == 1 and "Running" in pods[0] and "ready 1/1" in pods[0], pods
        assert tool(client, "kubernetes.list_deployments", namespace=NAMESPACE).json()["content"].startswith("hello  ready 1/1")
        events = tool(client, "kubernetes.list_events", namespace=NAMESPACE).json()
        assert events["ok"] and "Deployment/hello" in events["content"]
        log = tool(client, "kubernetes.pod_logs", namespace=NAMESPACE, pod=pods[0].split()[0]).json()
        assert log["ok"] is True
        assert tool(client, "kubernetes.list_pods", namespace="no-such-namespace").json()["content"].startswith("no pods")
        argo = tool(client, "argocd.list_applications").json()
        assert argo["ok"] is False and "404" in argo["content"], "this cluster has no Argo CD, and the tool says so plainly"
        refused = tool(client, "kubernetes.pod_logs", namespace="../../api/v1/namespaces/kube-system", pod="x")
        assert refused.status_code == 400


def test_restarting_a_real_deployment_needs_an_approval_and_then_really_restarts_it(approval_keys):
    private, public = approval_keys
    arguments = {"namespace": NAMESPACE, "name": "hello"}
    with start("read", public) as reader, start("change", public) as changer:
        before = hello_pods(reader)[0].split()[0]
        assert tool(changer, RESTART, **arguments).json()["error"]["code"] == "not_approved"
        assert hello_pods(reader)[0].split()[0] == before, "nothing happened without an approval"

        call = ToolCall(id="c-1", tool=RESTART, arguments=arguments)
        go = approval.sign(private, fingerprint=fingerprint(call), run_id="r-e2e", tenant="default", approver="e2e")
        done = tool(changer, RESTART, headers={"X-Aegis-Approval": go}, **arguments)
        assert done.status_code == 200 and done.json()["ok"] is True, done.text

        stamped = Cluster(API).get(f"/apis/apps/v1/namespaces/{NAMESPACE}/deployments/hello")
        assert "kubectl.kubernetes.io/restartedAt" in stamped["spec"]["template"]["metadata"]["annotations"]
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            names = [line.split()[0] for line in hello_pods(reader)]
            if names and before not in names and len(names) == 1:
                break
            time.sleep(2)
        else:
            pytest.fail(f"the old pod {before} was never replaced: {hello_pods(reader)}")

        assert tool(changer, RESTART, headers={"X-Aegis-Approval": go}, **arguments).status_code == 403, (
            "one approval, one restart"
        )
        elsewhere = {"namespace": "kube-system", "name": "coredns"}
        call = ToolCall(id="c-1", tool=RESTART, arguments=elsewhere)
        go = approval.sign(private, fingerprint=fingerprint(call), run_id="r-e2e", tenant="default", approver="e2e")
        refused = tool(changer, RESTART, headers={"X-Aegis-Approval": go}, **elsewhere)
        assert refused.json()["error"]["code"] == "refused_by_policy", "an approval never reaches a protected namespace"
