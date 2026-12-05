# mcp-seipro — Contexto para Claude Code

## O que é

MCP Server para o SEI (Sistema Eletrônico de Informações) via API REST mod-wssei v2 + scraper HTTP do frontend web (modo híbrido).
~116 tools cobrindo processos, documentos, tramitação, assinatura, blocos, marcadores, acompanhamento, credenciamento, modelos e mais.
Funciona com qualquer instância SEI que tenha o módulo mod-wssei v2 instalado.

## Stack

- Python 3.11+, FastMCP (mcp SDK 1.12+), httpx, BeautifulSoup, markdownify, pdfplumber, pytesseract
- Transport: stdio (local) ou Streamable HTTP + OAuth (remoto: `https://mcp.seipro.io`, na VPS KVM4)
- Configuração: variáveis de ambiente (SEI_URL, SEI_USUARIO, SEI_SENHA, SEI_ORGAO)

## Produção (mcp.seipro.io)

- Roda na VPS Hostinger KVM4 desde 2026-10-24: pilha em `/srv/mcp-seipro`, publicação com `/srv/mcp-seipro/deploy/deploy.sh [commit]` como root, depois de `git pull` no clone `/home/pedro/mcp-seipro`. Arranjo completo em `deploy/README.md`.
- **Nunca `railway up` no projeto `mcp-seipro` do Railway**: o serviço de lá é o proxy de transição (`deploy/railway-proxy/`), e o upload do código abriria um segundo servidor com outro `JWT_SECRET`.
- `JWT_SECRET` (em `/srv/mcp-seipro/env/app.env`) sela tokens e clientes OAuth: trocá-lo desconecta todo mundo. O guia de Railway do README é para instâncias de terceiros.
- DNS de `seipro.io` na Cloudflare (token em `~/.config/cloudflare/pedrohsoares.env` no Mac do Pedro).

## Arquivos principais

- `src/mcp_seipro/server.py` — FastMCP server com ~116 tools + helpers (_resolver_documento, _resolver_processo)
- `src/mcp_seipro/sei_client.py` — Cliente REST assíncrono para mod-wssei v2 (auth automática, auto-reauth 401/403, cache de metadados TTL 1h)
- `src/mcp_seipro/sei_web_client.py` — Cliente HTTP scraper do frontend web do SEI (login SIP, sessão persistente, parser de inbox/árvore/histórico)
- `src/mcp_seipro/html_utils.py` — html_to_text, html_to_markdown, pdf_to_text, pdf_to_markdown (com OCR fallback), sanitize_iso8859
- `src/mcp_seipro/sei_styles.py` — Dicionário de 39 estilos CSS do SEI + helpers (html_referencia_sei, html_destinatario)

## Convenções importantes

### API do SEI
- O `protocoloFormatado` (número SEI que o usuário vê) é DIFERENTE do `id` interno do documento
- A pesquisa Solr (`/processo/pesquisar?palavrasChave=`) funciona em produção para resolver número SEI → processo → id
- Documentos recém-criados podem não estar indexados no Solr ainda
- Paginação usa `start` como número de PÁGINA (0-indexed), não offset
- `listar_usuarios` filtra por unidade com parâmetro `unidade={id}` (a API ignora `filter` para nomes)
- `assuntos` no `criar_processo` precisa ser JSON: `[{"id":"876"}]`
- `alterar_processo` exige TODOS os campos (busca dados atuais primeiro)
- Hipóteses legais com sufixo (S) = sigiloso, sem = restrito

### Estilos CSS do SEI para documentos
- Corpo de Despachos: `Paragrafo_Numerado_Nivel1` (autonumera 1. 2. 3.)
- Títulos de Notas Técnicas: `Item_Nivel1/2/3/4` (≈ H1/H2/H3/H4)
- Alíneas: `Item_Alinea_Letra` — NUNCA escrever a) b) no texto
- Incisos: `Item_Inciso_Romano` — NUNCA escrever I - II - no texto
- Destinatário: `Texto_Alinhado_Esquerda` com span `ancoraSei interessadoSeiPro data-id`
- Referências SEI: span `ancoraSei` com `id="lnkSei{id_documento}"`
- `sei_editar_secao` preenche seções somenteLeitura automaticamente

### Compatibilidade de versão do mod-wssei
- **Todos os ~116 endpoints existem desde o mod-wssei 2.0.0** (SEI 4.0.x)
- Única exceção: `sei_listar_relacionamentos` (`GET /processo/{id}/relacionamentos`) requer **mod-wssei 3.0.2+** (SEI 5.0.x)
- Tabela de compatibilidade SEI ↔ mod-wssei:
  - SEI 4.0.x → mod-wssei 2.0.x (131 endpoints)
  - SEI 4.1.1 → mod-wssei 2.2.0 (131 endpoints, correções de bugs)
  - SEI 5.0.x → mod-wssei 3.0.1 (131 endpoints, compat PHP 8.2)
  - SEI 5.0.x → mod-wssei 3.0.2 (132 endpoints, +relacionamentos)
- Diferenças entre versões são majoritariamente correções de bugs e encoding, não endpoints novos
- v3.0.x corrigiu `iconv()` → `mb_convert_encoding()` para compatibilidade PHP 8.2
- v3.0.2 adicionou campo `dataHora` na resposta de `listar_assinaturas`
- Se um endpoint falhar com erro inesperado, usar `sei_versao` para verificar a versão instalada
- Funcionalidades que dependem do core SEI (ex: credenciamento) podem não funcionar se o órgão não habilitou processos sigilosos

