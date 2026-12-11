# Instruções para agentes neste repositório

Leia antes de mexer em qualquer coisa. O que está aqui não é resumo do README:
é o que já custou retrabalho e não está óbvio no código.

## O que este projeto é

Um pipeline de coleta em Python que publica um `data.js` estático, e um
`index.html` que o lê. O valor está na **camada de dados e nas suas defesas**,
não na renderização.

Cada defesa tem um docstring que diz qual incidente a pediu. Antes de
"simplificar" uma checagem, leia o docstring dela:

| data | o que a fonte fez | defesa que nasceu disso |
| --- | --- | --- |
| 2014-04-02 | `close` 15,56 contra `low` 15,70, com 66 M de volume — defeito antigo do histórico | `barra_coerente` só exige `high >= low`; `fora_da_faixa` marca sem remover |
| 2026-08-22 | HTTP 200 com a série terminando dois dias antes | `valida_atualidade` + trava de regressão |
| 2026-08-28 | barra do dia com `close` nulo por mais de 24 h | `recupera_fechamento_do_meta` |
| 2026-08-31 | `open/high/low/volume` iguais a `0`, virando "mínima histórica R$ 0,00" | `preco_possivel` + `confere_precos_possiveis` |
| 15/09 a 27/11 | pregão anunciado em `regularMarketTime` e barra diária omitida, em 21% das rodadas | `recompoe_barra_ausente` + rodada de manhã |
| 2026-11-26 | (nossa, não da fonte) e-mail anunciando fechamento de dois dias antes | assunto montado em `emit_summary.py` |
| 25/10 a 11/12 | (nossa) painel do Brent publicado com 36% dos pontos por 7 semanas, sem ninguém ver | repetição em `indice_base_100` + `cobertura_auxiliar` no payload + `suprime_paineis_rarefeitos` |

## Mapa do código

| arquivo | o que é | linhas (aprox.) |
| --- | --- | ---: |
| `scripts/yahoo_chart.py` | cliente da fonte e **todas** as defesas de coleta | 771 |
| `scripts/update_dashboard.py` | monta o payload, decide publicar, escreve `data.js` | 924 |
| `scripts/analitica.py` | cálculo financeiro puro — sem rede, sem estado | 567 |
| `scripts/noticias.py` | coleta e acervo de manchetes | 244 |
| `scripts/emit_summary.py` | o e-mail: assunto, título, banner, números | 113 |
| `scripts/*_petr4.py`, `run_etl_pipeline.py` | pipeline ETL antigo (Alpha Vantage → SQLite). **Não roda na rotina.** | — |

## Regras que não se negociam

1. **Não invente número.** Nenhum preço é estimado, interpolado ou completado.
   Se a fonte não entregou, a série não alcança aquele pregão e a pendência é
   sinalizada. Publicar um pregão com número inventado é pior do que publicá-lo
   um dia depois. Ler o mesmo número em **outra resposta da mesma fonte** não é
   inventar — é o que `recompoe_barra_ausente` faz, e cada campo dela continua
   sendo um número publicado pela fonte para aquele pregão.
2. **Antes de acrescentar fonte, esgote a que já existe.** O defeito mais
   frequente (21% das rodadas) era um único campo ausente — a abertura — e a
   mesma API o tinha em outro intervalo. Stooq bloqueia automação; Alpha Vantage
   e brapi revendem o mesmo dado de origem; só a COTAHIST da B3 seria autoridade
   de verdade, e é integração pesada. Segunda fonte só se o problema deixar de
   ser um campo e passar a ser a fonte inteira.
3. **Do intradiário, só a abertura.** Medido: a série de 5 min termina às 16:55 e
   perde o leilão de fechamento — fechamento −1,53%, máxima −1,39%, volume
   −24,7% no pregão de 26/11/2026. Fechamento, máxima, mínima e volume vêm do
   `meta`, que é pós-leilão. Reconstruir o dia inteiro do intradiário é a
   armadilha óbvia deste projeto.
4. **Nenhum calendário de feriados.** `meta.regularMarketTime` já responde "qual
   foi o último pregão" em feriados e emendas. Toda vez que alguém for tentado a
   codificar feriados da B3, a resposta é: pergunte à fonte.
