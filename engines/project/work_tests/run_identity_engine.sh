#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Run the sign-in tests against a disposable copy of the engine GoreeCloud Identity is built from.
# Set WORK_BROWSER_PYTHON to a Python with work_tests/browser-requirements.txt to include a real browser.
# Needs docker, openssl, the Python environment on PATH and the fixture database variables.
set -eu
# Keep this at the upstream version in GoreeCloud/identity UPSTREAM.md.
IMAGE=quay.io/keycloak/keycloak@sha256:787cf57bff6f1b363a17e15bb87e08b9807159c67c22dc643cf794b740157504  # 26.8.4
NAME=work-identity-engine-$$
DIR=$(mktemp -d)
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$DIR"; }
trap cleanup EXIT INT TERM
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost -addext subjectAltName=DNS:localhost,IP:127.0.0.1 \
    -keyout "$DIR/key.pem" -out "$DIR/cert.pem" 2>/dev/null
chmod 755 "$DIR"; chmod 644 "$DIR/key.pem"  # The container runs as another user; the key lasts one run.
WORK_ENGINE_PASSWORD=$(openssl rand -hex 24)
export WORK_ENGINE_PASSWORD
# The engine posts sign-out notices to the tests, so it needs an address where it can reach them.
WORK_ENGINE_SEES_TESTS_AT=$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}')
export WORK_ENGINE_SEES_TESTS_AT
docker run -d --name "$NAME" --memory 1200m -p 127.0.0.1:18443:8443 -v "$DIR:/tls:ro" \
    -e KC_BOOTSTRAP_ADMIN_USERNAME=fixture-admin -e KC_BOOTSTRAP_ADMIN_PASSWORD="$WORK_ENGINE_PASSWORD" "$IMAGE" \
    start-dev --hostname=https://localhost:18443 --https-certificate-file=/tls/cert.pem \
    --https-certificate-key-file=/tls/key.pem >/dev/null
export WORK_ENGINE_URL=https://localhost:18443 WORK_ENGINE_CA="$DIR/cert.pem" WORK_ENGINE_KEY="$DIR/key.pem"
tries=0
until curl -fsS --cacert "$WORK_ENGINE_CA" "$WORK_ENGINE_URL/realms/master" >/dev/null 2>&1; do
    tries=$((tries + 1))
    if [ "$tries" -ge 90 ]; then docker logs --tail 40 "$NAME"; echo "Identity engine did not start" >&2; exit 1; fi
    sleep 2
done
pytest --ds=plane.settings.work_login_fixture -o addopts=--nomigrations -q work_tests/test_identity_engine.py \
    work_tests/test_sign_in_browser.py "$@"