### Arquitetura híbrida REST + Web scraper
- **SEIWebClient** (sei_web_client.py) faz login via formulário SIP, captura `infra_hash` da cadeia de redirects e mantém sessão persistente
- Login web requer enviar `sbmLogin=Acessar` (par name=value do botão submit) — sem ele o backend PHP ignora o POST silenciosamente
- O token CSRF é dinâmico (`hdnToken<hash>`) e precisa ser capturado do GET inicial da página de login
- `infra_hash` é `sha256(params + sessionSecret)` — válido enquanto a sessão SIP viver, reaproveitado entre chamadas
- Visualização Detalhada forçada via POST `hdnTipoVisualizacao=D` no form de procedimento_controlar
- Especificação extraída do `onmouseover` do link do processo (`infraTooltipMostrar('Especificação','Tipo')`) — disponível INDEPENDENTE da configuração de colunas do painel
- Labels de documentos parseados via regex: "Despacho GPF 2874369" → tipo=Despacho, sigla=GPF, numero=2874369
- Tools que tinham caminho web: `sei_listar_processos`, `sei_arvore_processo`, `sei_listar_documentos`, `sei_listar_atividades`, `sei_consultar_processo` (híbrida)
- **Desde jun/2026 (SSO Microsoft da ANTAQ) o scraper web não loga mais → essas tools rodam por REST por padrão.** O caminho web virou opt-in via `SEI_WEB_SCRAPER=1` (gate `_web_scraper_enabled()` no server.py). Bug corrigido nesse processo: `listar_atividades` REST exige o param `procedimento` (não `protocolo`)

### List view enxuta de `sei_listar_processos` (para consumo por agente)
- `src/mcp_seipro/shaping.py` (`shape_processo_resumido`) converte o payload bruto da wssei (payload de tela de detalhe, ~28 flags "S"/"N", ciências = 29% dos bytes) numa list view tipada. Reduz ~82% o payload. Spec: `docs/spec_listar_processos.md`, testes: `tests/test_shaping.py`
- **D-1 (crítico):** `usuarioAtribuido`/`unidade` de topo da wssei NÃO é a atribuição na unidade consultada. `atribuido_unidade_atual` é derivado resolvendo por id contra `dadosAbertura.unidades[i]`↔`lista[i]` (paralelos) + regra "aberto só na unidade" + `atributos.unidade`. **Exige `sei_trocar_unidade` antes**, senão vem `null`
- Flags viram boolean; textos passam por `html.unescape`; `prazo` extraído em ISO; hex removido do nome do marcador. `incluir_detalhe=true` reanexa ciências/anotações; `apenas_contar=true` dá contagem barata
- `sei_resumo_processos` mantém REST direto (precisa dos flags estruturados de status para agrupamento)
- Cache in-memory TTL 1h no SEIClient para: `pesquisar_tipos_processo`, `listar_unidades_usuario`, `pesquisar_marcadores`

### WAF / Cloudflare (sei.antaq.gov.br) — bloqueio de borda
- Desde a migração SEI 3.1 → 5 (jun/2026), **todo o domínio sei.antaq.gov.br está atrás de um Cloudflare Managed Challenge** (header `cf-mitigated: challenge`, página "Just a moment...", `server: cloudflare`)
- Afeta REST (`/sei/modulos/wssei/...`) E o frontend web (`/sip/login.php`, `/sei/`) — as DUAS metades da arquitetura híbrida
- O 403 vem da BORDA, antes de chegar ao wssei → ocorre com QUALQUER credencial. **Não é erro de login, de versão do mod-wssei nem do MCP** — nenhuma mudança de código resolve
- Browsers passam automaticamente (executam o JS challenge e obtêm cookie `cf_clearance`); clientes httpx/sem-JS levam 403
- Diagnóstico rápido: `.venv/bin/python scripts/diag_conectividade.py`
- Código já detecta e levanta `SEICloudflareBlocked` (REST) / `RuntimeError` claro (web) em vez de 403 opaco
- **Correção definitiva (lado ANTAQ/infra)**: regra de bypass no Cloudflare para `/sei/modulos/wssei/` (e `/sip/login.php` se usar scraper), idealmente com header secreto; depois configurar `SEI_EXTRA_HEADERS`
- Escape hatch temporário/frágil: `SEI_CF_CLEARANCE` (cookie do browser, expira e é atrelado a IP+UA)
- **Transporte auto-detectável (multi-órgão), `SEI_TRANSPORT`**:
  - `auto` (PADRÃO) — começa em httpx; ao detectar o desafio do Cloudflare (`_handle_cloudflare` → `_is_cloudflare_challenge`), **escala sozinho** para o browser (Playwright) via `_escalate_to_browser`, re-autentica e refaz a chamada. **Órgãos sem WAF nunca escalam — funciona como sempre funcionou.** Se o Playwright não estiver instalado, levanta `SEICloudflareBlocked` (genérico, sem hardcode de órgão).
  - `httpx` — força httpx (nunca escala). `browser` — força o Chromium desde o início (pula a 1ª tentativa httpx; útil em deploy dedicado a um órgão sabidamente atrás de CF).
  - `browser_transport.py` roteia o REST por um Chromium real que resolve o desafio; serializa chamadas, pesado. Extra `playwright` + `playwright install chromium`; na imagem `--build-arg INSTALL_BROWSER=true` (a instância oficial usa). Testes: `tests/test_transport.py`. Cobre só o SEIClient REST — o SEIWebClient (scraper, opt-in) ainda cai no CF.