5. **São duas travas, e elas respondem perguntas diferentes.** Confundi-las
   custou o incidente de 10/12/2026.
   - `pregao_em_curso` responde **"o dia ainda está em movimento?"**. Mede o
     regular mais 1 h de after-market, contra `currentTradingPeriod`.
   - `fechamento_consolidado` responde **"a fonte já terminou de fechar o
     dia?"**. Mede 12 h contra `regularMarketTime`, porque o Yahoo publica a
     barra diária **antes** de incorporar o leilão de fechamento.
   Em 10/12 a primeira liberou às 21:00 UTC e a rotina publicou o pregão a
   R$ 41,66 com 35,2 M de volume; às 01:32 republicou o mesmo pregão a
   R$ 41,42 com 38,3 M. Os 3,1 M de diferença são o leilão. **Dois e-mails,
   dois fechamentos, o primeiro errado.** A variação do dia saiu 1,17% no
   primeiro e 0,58% no segundo.
   Em 25/09/2026 a barra ainda estava errada **seis horas** depois do
   fechamento. Não existe margem curta que funcione, e por isso a nova trava é
   larga: melhor um e-mail certo na manhã seguinte do que dois na véspera.
   A trava só vale para o pregão que a fonte acabou de anunciar — série que
   termina num pregão anterior já consolidou havia muito.
6. **Quatro tentativas por pregão, e todas miram a mesma janela de cinco
   horas.** Crons `23 2`, `11 4`, `41 5` e `53 6`, de terça a sábado, todas
   tratando do pregão da véspera.
   As duas travas da regra 5 definem a janela: **antes de 08:00 UTC** a barra
   ainda pode mudar na fonte; **depois de 13:00 UTC** o pregão seguinte abriu.
   Sobram cinco horas, e a fila do Actions varia de 2 h 58 a 8 h 48 — nenhum
   cron cai dentro dela com certeza. Daí quatro tentativas escalonadas, com
   55%, 86%, 75% e 54% das suas janelas de execução dentro do alvo.
   **Não volte ao disparo único**: ele caiu em 28/11/2026, quando a fila
   atrasou 8 h 48 e a rodada das 05:47 executou às 14:35, dentro do pregão.
   **E não mova para a noite**: essa ideia chegou a ser escrita aqui, com o
   argumento de disparar durante o pregão para publicar no mesmo dia. A
   medição de 10/12 a derrubou.
   O que torna quatro tentativas baratas é `mesmo_conteudo`: as outras três
   encontram o pregão já publicado e não reescrevem, não commitam e não mandam
   e-mail. **Isso não valia em outubro**, quando as rodadas extras foram
   removidas — por isso aquela remoção não contradiz esta regra.
7. **Alarme só quando há ação possível.** Fonte atrasada numa noite é aviso, não
   falha. Um alarme que toca em dia normal ensina a ignorar o alarme — foi assim
   que 34 rodadas falharam sem que nada estivesse errado.
8. **O que sai para fora não pode afirmar mais do que se sabe.** E-mail, assunto
   de e-mail e cartão do dashboard precisam dizer quando o dado está incompleto.
   Número certo com rótulo que induz a erro é erro. Foi o incidente de 26/11: o
   assunto "pregão de 2026-11-24" estava correto e mesmo assim se lia como o
   fechamento da véspera, porque chegava de madrugada e a data vinha depois da
   cotação. Quando há `pending_session`, a ressalva vem **antes** do número.
9. **Nada que vá para o e-mail é montado em expressão de YAML.** Assunto, título
   e avisos saem de `emit_summary.py`, porque expressão de YAML não tem teste — e
   foi exatamente no assunto, onde não havia teste, que o defeito de 26/11 morou.
10. **Português.** Código, comentários, docstrings, testes e mensagens de commit.
   Nomes de função em português; termos técnicos consagrados ficam em inglês.
11. **Nenhum teste toca a rede.** Sem exceção.

## Contrato de saída de `update_dashboard.py`

