"""Envio de arquivos ao SEI por link de uso único (modo HTTP).

Problema: o Claude/ChatGPT não consegue repassar a uma tool os bytes de um PDF que o usuário anexou
na conversa, e mandar base64 pela resposta do modelo só funciona para arquivos pequenos. Solução:

1. `sei_preparar_envio` (tool) resolve o processo, guarda o pedido (processo, tipo, descrição,
   nível de acesso e as credenciais da sessão, SELADAS com AES-GCM) e devolve um link
   `{BASE_URL}/enviar/{id}` válido por `SEI_ENVIO_MINUTOS` (padrão 30).
2. O arquivo chega ao link por um destes caminhos:
   - o ambiente de código do assistente (onde ficam os anexos da conversa) faz
     `curl -F arquivo=@a.pdf -F arquivo=@b.pdf {link}`;
   - o usuário abre o link no navegador e escolhe os arquivos.
3. O servidor cria um documento externo por arquivo, com o login de quem pediu, e responde com os
   números SEI criados. O link vale UMA vez (um envio com vários arquivos).

O id do link é aleatório; no banco (SQLite, junto de revogacoes) fica só o sha256 dele e o pedido
selado, então nem a URL nem o banco expõem a senha. Usuário bloqueado ou sessão revogada depois de
gerar o link: o envio é recusado. Tudo vai para a auditoria.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from mcp_seipro import auditoria, bloqueios, revogacoes

_lock = threading.Lock()
_inicializados: set[str] = set()


def minutos_validade() -> int:
    try:
        return max(1, int(os.environ.get("SEI_ENVIO_MINUTOS", "30")))
    except ValueError:
        return 30


def teto_bytes() -> int:
    """Teto por arquivo (MB), além do limite do próprio SEI."""
    try:
        mb = float(os.environ.get("SEI_ENVIO_MAX_MB", "100"))
    except ValueError:
        mb = 100.0
    return int(mb * 1024 * 1024)


MAX_ARQUIVOS = 20


def _db() -> Path:
    return Path(os.environ.get("SEI_ENVIOS_DB") or Path(revogacoes.DB_PATH).parent / "envios.sqlite3")


def _hash(valor: str) -> str:
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()


@contextmanager
def _conectar():
    caminho = _db()
    chave = str(caminho)
    if chave not in _inicializados:
        with _lock:
            if chave not in _inicializados:
                caminho.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.close(os.open(chave, os.O_CREAT | os.O_RDWR, 0o600))
    conn = sqlite3.connect(chave, timeout=10)
    try:
        if chave not in _inicializados:
            conn.execute("""CREATE TABLE IF NOT EXISTS envios (
                id_hash TEXT PRIMARY KEY, selado TEXT NOT NULL,
                expira_em REAL NOT NULL, usado_em REAL)""")
            conn.commit()
            _inicializados.add(chave)
        with conn:
            yield conn
    finally:
        conn.close()


def criar(pedido: dict) -> tuple[str, float]:
    """Guarda o pedido selado e devolve (id do link, expira_em)."""
    from mcp_seipro.auth import _selar

    ident = secrets.token_urlsafe(24)
    expira = time.time() + minutos_validade() * 60
    with _conectar() as conn:
        conn.execute("DELETE FROM envios WHERE expira_em < ?", (time.time() - 86400,))
        conn.execute("INSERT INTO envios (id_hash, selado, expira_em) VALUES (?, ?, ?)",
                     (_hash(ident), _selar(pedido, "envio", "e1."), expira))
    return ident, expira


def _abrir_pedido(selado: str) -> dict | None:
    from mcp_seipro.auth import _abrir

    return _abrir(selado, "envio", "e1.")


def situacao(ident: str) -> tuple[str, dict | None]:
    """('ok' | 'inexistente' | 'expirado' | 'usado' | 'bloqueado', pedido)."""
    if not ident or len(ident) > 100:
        return "inexistente", None
    with _conectar() as conn:
        row = conn.execute("SELECT selado, expira_em, usado_em FROM envios WHERE id_hash=?",
                           (_hash(ident),)).fetchone()
    if not row:
        return "inexistente", None
    selado, expira, usado = row
    if usado:
        return "usado", None
    if expira < time.time():
        return "expirado", None
    pedido = _abrir_pedido(selado)
    if not pedido:
        return "inexistente", None
    if bloqueios.bloqueado((pedido.get("sei") or {}).get("sei_usuario")) or revogacoes.esta_revogada(pedido.get("sid", "")):
        return "bloqueado", None
    return "ok", pedido


def consumir(ident: str) -> tuple[str, dict | None]:
    """Como situacao(), mas marca o link como usado (só o primeiro consumidor recebe 'ok')."""
    estado, pedido = situacao(ident)
    if estado != "ok":
        return estado, None
    with _conectar() as conn:
        cur = conn.execute("UPDATE envios SET usado_em=? WHERE id_hash=? AND usado_em IS NULL",
                           (time.time(), _hash(ident)))
        if cur.rowcount != 1:
            return "usado", None
    return "ok", pedido


MENSAGENS = {
    "inexistente": "Link de envio inválido.",
    "expirado": "Este link de envio expirou. Peça um novo ao assistente.",
    "usado": "Este link já foi usado. Peça um novo ao assistente para enviar outros arquivos.",
    "bloqueado": "O acesso a este conector foi encerrado ou bloqueado. Conecte de novo.",
}


def _sha256(conteudo: bytes) -> str:
    return hashlib.sha256(conteudo).hexdigest()


async def _conferir(cliente, item: dict) -> dict:
    """Baixa do SEI o anexo recém-criado e compara o sha256 com o arquivo recebido.

    Garante que o documento no processo é o arquivo enviado, byte a byte, e não uma cópia
    alterada no caminho. Falha ao baixar não desfaz o envio: vira conferido=None com o motivo.
    """
    baixar = getattr(cliente, "baixar_anexo", None)
    if not baixar or not item.get("id_documento"):
        return {"conferido": None, "conferencia": "Download do anexo indisponível."}
    try:
        no_sei = await baixar(str(item["id_documento"]))
    except Exception as e:
        return {"conferido": None, "conferencia": f"Não foi possível baixar do SEI: {str(e)[:200]}"}
    sha_sei = _sha256(no_sei)
    if sha_sei == item["sha256"]:
        return {"conferido": True, "conferencia": "Arquivo no SEI idêntico ao enviado (sha256)."}
    return {"conferido": False, "sha256_no_sei": sha_sei, "bytes_no_sei": len(no_sei),
            "conferencia": "O arquivo guardado no SEI é diferente do enviado."}


async def _conferir_nivel(cliente, item: dict, pedido: dict) -> dict:
    """Confere se o documento ficou com o nível de acesso pedido; se não, tenta corrigir.

    Só para restrito/sigiloso (público é o padrão). Falha na consulta não desfaz o envio.
    """
    from mcp_seipro import access_control as ac

    pedido_nivel = str(pedido.get("nivel_acesso") or "0")
    if pedido_nivel == "0" or not item.get("id_documento"):
        return {"nivel_acesso": ac.ROTULOS.get(pedido_nivel, pedido_nivel)}
    consultar = getattr(cliente, "consultar_documento_externo", None)
    if not consultar:
        return {"nivel_acesso": None, "aviso_nivel": "Não foi possível conferir o nível de acesso."}
    ident = str(item["id_documento"])
    try:
        nivel, _ = ac.extrair_nivel(await consultar(ident))
        if nivel != pedido_nivel:
            await cliente.alterar_documento_externo(
                id_documento=ident, nivel_acesso=pedido_nivel,
                id_hipotese_legal=pedido.get("id_hipotese_legal", ""))
            nivel, _ = ac.extrair_nivel(await consultar(ident))
        if nivel == pedido_nivel:
            return {"nivel_acesso": ac.ROTULOS[nivel]}
        return {"nivel_acesso": ac.ROTULOS.get(nivel or "", "?"),
                "aviso_nivel": "O documento não ficou com o nível de acesso pedido. Ajuste no SEI."}
    except Exception as e:
        return {"nivel_acesso": None, "aviso_nivel": f"Não foi possível conferir o nível: {str(e)[:200]}"}


async def enviar(pedido: dict, arquivos: list[tuple[str, bytes]], fabrica_cliente) -> dict:
    """Cria um documento externo por arquivo. fabrica_cliente(creds) -> SEIClient."""
    creds = pedido["sei"]
    cliente = fabrica_cliente(creds)
    criados, erros = [], []
    try:
        if pedido.get("id_unidade"):
            # mesma unidade da conversa que pediu o link (cabeçalho `unidade` em cada chamada)
            cliente._unidade_escolhida = pedido["id_unidade"]
        for nome, conteudo in arquivos:
            try:
                desc = pedido.get("descricao") or ""
                if len(arquivos) > 1 or not desc:
                    base = nome.rsplit(".", 1)[0]
                    desc = f"{desc} - {base}" if desc else base
                r = await cliente.criar_documento_externo(
                    id_procedimento=pedido["id_procedimento"], id_serie=pedido["id_serie"],
                    descricao=desc[:250], nivel_acesso=pedido.get("nivel_acesso", "0"),
                    arquivo_bytes=conteudo, nome_arquivo=nome,
                    data_elaboracao=pedido.get("data_elaboracao", ""),
                    id_hipotese_legal=pedido.get("id_hipotese_legal", ""),
                )
                item = {"arquivo": nome, "bytes": len(conteudo), "sha256": _sha256(conteudo),
                        "id_documento": r.get("idDocumento"),
                        "numero_sei": r.get("protocoloDocumentoFormatado")}
                item.update(await _conferir(cliente, item))
                item.update(await _conferir_nivel(cliente, item, pedido))
                criados.append(item)
            except Exception as e:
                erros.append({"arquivo": nome, "erro": str(e)[:300]})
    finally:
        try:
            await cliente.close()
        except Exception:
            pass
    resultado = {"processo": pedido.get("processo"), "criados": criados, "erros": erros}
    auditoria.registrar({
        **auditoria.identificar(pedido.get("sid"), creds.get("sei_usuario")),
        "tool": "envio_por_link",
        "args": {"processo": pedido.get("processo"), "id_serie": pedido["id_serie"],
                 "arquivos": [n for n, _ in arquivos]},
        "ok": bool(criados) and not erros,
        "resultado": {"criados": [c["numero_sei"] for c in criados], "erros": len(erros)},
    })
    return resultado


# ---------------------------------------------------------------------------
# Rotas HTTP: GET /enviar/{id} (página para escolher os arquivos) e POST /enviar/{id}
# ---------------------------------------------------------------------------
_HEADERS = {
    "Content-Security-Policy": ("default-src 'none'; style-src 'unsafe-inline'; "
                                "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
    "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
}


def _html(corpo: str, status: int = 200):
    from starlette.responses import HTMLResponse

    pagina = f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>SEI Pro &#8212; Enviar arquivos</title>
<style>body{{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;display:flex;justify-content:center;
padding:2rem 1rem}}.card{{background:#1e293b;border-radius:12px;padding:1.5rem 2rem;max-width:560px;width:100%}}
h1{{font-size:1.25rem}}p,li{{color:#cbd5e1;font-size:.95rem}}input[type=file]{{margin:1rem 0;color:#e2e8f0}}
button{{padding:.6rem 1.5rem;border:0;border-radius:6px;background:#3b82f6;color:#fff;font-weight:600;font-size:1rem}}
.erro{{color:#fca5a5}}.ok{{color:#86efac}}code{{color:#93c5fd}}</style></head>
<body><div class="card">{corpo}</div></body></html>"""
    return HTMLResponse(pagina, status_code=status, headers=_HEADERS)