### WAF do Cloudflare bloqueia ESCRITA por conteúdo (distinto do desafio)
- Além do Managed Challenge, o Cloudflare da ANTAQ tem **managed rules (WAF) que inspecionam o CORPO do POST**. O `POST /documento/secao/alterar` leva **403 "Attention Required"** quando o HTML das seções casa um padrão do ruleset — ex.: o conteúdo real de um template de Despacho. Payload benigno (mesmo grande, 22KB) passa; por isso "alguns docs editam, outros dão 403"
- É **bloqueio DURO** (`server: cloudflare`, 403, sem `cf-mitigated: challenge`) → o **browser-transport NÃO contorna** (ele passa o *challenge*, não o *managed-rule block*). Detectado por `_is_cloudflare_waf_block` → levanta `SEICloudflareBlocked` com mensagem específica de WAF; não re-autentica à toa
- **O gatilho é QUALQUER cor hexadecimal em atributo `style`** — não é o base64, não é o tamanho. Medido ao vivo em 30/07/2026 no doc 2979052 (NT 105). Refutou as hipóteses anteriores: 60 KB de HTML benigno **passa**; 21 KB de texto liso no lugar do brasão **bloqueia**. Primeiro caso isolado: `#333` do rodapé (seção dinâmica 742), em `<hr style="…border-top:medium double #333" />` — trocar por `black` passa; remover `double`, `medium` ou os `;` não resolve. Segundo caso, no dia seguinte: dois `color:#000000` no corpo (seção 740) deixaram o documento inescrevível de novo. É falso-positivo de managed rule sobre o `#` (marcador de comentário SQL) dentro de atributo — vem do template do SEI **e** de conteúdo colado, então não é problema de um documento só
- **Bissecção por prefixo mente; use remoção por janelas.** Truncar prefixo corta no meio de tag/palavra e produz fronteira artificial (num caso o limite caiu em `oportunam|ente`). Remover janelas de mesmo tamanho em offsets diferentes distingue o que interessa: se só uma ou duas remoções fazem passar, há culpado local; se quase todas passam, é score acumulativo. Foi assim que as duas cores `#000000` apareceram. Vale também checar **determinismo** (repetir o mesmo payload 3×) antes de concluir qualquer coisa — evita ler flutuação de score como padrão
- **Correção estrutural** (`sei_editar_secao`): seções com `DinamicaSecaoDocumento == "S"` vão **VAZIAS** no POST, sempre — não como fallback. `EditorRN::montarConteudoSecao` (core do SEI, idêntico em 3.1.7 e 5.0.x) usa `ConteudoOriginal` **lido do banco** para seção dinâmica e nem consulta o que veio no POST. Reenviá-las era mandar ~45% de bytes que o servidor descarta — e era por ali que o gatilho entrava. Critério é `SinDinamica`, **não** `somenteLeitura`: uma seção `somenteLeitura='S'` com `SinDinamica='N'` cai no ramo `else` e grava o que enviamos, então esvaziá-la **apagaria** a seção. Verificação pós-escrita relê e falha alto se alguma dinâmica voltou vazia (o SEI não regenerou)
- **Correção definitiva (lado ANTAQ/infra):** exceção de WAF para `/sei/modulos/wssei/` (ou desabilitar as managed rules nesse path). Verificado ao vivo 01/07/2026 no proc de teste 50300.018905/2018-67
- `_request` agora inclui o **corpo da resposta** no erro HTTP (`_raise_http_with_body`) — antes o `raise_for_status` engolia o `mensagem`/`exception` do wssei (ex.: "Conteúdo do documento incompleto")

### Normalização de entidades + escada de tentativas em `sei_editar_secao`
- **Entidades HTML são desescapadas antes do POST** (`normalizar_entidades_html` em html_utils.py) em TODAS as seções — inclusive nas relidas do próprio SEI, que é onde elas nascem e se acumulam a cada ciclo ler→reenviar. O SEI aceita UTF-8 literal. `&nbsp;` → ` ` (sobrevive ao ISO-8859-1). As **estruturais** (`&lt; &gt; &amp; &quot; &apos;` + numéricas equivalentes) são preservadas — desescapá-las viraria texto em marcação. Validado ao vivo: payload do doc 2953648 saiu com **zero** entidades
- **Sonda de WAF não-destrutiva** (`_waf_localizar_gatilho`): a chave é que `EditorRN::adicionarVersaoInterno` valida `versao` contra a última do documento e **lança a exceção ANTES de qualquer escrita** (o wssei manda `SinIgnorarNovaVersao='N'`). Logo, um POST com `versao=999999999` atravessa o WAF com o **corpo real** e o SEI o recusa sem tocar no documento. Isso permite bissectar o gatilho em produção sem o risco que inviabilizava a ideia (gravar conteúdo truncado). No 403-WAF a tool esvazia uma seção por vez até o corpo passar, depois bissecta por prefixo dentro da culpada, e reporta seção + posição + trecho. Limitado a `_MAX_SONDAS_WAF=14` e best-effort — diagnóstico nunca mascara o erro original
- **Envio parcial é impossível** — verificado no core: `adicionarVersaoInterno` compara a contagem de seções enviadas com a do banco e lança `Conteúdo do documento incompleto` se vier menos, além de exigir cada `idSecaoModelo` presente. Não existe PATCH de uma seção só; a docstring está certa
- **`dry_run=True`** devolve o payload exato (todas as seções normalizadas + bytes por seção + total) sem POST — isola o gatilho numa chamada só
- **Degrau 2 da escada: cores hexadecimais → `rgb()`.** No 403-WAF, `_converter_cores_hex` reescreve as cores **só dentro do valor de `style`** e refaz o POST; a troca renderiza idêntico. Restringir ao `style` é obrigatório: um regex solto casaria entidades numéricas (`&#233;`) e corromperia o texto. Validado ao vivo — tentativa 1 barrada, tentativa 2 com `rgb()` gravou
- **Âncora SEI: o TEXTO do link tem que ser o `protocoloFormatado` do id.** `EditorRN::processarLinkProtocolo` compara `arrProtocolos[id]` com o texto e, se diferirem, **descarta a tag** deixando só o texto. `idProtocolo` abrange **processos**, não só documentos — `<a id="lnkSei2378553">50300.004460/2024-86</a>` é válido porque 2378553 é o id do processo
- **`validar_referencias=True`** (padrão) parte do TEXTO do link (que é o que o usuário vê) e pergunta ao SEI qual id lhe corresponde. **Não opina sobre âncora de processo** (texto `NNNNN.NNNNNN/AAAA-NN`): a rota de consulta é de documento, e a versão anterior avisava nesses casos por colisão de namespace — chegou a induzir a "correção" de uma âncora correta, que o SEI então descartou e o link sumiu do documento. Avisos vão em `_avisos`, nunca bloqueiam a edição
- **`idSecaoModelo` inexistente não vira mais falso sucesso**: antes o POST gravava as seções atuais (no-op) e retornava sucesso. Agora: erro se NENHUM modelo informado existe (com a lista dos disponíveis); aviso em `_avisos` se só alguns

