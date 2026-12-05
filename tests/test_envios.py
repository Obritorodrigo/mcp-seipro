"""Envio de arquivos por link de uso único (sei_preparar_envio + /enviar/{id})."""
import asyncio
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("JWT_SECRET", "x" * 48)
os.environ.setdefault("SEI_URL", "https://exemplo.gov.br/api/v2")

from starlette.applications import Starlette  # noqa: E402
from starlette.routing import Route  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from mcp_seipro import bloqueios, envios, revogacoes  # noqa: E402

CREDS = {"sei_url": "https://sei.exemplo.gov.br/api", "sei_usuario": "10924687738",
         "sei_senha": "SenhaSecreta123", "sei_orgao": "0", "sei_verify_ssl": "true"}


class ClienteFalso:
    criados: list = []

    def __init__(self, creds):
        self.creds = creds
        self._unidade_escolhida = None
        self.fechado = False

    async def criar_documento_externo(self, **kw):
        if kw["nome_arquivo"].startswith("ruim"):
            raise Exception("Extensão não permitida")
        ClienteFalso.criados.append({**kw, "unidade": self._unidade_escolhida})
        n = len(ClienteFalso.criados)
        return {"idDocumento": str(1000 + n), "protocoloDocumentoFormatado": str(9000 + n)}

    async def close(self):
        self.fechado = True


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("JWT_SECRET", "x" * 48)
    monkeypatch.setenv("SEI_ENVIOS_DB", str(tmp_path / "envios.sqlite3"))
    monkeypatch.setenv("SEI_AUDITORIA_LOG", str(tmp_path / "auditoria.jsonl"))
    monkeypatch.setenv("MCP_BLOQUEIOS", str(tmp_path / "bloqueados.json"))
    monkeypatch.setattr(revogacoes, "DB_PATH", tmp_path / "revogacoes.sqlite3")
    ClienteFalso.criados = []
    yield tmp_path


def _pedido(**kw):
    return {"sid": "sid-1", "sei": dict(CREDS), "processo": "00000.000001/2026-01",
            "id_procedimento": "555", "id_serie": "12", "descricao": "Documentos para análise",
            "nivel_acesso": "0", "data_elaboracao": "", "id_unidade": "110000", **kw}


async def _receber(request):
    return await envios.receber(request, ClienteFalso)


def _app():
    return TestClient(Starlette(routes=[
        Route("/enviar/{ident}", envios.pagina, methods=["GET"]),
        Route("/enviar/{ident}", _receber, methods=["POST"]),
    ]))


def test_senha_nao_fica_no_banco_nem_no_link(_ambiente):
    ident, _ = envios.criar(_pedido())
    bruto = (_ambiente / "envios.sqlite3").read_bytes()
    assert b"SenhaSecreta123" not in bruto and ident.encode() not in bruto
    assert "Senha" not in ident


def test_envio_pelo_ambiente_de_codigo_cria_um_documento_por_arquivo(_ambiente):
    ident, _ = envios.criar(_pedido())
    r = _app().post(f"/enviar/{ident}", headers={"Accept": "application/json"},
                    files=[("arquivo", ("parecer.pdf", b"%PDF-1.4 a", "application/pdf")),
                           ("arquivo", ("planilha.pdf", b"%PDF-1.4 b", "application/pdf"))])
    assert r.status_code == 200
    dados = r.json()
    assert [c["numero_sei"] for c in dados["criados"]] == ["9001", "9002"]
    feitos = ClienteFalso.criados
    assert feitos[0]["id_procedimento"] == "555" and feitos[0]["id_serie"] == "12"
    assert feitos[0]["descricao"] == "Documentos para análise - parecer"
    assert feitos[0]["arquivo_bytes"] == b"%PDF-1.4 a" and feitos[0]["unidade"] == "110000"
    linhas = [json.loads(l) for l in (_ambiente / "auditoria.jsonl").read_text().splitlines()]
    assert linhas[-1]["tool"] == "envio_por_link" and linhas[-1]["usuario"] == "10924687738"


def test_link_vale_uma_vez(_ambiente):
    ident, _ = envios.criar(_pedido())
    app = _app()
    arq = [("arquivo", ("a.pdf", b"%PDF", "application/pdf"))]
    assert app.post(f"/enviar/{ident}", files=arq).status_code == 200
    r = app.post(f"/enviar/{ident}", files=arq)
    assert r.status_code == 410 and "já foi usado" in r.json()["erro"]
    assert len(ClienteFalso.criados) == 1


def test_link_expirado_ou_invalido(monkeypatch):
    monkeypatch.setenv("SEI_ENVIO_MINUTOS", "1")
    ident, _ = envios.criar(_pedido())
    real = time.time
    monkeypatch.setattr(envios.time, "time", lambda: real() + 120)
    assert envios.situacao(ident)[0] == "expirado"
    assert envios.situacao("nao-existe")[0] == "inexistente"


