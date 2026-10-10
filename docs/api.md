# Contrato REST

As consultas usam `Authorization: Bearer SUA_API_KEY`. O tenant é derivado da chave; nunca é escolhido por um parâmetro enviado pelo consumidor. Callbacks OAuth são públicos e exigem um `state` válido, específico da plataforma, de uso único e com expiração de dez minutos.

| Método | Caminho | Uso |
|---|---|---|
| GET | `/health` | Saúde e versão, sem credenciais |
| GET | `/v1/platforms` | Plataformas disponíveis para a chave |
| POST | `/v1/oauth/{platform}/authorize` | URL para autorizar Mercado Livre/Shopee |
| GET | `/v1/oauth/{platform}/callback` | Retorno da autorização do vendedor |
| POST | `/v1/connections/shein` | Conectar com chaves SHEIN autorizadas |
| GET | `/v1/connections` | Lojas do tenant consumidor |
| DELETE | `/v1/connections/{id}` | Remover conexão, credenciais e histórico local |
| POST | `/v1/connections/{id}/sync` | Agendar sincronização, retorna 202 |
| GET | `/v1/sync-jobs/{id}` | Status, período, contagem e erro sanitizado |
| GET | `/v1/orders` | Pedidos normalizados com paginação |
| GET | `/v1/products` | Produtos encontrados nos pedidos |
| GET | `/v1/analytics/summary` | Faturamento, série diária e ranking |

Consultas de vendas aceitam `platform` e `connection_id`. Pedidos e resumo aceitam `start`/`end` em ISO 8601 com fuso, com início inclusivo e fim exclusivo, pela data de criação do pedido. Resumo aceita `timezone`, padrão `America/Sao_Paulo`. Pedidos aceitam `limit` (1–200) e `offset`. Ordenação dos pedidos: conexão e id externo, estável para a mesma base.

Um sync manual recebe `{}` para usar o período padrão, ou:

```json
{"start":"2026-10-01T00:00:00Z","end":"2026-10-06T00:00:00Z"}
```

Cada job aceita até 90 dias. A janela é subdividida segundo o conector. Um sync solicitado enquanto outro está ativo retorna o job existente; ele não troca o período de um job que já está em andamento.

Valores monetários são strings decimais, como `"1250.50"`. Não some moedas distintas. `orders_missing_amount` mostra pedidos elegíveis sem valores completos; `revenue_orders` é a quantidade usada no ticket médio.

`DELETE` apaga os dados locais da conexão e retorna 204; não revoga o grant na plataforma. Para revogar o acesso na origem, use o painel do marketplace. Exclusão/reautorização durante sync ativo retorna 409; aguarde o job terminar.

Status normalizados: `pending`, `paid`, `shipped`, `completed`, `cancelled`, `refunded`, `unknown`. `source_status` mantém o estado original para inspeção. Não são armazenados nome, documento, e-mail ou endereço dos compradores.

Limites: até 120 requisições autenticadas por minuto por chave; payloads até 64 KiB com Content-Length. Erros de validação não repetem a entrada enviada. Erros externos usam códigos sanitizados, como `authorization_required` ou `invalid_provider_response`, sem tokens ou respostas privadas. HTTP 401: chave inválida; 404: recurso não disponível para a chave; 429: limite de requisições.

O esquema completo está em `/openapi.json`; uma cópia gerada acompanha [openapi.json](openapi.json).
