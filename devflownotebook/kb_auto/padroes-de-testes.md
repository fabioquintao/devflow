# Padroes de Teste

## Piramide adotada
Cobertura obrigatoria de teste unitario para toda regra de negocio em pricing-service. Testes de
integracao ficam em tests/integration e usam banco efemero via conteiner. Testes ponta a ponta do
checkout rodam apenas no pipeline noturno, por serem lentos.

## Testes de regressao de preco
Bugs de calculo exigem um caso de teste que reproduza o cenario exato do defeito antes da correcao
(teste que falha primeiro). O arquivo padrao e tests/unit/pricing/test_coupon_regression.py, com o
identificador da issue no nome do teste.

## Cenarios minimos para cupom
Todo ajuste em cupom precisa cobrir: cupom valido aplicado uma vez; tentativa de aplicar o mesmo
cupom duas vezes; dois cupons diferentes cumulativos; cupom expirado; e recalculo apos navegacao de
volta na maquina de estados do carrinho.