### Resolver nº SEI → id interno sem Solr
- `GET /documento/interno/formatado/consultar/{protocoloFormatado}` (ProtocoloRN::consultarRN0186) resolve **direto no banco** → funciona para documento **recém-criado**, que o Solr ainda não indexou. É a estratégia 1 de `_resolver_documento` (Solr virou a 2, id direto a 3)
- Retorna `idDocumento` (id interno), `nomeDocumento`, `protocolo` (= idProcedimento). NÃO devolve o discriminador I/X — o tipo vem da listagem do processo
- Validado ao vivo em SEI 5.0.4 / wssei 3.0.2: `2953648` → `3242105`

### `sei_listar_documentos`: ordem, paginação e list view
- A listagem do wssei é sempre ASC por sequência e **sem parâmetro de ordem** (`setOrdNumSequencia(ASC)`); `start` é PÁGINA. Para `ordem='desc'` ou offset alto, o cliente pagina o processo inteiro (`listar_documentos_todos`, teto de 25 páginas) e ordena client-side
- A resposta do wssei traz `total` (`getNumTotalRegistros`) — exposto como `total`, com `retornados`/`truncado`
- `resumido=True` (padrão) → id, protocoloFormatado, tipo, tipo_documento, unidade, nome, assinado, cancelado, acesso. O bruto (`resumido=False`) estoura a janela em processos grandes. **Não há data na listagem** — o wssei não a devolve nesse endpoint; use `sei_consultar_documento_interno` (campo `dataElaboracao`)

### Upload de documento externo por base64
- `sei_criar_documento_externo` aceita `arquivo_base64` + `nome_arquivo` (aceita data URI) além de `arquivo_path` — que só serve para arquivos no disco do SERVIDOR onde o MCP roda. `alterar_documento_externo` idem, via `arquivo_bytes`
- `_post_multipart` no cliente dá ao upload o mesmo tratamento de borda/re-auth do `_request` (antes o upload usava `_client.post` cru e engolia Cloudflare/403)
- Teto: `SEI_MAX_UPLOAD_BASE64_MB` (padrão 50 MB). O limite do SEI **não** serve de teto prático — na ANTAQ `SEI_TAM_MB_DOC_EXTERNO` = **5124 MB**

### 403 do WAF ≠ 403 de autenticação
- Os dois chegam como 403 e pedem ações OPOSTAS. `SEIAcessoNegado` (nova exceção) é levantada quando o 403/401 sobrevive à re-autenticação e o corpo é JSON do wssei → é o SEI recusando (unidade/permissão). Se o corpo não é JSON e `server: cloudflare`, vira `SEICloudflareBlocked` (borda)
- As respostas de erro das tools agora trazem `erro_origem` (`cloudflare_waf` | `cloudflare_borda` | `sei_acesso`) e `erro_acao` (`_classificar_erro` no server.py)

### Resolução de id nas tools de seção (número SEI ≠ id interno)
- `sei_listar_secoes` e `sei_editar_secao` agora resolvem via `_resolver_documento` (igual `sei_ler_documento`) — antes tratavam o argumento como id interno cru → passar um `protocoloFormatado` retornava **outro documento silenciosamente** (colisão de namespace: ambos são inteiros de magnitude parecida)
- Ambas ecoam `_documento_resolvido` ({id_documento, nome, protocoloFormatado, idProcedimento}) — `nomeDocumento` (ex.: "Despacho 2949729") é o rótulo mais inequívoco. No `consultar_documento_interno`, o campo `protocolo` é o **idProcedimento** (não o nº do doc), e o nº SEI do doc sai do fim de `nomeDocumento`

### Tool annotations e o gate de aprovação do cliente ("No approval received")
- O "No approval received" é o **gate de aprovação por-ferramenta do CLIENTE** (ex.: Claude.ai), NÃO do código nem do SEI. O servidor não tem flag de "requires confirmation" — só sinaliza via **tool annotations** (hints MCP). Claude.ai **não suporta elicitation** → confirmações têm que ser parâmetro (ex.: `confirmar_acesso_restrito`), nunca prompt interativo
- `_aplicar_tool_annotations()` (fim do server.py) aplica `title` e `ToolAnnotations` às ~116 tools por **convenção de nome** (`sei_<verbo>_...`), sem anotar decorators à mão: leitura (`listar/pesquisar/consultar/buscar/ler/arvore/gerar/baixar/estilos/resumo/versao/parametros/verificar/historico/sugestao`) → `readOnlyHint=true` (cliente tende a auto-aprovar); escrita que apaga, sobrescreve ou não se desfaz (`excluir/remover/retirar/cancelar/cassar/renunciar/desativar/alterar/editar/assinar/enviar/concluir`) → `destructiveHint=true` (critério do diretório da Anthropic: "modifica ou apaga dado"; o cliente sempre pede confirmação); `alterar/editar` também `idempotentHint=true`; escritas aditivas (criar, incluir, anotar, registrar…) → `destructiveHint=false`. Todas com `openWorldHint=true`. Respeita annotation já declarada no decorator. **Tool nova precisa de título em `_TITULOS_TOOLS`** — o teste falha sem ele. Testes: `tests/test_annotations.py`, `tests/test_texto_ao_modelo.py` (instruções/descrições/respostas descrevem, não mandam o modelo usar memória)
- Diretório de conectores da Anthropic: avaliado em set/2026 e **descartado** — a policy exige ser dono (ou proxy autorizado) da API chamada, e o SEI é dos órgãos. A parte técnica (OAuth DCR+PKCE, 401 com `resource_metadata`, Streamable HTTP) já atendia. Política de privacidade do MCP: `PRIVACY.md`
- Ressalva: annotations são *hints* — muitos clientes pedem aprovação em escrita de qualquer forma. Correção garantida do prompt é do lado do usuário: marcar o conector como "Permitir sempre" no Claude.ai

