# Lab DevFlow - agente com guardrails, RAG e aprovacao humana

Notebook didatico que constroi, do zero, um agente LangGraph completo: uma issue de software entra,
passa por guardrails, consulta uma base RAG local, recebe triagem e plano, e revisada, e **so
termina depois de uma decisao humana explicita**.

Curso: Agentic Engineering - SkillGo | Prof.: Ives Santos

## Como rodar

```bash
uv venv --python 3.13
uv pip install -r requirements.txt
cp .env.example .env      # e preencha as DUAS chaves
```

O `DevFlow_Lab_Agente_LangGraph.ipynb` usa **dois provedores**: Claude para triagem, plano e revisao,
e embeddings da OpenAI para a base de conhecimento. Sao pecas independentes - trocar uma nao mexe na
outra. Os outros dois notebooks precisam so da chave da Anthropic.

No VS Code, abra `DevFlow_Lab_Agente_LangGraph.ipynb` e **selecione o interpretador
`devflownotebook/.venv`** no seletor de kernel.

> **Python 3.10+ e obrigatorio.** O LangGraph nao suporta o Python 3.9.6 que vem no macOS. Se o
> kernel selecionado for o do sistema, a celula 1 falha de proposito, com a mensagem explicando.

## O que o notebook cobre

| Secao | Assunto | Chama LLM? |
|---|---|---|
| 1-2 | Ambiente e arquitetura do agente | nao |
| 3 | Contratos Pydantic e a invariante do revisor | nao |
| 4 | Guardrail de entrada: segredo, injecao de prompt, PII | nao |
| 5 | Base de conhecimento e RAG vetorial (OpenAI + cosseno) | **sim** |
| 6 | Claude com saida estruturada | **sim** |
| 7 | Estado e nos do grafo | nao |
| 8 | Guardrail de saida: procedencia de fonte e cobertura | nao |
| 9 | Montagem do grafo | nao |
| 10 | Execucao com pausa humana (`interrupt` / `Command`) | **sim** |
| 11-12 | Exercicios e ponte para o projeto real | - |

Das 27 celulas de codigo, apenas 5 chamam a API. O resto e deterministico - que e exatamente a
licao do laboratorio.

## Duas versoes

| Notebook | Para que serve | Precisa de chave? |
|---|---|---|
| `DevFlow_Lab_Agente_LangGraph.ipynb` | seguir em aula: constroi o agente, comentarios so onde precisa | sim |
| `DevFlow_Lab_Agente_LangGraph_comentado.ipynb` | estudar depois: **cada linha anotada**, mais blocos de *anatomia* | sim |
| `DevFlowAuto_Lab_comparativo.ipynb` | reconstroi o agente do zero e acrescenta o **portao de autonomia** | **nao** |

Os tres sao autocontidos: constroem o agente nas celulas, sem importar pacote externo. O terceiro
usa um motor deterministico por padrao (`USAR_CLAUDE = False` na secao 1), entao fecha em 1 segundo e
sem chave - necessario para o contraste entre aprovar sozinho e escalar sair igual em toda maquina.

As secoes 1 a 10 tem a **mesma numeracao** nos dois, entao da para ler lado a lado. Marcadores usados
na versao comentada: `# ->` o que a linha produz, `# !` armadilha, `# ?` decisao de projeto,
`# ==` separador de bloco.

## Custo

O padrao e `claude-opus-5`. Uma execucao completa faz cerca de 12 chamadas. Para baratear a aula,
defina no `.env`:

```
DEVFLOW_MODELO=claude-haiku-4-5
```

A logica do agente e identica; muda so a qualidade da triagem e do plano.

## Arquivos

| Arquivo | O que e |
|---|---|
| `DevFlow_Lab_Agente_LangGraph.ipynb` | o laboratorio |
| `requirements.txt` | dependencias |
| `.env.example` | modelo de configuracao (sem chave) |
| `kb/` | base de conhecimento, **criada pela celula 5 do notebook** |

## Projeto completo

A versao de producao deste agente esta em `../devflow/`: checkpoint em SQLite (a pausa sobrevive ao
fim do processo), CLI, LangGraph Studio e 22 testes automatizados.
