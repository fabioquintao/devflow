# Arquitetura do Checkout

## Maquina de estados do carrinho
O carrinho tem os estados RASCUNHO, ENDERECO, PAGAMENTO e CONFIRMADO. Cada transicao emite o evento
cart.state_changed e dispara uma nova chamada de POST /pricing/quote. Voltar de etapa nao limpa o
carrinho, apenas recalcula a cotacao.

## Aplicacao de cupons
Cupons sao aplicados exclusivamente no pricing-service. Um mesmo codigo de cupom so pode incidir uma
vez por cotacao. A lista aplicada e persistida em cart_coupons, com chave unica (cart_id, coupon_code).

## Interface do checkout
O checkout-web renderiza o resumo do pedido em largura minima de 320px. Rotulos de campo usam
truncamento por CSS quando o espaco e insuficiente.
