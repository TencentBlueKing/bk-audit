"""Run the legacy component clients against a local HTTPS server."""

import json
import ssl
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from requests.exceptions import SSLError

from blueking.component import base, client

APP_CODE = "audit-tests"
APP_SECRET = "test-secret"
COMPONENT_PATH = "/component/"
COMMON_ARGS = {"bk_username": "operator"}
BUSINESS_ARGS = {"username": "alice"}
REQUEST_ARGS = {"bk_app_code": APP_CODE, **COMMON_ARGS, **BUSINESS_ARGS}
SIGNATURE_ARGS = {"bk_timestamp": "1700000000", "bk_nonce": "123"}
COMPONENT_RESPONSE = b'{"result": true, "data": null}'
TIMEOUT = 3


def certificate_builder(subject, public_key):
    now = datetime.now(timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
    )


def make_ca(common_name):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    certificate = (
        certificate_builder(subject, key.public_key())
        .issuer_name(subject)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    return certificate, key


@pytest.fixture(scope="module")
def certificates(tmp_path_factory):
    directory = tmp_path_factory.mktemp("component-tls")
    ca, ca_key = make_ca("Component test CA")
    unrelated_ca, _ = make_ca("Unrelated test CA")
    server_key = ec.generate_private_key(ec.SECP256R1())
    server_subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    server_certificate = (
        certificate_builder(server_subject, server_key.public_key())
        .issuer_name(ca.subject)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    trusted_ca_path = directory / "ca.pem"
    unrelated_ca_path = directory / "unrelated-ca.pem"
    cert_path = directory / "server.pem"
    key_path = directory / "server.key"
    trusted_ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    unrelated_ca_path.write_bytes(unrelated_ca.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(server_certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=cert_path, keyfile=key_path)
    return context, trusted_ca_path, unrelated_ca_path


class ComponentHandler(BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            # The client can close the TLS connection before sending an HTTP request.
            pass

    def do_GET(self):  # noqa: N802
        self.record_and_respond()

    def do_POST(self):  # noqa: N802
        self.record_and_respond()

    def record_and_respond(self):
        url = urlsplit(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.received_requests.append((self.command, url.path, dict(parse_qsl(url.query)), body, self.headers))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(COMPONENT_RESPONSE)))
        self.end_headers()
        self.wfile.write(COMPONENT_RESPONSE)

    def log_message(self, *args):
        pass


class ComponentHTTPSServer(HTTPServer):
    def __init__(self, tls_context):
        super().__init__(("127.0.0.1", 0), ComponentHandler)
        self.tls_context = tls_context
        self.connection_count = 0
        self.received_requests = []

    def get_request(self):
        connection, address = super().get_request()
        # Count failed handshakes even though they never reach the HTTP handler.
        self.connection_count += 1
        connection.settimeout(TIMEOUT)
        try:
            return self.tls_context.wrap_socket(connection, server_side=True), address
        except OSError:
            connection.close()
            raise


@pytest.fixture
def https_server(certificates, monkeypatch):
    tls_context, trusted_ca_path, _ = certificates
    for variable in ("no_proxy", "NO_PROXY"):
        monkeypatch.setenv(variable, "localhost,127.0.0.1")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(trusted_ca_path))

    with ComponentHTTPSServer(tls_context) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def make_client(client_class):
    return client_class(
        app_code=APP_CODE,
        app_secret=APP_SECRET,
        common_args=COMMON_ARGS,
        use_test_env=True,
        language="en",
    )


@pytest.mark.parametrize(
    "client_class, method, expected_query, expected_body",
    [
        pytest.param(
            client.BaseComponentClient,
            "GET",
            {**REQUEST_ARGS, "bk_app_secret": APP_SECRET},
            None,
            id="plain-get",
        ),
        pytest.param(
            client.BaseComponentClient,
            "POST",
            {},
            {**REQUEST_ARGS, "bk_app_secret": APP_SECRET},
            id="plain-post",
        ),
        pytest.param(
            client.ComponentClientWithSignature,
            "GET",
            {**REQUEST_ARGS, **SIGNATURE_ARGS, "bk_signature": "Xj/WraIdpVtxerGuzt38T2o1OCc="},
            None,
            id="signed-get",
        ),
        pytest.param(
            client.ComponentClientWithSignature,
            "POST",
            {**SIGNATURE_ARGS, "bk_signature": "qAPBf5XPkQjuPmcAAj3dH6vSaS0="},
            REQUEST_ARGS,
            id="signed-post",
        ),
    ],
)
def test_trusted_certificate_preserves_request(
    client_class, method, expected_query, expected_body, https_server, monkeypatch
):
    # Freeze only the clock and nonce inputs used by the component client.
    monkeypatch.setattr(client, "time", SimpleNamespace(time=lambda: 1700000000))
    monkeypatch.setattr(client, "random", SimpleNamespace(randint=lambda *_: 123))
    url = f"https://localhost:{https_server.server_port}{COMPONENT_PATH}"
    request_arguments = {"params": BUSINESS_ARGS} if method == "GET" else {"data": BUSINESS_ARGS}

    response = make_client(client_class).request(
        method, url, headers={"x-test-header": "kept"}, timeout=TIMEOUT, **request_arguments
    )

    assert response.status_code == 200
    assert response.json() == {"result": True, "data": None}
    ((received_method, path, query, body, headers),) = https_server.received_requests
    assert (received_method, path) == (method, COMPONENT_PATH)
    assert query == expected_query
    assert (json.loads(body) if body else None) == expected_body
    assert headers["x-use-test-env"] == "1"
    assert headers["blueking-language"] == "en"
    assert headers["x-test-header"] == "kept"


@pytest.fixture(params=[client.BaseComponentClient, client.ComponentClientWithSignature], ids=["plain", "signed"])
def component_client(request):
    return make_client(request.param)


@pytest.mark.parametrize(
    "hostname, trust_server_ca",
    [
        pytest.param("localhost", False, id="untrusted-ca"),
        pytest.param("127.0.0.1", True, id="hostname-mismatch"),
    ],
)
def test_invalid_certificate_fails_without_retry(
    component_client, https_server, certificates, hostname, trust_server_ca, monkeypatch
):
    if not trust_server_ca:
        _, _, unrelated_ca_path = certificates
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(unrelated_ca_path))
    url = f"https://{hostname}:{https_server.server_port}{COMPONENT_PATH}"

    with pytest.raises(SSLError):
        component_client.request("GET", url, params=BUSINESS_ARGS, timeout=TIMEOUT)

    assert https_server.connection_count == 1
    assert https_server.received_requests == []


def test_component_api_returns_existing_error_on_tls_failure(component_client, https_server, monkeypatch):
    # The IP in the URL is absent from the certificate's subject alternative names.
    monkeypatch.setattr(base, "COMPONENT_SYSTEM_HOST", f"https://127.0.0.1:{https_server.server_port}")
    component_api = base.ComponentAPI(component_client, "GET", COMPONENT_PATH)

    response = component_api(**BUSINESS_ARGS)

    assert response["result"] is False
    assert response["data"] is None
    assert response["message"].startswith("Request component error, Exception:")
    assert https_server.connection_count == 1
    assert https_server.received_requests == []