| código | significa | efeito no workflow |
| --- | --- | --- |
| 0 | publicou, ou não havia o que publicar | commit se houve diff; e-mail se `data.js` mudou |
| 2 | dashboard parado atrás da fonte há mais de uma rodada | job vermelho, e-mail de erro |
| 3 | fonte indisponível | job vermelho, e-mail de erro |
| 9 | bolsa operando, ou pregão ainda não consolidado na fonte; nada foi escrito | job **verde**, passos seguintes pulados |

Mudar esses códigos exige mudar o workflow junto.

## Os quatro desfechos de `situacao_da_coleta`

`publica`, `em_dia` e `aguarda` saem com 0; só `atrasado` é falha. A idade da
pendência é medida contra **hoje no fuso da B3**, nunca contra o que está
publicado — entre dois pregões consecutivos cabem de 1 a 6 dias de calendário, e
medir contra o publicado traria de volta o calendário de feriados que a regra 4
proíbe.

## As duas recomposições, que são irmãs e não a mesma coisa

Confundi-las já custou tempo. A diferença é se a barra existe:

| | `recupera_fechamento_do_meta` | `recompoe_barra_ausente` |
| --- | --- | --- |
| sintoma | a barra existe, `close` vem nulo | não há nem `timestamp` para o dia |
| de onde vem o fechamento | `meta.regularMarketPrice` | `meta.regularMarketPrice` |
| de onde vem a abertura | da própria barra | **série intradiária de 5 min** (`abertura_do_intradiario`) |
| marcador na linha | `c_de_meta` | `c_de_meta` **e** `o_de_intradiario` |
| guarda específica | preço do `meta` dentro de `[low, high]` | primeira barra intradiária dentro de `TOLERANCIA_ABERTURA` (15 min) do início do pregão |

A guarda dos 15 min não é arbitrária: em 60 pregões medidos, a abertura derivada
do intradiário bateu exatamente com a oficial em 59. O único desvio (0,22%) é
justamente aquele em que a primeira barra só aparece às 10:50 — a série perdeu o
leilão de abertura. As boas começam às 10:00, 10:05 ou 10:10.

A requisição intradiária é a **quarta** da rodada e só acontece quando falta
pregão. Rodada saudável não paga por ela.

## Contrato de `emit_summary.py` com o workflow

O passo de e-mail consome estes outputs; mudar nome ou semântica de qualquer um
quebra o workflow em silêncio (expressão de YAML não resolvida vira string
vazia, não erro):

| output | papel |
| --- | --- |
| `assunto` | o assunto inteiro, já com a ressalva na frente se houver pendência |
| `titulo` | o `<h2>` do corpo |
| `banner_pendencia` | bloco HTML de aviso, ou string vazia |
| `pendente` | a data pendente, ou string vazia |

Todo valor é **uma linha só**: `$GITHUB_OUTPUT` é `chave=valor` por linha e
quebra com qualquer `\n`. Há teste cobrindo isso para todos os campos, nos dois
estados.

## O `data.js` é contrato, não formato interno

Desde 27/11/2026 o payload tem um **consumidor tipado fora deste repositório**:
o dashboard novo (Vite + React + TypeScript) declara a forma inteira dele em
`src/types/dashboard.ts`, derivada do payload publicado e deste código.

O que isso muda para quem mexe aqui: **o `pytest` deste repo não vê o outro
lado.** Renomear uma chave, trocar o tipo de um campo ou parar de emitir um
bloco passa verde aqui e quebra lá — em tempo de execução, não de compilação,
porque o consumidor recebe o JSON pronto. Ao mexer na forma do payload, avise
no texto do PR quais chaves mudaram; é o único canal que existe entre os dois
repositórios.

O que o outro lado assume hoje, e que portanto não se muda de graça:

| bloco | garantia |
| --- | --- |
| `stats` | 66 campos: **42 sempre presentes**, 24 opcionais |
| `D`, `W` | colunar, sete arrays do mesmo tamanho, índices posicionais |
| `M`, `DIV` | sempre presentes |
| `REF`, `TR`, `BRENT`, `PARES`, `RISCO`, `SESSAO`, `SESSOES` | opcionais |
| `pending_session` | `string` ou `null` — **nunca** `""` |
| `close_source` | só `'meta'` ou `'chart'` |

Dois detalhes que custaram leitura de código para descobrir e que o JSON de um
dia qualquer não revela:

- **`null` numa série derivada não é zero**, é "ainda não dá para calcular"
  (`RISCO.v252` nos primeiros 251 pregões, `BRENT.b` antes do primeiro dado).
  Quem plotar isso como 0 inventa número, o que a regra 1 proíbe — do outro
  lado da fronteira também.
  Desde 11/12/2026 `BRENT.b` tem muito menos nulos do que tinha: a série
  **repete o último valor conhecido** nas datas em que Brent e câmbio não
  cotaram, como `REF` sempre fez. Antes disso ela publicava 36% dos pontos
  sobre um dado que existia em 84% dos pregões (ver a linha de 25/10 na tabela
  de incidentes). Repetição é para desenhar linha; `corr` e `beta`, no mesmo
  bloco, continuam vindo só das datas em que as duas séries negociaram.
- **`stats.cobertura_auxiliar`** (opcional, novo em 11/12/2026) diz quanto de
  cada série auxiliar a fonte de fato entregou, medido contra os pregões da
  PETR4 e **antes** da repetição de desenho: `{"brent_brl": 0.843, "adr": ...,
  "on": ..., "ref": ...}`. É o número cuja ausência deixou uma degradação
  passar sete semanas. `suprime_paineis_rarefeitos` compara com o publicado e,
  se cair mais de 10 pontos, tira o painel do payload e **avisa sem falhar** —
  regra 7: não há ação daqui que conserte uma fonte incompleta.
- **`SESSAO.atr_fatores`, `ref_nome` e `commodity_nome` entram ou faltam
  juntos.** Saem do mesmo `if`. Checar um e assumir os outros dois é bug.

O que **não** entra aqui: stack, versões e configuração do consumidor. Isso é
problema do outro repositório, e encher este arquivo com aquilo faz quem veio
mexer no pipeline em Python ler duas páginas que não o ajudam.

## Workflows

| arquivo | o que faz | quando roda | escreve no repo |
| --- | --- | --- | --- |
| `ci.yml` | lint e formatação (informativos) + `pytest` | push em `main` e pull request | não (`contents: read`) |
| `update-dashboard.yml` | coleta, commit e e-mail | `23 2`, `11 4`, `41 5` e `53 6`, terça a sábado (UTC); ou manual | **sim** (`contents: write`) |

Os passos de `update-dashboard.yml`, na ordem, com o que liga cada um:

| passo | condição |
| --- | --- |
| `checkout` | — |
| Verifica secrets de e-mail | — (define `steps.mail.outputs.ok`) |
| `setup-python` | — |
| Atualiza dados | — (define `pulou`; saída 9 vira `pulou=true` e `exit 0`; saídas 2 e 3 viram aviso verde fora da última tentativa). **As duas travas da regra 5 rodam aqui dentro**, antes de qualquer escrita |
| Commita se houver mudança | `pulou != 'true'` (define `commitou` e `data_js`) |
| Extrai resumo para o e-mail | `pulou != 'true' && data_js == 'true'` |
| Envia e-mail com o dashboard | o anterior **+** `success()` **+** `mail.ok == 'true'` |
| Notifica falha por e-mail | `failure() && mail.ok == 'true'` |

Quatro coisas que não se veem lendo o YAML rápido:

- **Só a última tentativa do dia alarma.** O passo "Atualiza dados" compara
  `github.event.schedule` com `53 6 * * 2-6` e, fora dela, converte os códigos
  2 e 3 — os dois que falam da **fonte** — em aviso verde. Disparo manual tem
  `github.event.schedule` vazio e por isso conta como final. Qualquer outro
  código diferente de zero derruba o job em qualquer tentativa: esses falam do
  nosso código, e defeito nosso não melhora esperando.

- **`pulou` desliga commit, resumo e e-mail de uma vez.** É assim que o código 9
  vira job verde e silencioso.
- **`data_js` existe porque o acervo de manchetes cresce sozinho.** Um dia em que
  só `noticias.json` muda não trouxe fechamento novo, e mandar o e-mail do dia
  nesse caso seria reanunciar a véspera.
- **Armadilha:** "Notifica falha por e-mail" roda em `failure()` mas exige
  `mail.ok == 'true'`. Sem os secrets configurados, a rotina falha **sem avisar
  ninguém** — o job fica vermelho só na aba Actions.