def test_usuario_bloqueado_ou_sessao_revogada_nao_envia():
    ident, _ = envios.criar(_pedido())
    bloqueios.bloquear("10924687738", por="adm")
    r = _app().post(f"/enviar/{ident}", files=[("arquivo", ("a.pdf", b"%PDF", "application/pdf"))])
    assert r.status_code == 410 and not ClienteFalso.criados
    bloqueios.desbloquear("10924687738")
    ident2, _ = envios.criar(_pedido(sid="sid-2"))
    revogacoes.revogar("sid-2", time.time() + 3600)
    assert envios.situacao(ident2)[0] == "bloqueado"


def test_pagina_do_navegador_e_resposta_em_html():
    ident, _ = envios.criar(_pedido())
    app = _app()
    r = app.get(f"/enviar/{ident}")
    assert r.status_code == 200 and 'type="file"' in r.text and "00000.000001/2026-01" in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    r = app.post(f"/enviar/{ident}", headers={"Accept": "text/html"},
                 files=[("arquivo", ("a.pdf", b"%PDF", "application/pdf"))])
    assert r.status_code == 200 and "9001" in r.text


def test_erro_em_um_arquivo_nao_perde_os_outros():
    ident, _ = envios.criar(_pedido())
    r = _app().post(f"/enviar/{ident}", files=[("arquivo", ("ruim.exe", b"MZ", "application/octet-stream")),
                                                ("arquivo", ("bom.pdf", b"%PDF", "application/pdf"))])
    dados = r.json()
    assert [c["arquivo"] for c in dados["criados"]] == ["bom.pdf"]
    assert dados["erros"][0]["arquivo"] == "ruim.exe"


def test_sem_arquivo_nao_consome_o_link():
    ident, _ = envios.criar(_pedido())
    r = _app().post(f"/enviar/{ident}", data={"x": "1"})
    assert r.status_code == 400
    assert envios.situacao(ident)[0] == "ok"


def test_tool_prepara_link(monkeypatch):
    import mcp_seipro.server as srv

    class Cli:
        _unidade_escolhida = "110000"

    async def resolver(client, ref):
        return "555"

    monkeypatch.setattr(srv, "_http_mode", True)
    monkeypatch.setattr(srv, "_get_client", lambda ctx: Cli())
    monkeypatch.setattr(srv, "_credenciais_sessao", lambda: ("sid-1", dict(CREDS)))
    monkeypatch.setattr(srv, "_resolver_processo", resolver)
    monkeypatch.setenv("BASE_URL", "https://mcp.exemplo.com.br")
    fn = srv.mcp._tool_manager._tools["sei_preparar_envio"].fn
    r = json.loads(asyncio.run(fn(processo="00000.000001/2026-01", id_serie="12")))
    assert r["link"].startswith("https://mcp.exemplo.com.br/enviar/")
    assert r["link"] in r["comando_upload"]
    ident = r["link"].rsplit("/", 1)[1]
    estado, pedido = envios.situacao(ident)
    assert estado == "ok" and pedido["id_procedimento"] == "555" and pedido["id_unidade"] == "110000"


class ClienteQueGuarda(ClienteFalso):
    """Guarda os bytes como o SEI guardaria e devolve no download (opcionalmente alterados)."""
    guardado: dict = {}
    corromper = False

    async def criar_documento_externo(self, **kw):
        r = await super().criar_documento_externo(**kw)
        ClienteQueGuarda.guardado[r["idDocumento"]] = kw["arquivo_bytes"]
        return r

    async def baixar_anexo(self, id_documento):
        dados = ClienteQueGuarda.guardado[id_documento]
        return dados + b"x" if ClienteQueGuarda.corromper else dados


def _app_conferindo():
    async def _rec(request):
        return await envios.receber(request, ClienteQueGuarda)
    return TestClient(Starlette(routes=[Route("/enviar/{ident}", _rec, methods=["POST"])]))


def test_confere_por_sha256_que_o_sei_guardou_o_mesmo_arquivo(_ambiente):
    import hashlib
    ClienteQueGuarda.guardado, ClienteQueGuarda.corromper = {}, False
    conteudo = b"%PDF-1.7 bilhete \x00\xff" * 500
    ident, _ = envios.criar(_pedido())
    r = _app_conferindo().post(f"/enviar/{ident}", headers={"Accept": "application/json"},
                               files=[("arquivo", ("bilhete.pdf", conteudo, "application/pdf"))])
    c = r.json()["criados"][0]
    assert c["sha256"] == hashlib.sha256(conteudo).hexdigest()
    assert c["bytes"] == len(conteudo) and c["conferido"] is True


def test_aponta_quando_o_sei_guardou_outro_conteudo(_ambiente):
    ClienteQueGuarda.guardado, ClienteQueGuarda.corromper = {}, True
    ident, _ = envios.criar(_pedido())
    r = _app_conferindo().post(f"/enviar/{ident}", headers={"Accept": "text/html"},
                               files=[("arquivo", ("a.pdf", b"%PDF-1.4 abc", "application/pdf"))])
    assert "diferente do enviado" in r.text
    ClienteQueGuarda.corromper = False