### Estado verificado (atualização) — SEI 5.0.4 / wssei 3.0.2
- **REST login/senha via `/autenticar` VOLTOU A FUNCIONAR.** O bug `ConfiguracaoMdWSSEI not found` (abaixo) foi corrigido pela TI da ANTAQ. No transporte `auto` (padrão) o MCP detecta o CF e escala p/ browser sozinho — validado: token + `versao` {sei:5.0.4, wssei:3.0.2} + 258 unidades
- **O Cloudflare CONTINUA ativo na borda** → httpx puro leva 403, e o modo `auto` escala automaticamente (ou regra de bypass no WAF, ainda pendente)
- **Login do frontend web virou SSO Microsoft (Entra ID).** A página `/sip/login.php` só expõe "Entrar com Microsoft" (`acaoLogin(11,'Microsoft')` → `login_sso.php`); NÃO há mais campos usuário/senha. POST local é rejeitado. → O **scraper web (SEIWebClient) ficou inoperante**; usar REST. O REST `/autenticar` NÃO é afetado (caminho de auth separado, ainda aceita login/senha local)
- Automatizar o login Microsoft via Playwright esbarra em MFA/2FA + Conditional Access (IP de datacenter) — frágil e desnecessário pro core. Se o scraper for mesmo necessário, padrão viável é persistir sessão (`storage_state`) após login manual, não automação headless de senha

### Bug de instalação do wssei no SEI 5 da ANTAQ (lado servidor) — RESOLVIDO
- (Histórico) Pós-migração SEI 5 (jun/2026), `POST /autenticar` retornava **500** mesmo passando o Cloudflare: `Class "ConfiguracaoMdWSSEI" not found` em `MdWsSeiUsuarioRN.php:88` (`getTokenSecret()`)
- Causa: o arquivo de config do módulo (`<raiz>/sei/config/mod-wssei/ConfiguracaoMdWSSEI.php`) não foi recriado na migração — não é versionado (`.gitignore` do pengovbr/mod-wssei), é criado copiando `ConfiguracaoMdWSSEI.exemplo.php` (passo 6 do `docs/INSTALACAO.md`)
- Ocorria ANTES de validar credenciais → "falha com qualquer credencial". Corrigido pela TI da ANTAQ (arquivo recriado). Mantido aqui como referência caso reincida após updates do módulo

### Segurança do modo HTTP (OAuth, deploy remoto)
- `auth.py`: tokens são **AES-256-GCM** (`s2.` + nonce‖ciphertext, chave via HKDF de `JWT_SECRET`), não mais base64+HMAC — a senha ficava legível no token. `JWT_SECRET` < 32 bytes → servidor não sobe
- Access 1 h, refresh 14 d **rotativo** (reuso fora de 30 s revoga a sessão inteira), teto de sessão 30 d. `/revoke` derruba a sessão (`sid`). Revogação e uso único do refresh ficam em **SQLite** (`revogacoes.py`, caminho `SEI_REVOGACOES_DB`, padrão `/var/lib/sei-pro/revogacoes.sqlite3`; ids gravados como sha256, arquivo 0600) → sobrevivem a restart e valem entre processos
- **Cache de clientes por sessão** (`_obter_cliente_sessao` no server.py): com `stateless_http` o SDK recria o lifespan a CADA request (`StreamableHTTPSessionManager._handle_stateless_request` → `app.run`), então guardar cliente no lifespan não tem efeito e cada tool fazia um `/autenticar` novo. A cache é de módulo, chave `(tipo, sid, sha256(credenciais))`, TTL `SEI_CLIENT_CACHE_TTL` (600 s) e teto `SEI_CLIENT_CACHE_MAX` (200). Despejado só fecha após carência (pode estar em uso por request concorrente). Revogação continua valendo: o token é reaberto a cada chamada antes de consultar a cache. Testes: `tests/test_isolamento_multiusuario.py`, `tests/test_ciclo_vida_sessoes.py`
- `HOST` (padrão `127.0.0.1`, para proxy reverso no mesmo host); o Dockerfile define `HOST=0.0.0.0`
- `client_id` do registro dinâmico é **selado** (`c2.` + metadados criptografados) → sobrevive a restart sem banco. Sem isso, com access curto, todo deploy forçaria relogin
- `redirect_uri` só https em `OAUTH_ALLOWED_REDIRECT_HOSTS` (padrão claude.ai, claude.com) ou http loopback. A tela de login mostra cliente e destino; tudo escapado e servido com CSP sem script
- `seguranca.py`: URL do SEI no login exige https, host em `SEI_ALLOWED_HOSTS` (se definido) e IPs só públicos (anti-SSRF). `SEI_EXTRA_HEADERS`/`SEI_CF_CLEARANCE` só vão ao host de `SEI_URL` (ou `SEI_SECRET_HOSTS`)
- `arquivo_path` desabilitado em modo HTTP (era leitura arbitrária de arquivos do servidor, ex. `/proc/self/environ`). Testes: `tests/test_seguranca_http.py`
- **Bloqueio de usuários (lista compartilhada com FIPLAN RR e SGP2RR)**: `bloqueios.py` lê `MCP_BLOQUEIOS` (padrão `~/mcp-compartilhado/bloqueados.json`; chave = login em minúsculas ou CPF só com dígitos). `_abrir_token` recusa token (access e refresh) cujo `sei_usuario`/`sub` esteja na lista, então o bloqueio vale no próximo pedido, sem estado; `login_submit` recusa com 403. Sem o arquivo, ninguém é bloqueado. Administração (`admin_bloqueios.py` + tools `sei_admin_bloqueios`, `sei_admin_bloquear`, `sei_admin_desbloquear`, só modo HTTP): administradores = logins do SEI em `SEI_ADMINS` (padrão `admins.txt` na pasta da auditoria, ex. `/var/lib/sei-pro/admins.txt`); prévia sem `confirmar=true`; não bloqueia a si nem outro admin; verbo `admin` cai na auditoria como escrita. Não há sessão a derrubar (sem estado): o token cai no próximo pedido. A lista de usuários vem da auditoria (só escritas). Testes: `tests/test_bloqueios.py`, `tests/test_admin_bloqueios.py`

