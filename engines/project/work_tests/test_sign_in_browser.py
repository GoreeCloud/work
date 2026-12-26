# SPDX-License-Identifier: AGPL-3.0-only
"""A real browser, a real HTTPS Work server and the real Identity engine. Started by run_identity_engine.sh.

Work runs on 127.0.0.1 and Identity on localhost, so to the browser they are different sites.
"""
import base64
import hashlib
import json
import os
import ssl
import subprocess
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.db import connections
from django.test.testcases import LiveServerThread, _StaticFilesHandler
from work_tests.test_identity_engine import BROWSER_CALLBACK, EMAIL, URL, engine, local_account, use  # noqa: F401

PYTHON = os.environ.get("WORK_BROWSER_PYTHON")
pytestmark = [pytest.mark.django_db(transaction=True),
              pytest.mark.skipif(not (URL and PYTHON), reason="needs run_identity_engine.sh and WORK_BROWSER_PYTHON")]


class HttpsServer(LiveServerThread):
    def _create_server(self, connections_override=None):
        server = super()._create_server(connections_override)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(os.environ["WORK_ENGINE_CA"], os.environ["WORK_ENGINE_KEY"])
        # Shake hands in each request's own thread: browsers open idle connections, which would block accept().
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        server.base_environ["HTTPS"] = "on"
        return server


@pytest.fixture
def server(settings):
    settings.ALLOWED_HOSTS = ["127.0.0.1"]
    thread = HttpsServer("127.0.0.1", _StaticFilesHandler, port=18444)
    thread.daemon = True
    thread.start()
    thread.is_ready.wait()
    if thread.error:
        raise thread.error
    yield
    thread.terminate()
    connections.close_all()


def browse(engine, *steps):  # noqa: F811
    key = x509.load_pem_x509_certificate(Path(os.environ["WORK_ENGINE_CA"]).read_bytes()).public_key()
    pin = base64.b64encode(hashlib.sha256(key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).digest()).decode()
    result = subprocess.run([PYTHON, "-I", str(Path(__file__).with_name("browser_sign_in.py")), *steps], text=True,
                            capture_output=True, timeout=180,
                            input=json.dumps({"email": EMAIL, "password": engine.password, "pin": pin}))
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_person_signs_in_with_a_browser(engine, use, server, settings):  # noqa: F811
    space = engine.spaces[0]
    use(space)
    settings.WORK_IDENTITY = {**settings.WORK_IDENTITY, "redirect_uri": BROWSER_CALLBACK}
    browse(engine, "no-access")
    user = local_account(engine, space)
    user.display_name = "Sam Example"
    user.save()
    browse(engine, "layout", "sign-in", "screens")