### Por que `data.js` e `noticias.json` estão no `paths-ignore` do `ci.yml`

Os dois ficam na **raiz**, e por isso escapavam do `data/**`: cada commit diário
da rotina disparava a suíte inteira sobre um diff que não tem como quebrá-la.
Foram acrescentados às duas listas, `push` e `pull_request`, em 27/11/2026
(commit `60ea5af`). Duas coisas a lembrar antes de mexer:

- **`paths-ignore` só pula quando *tudo* o que veio no push está na lista.** Um
  push que mexa em `scripts/` e em `data.js` junto roda o CI normalmente — que é
  exatamente o que se quer. Não troque por `paths`, que inverteria a lógica.
- **Este `ci.yml` é template compartilhado.** O cabeçalho dele diz que serve a
  `oil-gas-financial-dashboard`, `vendas-liquidos`, `projeto_bloomberg` e
  `resumo-focus-public`. As duas entradas são inócuas onde esses arquivos não
  existem, então o template continua copiável inteiro; mas se em algum desses
  repos `data.js` for **código**, e não saída de rotina, a linha precisa sair lá.

## O relógio da rotina

Quatro tempos, e confundi-los custou três correções seguidas:

| tempo | quem controla | valor |
| --- | --- | --- |
| disparo do cron | nós | o que está no `schedule` |
| fila do Actions | ninguém | 2 h 58 a 8 h 48 (mediana 4,85 h, n=19) |
| fim do after-market | a B3 | fechamento + 1 h = 21:00 UTC |
| consolidação da fonte | o Yahoo | **não se observa daqui**; medido errado até +6 h |

As duas primeiras linhas dizem que **o cron não marca quando a rotina roda,
marca quando ela entra na fila**. As duas últimas dizem que estar fora do
pregão não é o mesmo que o dado estar pronto.

Sobre a quarta linha, um aviso de método: só se descobre que um valor estava
errado quando o pregão é republicado por acaso. Dos 19 pregões republicados na
história do repositório, 2 mudaram de fechamento. Entre os publicados uma
única vez não há como saber — **a taxa real de erro é desconhecida e é maior
que 2/19**. Toda escolha de margem aqui é conservadora de propósito.

## Ambiente: o que não funciona daqui

Isto é friction conhecida, redescoberta a cada sessão. Não gaste tempo:

- **O MCP do GitHub escreve; `git push` e `gh` não.** Isto foi medido em
  11/12/2026, e **corrige o que este arquivo afirmava antes**: a versão anterior
  dizia que o MCP devolvia 403 para o repositório inteiro. Não devolve. O que
  cada caminho faz:

  | caminho | resultado |
  | --- | --- |
  | `git push` por HTTPS | 403 do proxy ("not in this session's authorized repository set") |
  | `gh api` | 403 |
  | MCP `get_file_contents`, `create_branch`, `push_files`, `create_pull_request` | **funcionam** |
  | MCP `push_files` em `.github/workflows/**` | 403 "Resource not accessible by integration" — falta o escopo `workflows` ao token |

  Ou seja: **todo o repositório vai por MCP, menos os workflows.** A afirmação
  errada aqui custou semanas de commits manuais que não eram necessários; se for
  reescrevê-la de novo, teste antes de escrever.
  Para `.github/workflows/**`, dois caminhos, nesta ordem de preferência:
  1. **Pedir ao usuário que commite.** Entregue o arquivo pronto com
     `SendUserFile` e diga o caminho exato. Já funcionou, e é o mais rápido.
  2. **Editor web pelo navegador** (extensão Claude in Chrome): abrir
     `/edit/main/<caminho>`, clicar no editor, `ctrl+a`, colar via
     `ClipboardEvent` sintético com `DataTransfer`. Truque que evita retranscrever
     o arquivo: buscar o conteúdo atual com `fetch` na própria página e aplicar as
     substituições em JS antes de colar. Busque por
     `/<dono>/<repo>/raw/<sha-do-commit>/<caminho>` — same-origin a partir de
     `github.com`, e o SHA elimina de uma vez o cache do `raw` citado abaixo.
     Num arquivo grande isso é obrigatório, e não otimização, porque o
     CodeMirror virtualiza — num `CLAUDE.md` de 245 linhas, só 43 existiam
     no DOM.

     **Confira dentro da página antes de entregar o clique.** Leia o documento
     pelos divs `.cm-content > .cm-line` (`textContent`, juntos por `\n`), nunca
     por `innerText` — ele conta linha em branco duas vezes e dá falso alarme — e
     compare o SHA-256 com `crypto.subtle.digest` contra o hash do arquivo local.
     É a mesma exigência da seção "Depois de publicar, confira", só que antes do
     commit: foi um subagente trocando um acento em silêncio que criou a regra.