### Formulários em ISO-8859-1 (`SEI_FORM_CHARSET`)
- O wssei repassa os campos de formulário **crus** ao núcleo do SEI (`getParam` não converte), que grava em ISO-8859-1. Campo enviado em UTF-8 vira `AdministraÃ§Ã£o` no banco — e na assinatura o cargo deixa de casar com o cadastro ("Cargo/Função … não está associado com este usuário"). Validado ao vivo em SEI 5.0.5 / wssei 3.0.4 (sei.rr.gov.br)
- `_request` converte todo `data=dict` em corpo urlencoded ISO-8859-1 (`_codificar_formulario`); multipart idem nos campos (`_campos_multipart`). Tipografia fora do Latin-1 (– — “ ” …) é transliterada, não escapada: em campo de texto puro uma entidade apareceria literal
- **JSON não precisa**: `secao/alterar` manda as seções via `json.dumps` (ASCII com `\uXXXX`), e o `json_decode` do PHP + conversão do wssei já entregam o texto certo — por isso a edição de seção nunca corrompeu acentos
- `SEI_FORM_CHARSET=utf-8` restaura o envio antigo (para instalação que já converta do lado do servidor). O browser transport respeita `content=`; upload multipart via browser segue em UTF-8 (limitação do FormData)
- Cargo (`_resolver_cargo`): o SEI assina pelo NOME exato do cargo da lista `/assinante/listar` (que depende da unidade ativa — por isso é resolvido DEPOIS de `_ativar_unidade_geradora`). Aceita o id da lista ("7376"), o nome exato (precedência: "Diretor do …" × "Diretora do …") ou parte única do nome; ambíguo/inexistente não assina e devolve `cargos_disponiveis`. Vale para documento e blocos. Testes: `tests/test_cargo_e_blocos_assinatura.py`
- Assinatura: `IdUsuario`/`IdOrgao` vêm do `loginData` do mesmo login (o `AssinaturaRN` exige ambos). `_ativar_unidade_geradora` troca para a unidade geradora **só se** o usuário tiver acesso a ela, e é melhor-esforço — documento de outra unidade ou falha de consulta não bloqueiam; o SEI decide. Testes: `tests/test_codificacao_formulario.py`, `tests/test_assinatura_unidade.py`

### Alterar documento APAGA o que não for enviado
- `MdWsSeiDocumentoRN::encapsulaDocumento` (wssei 3.0.4) grava todos os campos a partir do POST: o que faltar vira nulo/vazio — descrição, nível de acesso ("Nível de acesso local não informado"), hipótese, grau de sigilo, observação, assuntos (lista vazia), interessados, destinatários, tipo de conferência e, no externo, número, série, data de elaboração e remetente
- `alterar_documento_interno`/`_externo` consultam o documento primeiro e reenviam tudo (`_payload_alteracao`), trocando só o informado. Tornar público limpa hipótese e grau; restrito limpa grau. Testes: `tests/test_alterar_documento_preserva.py`
- Mudar nível de acesso (`_alterar_nivel_documento` no server.py): `nivel_acesso` aceita publico/restrito/sigiloso ou 0/1/2; `hipotese_legal` aceita id ou nome (normalizado, contra `/hipoteseLegal/pesquisar?nivelAcesso=`). Restrito/sigiloso sem hipótese, ou com nome ambíguo, NÃO altera nada e devolve `hipoteses_disponiveis` — mesmo padrão do cargo na assinatura (Claude.ai não tem elicitation). Testes: `tests/test_nivel_acesso_documento.py`

### Rotas do wssei 3.0.x com defeito ou nome enganoso (contornadas no cliente)
- `GET /usuario/unidades` sem `usuario` → o SIP devolve TODAS as unidades do sistema (6.232 em sei.rr.gov.br, ~860 KB). Com `usuario`, devolve as do usuário MENOS a unidade atual da sessão. `listar_unidades_usuario` manda `usuario=_id_usuario` e repõe a atual (`atual: true`); `IdUnidadeAtual` do `loginData` alimenta `_unidade_ativa` já no login (antes só após `trocar_unidade`), e trocar de unidade invalida o cache
- `GET /processo/verifica/acesso/{protocolo}`: a closure nunca lê `{protocolo}` da rota → sempre "Processo não encontrado!". `verificar_acesso` cai para `GET /processo/consultar/{id}`, que aplica as mesmas regras de acesso
- `GET /processo/listar/unidades/{id}` conta processos RELACIONADOS (`RelProtocoloProtocolo`) e devolve `{"unidades": N}`. As unidades de abertura vêm de `dadosAbertura` em `GET /processo/{id}`; `listar_unidades_processo` extrai id, sigla e "atribuído a"
- `sei_listar_secoes` omite por padrão o conteúdo das seções dinâmicas (brasão base64 ≈ 750 KB); `incluir_dinamicas=true` devolve tudo
- Busca sem acento/ordem (`_normalizar_busca`) também em `sei_pesquisar_tipos_documento` (lista inteira em cache 1 h) e `sei_listar_unidades(filtro=)`. `_resolver_processo` tenta o separador do dígito trocado (`2026-08` ↔ `2026.08`)
- `sei_consultar_documento_interno`: metadados do documento gerado (assuntos, interessados, destinatários, observação), que antes não tinham tool