def test_sem_download_nao_falha_o_envio(_ambiente):
    ident, _ = envios.criar(_pedido())
    r = _app().post(f"/enviar/{ident}", headers={"Accept": "application/json"},
                    files=[("arquivo", ("a.pdf", b"%PDF", "application/pdf"))])
    c = r.json()["criados"][0]
    assert r.status_code == 200 and c["conferido"] is None and len(c["sha256"]) == 64


class ClienteComNivel(ClienteFalso):
    """Simula o SEI guardando nível e hipótese; `ignora_hipotese` imita um SEI que não grava na criação."""
    docs: dict = {}
    ignora_hipotese = False
    alteracoes: list = []

    async def criar_documento_externo(self, **kw):
        r = await super().criar_documento_externo(**kw)
        nivel = "0" if ClienteComNivel.ignora_hipotese else kw["nivel_acesso"]
        ClienteComNivel.docs[r["idDocumento"]] = {"nivelAcesso": nivel, "idHipoteseLegal": kw["id_hipotese_legal"]}
        return r

    async def consultar_documento_externo(self, id_documento):
        return ClienteComNivel.docs[id_documento]

    async def alterar_documento_externo(self, id_documento, nivel_acesso="", id_hipotese_legal="", **kw):
        ClienteComNivel.alteracoes.append((id_documento, nivel_acesso, id_hipotese_legal))
        ClienteComNivel.docs[id_documento] = {"nivelAcesso": nivel_acesso, "idHipoteseLegal": id_hipotese_legal}


def _app_nivel():
    async def _rec(request):
        return await envios.receber(request, ClienteComNivel)
    return TestClient(Starlette(routes=[Route("/enviar/{ident}", _rec, methods=["POST"])]))


def test_restrito_ja_nasce_com_hipotese(_ambiente):
    ClienteComNivel.docs, ClienteComNivel.alteracoes, ClienteComNivel.ignora_hipotese = {}, [], False
    ident, _ = envios.criar(_pedido(nivel_acesso="1", id_hipotese_legal="34"))
    r = _app_nivel().post(f"/enviar/{ident}", headers={"Accept": "application/json"},
                          files=[("arquivo", ("bilhete.pdf", b"%PDF-1.4 x", "application/pdf"))])
    c = r.json()["criados"][0]
    assert ClienteFalso.criados[0]["nivel_acesso"] == "1"
    assert ClienteFalso.criados[0]["id_hipotese_legal"] == "34"
    assert c["nivel_acesso"] == "Restrito" and "aviso_nivel" not in c
    assert ClienteComNivel.alteracoes == []


def test_se_o_sei_nao_gravar_o_nivel_corrige_depois(_ambiente):
    ClienteComNivel.docs, ClienteComNivel.alteracoes, ClienteComNivel.ignora_hipotese = {}, [], True
    ident, _ = envios.criar(_pedido(nivel_acesso="1", id_hipotese_legal="34"))
    r = _app_nivel().post(f"/enviar/{ident}", headers={"Accept": "application/json"},
                          files=[("arquivo", ("bilhete.pdf", b"%PDF", "application/pdf"))])
    c = r.json()["criados"][0]
    assert ClienteComNivel.alteracoes == [("1001", "1", "34")]
    assert c["nivel_acesso"] == "Restrito"
    ClienteComNivel.ignora_hipotese = False


def test_tool_restrito_sem_hipotese_nao_gera_link(monkeypatch):
    import mcp_seipro.server as srv

    class Cli:
        _unidade_escolhida = "110000"

        async def pesquisar_hipoteses_legais(self, limit=300, nivel_acesso=""):
            return {"hipoteses": [{"id": 34, "nome": "Informação Pessoal", "baselegal": "Art. 31 da Lei 12.527/2011"},
                                  {"id": 9, "nome": "Controle Interno", "baselegal": "Art. 26 Lei 10.180"}]}

    async def resolver(client, ref):
        return "555"

    monkeypatch.setattr(srv, "_http_mode", True)
    monkeypatch.setattr(srv, "_get_client", lambda ctx: Cli())
    monkeypatch.setattr(srv, "_credenciais_sessao", lambda: ("sid-1", dict(CREDS)))
    monkeypatch.setattr(srv, "_resolver_processo", resolver)
    monkeypatch.setenv("BASE_URL", "https://mcp.exemplo.com.br")
    fn = srv.mcp._tool_manager._tools["sei_preparar_envio"].fn
    r = json.loads(asyncio.run(fn(processo="00000.000001/2026-01", id_serie="12", nivel_acesso="restrito")))
    assert "link" not in r and r["hipoteses_disponiveis"]
    r = json.loads(asyncio.run(fn(processo="00000.000001/2026-01", id_serie="12",
                                  nivel_acesso="restrito", hipotese_legal="informacao pessoal")))
    assert r["nivel_acesso"] == "Restrito" and r["id_hipotese_legal"] == "34"
    _, pedido = envios.situacao(r["link"].rsplit("/", 1)[1])
    assert pedido["nivel_acesso"] == "1" and pedido["id_hipotese_legal"] == "34"
