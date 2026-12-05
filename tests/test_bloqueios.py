"""Lista de bloqueio compartilhada com os conectores do FIPLAN RR e do SGP2RR.

O administrador bloqueia um login num daqueles conectores (arquivo MCP_BLOQUEIOS); o SEI Pro passa a
recusar os tokens da pessoa (access e refresh) e a tela de login não deixa conectar de novo.
"""
import asyncio
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("JWT_SECRET", "x" * 48)

from mcp.server.auth.provider import AuthorizationParams  # noqa: E402
from mcp.shared.auth import OAuthClientInformationFull  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.routing import Route  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

import mcp_seipro.auth as auth  # noqa: E402
from mcp_seipro import bloqueios  # noqa: E402

CREDS = {
    "sei_url": "https://sei.exemplo.gov.br/sei/modulos/wssei/controlador_ws.php/api/v2",
    "sei_usuario": "Fulano.Silva",
    "sei_senha": "senha",
    "sei_orgao": "0",
    "sei_verify_ssl": "true",
}


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture(autouse=True)
def _isolado(monkeypatch, tmp_path):
    monkeypatch.setenv("JWT_SECRET", "x" * 48)
    monkeypatch.setenv("MCP_BLOQUEIOS", str(tmp_path / "bloqueados.json"))
    for d in (auth._clients, auth._auth_codes, auth._sessoes_revogadas, auth._refresh_usados):
        d.clear()
    yield


def _conectar(creds=CREDS):
    p = auth.SEIProOAuthProvider()
    c = OAuthClientInformationFull(client_id="tmp", client_secret="s", client_name="Claude",
                                   redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
                                   token_endpoint_auth_method="client_secret_post")
    _run(p.register_client(c))
    auth._auth_codes["code:abc"] = {"client_id": c.client_id, "params": {}, "sei_creds": dict(creds),
                                    "expires_at": time.time() + 60}
    tok = _run(p.exchange_authorization_code(c, type("C", (), {"code": "abc", "scopes": []})()))
    return p, c, tok


def test_sem_arquivo_ninguem_bloqueado():
    p, c, tok = _conectar()
    assert _run(p.load_access_token(tok.access_token)) is not None
    assert bloqueios.listar() == []


def test_bloqueio_invalida_access_e_refresh():
    p, c, tok = _conectar()
    bloqueios.bloquear("fulano.silva", por="adm", conector="fiplan")  # feito em outro conector
    assert _run(p.load_access_token(tok.access_token)) is None
    assert _run(p.load_refresh_token(c, tok.refresh_token)) is None
    assert auth.get_sei_credentials_from_token(tok.access_token) is None
    bloqueios.desbloquear("FULANO.SILVA")
    assert _run(p.load_access_token(tok.access_token)) is not None


def test_bloqueio_por_cpf():
    p, c, tok = _conectar({**CREDS, "sei_usuario": "12345678901"})
    bloqueios.bloquear("123.456.789-01", por="adm")
    assert _run(p.load_access_token(tok.access_token)) is None


def test_mudanca_feita_por_outro_processo_e_vista(tmp_path):
    p, c, tok = _conectar()
    arq = bloqueios.arquivo()
    arq.write_text(json.dumps({"fulano.silva": {"por": "adm"}}), encoding="utf-8")
    assert _run(p.load_access_token(tok.access_token)) is None


def test_tela_de_login_recusa_bloqueado(monkeypatch):
    async def ok(url):
        return None
    monkeypatch.setattr(auth, "validar_url_sei", ok)
    bloqueios.bloquear("fulano.silva", por="adm")
    p = auth.SEIProOAuthProvider()
    c = OAuthClientInformationFull(client_id="tmp", client_secret="s", client_name="Claude",
                                   redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
                                   token_endpoint_auth_method="client_secret_post")
    _run(p.register_client(c))
    url = _run(p.authorize(c, AuthorizationParams(
        state="st", scopes=[], code_challenge="x" * 43,
        redirect_uri="https://claude.ai/api/mcp/auth_callback", redirect_uri_provided_explicitly=True)))
    sid = url.split("session=", 1)[1]
    app = TestClient(Starlette(routes=[Route("/login", auth.login_submit, methods=["POST"])]))
    r = app.post("/login", data={**CREDS, "session": sid})
    assert r.status_code == 403
    assert "bloqueado" in r.text
    assert not [k for k in auth._auth_codes if k.startswith("code:")]


def test_arquivo_corrompido_nao_derruba():
    arq = bloqueios.arquivo()
    arq.write_text("{quebrado", encoding="utf-8")
    p, c, tok = _conectar()
    assert _run(p.load_access_token(tok.access_token)) is not None
