# Operação

API e worker compartilham o mesmo banco SQLite em volume persistente no mesmo host. O worker é necessário para executar os jobs; o endpoint de sync apenas os agenda.

Configuração padrão: sincronização a cada hora, primeiro período de sete dias e reconciliação de 30 dias nas execuções seguintes. Ajuste `SYNC_INTERVAL_SECONDS` (mínimo 300), `INITIAL_LOOKBACK_DAYS` e `RECONCILIATION_DAYS` (1–90). Também pode chamar `slothbridge-worker --once` em um scheduler: agenda lojas vencidas, drena a fila e termina. Não precisa executar prompt ou pagar API de IA para sincronizar ou calcular métricas.

ML pesquisa por criação; Shopee e SHEIN por atualização. Backfill manual de um período antigo pode capturar mudanças fora da janela, sujeito ao histórico disponibilizado pelo provedor. Vendas anteriores ao primeiro período não aparecem automaticamente.

HTTP 429/5xx e falhas transitórias de consulta recebem até três tentativas com espera limitada. A troca OAuth e renovação de tokens não repetem requisições automaticamente após timeout, porque códigos e refresh tokens podem ser consumidos/rotacionados. Uma falha entre a emissão do token e sua gravação pode exigir reautorização. Sem credenciais válidas, um job falha e não avança `last_sync`.

Jobs têm uma concessão de 180 segundos, renovada em cada chamada externa e gravação de pedido. Um worker que perder a concessão não pode salvar tokens nem dados. Jobs abandonados são retomados até três tentativas; resultados parciais podem ficar disponíveis, mas o status do job expõe a falha. A chave `(connection_id, external_id)` impede duplicatas. Atualizações mais antigas não sobrescrevem pedidos recentes.

Pedidos são importados com seus estados atuais; métricas históricas são recalculadas com esses estados. Não há snapshots de saldo ou de posições financeiras nesta versão. Não use o resumo para conciliação contábil de repasses/devoluções parciais.

Faça backups consistentes com a API `sqlite3.Connection.backup` e guarde também `TOKEN_ENCRYPTION_KEY` em armazenamento seguro. Sem essa chave, os tokens existentes não podem ser recuperados. Não copie apenas o arquivo principal enquanto houver gravações WAL; não commit o banco ou o `.env`.

API keys são vinculadas a clientes backend. Use tenants separados para usuários/empresas cujos dados não devem se misturar. Clientes do mesmo tenant podem ter várias chaves com escopos distintos. Após alterar chaves ou conectores no ambiente, reinicie API e worker juntos.

Use HTTPS externamente, configure o proxy para não registrar query strings dos callbacks e preserve `--no-access-log`. O serviço não habilita CORS; dashboards acessam seus próprios backends. O exemplo Docker é para um host único e não foi implantado em um provedor neste pacote.

Para maior volume: adicione índices/dimensões de analytics no banco, paginação no catálogo e persistência PostgreSQL antes de expandir para múltiplos hosts. Esta versão calcula o resumo sobre os pedidos armazenados e é voltada à validação com poucas lojas.