- **A extensão do Chrome cai no meio da sessão.** Já aconteceu mais de uma vez:
  funciona no começo do turno e some depois. Não conte com ela para o passo
  final de uma cadeia — faça o que depende dela cedo, ou tenha o plano B (acima).
- **`gh` CLI devolve 403** para a API deste repo pelo mesmo motivo.
- **`raw.githubusercontent.com` serve cache** de até alguns minutos. Para
  conferir o que foi publicado, use `git clone --depth 1 --branch <branch>` e
  `cmp`, nunca `curl` no raw. Isso já produziu um diagnóstico falso.
- **Os endpoints do Yahoo não são alcançáveis** do contêiner, nem Stooq, Alpha
  Vantage ou brapi. Os testes são todos offline, de propósito. Para **investigar**
  a fonte ao vivo, use o navegador do usuário: navegue até a URL da API e leia o
  JSON com `javascript_tool` (`JSON.parse(document.body.innerText)`), ou navegue
  até a raiz do host e faça `fetch` same-origin para fugir do CORS.
- `git clone` e `git ls-remote` por HTTPS **funcionam** (leitura).

## Depois de publicar, confira

Transcrição por MCP já corrompeu arquivo em silêncio (um acento trocado por um
subagente). Toda publicação é conferida byte a byte — inclusive a que o usuário
fez à mão:

```bash
git clone -q --depth 1 --branch <branch> https://github.com/jmagomez/projeto_bloomberg.git chk
cmp <arquivo-local> chk/<arquivo>
```

Há um jeito mais barato, que não baixa nada e não gasta contexto: o hash do blob
do git é determinístico, e a listagem de diretório do MCP devolve o de cada
arquivo. Compare os dois lados:

```bash
git hash-object <arquivo-local>     # local
```

```
get_file_contents(path="scripts/", ref="refs/heads/<branch>", fields=["name","sha"])
```

SHAs iguais significam bytes iguais — é a mesma garantia do `cmp`, por uma
chamada de listagem em vez de um clone. Use isto por padrão e o clone quando
precisar do arquivo em disco de verdade.

Ao delegar a transcrição a um subagente, exija que ele escreva a cópia em disco
e rode `cmp` **antes** de publicar: um retry de `push_files` é outra retranscrição
e tem o mesmo modo de falha.

## Antes de abrir PR

```bash
ruff check .
ruff format --check .      # 5 scripts antigos de ETL já estão fora de forma; ignore
PYTHONPATH=scripts pytest -q
```

O CI roda `pytest` sem `PYTHONPATH` — quem resolve é `tests/conftest.py`.

## Diagnóstico: onde olhar primeiro

Falha da rotina quase sempre é a fonte, não o código. O log do passo
"Atualiza dados" diz qual dos casos é, com as datas. Antes de propor correção,
leia o log da rodada que falhou — a aba Actions, filtrada por `is:failure`.

E antes de propor correção de **frequência**, meça. O histórico de commits de
`data.js` dá a série de pregões publicados, e a lista de sessões conhecidas sai
do próprio `data.js` — dá para medir a defasagem sem calendário de feriados e
sem rede. Foi assim que "a fonte parece lenta" virou "21% das rodadas, sempre
exatamente um pregão".

## Convenções comuns a todos os pipelines

@CONVENCOES-COMUNS.md

Esse arquivo é uma cópia sincronizada de
https://github.com/jmagomez/convencoes-claude. Não edite a cópia daqui: a
próxima sincronização a sobrescreve sem avisar. Mude a fonte, e o workflow
"Sincronizar convenções" traz a mudança de volta.
