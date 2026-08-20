# Historico de Incidentes

## INC-2287 - Recalculo ao voltar etapa
Clientes que voltavam da etapa de pagamento para a de endereco viam o frete zerado. A causa foi o
reaproveitamento de uma cotacao em cache sem invalidacao na transicao de estado. Aprendizado: toda
transicao de estado deve invalidar a cotacao anterior antes de pedir uma nova.

## INC-2310 - Ajuste visual sem risco
Um truncamento de rotulo no resumo do carrinho foi corrigido com mudanca de CSS apenas, sem tocar em
regra de preco. Serviu de referencia para classificar ajustes puramente visuais como severidade baixa.
