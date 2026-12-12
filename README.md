# SlothBridge

[![Tests](https://github.com/PHnsilva/SlothBridge/actions/workflows/ci.yml/badge.svg)](https://github.com/PHnsilva/SlothBridge/actions/workflows/ci.yml)

API independente para sincronizar vendas de marketplaces. Pode ser consumida pelo SlothMint, por um dashboard de vendedor ou por outro backend. Cada cliente usa uma chave vinculada a um tenant; cada loja tem sua própria conexão e credenciais.

**MVP v0.1.0:** conectores de Mercado Livre, Shopee e SHEIN. Ative qualquer combinação, inclusive somente uma plataforma. Não exige SlothMint, Supabase, SlothSignal ou OpenAI.

> Os conectores usam endpoints oficiais e foram testados com respostas simuladas. A validação com lojas reais depende de aplicações aprovadas, permissões e autorização dos vendedores. Criar o repositório não concede acesso às contas.

## O que esta versão entrega

- REST API versionada em `/v1` e documentação OpenAPI em `/docs`.
- Mercado Livre: autorização OAuth com PKCE, renovação de tokens e consulta de pedidos.
- Shopee: autorização da loja, assinatura HMAC, renovação de tokens, pedidos e detalhes.
- SHEIN: conexão com `openKeyId` e `secretKey` já autorizado e **descriptografado**; assinatura oficial, consulta e detalhes de pedidos. A obtenção/descriptografia inicial das chaves acontece na plataforma SHEIN nesta versão.
- Worker independente com agendamento periódico, fila persistida, paginação, janelas de consulta e reprocessamento idempotente.
- Pedidos normalizados, catálogo dos **produtos encontrados nos pedidos**, faturamento por plataforma/moeda, série diária, quantidade vendida e ranking de produtos.
- Credenciais criptografadas em repouso; consultas isoladas por cliente, loja e plataforma. API keys ficam no ambiente do servidor.

## Arquitetura

Stack: **Python 3.12+, FastAPI, Pydantic, HTTPX, SQLite WAL e Fernet**.
API e worker são processos separados do mesmo serviço, com implantação própria.

```mermaid
flowchart TD
  ML["Mercado Livre"] --> C["Conectores independentes"]
  SH["Shopee"] --> C
  SE["SHEIN"] --> C
  C --> W["Worker e fila persistida"]
  W --> DB["Banco com dados separados por tenant"]
  DB --> API["SlothBridge REST API"]
  API --> SM["Backend SlothMint"]
  API --> SD["Backend do vendedor"]
```

Os dashboards continuam em seus projetos. Este repositório fornece a coleta, os dados e as métricas. A chave de um cliente não permite consultar as vendas de outro tenant.

![Documentação OpenAPI executada localmente](docs/images/openapi.png)

Captura de 10/10/2026: documentação real da API, sem lojas conectadas. Ela não
comprova sincronização com marketplaces em produção.

## Iniciar com Docker

Requisitos: Docker e Docker Compose.

```bash
cp .env.example .env
docker compose build
docker compose run --rm --no-deps api slothbridge-keys
```

Copie a chave Fernet para `TOKEN_ENCRYPTION_KEY` e gere chaves de API diferentes para os clientes. Preencha `API_CLIENTS_JSON` no `.env`. Nunca use os textos de exemplo como credenciais.

```json
[
  {"tenant_id": "slothmint", "key": "CHAVE_ALEATORIA_DE_PELO_MENOS_32_CARACTERES"},
  {"tenant_id": "seller-dashboard", "key": "OUTRA_CHAVE_ALEATORIA_DE_PELO_MENOS_32_CARACTERES"}
]
```

```bash
docker compose up -d
```

Abra `http://localhost:8000/docs` para explorar os endpoints. A configuração padrão publica a porta apenas em localhost. Para acesso externo, use um proxy HTTPS e configure `PUBLIC_BASE_URL` com a origem pública da API. Registre as URLs de callback nas aplicações dos marketplaces. Veja [configuração das plataformas](docs/platforms.md).

## Usar apenas uma plataforma

```dotenv
ENABLED_PLATFORMS=mercado_livre
ML_CLIENT_ID=SEU_APP_ID
ML_CLIENT_SECRET=SEU_APP_SECRET
```

Shopee e SHEIN não precisam de credenciais nessa configuração. Uma chave pode ter acesso ainda mais restrito:

```json
[{"tenant_id":"seller-dashboard","key":"CHAVE_ALEATORIA_DE_PELO_MENOS_32_CARACTERES","platforms":["mercado_livre"]}]
```

Os mesmos filtros estão disponíveis nas consultas: `?platform=mercado_livre`, `?platform=shopee` ou `?platform=shein`. `connection_id` seleciona uma loja específica.

## Fluxo de integração

1. O backend consumidor pede a URL de autorização para Mercado Livre ou Shopee. O vendedor abre essa URL e autoriza a aplicação. Para SHEIN, forneça as chaves autorizadas pelo endpoint específico.
2. Liste `/v1/connections` e guarde o `connection_id` no seu sistema.
3. O worker faz a primeira sincronização e depois atualiza a cada hora por padrão. Para antecipar, envie `POST /v1/connections/{id}/sync` com `{}`. A resposta é `202`: acompanhe o job retornado.
4. Leia `/v1/orders`, `/v1/products` e `/v1/analytics/summary` para montar a interface do seu sistema.

Exemplo de consulta feita **no backend**:

```bash
curl 'http://localhost:8000/v1/analytics/summary?platform=mercado_livre' \
  -H "Authorization: Bearer $SLOTHBRIDGE_API_KEY"
```

Nunca coloque uma API key SlothBridge no JavaScript entregue ao navegador. O seu backend deve verificar qual usuário pode ver as métricas antes de chamar a API. Veja [cliente JavaScript](examples/slothbridge-client.mjs) e [contrato da API](docs/api.md).

## Métricas e limites

`gross_revenue` é a soma dos preços dos itens vendidos, antes de taxas e sem frete. Inclui pedidos `paid`, `shipped` e `completed`; exclui pendentes, cancelados, reembolsados e estados desconhecidos. Moedas diferentes são apresentadas separadamente. Datas são armazenadas em UTC e a série diária usa `America/Sao_Paulo` por padrão.

**Faturamento bruto não é lucro nem saldo recebido.** `profit` e `net_payout` são `null` nesta versão. Conciliação completa de taxas, repasses, descontos, impostos, devoluções parciais e custos dos produtos fica fora do MVP. Os preços de itens da SHEIN são voltados ao modo autônomo; sem preço disponível, o pedido informa cobertura incompleta e não inventa um valor.

O ranking separa lojas e anúncios. O mesmo produto anunciado em duas plataformas precisa de um mapeamento explícito futuro para ser consolidado. O catálogo não representa o estoque atual nem inclui anúncios que nunca apareceram nos pedidos sincronizados.

No primeiro sync, o padrão busca sete dias. Depois, usa uma janela de reconciliação de 30 dias. Mercado Livre consulta por **criação** do pedido; Shopee/SHEIN consultam por **atualização**. Alterações em pedidos do Mercado Livre criados antes da janela requerem backfill do período original. O histórico mais antigo também depende da retenção e das permissões de cada plataforma. Veja [operação](docs/operations.md).

## Desenvolvimento

Requisitos: Python 3.12 ou superior. Os lockfiles registram as dependências da
revisão; o pacote inclui a base de fusos horários para Windows.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.lock
.venv/bin/pip install --no-deps -e .
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

No Windows PowerShell:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-dev.lock
.venv/Scripts/python.exe -m pip install --no-deps -e .
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/ruff.exe check .
.venv/Scripts/ruff.exe format --check .
```

Para rodar sem Docker, carregue as variáveis de ambiente, use `DATABASE_PATH=./data/slothbridge.sqlite3` e execute em dois terminais:

```bash
uvicorn slothbridge.api:create_app --factory --no-access-log
slothbridge-worker
```

SQLite WAL é adequado ao MVP em **um único host com volume persistente**. Não use disco temporário de uma função serverless e não compartilhe o arquivo via NFS. Uma futura versão pode trocar o repositório de persistência por PostgreSQL para múltiplos hosts.

## Extensão

Novas plataformas implementam `Connector.orders()` e são registradas em `connectors/__init__.py`. Cada conector possui seu próprio cliente, normalização e requisitos de credenciais; não há dependência entre os três conectores.

Amazon, Magalu, TikTok Shop, AliExpress e outros são candidatos à expansão; **não estão implementados** nesta versão. Critérios: demanda do consumidor, acesso oficial aprovado, escopo disponível e validação com loja autorizada.

Documentação consultada em 06/10/2026: [referências oficiais](docs/platforms.md#referencias-oficiais).

## Validação e próximos passos

A revisão de 10/10/2026 passou em **26 testes**, lint, formatação e verificação de
dependências no Windows/Python 3.13. A API foi iniciada e a documentação OpenAPI
foi inspecionada no navegador. Os testes cobrem isolamento, autorização,
renovação de tokens, paginação, duplicatas, métricas e limite de requisições.
O CI também verifica Python 3.12 no Linux.

Os conectores foram exercitados com respostas simuladas. **Ainda falta:**

- Homologar autorização, campos, estados e sincronização nas três plataformas
  com aplicações aprovadas e lojas autorizadas.
- Executar e verificar a imagem Docker. O daemon Docker local estava indisponível
  na revisão; os arquivos de container não equivalem a um deploy validado.
- Implantar API e worker com HTTPS, volume persistente, backup e monitoramento.
- Integrar o SlothMint e o dashboard do vendedor ao contrato publicado.
- Adicionar Amazon conforme a demanda e o acesso oficial.
- Conciliar taxas, repasses, custos e devoluções parciais antes de calcular lucro.

Para atualizar o contrato salvo: `python scripts/export_openapi.py`.

## Contribuição e licença

Veja [CONTRIBUTING.md](CONTRIBUTING.md) para o fluxo de issues, branches,
validação e pull requests.

Os Materiais abrangidos seguem a [LPC/PSVL 1.0](LICENSE). Para solicitar autorização, envie uma breve descrição do uso pretendido para [PHnsilva1@gmail.com](mailto:PHnsilva1@gmail.com) e aguarde autorização expressa por escrito. Permissões válidas anteriores, inclusive sob MIT, continuam sob os termos originais; os direitos próprios do GitHub para repositórios públicos também se aplicam (seção 5 do LICENSE).

As permissões MIT para cópias e versões validamente distribuídas enquanto vigorava estão registradas em [LICENSE-MIT-LEGACY](LICENSE-MIT-LEGACY); esse arquivo histórico não licencia novas versões.
