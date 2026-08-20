# Atalhos do DevFlow.
#
# Existe por um motivo específico: neste macOS o diretório `.venv` recebe a flag
# UF_HIDDEN (oculto), ela se propaga para tudo que nasce lá dentro, e o Python
# 3.13 passou a IGNORAR arquivos `.pth` ocultos. Resultado: a instalação editável
# do projeto some do `sys.path` e você vê
# `ModuleNotFoundError: No module named 'devflow'`.
#
# A flag reaparece de forma intermitente (não é o `uv sync` — isso foi testado),
# então os alvos aqui usam DUAS defesas independentes:
#
#   1. `chflags -R nohidden .venv` — desfaz a flag quando ela aparece;
#   2. `PYTHONPATH=src` — faz o pacote ser encontrado mesmo que o `.pth` esteja
#      oculto, porque a checagem de arquivo oculto do Python vale só para `.pth`.
#
# A segunda sozinha já resolve; a primeira mantém o `uv run` avulso funcionando.
# E `uv run --no-sync` evita que o sync implícito recrie o `.pth` no meio do
# comando, depois do chflags.

UV     ?= uv
RUN    := PYTHONPATH=src $(UV) run --no-sync
ISSUE  ?= data/issues/ISSUE-1042.json
THREAD ?= demo

.PHONY: ajuda preparar instalar rodar simular demo status decidir bloqueio studio entrada grafo teste limpar docker-build docker-simular docker-decidir docker-studio docker-shell docker-teste

ajuda:
	@echo "make instalar   — sincroniza dependências e destrava o venv"
	@echo "make rodar      — analisa a issue com o Claude (interativo)"
	@echo "make simular    — idem, sem chave de API (motor determinístico)"
	@echo "make demo       — pausa o fluxo e mostra como retomar depois"
	@echo "make decidir    — retoma a thread \$$THREAD aprovando"
	@echo "make bloqueio   — issue com injeção de prompt sendo barrada"
	@echo "make studio     — LangGraph Studio no navegador"
	@echo "make entrada    — payload pronto para colar no Studio"
	@echo "make grafo      — desenha a topologia no terminal"
	@echo "make teste      — roda a suíte"
	@echo "make limpar     — apaga checkpoints e saídas"
	@echo ""
	@echo "Docker:"
	@echo "make docker-build   — constrói a imagem"
	@echo "make docker-simular — roda no container e pausa no humano"
	@echo "make docker-decidir — retoma a thread \$$THREAD (mesmo volume)"
	@echo "make docker-studio  — Studio no container, porta 2024"
	@echo "make docker-teste   — suíte dentro da imagem"
	@echo ""
	@echo "Variáveis: ISSUE=$(ISSUE)  THREAD=$(THREAD)"

# Sincroniza e destrava. O `-` no chflags é de propósito: em Linux o comando não
# existe e isso não pode quebrar o build.
preparar:
	@$(UV) sync
	@-chflags -R nohidden .venv 2>/dev/null || true

instalar: preparar
	@echo "pronto — venv destravado."

rodar: preparar
	@$(RUN) devflow analisar $(ISSUE)

simular: preparar
	@$(RUN) devflow analisar $(ISSUE) --simulado

demo: preparar
	@$(RUN) devflow analisar $(ISSUE) --simulado \
		--thread $(THREAD) --nao-interativo
	@echo ""
	@echo ">> o fluxo está pausado em disco. Veja com:  make status"
	@echo ">> conclua com:                              make decidir"

status: preparar
	@$(RUN) devflow status --thread $(THREAD)

decidir: preparar
	@$(RUN) devflow decidir --thread $(THREAD) \
		--acao aprovar --revisor $(USER) --simulado

bloqueio: preparar
	@$(RUN) devflow analisar data/issues/ISSUE-1043-suspeita.json --simulado

studio: preparar
	@DEVFLOW_SIMULADO=1 $(RUN) langgraph dev

# Imprime o payload pronto para colar no campo de entrada do Studio, já com o
# invólucro `issue_bruta` — colar o JSON da issue sem ele faz o input_schema
# descartar tudo.
entrada:
	@python3 -c "import json,sys; print(json.dumps({'issue_bruta': json.load(open('$(ISSUE)'))}, ensure_ascii=False, indent=2))"

grafo: preparar
	@$(RUN) devflow grafo --ascii

teste: preparar
	@$(RUN) pytest -q

# --- Docker -----------------------------------------------------------------
IMAGEM ?= devflow:local

docker-build:
	@docker build -t $(IMAGEM) .

docker-simular: docker-build
	@docker run --rm -v devflow-estado:/estado -v "$(PWD)/saidas:/saidas" $(IMAGEM) \
		analisar data/issues/ISSUE-1042.json --simulado --nao-interativo

docker-decidir: docker-build
	@docker run --rm -v devflow-estado:/estado -v "$(PWD)/saidas:/saidas" $(IMAGEM) \
		decidir --thread $(THREAD) --acao aprovar --revisor $(USER) --simulado

docker-studio: docker-build
	@docker compose up studio

docker-shell: docker-build
	@docker run --rm -it --entrypoint /bin/bash $(IMAGEM)

docker-teste: docker-build
	@docker run --rm --entrypoint pytest $(IMAGEM) -q

limpar:
	@rm -rf .devflow saidas .pytest_cache
	@echo "checkpoints e saídas removidos."
