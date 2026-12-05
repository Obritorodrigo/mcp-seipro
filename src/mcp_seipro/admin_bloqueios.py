"""Administração do bloqueio de usuários (lista compartilhada com FIPLAN RR e SGP2RR).

Administradores: logins do SEI listados em `SEI_ADMINS` (arquivo; padrão `admins.txt` na pasta da
auditoria, normalmente `/var/lib/sei-pro/admins.txt`), um por linha, `#` para comentários. O arquivo
fica no servidor, fora do código e do GitHub: ninguém vira administrador por uma mudança no
repositório. Sem o arquivo, ninguém é administrador.

O bloqueio em si fica em bloqueios.py. O SEI Pro não guarda sessões (as credenciais vão
criptografadas no token), então não há conexão a "derrubar": o token do bloqueado é recusado no
pedido seguinte, em `auth._abrir_token`.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from mcp_seipro import auditoria, bloqueios

_ID = re.compile(r"[\w.@-]{1,64}|[\d.\-\s]{11,14}")


class AdminErro(Exception):
    pass


def arquivo_admins() -> Path:
    return Path(os.environ.get("SEI_ADMINS") or auditoria.caminho().parent / "admins.txt")


def administradores() -> set[str]:
    try:
        linhas = arquivo_admins().read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {bloqueios.chave(l.split("#", 1)[0]) for l in linhas if l.split("#", 1)[0].strip()}


def eh_admin(usuario: str | None) -> bool:
    return bool(usuario) and bloqueios.chave(usuario) in administradores()


def identificador(usuario: str | None) -> str:
    u = (usuario or "").strip()
    if not _ID.fullmatch(u):
        raise AdminErro("Informe o login do SEI (ex.: fulano.silva) ou o CPF.")
    return u


def usuarios_da_auditoria() -> dict[str, str]:
    """login -> última ação registrada (a auditoria do SEI só registra escritas)."""
    vistos: dict[str, str] = {}
    try:
        with open(auditoria.caminho(), encoding="utf-8") as f:
            for linha in f:
                try:
                    r = json.loads(linha)
                except ValueError:
                    continue
                u = (r.get("usuario") or "").strip()
                if u and u != "?":
                    vistos[u] = r.get("ts") or vistos.get(u, "")
    except OSError:
        pass
    return vistos


def situacao() -> dict:
    vistos = usuarios_da_auditoria()
    return {
        "usuarios": [{"login": u, "ultima_acao_de_escrita": ts, "bloqueado": bloqueios.bloqueado(u),
                      "administrador": eh_admin(u)}
                     for u, ts in sorted(vistos.items(), key=lambda x: x[0].lower())],
        "bloqueados": bloqueios.listar(),
        "arquivo_da_lista": str(bloqueios.arquivo()),
        "nota": "O SEI Pro não guarda sessões: a lista de usuários vem da auditoria (só ações de escrita).",
    }


def bloquear(autor: str, usuario: str, motivo: str = "", confirmar: bool = False) -> dict:
    alvo = identificador(usuario)
    if bloqueios.chave(alvo) == bloqueios.chave(autor):
        raise AdminErro("Você não pode bloquear o próprio acesso.")
    if eh_admin(alvo):
        raise AdminErro(f"Este usuário é administrador. Retire-o de {arquivo_admins()} antes de bloquear.")
    if bloqueios.bloqueado(alvo):
        reg = next(b for b in bloqueios.listar() if b["login"] == bloqueios.chave(alvo))
        return {"situacao": "já estava bloqueado", **reg}
    if not confirmar:
        return {"previa": True, "acao": "bloquear", "usuario": bloqueios.chave(alvo), "motivo": motivo,
                "efeito": "A conexão dele cai no próximo pedido e ele não consegue conectar de novo "
                          "no SEI, FIPLAN e SGP2RR.",
                "proximo_passo": "Confirme com o usuário e chame de novo com confirmar=true."}
    reg = bloqueios.bloquear(alvo, por=autor or "?", motivo=(motivo or "").strip()[:300], conector="sei")
    return {"situacao": "bloqueado", "usuario": reg["login"], "em": reg.get("em")}


def desbloquear(usuario: str, confirmar: bool = False) -> dict:
    alvo = identificador(usuario)
    if not bloqueios.bloqueado(alvo):
        return {"situacao": "não estava bloqueado", "usuario": bloqueios.chave(alvo)}
    if not confirmar:
        return {"previa": True, "acao": "desbloquear", "usuario": bloqueios.chave(alvo),
                "proximo_passo": "Confirme com o usuário e chame de novo com confirmar=true."}
    bloqueios.desbloquear(alvo)
    return {"situacao": "desbloqueado", "usuario": bloqueios.chave(alvo)}
