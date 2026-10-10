# Conectar marketplaces

Credenciais reais ficam no ambiente do servidor ou no banco criptografado. Nenhuma senha de vendedor é necessária. A disponibilidade de APIs, permissões e ambientes de teste deve ser confirmada no cadastro de cada aplicação.

## Mercado Livre

1. Cadastre uma aplicação apropriada ao uso como integrador. Decida qual conta/empresa será proprietária da aplicação antes do cadastro.
2. Configure `ML_CLIENT_ID`, `ML_CLIENT_SECRET` e `PUBLIC_BASE_URL`.
3. Registre o callback exato: `https://sua-api.example/v1/oauth/mercado_livre/callback`. Ative/configure PKCE conforme as opções da aplicação.
4. Peça as permissões de leitura necessárias para pedidos. Configure os IPs de saída da API/worker quando exigido pelo marketplace.
5. Chame `POST /v1/oauth/mercado_livre/authorize` com `{"label":"Minha loja"}` usando a chave do tenant consumidor.
6. Abra a URL retornada. O callback troca o código pelo token e retorna um `connection_id`, sem devolver credenciais.

Os tokens são renovados pelo worker quando estão próximos da expiração. O refresh token rotacionado é persistido. Se a autorização for revogada ou a renovação ficar ambígua após falha de rede/crash, conecte a conta novamente.

## Shopee

1. Cadastre e obtenha aprovação da aplicação na Shopee Open Platform para o mercado/loja desejados.
2. Configure `SHOPEE_PARTNER_ID`, `SHOPEE_PARTNER_KEY`, `PUBLIC_BASE_URL` e, para testes, `SHOPEE_SANDBOX=true`.
3. Cadastre a origem/URL de redirecionamento exigida pela aplicação. A base do callback é `https://sua-api.example/v1/oauth/shopee/callback`; a URL de autorização inclui `state` no parâmetro `redirect`.
4. Confirme permissões dos endpoints de pedidos e a exigência de IPs de saída autorizados no seu cadastro.
5. Chame `POST /v1/oauth/shopee/authorize` com `{"label":"Minha loja"}` e abra a URL retornada.
6. O callback recebe `code`, `shop_id` e `state`, salva a conexão e retorna `connection_id`.

Usa assinatura HMAC-SHA256 por requisição; APIs de loja incluem token e `shop_id` na base de assinatura. Consulta por `update_time`, paginação por cursor e detalhes em lotes de até 50 pedidos. A janela interna tem 14 dias.

## SHEIN

1. Obtenha acesso e aprovação na plataforma de desenvolvedores conforme o modelo da loja.
2. Autorize a aplicação com o vendedor pelo processo oficial da SHEIN.
3. Obtenha `openKeyId` e **descriptografe `secretKey`** segundo o procedimento oficial da sua aplicação. A SHEIN não fornece a mesma troca OAuth de Mercado Livre/Shopee; não envie a chave ainda criptografada ao SlothBridge.
4. O seu backend envia `POST /v1/connections/shein` com:

```json
{
  "label": "Loja SHEIN",
  "open_key_id": "CHAVE_AUTORIZADA_DO_VENDEDOR",
  "secret_key": "SECRET_KEY_JA_DESCRIPTOGRAFADO"
}
```

O serviço faz uma consulta curta para validar acesso antes de salvar. `openKeyId` é guardado criptografado; o identificador `account_id` público da conexão é seu hash. Use `SHEIN_SANDBOX=true` somente com chaves e loja do ambiente de teste.

Pedidos são consultados por atualização em janelas de 24 horas, abaixo do limite de 48 horas. Detalhes usam lotes de até 30 pedidos. Datas sem fuso da SHEIN são interpretadas como UTC+8. Cada entidade `goodsId` representa uma unidade; SKU identifica a variação. Estados mistos são conservadoramente classificados como `unknown`.

O MVP normaliza preços do modo autônomo. Em modalidades semi-gerenciadas ou integrações com campos distintos, valide os campos disponíveis antes de usar as métricas como indicador comercial. Valores de fornecimento ou renda estimada não são substituídos por faturamento ao comprador.

## Referências oficiais

- [Mercado Livre — autenticação, autorização e renovação](https://developers.mercadolivre.com.br/autenticacao-e-autorizacao)
- [Mercado Livre — pedidos](https://developers.mercadolivre.com.br/pt_br/pedidos-e-opinioes)
- [Shopee — assinaturas e autenticação](https://open.shopee.com/developer-guide/16)
- [Shopee — pedidos](https://open.shopee.com/documents/v2/v2.order.get_order_list?module=94&type=1)
- [SHEIN — regras de assinatura](https://open.sheincorp.com/documents/system/passwdrule)
- [SHEIN — troca das credenciais de autorização](https://open.sheincorp.com/documents/apidoc/detail/3001520-1000012)
- [SHEIN — lista de pedidos](https://open.sheincorp.com/documents/apidoc/detail/3001083)
- [SHEIN — detalhes de pedidos](https://open.sheincorp.com/documents/apidoc/detail/2000035)

Consultadas em 06/10/2026. Algumas páginas dependem de login ou renderização dinâmica. O teste com uma loja autorizada é a próxima etapa para homologação real.
