"""Ferramentas de administração do bloqueio (sei_admin_*): só administradores, com prévia,
e o bloqueio feito aqui vale para os tokens do SEI (e para os outros conectores, pelo arquivo)."""
import asyncio
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("SEI_URL", "https://exemplo.gov.br/api/v2")

import mcp_seipro.server as srv  # noqa: E402
from mcp_seipro import admin_bloqueios as adm, bloqueios  # noqa: E402

_TOOLS = srv.mcp._tool_manager._tools


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("MCP_BLOQUEIOS", str(tmp_path / "bloqueados.json"))
    monkeypatch.setenv("SEI_AUDITORIA_LOG", str(tmp_path / "auditoria.jsonl"))
    monkeypatch.delenv("SEI_ADMINS", raising=False)
    (tmp_path / "admins.txt").write_text("# administradores\nChefe.Silva\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_http_mode", True)
    quem = {"u": "chefe.silva"}
    monkeypatch.setattr(srv, "_credenciais_sessao", lambda: ("sid-1", {"sei_usuario": quem["u"]}))
    yield quem


def chamar(nome, **kw):
    return json.loads(asyncio.run(_TOOLS[nome].fn(**kw)))


def test_admins_vem_da_pasta_da_auditoria(tmp_path):
    assert adm.arquivo_admins() == tmp_path / "admins.txt"
    assert adm.eh_admin("CHEFE.SILVA") and not adm.eh_admin("maria")


def test_nao_admin_recusado(_ambiente):
    _ambiente["u"] = "maria"
    r = chamar("sei_admin_bloquear", usuario="joao", confirmar=True)
    assert "error" in r and "administradores" in r["error"]
    assert not bloqueios.bloqueado("joao")
    assert "error" in chamar("sei_admin_bloqueios")


def test_previa_confirmacao_e_desbloqueio(tmp_path):
    r = chamar("sei_admin_bloquear", usuario="Joao.Souza", motivo="saiu do setor")
    assert r["previa"] is True and not bloqueios.bloqueado("joao.souza")
    r = chamar("sei_admin_bloquear", usuario="Joao.Souza", motivo="saiu do setor", confirmar=True)
    assert r["situacao"] == "bloqueado" and bloqueios.bloqueado("joao.souza")
    assert bloqueios.listar()[0]["conector"] == "sei"
    assert bloqueios.listar()[0]["por"] == "chefe.silva"
    lista = chamar("sei_admin_bloqueios")
    assert [b["login"] for b in lista["bloqueados"]] == ["joao.souza"]
    assert chamar("sei_admin_desbloquear", usuario="joao.souza")["previa"] is True
    assert chamar("sei_admin_desbloquear", usuario="joao.souza", confirmar=True)["situacao"] == "desbloqueado"
    assert not bloqueios.bloqueado("joao.souza")
    # tudo foi para a auditoria (verbo "admin" é tratado como escrita)
    tools = [json.loads(l)["tool"] for l in (tmp_path / "auditoria.jsonl").read_text().splitlines()]
    assert "sei_admin_bloquear" in tools and "sei_admin_desbloquear" in tools


def test_nao_bloqueia_a_si_nem_outro_admin():
    r = chamar("sei_admin_bloquear", usuario="CHEFE.SILVA", confirmar=True)
    assert "error" in r and not bloqueios.bloqueado("chefe.silva")


def test_identificador_invalido():
    assert "error" in chamar("sei_admin_bloquear", usuario="a b; rm", confirmar=True)


def test_so_no_modo_online(monkeypatch):
    monkeypatch.setattr(srv, "_http_mode", False)
    assert "error" in chamar("sei_admin_bloqueios")


def test_annotations_das_ferramentas_admin():
    assert _TOOLS["sei_admin_bloqueios"].annotations.readOnlyHint is True
    for n in ("sei_admin_bloquear", "sei_admin_desbloquear"):
        a = _TOOLS[n].annotations
        assert a.readOnlyHint is False and a.destructiveHint is True and a.title