def _quer_json(request) -> bool:
    return "text/html" not in (request.headers.get("accept") or "")


def _resposta(request, dados: dict, status: int = 200):
    from starlette.responses import JSONResponse

    if _quer_json(request):
        return JSONResponse(dados, status_code=status, headers={"Cache-Control": "no-store"})
    from html import escape as e

    if "erro" in dados:
        return _html(f'<h1>SEI Pro</h1><p class="erro">{e(dados["erro"])}</p>', status)
    def _conf(c):
        if c.get("conferido") is True:
            return " &#183; conferido: id&#234;ntico ao enviado"
        if c.get("conferido") is False:
            return ' &#183; <span class="erro">ATEN&#199;&#195;O: diferente do enviado</span>'
        return " &#183; n&#227;o conferido"

    def _nivel(c):
        if c.get("aviso_nivel"):
            return f' &#183; <span class="erro">{e(c["aviso_nivel"])}</span>'
        return f' &#183; acesso: {e(str(c["nivel_acesso"]))}' if c.get("nivel_acesso") else ""

    itens = "".join(f'<li class="ok">{e(c["arquivo"])} &#8594; SEI n&#186; <b>{e(str(c["numero_sei"]))}</b>'
                    f'{_conf(c)}{_nivel(c)}<br><code>sha256 {e(c.get("sha256", ""))}</code></li>'
                    for c in dados.get("criados", []))
    itens += "".join(f'<li class="erro">{e(x["arquivo"])}: {e(x["erro"])}</li>' for x in dados.get("erros", []))
    return _html(f"<h1>Arquivos enviados ao processo {e(str(dados.get('processo') or ''))}</h1><ul>{itens}</ul>"
                 "<p>Pode fechar esta aba e voltar à conversa.</p>", status)


