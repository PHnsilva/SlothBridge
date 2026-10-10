# Contribuição

Abra uma issue com o problema, cenário e comportamento esperado. Para mudanças,
use uma branch própria e um pull request vinculado à issue. Descreva o impacto
no contrato, nas métricas e na configuração. Preserve compatibilidade ou
documente a migração.

Execute `pytest -q`, `ruff check .` e `ruff format --check .` no ambiente de
desenvolvimento. Mudanças em conectores precisam de fixtures sanitizadas e
evidência do contrato oficial. Respostas simuladas não comprovam homologação.

Nunca inclua tokens, chaves, bancos de lojas ou dados de compradores.
