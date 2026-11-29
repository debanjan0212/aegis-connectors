# The same commands run on a laptop and in CI.
.PHONY: install lint test e2e run image lock check

PORT ?= 8082
IMAGE ?= aegis-connectors:local
# `kubectl proxy` on this machine. It uses whatever cluster your kubectl points at, with your own rights.
K8S ?= http://127.0.0.1:8001

install:  ## everything the checks need, by exact version and checksum, then the Aegis packages by commit
	pip install --require-hashes -r requirements.lock
	pip install --no-deps --no-build-isolation -r requirements-aegis.txt
	pip install --no-deps --no-build-isolation -e .

lint:
	ruff check .
	ruff format --check .

test:  ## against a stand-in Kubernetes. Set AEGIS_E2E_K8S_API to also run the tests that need a real cluster
	pytest -q

e2e:  ## the tools against a real cluster through `kubectl proxy`. It restarts the deployment `hello` in namespace `aegis-e2e`
	AEGIS_E2E_K8S_API=$(K8S) pytest -q -rA tests/test_real_cluster.py

run:  ## the read tools on this machine, against `kubectl proxy`. No sign-in, so it answers this machine only
	K8S_API=$(K8S) CONNECTORS_MODE=read CONNECTORS_PORT=$(PORT) python -m aegis_connectors

image:  ## build the container image (needs Docker)
	docker build --tag $(IMAGE) .

lock:  ## after changing dependencies in pyproject.toml (needs uv). One file for the checks, one for the image
	uv pip compile pyproject.toml --extra dev --universal --generate-hashes --python-version 3.11 -o requirements.lock
	uv pip compile pyproject.toml --universal --generate-hashes --python-version 3.11 -o requirements-run.lock

check: lint test
