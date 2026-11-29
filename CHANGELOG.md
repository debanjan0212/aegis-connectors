# Changelog

## Unreleased

- A container image, published to ghcr.io when a new version reaches `main`. Built from checksummed wheels only, on a base
  with no shell, not root, read-only.

## 0.1.0

- Five read tools for Kubernetes and Argo CD, and one change tool: restart a deployment.
- Two modes, `read` and `change`, meant to run as two copies with separate Kubernetes accounts.
- Every call checked against the policy again. Changes need a single-use approval token for exactly that call.
- Tool output cleaned of secrets, with instruction-like lines set aside.
