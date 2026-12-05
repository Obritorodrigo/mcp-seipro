"""Lista de bloqueio de usuários, compartilhada entre os conectores (FIPLAN RR, SEI Pro, SGP2RR).

Um arquivo JSON fora do repositório, por padrão ~/mcp-compartilhado/bloqueados.json (variável
MCP_BLOQUEIOS para mudar). Os três serviços rodam como o mesmo usuário no mesmo servidor, então
um bloqueio feito em qualquer conector vale para todos que leem o mesmo arquivo.

Cada entrada é um login (minúsculas) ou um CPF (só dígitos):
    {"henrique.sagica": {"por": "rodrigo.silva", "em": "2026-12-05T08:30:00-04:00",
                         "motivo": "...", "conector": "fiplan"}}

No SEI Pro o arquivo só é lido (o bloqueio é feito nos conectores do FIPLAN e do SGP2RR, que têm
administradores); sem o arquivo, ninguém está bloqueado. Só biblioteca padrão. A leitura fica em cache e só relê o arquivo quando ele muda, porque
`bloqueado()` é chamado a cada requisição.
"""
from __future__ import annotations

import json
import os
import re
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows (uso local, sem OAuth): só leitura
    fcntl = None

try:
    from zoneinfo import ZoneInfo
    _FUSO = ZoneInfo(os.environ.get("MCP_FUSO", "America/Boa_Vista"))
except Exception:
    _FUSO = None

_lock = threading.Lock()
_cache: dict = {"chave": None, "dados": {}}


def arquivo() -> Path:
    return Path(os.environ.get("MCP_BLOQUEIOS") or Path.home() / "mcp-compartilhado" / "bloqueados.json")


def chave(x: str | None) -> str:
    """Login em minúsculas; CPF (com ou sem pontuação) só com os dígitos."""
    x = (x or "").strip()
    if re.fullmatch(r"[\d.\-\s]{11,14}", x):
        return re.sub(r"\D", "", x)
    return x.lower()


def ler() -> dict:
    arq = arquivo()
    try:
        st = arq.stat()
    except OSError:
        return {}
    marca = (str(arq), st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache["chave"] == marca:
            return _cache["dados"]
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        if not isinstance(dados, dict):
            dados = {}
    except (OSError, ValueError):
        dados = {}
    with _lock:
        _cache.update(chave=marca, dados=dados)
    return dados


def bloqueado(*identificadores: str | None) -> bool:
    """True se algum dos identificadores (login, CPF) estiver na lista."""
    dados = ler()
    return bool(dados) and any(chave(i) in dados for i in identificadores if i)


@contextmanager
def _travado():
    arq = arquivo()
    arq.parent.mkdir(parents=True, exist_ok=True)
    with open(arq.with_suffix(".lock"), "a+") as lk:
        if fcntl:
            fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield arq
        finally:
            if fcntl:
                fcntl.flock(lk, fcntl.LOCK_UN)


def _gravar(arq: Path, dados: dict) -> None:
    tmp = arq.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, arq)


def bloquear(identificador: str, por: str, motivo: str = "", conector: str = "") -> dict:
    k = chave(identificador)
    if not k:
        raise ValueError("identificador vazio")
    with _travado() as arq:
        dados = dict(ler())
        if k in dados:
            return {"ja_estava": True, "login": k, **dados[k]}
        dados[k] = {"por": por, "em": datetime.now(_FUSO).isoformat(timespec="seconds"),
                    "motivo": motivo, "conector": conector}
        _gravar(arq, dados)
    return {"ja_estava": False, "login": k, **dados[k]}


def desbloquear(identificador: str) -> bool:
    k = chave(identificador)
    with _travado() as arq:
        dados = dict(ler())
        if k not in dados:
            return False
        dados.pop(k)
        _gravar(arq, dados)
    return True


def listar() -> list[dict]:
    return [{"login": k, **v} for k, v in sorted(ler().items())]
