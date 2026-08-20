# DevFlow

Agente de **triagem e planejamento de issues de software**, construído com
**LangGraph**. Uma issue entra no sistema, passa por **guardrails**, consulta uma
**base RAG local**, recebe **triagem** e **plano**, é **revisada** — e **só termina
depois de uma decisão humana explícita**.

```
START → guardrail_entrada → recuperar_contexto (RAG) → triar → planejar → revisar
            │ (reprovado)                                        ↑     │
            │                                                    │     ▼
            │                                          ┌─── guardrail_saida
            │                                          │          │
            │                                          │          ▼
            │                                          └──── revisao_humana  ⏸ interrupt()
            │                                                     │
            │                          aprovar ──► finalizar ──► END
            │                          revisar ──► planejar
            └──────────────────────────rejeitar ─► encerrar ───► END
```

Não existe caminho até `END` que não passe por `revisao_humana`. O requisito de
aprovação humana é **estrutural**, não uma checagem `if` perdida no meio do código.

## Instalação

```bash
make instalar           # uv sync + destrava o venv (ver "Solução de problemas")
cp .env.example .env    # e preencha ANTHROPIC_API_KEY
```

Sem `make`, o equivalente é `uv sync && chflags -R nohidden .venv` no macOS.

## Atalhos

| Comando | O que faz |
|---|---|
| `make rodar` | analisa a issue com o Claude, interativo |
| `make simular` | idem, sem chave de API |
| `make demo` | pausa o fluxo e mostra como retomar depois |
| `make status` / `make decidir` | inspeciona e conclui a thread pausada |
| `make bloqueio` | issue com injeção de prompt sendo barrada |
| `make studio` | LangGraph Studio no navegador |
| `make grafo` | desenha a topologia no terminal |
| `make teste` | roda a suíte |

Troque a issue com `make rodar ISSUE=data/issues/OUTRA.json`.

## Uso

```bash
# 1) Roda com Claude (precisa de ANTHROPIC_API_KEY), modo interativo
uv run devflow analisar data/issues/ISSUE-1042.json

# 2) Roda sem chave de API, com o motor determinístico
uv run devflow analisar data/issues/ISSUE-1042.json --simulado

# 3) Demonstra a pausa real: o processo termina com o grafo suspenso...
uv run devflow analisar data/issues/ISSUE-1042.json --simulado \
    --thread demo --nao-interativo

# ...e outro processo (outro dia, outra pessoa) retoma de onde parou
uv run devflow status  --thread demo
uv run devflow decidir --thread demo --acao revisar \
    --comentario "Detalhar o rollback da feature flag" --revisor ana --simulado
uv run devflow decidir --thread demo --acao aprovar --revisor ana --simulado

# 4) Guardrail de entrada bloqueando issue com injeção de prompt e segredo
uv run devflow analisar data/issues/ISSUE-1043-suspeita.json --simulado
```

O dossiê final aprovado é gravado em `saidas/<ISSUE>.md`.

## Estrutura

| Arquivo | Responsabilidade |
|---|---|
| `src/devflow/models.py` | Contratos Pydantic: `Issue`, `Triagem`, `Plano`, `Revisao`, `DecisaoHumana` |
| `src/devflow/state.py` | `EstadoDevFlow` — o estado que atravessa o grafo |
| `src/devflow/rag.py` | Base de conhecimento local: indexação de Markdown + busca BM25 |
| `src/devflow/guardrails.py` | Barreiras determinísticas de entrada e saída (sem LLM) |
| `src/devflow/prompts.py` | Prompts, com conteúdo não confiável envelopado em tags |
| `src/devflow/llm.py` | `MotorClaude` (produção) e `MotorSimulado` (offline) |
| `src/devflow/nodes.py` | Um nó do grafo por função + as funções de roteamento |
| `src/devflow/graph.py` | Montagem e compilação do `StateGraph` |
| `src/devflow/cli.py` | CLI: `analisar`, `decidir`, `status` |
| `data/kb/*.md` | Base RAG local (política, arquitetura, testes, runbook, incidentes) |
| `data/issues/*.json` | Issues fictícias de entrada |

## Guardrails

**Entrada** (roda antes de qualquer token ser gasto):
esquema Pydantic · credenciais (bloqueia) · injeção de prompt (bloqueia) ·
PII (mascara) · qualidade mínima (avisa).

**Saída** (roda depois do modelo, antes do humano):
fontes citadas existem mesmo no contexto recuperado (anti-alucinação de
referência) · todo critério de aceite coberto por algum passo · nenhuma
credencial no texto gerado · coerência severidade × prioridade (aviso) ·
plano sem teste reprova.

Guardrail nunca usa LLM: se a barreira que protege o modelo depende do próprio
modelo, ela pode ser convencida a se abrir.

## Visualizando a execução

Três níveis, do mais leve ao mais completo.

### 1. Diagrama do grafo (estático, offline)

```bash
uv run devflow grafo           # Mermaid, também gravado em saidas/grafo.mmd
uv run devflow grafo --ascii   # desenha direto no terminal
```

Cole o `.mmd` em <https://mermaid.live> ou abra num Markdown que renderize
mermaid. Serve para conferir a topologia — em especial que todo caminho até o
fim passa por `revisao_humana`.

### 2. LangGraph Studio (execução passo a passo, no navegador)

**Passo 1 — suba o servidor** e deixe o terminal aberto (fechar derruba o Studio):

```bash
make studio
```

**Passo 2 — abra a interface:**

```
https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024
```

A interface é hospedada pela LangChain e conversa com o servidor local — o
código e os dados não saem da máquina. Pede login LangSmith (conta gratuita).

**Passo 3 — preencha a entrada.** O grafo declara `EntradaDevFlow` como
`input_schema`, então o formulário pede **um único campo**: `issue_bruta`.

