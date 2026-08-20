# Politica de Engenharia

## Definicao de pronto
Uma tarefa so e considerada pronta quando existe teste automatizado cobrindo o comportamento
descrito nos criterios de aceite, a mudanca passou por revisao de pelo menos uma pessoa, e a
observabilidade do caminho alterado foi verificada.

## Classificacao de severidade
`critica`: perda financeira direta, indisponibilidade total ou vazamento de dados.
`alta`: erro de calculo visivel ao cliente ou bloqueio de fluxo principal.
`media`: comportamento incorreto com contorno possivel.
`baixa`: ajuste cosmetico, texto ou melhoria de log.
Prioridade `P0` para severidade critica em producao; `P1` para alta; `P2` para media; `P3` para baixa.

## Estimativa de esforco
A escala e `XS` (ate 2 horas), `S` (ate 1 dia), `M` (ate 3 dias), `L` (ate 1 semana) e `XL`.
