# Runbook de Pagamentos

## Contatos e janelas
O time de Pagamentos e responsavel por pricing-service e payment-gateway. A janela de deploy e de
segunda a quinta, das 10h as 16h. Correcoes de severidade critica podem ir fora da janela com
aprovacao do plantao.

## Feature flags de preco
Toda regra de desconto roda atras de uma flag no formato pricing.<nome_da_regra>. A flag comeca em
0% do trafego, sobe para 10%, 50% e 100% com pelo menos 30 minutos de observacao em cada degrau.

## Metricas de cupom
As metricas relevantes sao pricing_coupon_applied_total, pricing_coupon_rejected_total e
pricing_quote_total_amount. Uma queda anomala em pricing_quote_total_amount sem queda correspondente
no volume de pedidos indica desconto aplicado indevidamente.