### Converter documento (`sei_converter_documento`)
- O SEI não troca o tipo de um documento. A tool cria outro do tipo pedido no mesmo processo e copia o conteúdo por PAPEL da seção (`_papel_secao`: principal | destinatario | assunto | vocativo | outra), não por `idSecaoModelo` — modelos de tipos diferentes têm ids diferentes (em RR, Despacho 461–470, Ofício 3157–3167). Papel sai de `PrincipalSecaoDocumento`, dos marcadores do modelo (`@..._destinatario@`, `@vocativo_destinatario@`) e do texto ("Ao Senhor", "Assunto:", parágrafo curto terminado em vírgula)
- Se o destino tem seção de vocativo e a origem não, o primeiro parágrafo curto terminado em "," do corpo vira vocativo. Seções do destino com marcador `@x@` ou "Digite aqui" que ficaram sem conteúdo são limpas. Seções dinâmicas/somente leitura nunca são enviadas
- A criação não aceita hipótese legal nem assuntos: depois do conteúdo, `copiar_metadados_documento_interno` grava no novo documento o payload completo da ORIGEM (nível, hipótese, assuntos, interessados, destinatários, observação). O original não é excluído (a API não tem rota). Testes: `tests/test_converter_documento.py`

### Unidade por requisição e número SEI × id interno (CRÍTICO)
- O wssei refaz o login A CADA requisição (o token carrega sigla+senha+órgão; `TokenValidationMiddleware` → `autenticarToken`). A "unidade atual" vem da ÚLTIMA unidade usada pelo usuário em QUALQUER lugar (`SessaoSEI::trocarUnidadeAtual` persiste) — outra conversa ou a tela do SEI mudam a unidade desta sessão no meio de uma operação. O middleware aceita o cabeçalho `unidade` e chama `alterarUnidadeAtual` antes da rota: `_get_headers` o envia sempre que a sessão escolheu uma unidade (`_unidade_escolhida`, definida em `trocar_unidade`); login novo não a sobrescreve
- `_resolver_documento`: `consultarDocumentoInternoFormatado` acha o número em QUALQUER unidade e só depois checa acesso. Só "não encontrado" autoriza tratar o número como id interno (estratégia 3); outro erro = o documento existe mas a unidade não o vê → erro explícito. Visto ao vivo: sem acesso ao despacho 24847106, o número caiu como id interno num Empenho de outra secretaria. Testes: `tests/test_unidade_e_resolucao.py`

### Prazos e pendências (`sei_listar_prazos`, `sei_listar_pendencias`)
- Fonte: itens de `/processo/listar` (caixa da unidade, `start` = página de 50). Prazo = `status.retornoData.dataProgramada` (retorno programado; `MdWsSeiProcedimentoRN` também dá `retornoAtrasado`) ou a 1ª data dd/mm/aaaa no texto/nome de um marcador. "Hoje" no fuso `SEI_FUSO_HORARIO` (padrão America/Sao_Paulo)
- Pendências: não lidos = `processoAcessadoUnidade == "N"`; documento novo = `documentoNovo == "S"`; atribuídos a mim = `atribuido_unidade_atual` (shaping) com `id_usuario` = `_id_usuario` ou nome = `loginData.nome`; blocos `A,D,R` com documentos (origem "da unidade" × "recebido de outra unidade"); documentos internos da unidade sem assinatura nos N processos mais recentes (uma consulta por processo, 4 em paralelo). Somente leitura. Testes: `tests/test_prazos_pendencias.py`

### Assinatura em lote, modelos, prazos no texto e marcar prazo
- `sei_assinar_documentos`: `POST /documento/assinar/bloco` (`apiAssinarDocumentos`, `arrDocumento` = ids separados por vírgula) — assina documentos AVULSOS, sem bloco. Ativa a unidade do 1º documento, resolve o cargo e confere depois, por `listar_assinaturas`, se cada um recebeu a assinatura
- `sei_consultar_modelo_documento` / `_processo`: `GET /documento/tipo/template` (`id`, `procedimento`) e `GET /processo/tipo/template` (`id`) — sugestões do órgão para o tipo
- `sei_buscar_prazos_no_texto`: lê os N documentos internos mais recentes (HTML) e extrai datas junto de "até/prazo/data-limite…", datas por extenso e "no prazo de N dias (úteis)" contados da `dataElaboracao`. Não grava nada
- `sei_marcar_prazo`: usa marcador EXISTENTE (padrão "Prazo"); texto "Prazo: dd/mm/aaaa – descrição", que `_prazo_do_processo` reconhece. Não cria marcador sozinho (muda a lista da unidade)
- Pendências: minutas sem assinatura ganham `criado_em`/`dias_sem_assinatura` (via `consultar_documento_interno`, até 40) e vêm das mais antigas para as mais novas. Testes: `tests/test_lote_modelos_prazos.py`
- Rotas do wssei 3.0.4 deliberadamente NÃO usadas: `/documento/incluir` (rota de teste com dados fixos), `/documento/linkedicao` (link preso à sessão PHP do servidor), `/bloco/{id}/anotacao` (duplica as anotações por tipo), `/acompanhamentoespecial/listar` (equivalente às listagens já usadas), `/processo/identificacao/acesso` (pede a senha de novo para sigiloso)

