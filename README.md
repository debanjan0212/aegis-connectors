# aegis-connectors

The hands and eyes of the agents. A model cannot touch a cluster. It asks for a tool, and this service runs it,
after checking everything again.

| Tool | What it does | Kind |
|---|---|---|
| `kubernetes.list_pods` | Pods in a namespace: phase, why a container is waiting, restarts, age | read |
| `kubernetes.pod_logs` | The last lines of a pod's log (200 at most), also of the container that crashed | read |
| `kubernetes.list_events` | Recent events in a namespace, warnings first | read |
| `kubernetes.list_deployments` | Deployments: ready and wanted replicas, images | read |
| `argocd.list_applications` | Argo CD applications: in sync, healthy, at which commit | read |
| `kubernetes.restart_deployment` | Replace a deployment's pods one by one | **change** |

No tool reads a Secret, runs a command in a pod, or deletes anything.

Part of the Aegis family: [aegis-contracts](https://github.com/debanjan0212/aegis-contracts) (the shapes) ·
[aegis-guard](https://github.com/debanjan0212/aegis-guard) (the policy and the approvals) ·
[aegis-deploy](https://github.com/debanjan0212/aegis-deploy).

## How a call is guarded

1. **Two copies, two accounts.** The service runs as a `read` copy and a `change` copy. The read copy does not even
   contain the change tool, and its Kubernetes account can only read. Only the change copy's account can patch a deployment.
2. **The policy is checked again here**, at the last moment before anything happens. A tool that is switched off, a
   namespace not on its list, or a protected name is refused, whatever the caller says.
3. **A change needs a person's approval token** for exactly that call: same tool, same arguments, same run, same tenant,
   used once, within five minutes. This service holds only the public key, so it can check a token and never make one.
4. **Arguments are checked before they go anywhere.** A namespace or a name must be a Kubernetes name, so it can never
   turn into a path such as `../../secrets`.
5. **What comes back is cleaned.** Secrets are dropped. Lines that read like an order to the model are set aside: people
   see them, the model does not.

## Try it on your laptop (reading only)

Costs nothing. It reads whatever cluster your `kubectl` points at, with your own rights.

### Before you start

- Python 3.11 or newer.
- `kubectl` pointing at a cluster. The kind cluster from [aegis-infra](https://github.com/debanjan0212/aegis-infra) is fine.

### Do it

```bash
python3 -m venv .venv && . .venv/bin/activate
make install          # exact versions, checked against their checksums
kubectl proxy &       # the cluster's API on http://127.0.0.1:8001
make run              # the read tools on http://localhost:8082, answering this machine only
```

### After

```bash
curl -s localhost:8082/v1/tools                       # the read tools the default policy switches on
curl -s localhost:8082/v1/tools/kubernetes.list_pods -H 'content-type: application/json' \
  -d '{"call":{"id":"c-1","tool":"kubernetes.list_pods","arguments":{"namespace":"kube-system"}},"run_id":"r-1"}'
```

- The answer is `{"ok": true, "content": "..."}` with one line per pod.
- Ask for the namespace `../../secrets` and you get `bad_arguments`. Nothing was sent to the cluster.
- Ask for `kubernetes.restart_deployment` and you get `no_such_tool`: this copy cannot change anything.

## Try it against a real cluster, change included

This restarts one deployment that the test itself creates. Use a throwaway cluster.

### Before you start

- A kind cluster you can lose, and `kubectl proxy` running as above.

### Do it

```bash
kubectl create namespace aegis-e2e
kubectl --namespace aegis-e2e create deployment hello --image=registry.k8s.io/pause:3.10
kubectl --namespace aegis-e2e rollout status deployment/hello
make e2e
```

### After

- Two tests pass. The second one is refused without an approval, restarts `hello` with one, waits until Kubernetes has
  replaced the pod, and is refused when it uses the same approval again.
- `kubectl delete namespace aegis-e2e` cleans up.

## Run it for the agents (on a cluster)

### Before you start

- An identity provider (Keycloak from aegis-deploy) and a client for the agent service.
- A policy file. Start from the default in aegis-guard and check yours with `aegis-guard validate`.
- For the change copy: the **public** half of the approval key pair (see aegis-guard's README), and a Kubernetes
  account allowed to `patch` deployments only in the namespaces your policy lists.
- For the read copy: a Kubernetes account allowed to `get` and `list` pods, pods/log, events, deployments and
  Argo CD applications. Not Secrets.

### Do it

Run two copies with `python -m aegis_connectors`:

| Setting | Meaning | Default |
|---|---|---|
| `CONNECTORS_MODE` | `read` or `change` | `read` |
| `AEGIS_POLICY` | Path to the policy file | aegis-guard's default: reading on, every change off |
| `AEGIS_APPROVAL_PUBLIC_KEY_FILE` | The public key that checks approvals. The change copy will not start without it | none |
| `AEGIS_ISSUER`, `AEGIS_AUDIENCE`, `AEGIS_SERVICES` | Sign-in, the same in every Aegis service | empty issuer: this machine only |
| `AEGIS_JWKS_URL` | Where to fetch the sign-in keys from inside, when a pod cannot reach the address the tokens carry. Must be `https` | fetched from the issuer |
| `K8S_API` | The Kubernetes API address | inside a cluster: the cluster's own, with the pod's account |
| `ARGOCD_NAMESPACE` | Where Argo CD keeps its applications | `argocd` |
| `CONNECTORS_PORT` | Port to listen on | `8082` |

### After

- `GET /healthz` answers with the mode.
- `GET /v1/tools` on the read copy lists read tools only, and on the change copy change tools only.
- A network policy should let only the agent service reach either copy. That lives in aegis-deploy.

## The container image

The image is `ghcr.io/debanjan0212/aegis-connectors:<version>`, for amd64 and arm64. It is built on a base with no shell and no
package manager, runs as user 65532, and needs no writable files, so run it with a read-only filesystem. A version is
published once, when it reaches `main`, and never replaced. To publish a new one, raise `version` in `pyproject.toml`.

```bash
make image      # builds aegis-connectors:local on your machine (needs Docker)
```

Inside a container it listens on this machine only until `AEGIS_ISSUER` is set, which means nothing outside the
container can reach it. That is on purpose: without sign-in it must not be reachable.

## If something goes wrong

| What you see | Why | What to do |
|---|---|---|
| `"ok": false, "content": "the cluster could not be reached (ConnectError)"` | Nothing answers at `K8S_API` | On a laptop start `kubectl proxy`. On a cluster check the pod's network policy |
| `"ok": false, "content": "Kubernetes answered 403: ..."` | The Kubernetes account is not allowed to do that | Give the account the right in that namespace. Never give it Secrets |
| `"ok": false, "content": "Kubernetes answered 404: ..."` from `argocd.list_applications` | No Argo CD on this cluster, or another namespace | Set `ARGOCD_NAMESPACE`, or switch the tool off in the policy |
| `bad_arguments` | A namespace or name is not a Kubernetes name | The model asked for something malformed. Nothing was sent |
| `refused_by_policy` | The tool is off, the value is not on its list, or the name is protected. `checks` says which | Change the policy file if that is really wanted, and validate it |
| `not_approved: ... for a different fingerprint` | The call is not the one the person approved | Ask the person again |
| `not_approved: ... already used` | The approval was used once already | One approval, one change. Ask again |
| `no_such_tool` | The tool is not in this copy: a change tool on the read copy, or the reverse | Call the other copy |
| The change copy stops at start with `needs AEGIS_APPROVAL_PUBLIC_KEY_FILE` | No key to check approvals with | Mount the public key and set the path |

## Work on it

```bash
make check     # lint and 35 tests against a stand-in Kubernetes on this machine. Nothing real is touched
```

To add a tool: write the function and its entry in `aegis_connectors/kubernetes.py`, mark it `read` or `change`,
add it to the policy pack in aegis-guard, and add a test that shows what it refuses.

## Not here yet

- **The MCP wrapper.** The tools speak the shared Aegis shapes over plain HTTP. Exposing the same tools to outside MCP
  clients is a thin layer on top, not built.
- **More systems.** Metrics, traces, GitHub, Slack. Kubernetes and Argo CD come first because they are already running.
- **One cluster per copy.** A tenant is recorded with every call but all tenants see the same cluster.
- **Used approvals are remembered in memory**, so run one change copy.