⚠️ O erro mais comum aqui é colar o JSON da issue **sem o invólucro**. O
`input_schema` descarta toda chave que não reconhece, o grafo recebe entrada
vazia, e o Studio mostra `Error running graph / No run id`. O payload correto é:

```json
{ "issue_bruta": { ...conteúdo do arquivo da issue... } }
```

Para não errar, gere o payload pronto e copie a saída inteira:

```bash
make entrada                                   # usa ISSUE-1042
make entrada ISSUE=data/issues/OUTRA.json
```

Se a interface mostrar um formulário com o campo `issue_bruta` isolado (em vez
de um editor do objeto inteiro), aí sim cole só o conteúdo do arquivo da issue.

**Passo 4 — envie.** Os nós acendem na ordem
`guardrail_entrada → recuperar_contexto → triar → planejar → revisar →
guardrail_saida` e a execução **para** em `revisao_humana`.

**Passo 5 — responda a decisão humana.** O Studio mostra o dossiê e espera o
valor de retomada. Informe um objeto com as três chaves de `DecisaoHumana`:

```json
{"acao": "aprovar", "comentario": "revisado por mim", "revisor": "ivo"}
```

`acao` aceita `aprovar` (vai para `finalizar` e encerra), `revisar` (volta para
`planejar` e para de novo aqui) ou `rejeitar` (vai para `encerrar`).

Para rodar com o Claude em vez do motor simulado, corrija a chave no `.env` e
suba com `DEVFLOW_SIMULADO= make studio`.

### 3. LangSmith (rastro de cada chamada de modelo)

```bash
export LANGSMITH_TRACING=true
export LANGSMITH_API_KEY=lsv2_...
uv run devflow analisar data/issues/ISSUE-1042.json
```

Cada nó vira um span em <https://smith.langchain.com>: prompt enviado, resposta
estruturada, tokens e latência por chamada. É o que você quer quando a pergunta
é "por que o modelo classificou assim?".

Sem nada disso, o CLI já imprime a trilha de auditoria (o campo acumulativo
`log` do estado) e o dossiê completo antes da decisão.

## Docker

```bash
make docker-build
make docker-simular              # roda e pausa no humano
make docker-decidir THREAD=<id>  # retoma, em outro container, mesmo volume
make docker-studio               # Studio em http://127.0.0.1:2024
make docker-teste                # a suíte dentro da imagem
```

O refactor que tornou isso possível está em [config.py](src/devflow/config.py): todo diretório vem
do ambiente, com o layout do repositório como padrão. Instalado como pacote,
`Path(__file__).parents[2]` cai dentro do `site-packages` — e `data/` não está lá.

A divisão que importa:

| Diretório | Variável | No container |
|---|---|---|
| base de conhecimento e issues | `DEVFLOW_DIR_DADOS` | entra na **imagem** (só leitura) |
| checkpoints da pausa humana | `DEVFLOW_DIR_ESTADO` | **volume** `/estado` |
| dossiês aprovados | `DEVFLOW_DIR_SAIDAS` | **volume** `/saidas` |

Sem o volume em `/estado`, o checkpoint morre com o container e não há o que retomar — a pausa
humana deixaria de funcionar entre dois `docker run`.

A chave de API **não** entra na imagem: o `docker-compose.yml` a passa por `env_file: .env`, em
tempo de execução. E o container roda como usuário `devflow` (uid 1000), não como root.

## Testes

```bash
uv run pytest -q
```

14 testes cobrem os guardrails (injeção, segredo, PII, fonte alucinada, critério
descoberto), a recuperação da base e o grafo ponta a ponta — inclusive a
garantia de que ele **não** termina sem decisão humana. Tudo roda offline, com o
`MotorSimulado`.

## Solução de problemas

**macOS: `ModuleNotFoundError: No module named 'devflow'`.**

Causa: o `uv` cria o diretório `.venv` com a flag `UF_HIDDEN` do macOS (para o
Finder não mostrá-lo). A flag é herdada por tudo que nasce lá dentro — inclusive
o `_editable_impl_devflow.pth`, o arquivo que põe `src/` no `sys.path`. E o
Python 3.13 passou a **ignorar arquivos `.pth` ocultos**. Resultado: a instalação
editável do projeto simplesmente não existe para o interpretador.

Solução imediata:

```bash
chflags -R nohidden .venv
```

Recursivo importa: limpar a flag só dos `.pth` não resolve, porque os arquivos
seguintes voltam a herdá-la dos diretórios.

**A flag reaparece de tempos em tempos** — não é o `uv sync` que a reintroduz
(isso foi testado). Por isso os alvos do `Makefile` não dependem dela: todos
rodam com `PYTHONPATH=src`, e a checagem de arquivo oculto do Python vale
**só para `.pth`**, não para o `PYTHONPATH`. Com `make`, funciona mesmo com o
venv inteiro oculto.

Se preferir chamar `uv run` na mão, use a mesma defesa:

```bash
PYTHONPATH=src uv run devflow analisar data/issues/ISSUE-1042.json
```

**`401 authentication_error` / `API key is invalid`.** O `.env` está com o
placeholder do `.env.example` (`sk-ant-...`) ou com uma chave revogada. Coloque
a chave real na linha `ANTHROPIC_API_KEY=` do `.env`, sem aspas e sem espaços.
Placeholders agora são barrados antes da chamada, com mensagem explícita.

## Modelo

Padrão: `claude-opus-5` via `langchain-anthropic`, com `with_structured_output`
— o modelo é obrigado a preencher o schema Pydantic, então não existe parsing de
texto livre no código. Ajuste por variável de ambiente:

```bash
DEVFLOW_MODELO=claude-opus-5
DEVFLOW_MAX_TOKENS=8000
```