### Auditoria (`auditoria.py`)
- Toda tool de escrita (verbo fora de `_ANNOT_VERBOS_LEITURA`) é envolvida em `_aplicar_auditoria()` e grava uma linha JSON em `SEI_AUDITORIA_LOG` (padrão `/var/lib/sei-pro/auditoria.jsonl`, 0600): ts, usuário SEI, apelido da sessão (sha256 do sid, 12 hex), tool, argumentos, ok/erro, ms
- Conteúdo e segredo nunca entram (`secoes`, `conteudo`, `arquivo_base64`, `senha`…); textos são truncados. `SEI_AUDITORIA=0` desliga. Rotação: logrotate do host. Testes: `tests/test_auditoria.py`

### Limite de uso e página de status
- `limites.py`: janela deslizante de 60 s por sessão OAuth (sid), em memória. `SEI_LIMITE_POR_MINUTO` (60) para toda tool e `SEI_LIMITE_ESCRITAS_POR_MINUTO` (20) para as de escrita; `0` desliga. `_aplicar_limites()` envolve TODAS as tools por fora da auditoria: bloqueada não chega ao SEI, não consome cota e, se for escrita, vai para a auditoria como `"ok": "bloqueado_limite"`. Resposta traz `erro_origem: "limite_de_uso"`
- `GET /status` (público, sem dados de usuário): versão, início, sessões ativas (sids distintos na cache), chamadas nos últimos 5 min, limites e o SEI testado pela rota pública `/orgao/listar` — sem credencial, cache de 30 s para a página não virar amplificador contra o SEI. Testes: `tests/test_limites_e_status.py`

### Envio de arquivos por link de uso único (`sei_preparar_envio`, `envios.py`)
- Problema: o cliente (Claude.ai/ChatGPT) não repassa a uma tool os bytes de um PDF anexado na conversa, e base64 pela resposta do modelo só serve para arquivos pequenos
- `sei_preparar_envio(processo, id_serie, descricao, nivel_acesso, data_elaboracao)` resolve o processo e grava o pedido **selado** (AES-GCM, finalidade `envio`, prefixo `e1.`) com as credenciais da sessão e a unidade escolhida, em SQLite (`SEI_ENVIOS_DB`, padrão `envios.sqlite3` na pasta de `revogacoes`); no banco fica só o sha256 do id do link. Devolve `{BASE_URL}/enviar/{id}` (validade `SEI_ENVIO_MINUTOS`, 30) e um `comando_upload` (curl multipart, campo `arquivo` repetido)
- Dois caminhos: o ambiente de código do assistente (anexos em `/mnt/user-data/uploads` no Claude; precisa de acesso de rede ao domínio do conector) faz o POST e recebe JSON com os números SEI; ou o usuário abre o link e escolhe os arquivos (página sem script, CSP). Uso ÚNICO por envio (até 20 arquivos, `SEI_ENVIO_MAX_MB` por arquivo, padrão 100 — o Cloudflare gratuito corta corpo > 100 MB); envio sem arquivo não consome o link
- **Conferência byte a byte**: cada arquivo recebe `sha256` na chegada; depois de criado, `_conferir` baixa o anexo do SEI (`baixar_anexo`) e compara → `conferido` true/false (false traz `sha256_no_sei`), ou null se o download falhar (o envio não é desfeito). A página mostra o resultado e o hash
- **Nível de acesso**: `nivel_acesso` aceita publico/restrito/sigiloso ou 0/1/2; restrito/sigiloso exigem `hipotese_legal` (id ou nome, via `_resolver_hipotese`) já ao gerar o link — sem ela, nenhum link e a resposta traz `hipoteses_disponiveis`. O id vai no pedido selado e em `idHipoteseLegal` na criação do externo, então o documento nasce restrito. `_conferir_nivel` consulta o documento depois e, se o nível não bateu, corrige com `alterar_documento_externo`; se ainda assim não bater, `aviso_nivel`
- Usuário bloqueado ou sessão revogada depois de gerar o link: recusado. Cada arquivo vira um documento externo (`descrição - nome do arquivo` quando há vários); erro num arquivo não perde os outros. Auditoria: `tool: envio_por_link`. Testes: `tests/test_envios.py`

### Limitações conhecidas
- **Cancelar/excluir DOCUMENTO não existe na API**: o mod-wssei (conferido no master, 3.x) não tem rota nem RN para isso — as únicas rotas "cancelar" são `/bloco/assinatura/{id}/disponibilizacao/cancelar` e `/processo/{protocolo}/cancelar/sobrestamento`. Uma minuta indesejada só sai pela interface web (ou pelo scraper, hoje inoperante por SSO). Não há como fechar esse ciclo de erro do agente sem mudança no módulo
- Cancelar assinatura: a função `DocumentoRN::cancelarAssinaturaInternoControlado` existe no core SEI (linha 4026) mas NÃO está exposta na API REST
- `sei_marcar_nao_lido` usa workaround de enviar processo para a própria unidade
- Upload de doc externo: multipart/form-data com campo `anexo`, requer `dataElaboracao`
- Web scraper aborta se detectar CAPTCHA ou 2FA na página de login
- Colunas da Detalhada dependem da configuração do painel do usuário (mas especificação sempre vem do tooltip)
- `sei_listar_documentos` e `sei_arvore_processo` via web não retornam flags de status (assinado, cancelado, etc.) — para isso usar `sei_consultar_documento_externo` ou `sei_consultar_documento_interno` (REST) por documento

## Ambientes testados

- Produção: https://sei.antaq.gov.br/sei/modulos/wssei/controlador_ws.php/api/v2
- Treinamento: https://treinamentosei.antaq.gov.br/sei/modulos/wssei/controlador_ws.php/api/v2 (instável)

## Plano futuro

Ver `.claude/plans/roadmap.md` para o plano completo de ecossistema (interface web, mobile, SaaS, plugins).
