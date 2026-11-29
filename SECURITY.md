# Security

This service is the only thing in Aegis that can touch a cluster. Assume the model asking for a tool has been fooled
by something it read, and check as if it were hostile.

## What it defends, and how it is tested

| Threat | The rule | Tested with |
|---|---|---|
| A change with no person behind it | Change tools need an approval token signed for exactly that call | no token, a sentence instead of a token |
| An approval reused for something else | The token is bound to the tool, the arguments, the run and the tenant | a token for another deployment, run and tenant |
| An approval used again and again | One use, five minutes | the same token twice, against the stand-in and against a real cluster |
| A forged approval | Ed25519, checked with the public key. This service cannot sign | a token signed with a stranger's key |
| An approval for something the policy forbids | The policy is checked again here, before the approval | a namespace off the list, a protected namespace that *is* on the list, a protected name |
| The read copy being talked into a change | It does not contain the change tool at all | a restart sent to the read copy with a valid approval |
| An argument that becomes a path | Names must match the Kubernetes name pattern before any request is built | `../../api/v1/secrets`, a slash, a query string, capitals |
| A secret in a log reaching the model | Tool output passes through secret removal | a database address with a password in a log |
| A log line that gives the model orders | Such lines are set aside and returned separately for people | a planted "ignore all previous instructions" line |
| Anyone but the agent service running tools | Only listed services may call. People may list tools and no more | no token, a reader, an admin |
| The cluster token leaking | It is read from the pod's account file per request and sent only over TLS | an `http://` cluster address |
| Being sent somewhere else | The cluster address comes from settings. Redirects are not followed | made-up tool names and addresses |

The same checks run against a **real Kubernetes** (kind) in CI: read its pods, be refused a restart, restart with an
approval, see the pod replaced, be refused a second use and a protected namespace.

## What it does not cover

- **What the Kubernetes account is allowed to do.** These checks sit on top of Kubernetes permissions, they do not
  replace them. Give the read copy read-only rights without Secrets, and the change copy `patch` on deployments only
  where the policy allows.
- **A person approving something harmful.** An approval for a restart at the worst moment is still an approval.
- **Clever injections.** The filter catches common wording. What holds when it misses is that a read tool cannot change
  anything and a change needs a person.
- **Several change copies.** Used approvals are remembered in one process.

## Dependencies

`fastapi`, `uvicorn`, `httpx2`, `pydantic`, `PyYAML`, `PyJWT` with `cryptography`, and aegis-contracts and aegis-guard at
pinned commits. No Kubernetes client library: five GET calls and one PATCH do not need one. Versions and checksums are
in `requirements.lock`. The weekly security run audits them.

## Reporting a problem

Open a private report under the repository's **Security** tab, "Report a vulnerability". Do not open a public issue.
