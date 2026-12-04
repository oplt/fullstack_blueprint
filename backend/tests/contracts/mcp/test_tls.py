"""Real TCP/TLS with a private test CA and an isolated socket destination."""

import asyncio
import ssl
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from backend.core import safe_http
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def certificate(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "one.example")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=10))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("one.example")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "cert.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path = tmp_path / "key.pem"
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert_path, key_path)
    return server, ssl.create_default_context(cafile=str(cert_path))


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["one.example", "other.example"])
async def test_pinned_transport_preserves_sni_and_verifies_certificate(
    tmp_path, monkeypatch, target
):
    server_tls, client_tls = certificate(tmp_path)
    seen_names = []
    request_headers = []

    def record_name(_sock, name, _context):
        seen_names.append(name)

    server_tls.set_servername_callback(record_name)

    async def serve(reader, writer):
        try:
            request_headers.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    listener = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=server_tls)
    async with listener:
        local_port = listener.sockets[0].getsockname()[1]
        transport = safe_http.PinnedHttpsTransport(
            allowed_hosts={target}, allowed_origin=f"https://{target}/mcp", max_response_bytes=128
        )
        await transport.transport.aclose()
        transport.transport = httpx.AsyncHTTPTransport(verify=client_tls)
        network = transport.transport._pool._network_backend
        connect = network.connect_tcp

        async def route_test_socket(host, port, **kwargs):
            assert host == "93.184.216.34"
            assert port == 443
            return await connect(host="127.0.0.1", port=local_port, **kwargs)

        async def resolve(host, _port):
            assert host == target
            return ("93.184.216.34",)

        monkeypatch.setattr(network, "connect_tcp", route_test_socket)
        monkeypatch.setattr(safe_http, "resolve_public_ips", resolve)
        async with httpx.AsyncClient(transport=transport) as client:
            if target == "one.example":
                assert (await client.get(f"https://{target}/mcp")).json() == {}
                assert b"Host: one.example" in request_headers[0]
            else:
                with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
                    await client.get(f"https://{target}/mcp")
                assert not request_headers
    assert seen_names == [target]