async def pagina(request):
    from html import escape as e

    ident = request.path_params.get("ident", "")
    estado, pedido = situacao(ident)
    if estado != "ok":
        return _html(f'<h1>SEI Pro</h1><p class="erro">{e(MENSAGENS[estado])}</p>', 410 if estado != "inexistente" else 404)
    return _html(f"""<h1>Enviar arquivos ao SEI</h1>
<p>Processo <b>{e(str(pedido.get('processo') or ''))}</b> &#183; tipo <b>{e(str(pedido.get('nome_serie') or pedido.get('id_serie')))}</b>
&#183; usu&#225;rio <b>{e(str(pedido['sei'].get('sei_usuario') or ''))}</b></p>
<form method="post" enctype="multipart/form-data">
<input type="file" name="arquivo" multiple required><br>
<button type="submit">Enviar ao processo</button></form>
<p>Cada arquivo vira um documento externo no processo. Este link vale uma vez.</p>""")


async def receber(request, fabrica_cliente):
    ident = request.path_params.get("ident", "")
    tamanho = int(request.headers.get("content-length") or 0)
    if tamanho > teto_bytes() * MAX_ARQUIVOS:
        return _resposta(request, {"erro": "Envio grande demais."}, 413)
    estado, _ = situacao(ident)
    if estado != "ok":
        return _resposta(request, {"erro": MENSAGENS[estado]}, 410 if estado != "inexistente" else 404)
    form = await request.form(max_files=MAX_ARQUIVOS)
    arquivos: list[tuple[str, bytes]] = []
    for item in form.getlist("arquivo"):
        if not hasattr(item, "read"):
            continue
        nome = Path(item.filename or "arquivo.pdf").name[:180] or "arquivo.pdf"
        conteudo = await item.read()
        if not conteudo:
            continue
        if len(conteudo) > teto_bytes():
            return _resposta(request, {"erro": f"{nome} passa do limite de {teto_bytes() // 1048576} MB."}, 413)
        arquivos.append((nome, conteudo))
    if not arquivos:
        return _resposta(request, {"erro": "Nenhum arquivo recebido (campo 'arquivo')."}, 400)
    estado, pedido = consumir(ident)
    if estado != "ok":
        return _resposta(request, {"erro": MENSAGENS[estado]}, 410)
    resultado = await enviar(pedido, arquivos, fabrica_cliente)
    return _resposta(request, resultado, 200 if resultado["criados"] else 502)
