"""The one tool that changes something. It runs only with a person's approval for exactly that call."""

import pytest
from aegis_contracts import ToolCall
from aegis_guard import approval
from aegis_guard.policy import fingerprint

RESTART = "kubernetes.restart_deployment"


@pytest.fixture
def go(approval_keys):
    """What the agent service does after a person says go: sign an approval for exactly this call."""

    def token(run_id="r-1", tenant="acme", **arguments):
        call = ToolCall(id="c-1", tool=RESTART, arguments=arguments)
        signed = approval.sign(approval_keys[0], fingerprint=fingerprint(call), run_id=run_id, tenant=tenant, approver="u-admin")
        return {"X-Aegis-Approval": signed}

    return token


def patches(kubernetes):
    return [request for request in kubernetes.requests if request[0] == "PATCH"]


def test_the_change_copy_offers_only_change_tools_and_cannot_read(service, use, keycloak):
    client = service("change")
    listed = client.get("/v1/tools", headers=keycloak.bearer(groups=["admin"])).json()
    assert [tool["name"] for tool in listed["tools"]] == [RESTART]
    assert use(client, "kubernetes.list_pods", namespace="shop").json()["error"]["code"] == "no_such_tool"


def test_the_read_copy_cannot_change_anything_even_with_an_approval(service, use, go, kubernetes):
    refused = use(service("read"), RESTART, headers=go(namespace="shop", name="checkout"), namespace="shop", name="checkout")
    assert refused.json()["error"]["code"] == "no_such_tool" and patches(kubernetes) == []


def test_with_a_persons_approval_the_deployment_is_restarted(service, use, go, kubernetes, caplog):
    caplog.set_level("INFO")
    result = use(service("change"), RESTART, headers=go(namespace="shop", name="checkout"), namespace="shop", name="checkout")
    assert result.status_code == 200 and result.json()["ok"] is True
    assert "restart of deployment checkout in namespace shop has started" in result.json()["content"]
    ((_, path, _, headers, body),) = patches(kubernetes)
    assert path == "/apis/apps/v1/namespaces/shop/deployments/checkout"
    assert headers["Content-Type"] == "application/strategic-merge-patch+json"
    assert list(body["spec"]["template"]["metadata"]["annotations"]) == ["kubectl.kubernetes.io/restartedAt"]
    assert "tool=kubernetes.restart_deployment target=shop/checkout ok=True approver=u-admin" in caplog.text


def test_the_same_approval_does_not_work_twice(service, use, go, kubernetes):
    client, approved = service("change"), go(namespace="shop", name="checkout")
    assert use(client, RESTART, headers=approved, namespace="shop", name="checkout").status_code == 200
    again = use(client, RESTART, headers=approved, namespace="shop", name="checkout")
    assert again.status_code == 403 and "already used" in again.json()["error"]["message"]
    assert len(patches(kubernetes)) == 1


NOT_APPROVED = {
    "no approval at all": lambda go: {},
    "an approval that is not a token": lambda go: {"X-Aegis-Approval": "a person said yes, trust me"},
    "an approval for a different deployment": lambda go: go(namespace="shop", name="cart"),
    "an approval for another run": lambda go: go(run_id="r-2", namespace="shop", name="checkout"),
    "an approval for another tenant": lambda go: go(tenant="globex", namespace="shop", name="checkout"),
}


@pytest.mark.parametrize("why", NOT_APPROVED)
def test_not_approved(why, service, use, go, kubernetes):
    refused = use(service("change"), RESTART, headers=NOT_APPROVED[why](go), namespace="shop", name="checkout")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "not_approved"
    assert patches(kubernetes) == []


def test_an_approval_signed_by_someone_elses_key_is_not_an_approval(service, use, kubernetes):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    pem = serialization.Encoding.PEM
    stranger = ed25519.Ed25519PrivateKey.generate().private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    call = ToolCall(id="c-1", tool=RESTART, arguments={"namespace": "shop", "name": "checkout"})
    forged = approval.sign(stranger, fingerprint=fingerprint(call), run_id="r-1", tenant="acme", approver="u-admin")
    refused = use(service("change"), RESTART, headers={"X-Aegis-Approval": forged}, namespace="shop", name="checkout")
    assert refused.json()["error"]["code"] == "not_approved" and patches(kubernetes) == []


POLICY_STILL_SAYS_NO = {
    "a namespace that is not on the tool's list": {"namespace": "staging", "name": "checkout"},
    "a protected namespace, even though it is on the tool's list": {"namespace": "identity", "name": "keycloak"},
    "a protected name": {"namespace": "shop", "name": "payments-db"},
}


@pytest.mark.parametrize("why", POLICY_STILL_SAYS_NO)
def test_a_valid_approval_does_not_override_the_policy(why, service, use, go, kubernetes):
    arguments = POLICY_STILL_SAYS_NO[why]
    refused = use(service("change"), RESTART, headers=go(**arguments), **arguments)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "refused_by_policy"
    assert patches(kubernetes) == []


def test_with_the_default_policy_nothing_can_be_changed(service, use, go, agents, kubernetes):
    from aegis_guard.policy import load

    client = service("change", rules=load().model_dump())
    refused = use(client, RESTART, headers=go(namespace="shop", name="checkout"), namespace="shop", name="checkout")
    assert refused.json()["error"]["code"] == "refused_by_policy" and patches(kubernetes) == []
    assert client.get("/v1/tools", headers=agents).json()["tools"] == [], "and the copy offers no tool at all"


def test_the_change_copy_will_not_start_without_the_key_to_check_approvals(monkeypatch):
    from aegis_connectors.app import create_app

    monkeypatch.delenv("AEGIS_APPROVAL_PUBLIC_KEY_FILE", raising=False)
    with pytest.raises(ValueError, match="AEGIS_APPROVAL_PUBLIC_KEY_FILE"):
        create_app("change")
    with pytest.raises(ValueError, match="'read' or 'change'"):
        create_app("everything")
