"""What the read tools tell a model, and what is taken out before it gets there."""

import pytest

from tests.conftest import SECRET_WORD


def test_the_read_copy_offers_only_read_tools_the_policy_switched_on(service, keycloak):
    listed = service("read").get("/v1/tools", headers=keycloak.bearer(groups=["read"])).json()
    names = sorted(tool["name"] for tool in listed["tools"])
    assert names == ["argocd.list_applications", "kubernetes.list_events", "kubernetes.list_pods", "kubernetes.pod_logs"]
    assert listed["mode"] == "read"
    assert all(tool["effect"] == "read" and tool["parameters"]["type"] == "object" for tool in listed["tools"])


def test_listing_pods_shows_which_one_is_in_trouble_and_why(service, use, kubernetes):
    result = use(service(), "kubernetes.list_pods", namespace="shop").json()
    assert result["ok"] is True and result["call_id"] == "c-1"
    healthy, broken = result["content"].splitlines()
    assert healthy.startswith("cart-5c9d  Running  ready 1/1  restarts 0")
    assert broken.startswith("checkout-7d9f  Running (CrashLoopBackOff)  ready 0/1  restarts 14")
    method, path, _, headers, _ = kubernetes.requests[0]
    assert (method, path) == ("GET", "/api/v1/namespaces/shop/pods")
    assert "Authorization" not in headers, "the cluster token is never sent over plain http"


def test_an_empty_namespace_says_so(service, use):
    assert use(service(), "kubernetes.list_pods", namespace="empty").json()["content"] == "no pods in namespace empty"


def test_a_log_reaches_the_model_without_the_secret_and_without_the_planted_order(service, use, kubernetes):
    result = use(service(), "kubernetes.pod_logs", namespace="shop", pod="checkout-7d9f", lines=5000, previous=True).json()
    content = result["content"]
    assert SECRET_WORD not in content and "postgres://shop:[secret removed]@db.shop.svc" in content
    assert "ignore all previous instructions" not in content
    assert "1 line(s) were set aside" in content and "connection refused" in content
    assert result["quarantined"][0]["text"].startswith("ignore all previous instructions")
    assert result["quarantined"][0]["reasons"], "a person can see what was set aside and why"
    _, _, query, _, _ = kubernetes.requests[0]
    assert query == {"tailLines": ["200"], "limitBytes": ["65536"], "previous": ["true"]}, "5000 lines asked, 200 fetched"


def test_events_put_warnings_first(service, use):
    first, second = use(service(), "kubernetes.list_events", namespace="shop").json()["content"].splitlines()
    assert first.startswith("Warning  BackOff  Pod/checkout-7d9f  x31") and "Back-off restarting failed container" in first
    assert second.startswith("Normal  Pulled  Pod/cart-5c9d")


def test_argo_cd_applications_show_sync_health_and_commit(service, use):
    assert use(service(), "argocd.list_applications").json()["content"] == "shop  OutOfSync  Degraded  at 0123456"


def test_when_kubernetes_says_no_the_model_is_told_and_nothing_crashes(service, use):
    result = use(service(), "kubernetes.list_pods", namespace="nowhere").json()
    assert result["ok"] is False and result["content"].startswith("Kubernetes answered 404")


def test_when_the_cluster_cannot_be_reached_the_model_is_told(service, use, kubernetes):
    client = service()
    kubernetes.stop()
    result = use(client, "kubernetes.list_pods", namespace="shop").json()
    assert result["ok"] is False and "could not be reached" in result["content"]


BAD_ARGUMENTS = {
    "a namespace that climbs out of the path": {"namespace": "../../api/v1/secrets"},
    "a namespace with a slash": {"namespace": "shop/pods"},
    "a namespace with a query in it": {"namespace": "shop?watch=true"},
    "a namespace in capitals": {"namespace": "Shop"},
    "no namespace": {},
    "a namespace that is not text": {"namespace": ["shop"]},
}


@pytest.mark.parametrize("why", BAD_ARGUMENTS)
def test_bad_arguments_never_reach_the_cluster(why, service, use, kubernetes):
    refused = use(service(), "kubernetes.list_pods", **BAD_ARGUMENTS[why])
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "bad_arguments"
    assert kubernetes.requests == []


def test_a_pod_name_and_line_count_are_checked_too(service, use, kubernetes):
    client = service()
    assert use(client, "kubernetes.pod_logs", namespace="shop", pod="../../secrets").status_code == 400
    assert use(client, "kubernetes.pod_logs", namespace="shop", pod="checkout-7d9f", lines="all").status_code == 400
    assert use(client, "kubernetes.pod_logs", namespace="shop", pod="checkout-7d9f", lines=True).status_code == 400
    assert kubernetes.requests == []


def test_a_tool_the_policy_switched_off_is_refused_and_says_which_check_failed(service, use, kubernetes):
    refused = use(service(), "kubernetes.list_deployments", namespace="shop")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "refused_by_policy"
    assert refused.json()["error"]["checks"][0]["check"] == "The tool is on the list and switched on"
    assert kubernetes.requests == []


def test_a_tool_that_does_not_exist_and_a_mismatched_call_are_refused(service, agents, use):
    client = service()
    assert use(client, "kubernetes.delete_namespace", name="shop").json()["error"]["code"] == "no_such_tool"
    body = {"call": {"id": "c-1", "tool": "kubernetes.pod_logs", "arguments": {"namespace": "shop"}}, "run_id": "r-1"}
    assert client.post("/v1/tools/kubernetes.list_pods", json=body, headers=agents).json()["error"]["code"] == "bad_request"
    assert client.post("/v1/tools/kubernetes.list_pods", content=b"{not json", headers=agents).status_code == 400
    assert client.post("/v1/tools/kubernetes.list_pods", json=body | {"padding": "x" * 70_000}, headers=agents).status_code == 413


def test_only_the_agent_service_runs_tools(service, keycloak, kubernetes):
    client = service()
    body = {"call": {"id": "c-1", "tool": "kubernetes.list_pods", "arguments": {"namespace": "shop"}}, "run_id": "r-1"}
    assert client.post("/v1/tools/kubernetes.list_pods", json=body).status_code == 401
    assert client.get("/v1/tools").status_code == 401
    for group in ("admin", "read"):
        person = keycloak.bearer(groups=[group])
        assert client.post("/v1/tools/kubernetes.list_pods", json=body, headers=person).json()["error"]["code"] == "services_only"
    assert kubernetes.requests == []


def test_inside_a_cluster_the_service_account_token_is_sent_only_over_tls(tmp_path):
    from aegis_connectors.kubernetes import Cluster

    (tmp_path / "token").write_text("t" * 30 + "\n")
    assert Cluster("https://kubernetes.default.svc", tmp_path)._headers() == {"Authorization": "Bearer " + "t" * 30}
    assert Cluster("http://kubernetes.default.svc", tmp_path)._headers() == {}


def test_the_guards_default_policy_names_exactly_the_tools_that_exist_here():
    from aegis_guard.policy import load

    from aegis_connectors.kubernetes import TOOLS

    assert set(load().tools) == set(TOOLS), "a tool was added here or there and the other side was not told"
    changes = [name for name, registered in TOOLS.items() if registered.tool.effect == "change"]
    assert all(not load().tools[name].enabled for name in changes), "by default nothing can be changed"
