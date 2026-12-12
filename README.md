# Pipeline ETL de Ações — "Sua Própria Bloomberg"

Pipeline de dados que coleta cotações diárias de uma ação da B3 (PETR4), trata os dados e os publica em um dashboard estático, além de carregá-los em um banco SQLite na arquitetura medalhão (raw → silver → gold).

📊 **Dashboard:** https://jmagomez.github.io/projeto_bloomberg/

## Estrutura

```
projeto_bloomberg/
├── scripts/
│   ├── yahoo_chart.py        # cliente do Yahoo Finance + validação de atualidade
│   ├── analitica.py          # cálculos financeiros puros (beta, correlação, retorno total, vol)
│   ├── noticias.py           # coleta e acervo de manchetes datadas
│   ├── update_dashboard.py   # gera data.js (stats, drawdown e séries diária, semanal, mensal, proventos, Brent, ON/PN, ADR, risco e Ibovespa)
│   ├── emit_summary.py       # resumo do último pregão para o e-mail da rotina
│   ├── extract_petr4.py      # (ETL) baixa cotações da Alpha Vantage -> data/raw/*.json
│   ├── transform_petr4.py    # (ETL) limpa e padroniza -> data/silver/*.csv
│   ├── load_petr4.py         # (ETL) carrega no SQLite -> data/gold/petr4.db
│   ├── query_petr4.py        # (ETL) consulta o banco e imprime análises
│   └── run_etl_pipeline.py   # (ETL) extract -> transform -> load -> query
├── tests/                    # testes sem rede das agregações e da validação
├── data/
│   ├── raw/     # dados brutos (JSON) — inclui um arquivo de exemplo
│   ├── silver/  # dados tratados (CSV) — gerado, fora do controle de versão
│   └── gold/    # banco de dados (SQLite) — gerado, fora do controle de versão
├── data.js      # payload do dashboard, gerado pela rotina
├── noticias.json # acervo de manchetes, acumulado uma rodada por vez
├── index.html   # dashboard interativo (GitHub Pages)
└── requirements*.txt
```

## O dashboard e sua rotina

`scripts/update_dashboard.py` baixa a série diária da PETR4 desde 2010 no Yahoo
Finance (preço e proventos), busca o Ibovespa (`^BVSP`) para a comparação,
calcula os indicadores e escreve `data.js`. O GitHub Actions roda a rotina
**na manhã seguinte ao pregão**, commita o `data.js` e envia **um** e-mail com
o resumo. São três tentativas — crons às 22:42 UTC de segunda a sexta e às
03:27 e 08:12 UTC de terça a sábado —, e só a primeira que encontra o dado
pronto publica: as outras acham o pregão já publicado e não fazem nada.

Três tentativas, e não uma, porque a execução é **disparo mais fila do GitHub
Actions**, e a fila não se controla: já foi de 5 minutos e já foi de 10 horas
neste repositório. O cron não marca quando a rotina roda; marca quando ela
entra na fila. Os minutos fora de `:00` e `:30` são deliberados: são os
horários mais disputados.

Com essa grade, e sob os atrasos já medidos, **o e-mail chega entre 05:12 e
09:09 de Brasília** — sempre antes da abertura da B3. Não há como fixar a hora
exata; o que há é o intervalo garantido, mais a trava que impede o e-mail de
sair fora dele (ver *Três travas, não duas*).

### Por que várias tentativas, se em outubro foram removidas

A grade teve três horários até 23/10/2026 — 18:47, 20:47 e sábado às 08:13 —,
eles foram removidos, e agora são três de novo. Isso **não** é andar em
círculo: o que mudou no meio foi o código, e é ele que torna a repetição
barata hoje e cara naquela época. Vale reconstruir o raciocínio, porque a
tentação de "simplificar para uma rodada só" volta.

Na época, os dois sintomas tinham a mesma raiz.

**Commits repetidos.** Em quatro das cinco últimas sextas, o mesmo pregão foi
commitado três vezes. Comparando duas dessas publicações campo a campo, a única
diferença eram `stats.updated` e `stats.updated_utc` — o carimbo da hora em que
a rotina rodou. Como esses campos mudam sempre, o `git diff --cached --quiet` do
workflow nunca podia ser verdadeiro, e toda rodada virava commit, push e e-mail
com os mesmos números.

**Falha diária.** 24 das 63 rodadas entre 15/09 e 23/10 terminaram em erro,
todas com a mesma mensagem e sempre na segunda rodada do dia. O log da #91 é
representativo: a fonte informa que o último pregão fechado é 13/10 e serve uma
série que termina em 09/10 — cache velho de um nó do Yahoo. O dashboard já
tinha publicado 13/10, ou seja, **estava correto e em dia**; mas a trava
perguntava "a coleta avançou?" em vez de "o dashboard está atrás da fonte?", e
respondia falha. Alarme que toca em dia normal ensina a ignorar alarme.

As duas correções estão no código, não na grade:

- `mesmo_conteudo()` compara o payload novo com o publicado ignorando os campos
  de carimbo de hora. Se nada mudou, o arquivo **não é reescrito** — e aí o
  `git diff` do workflow enfim diz a verdade. A rotina passa a ser idempotente:
  rodar duas vezes no mesmo pregão tem o mesmo efeito que rodar uma.
- `situacao_da_coleta()` separa três desfechos onde antes havia dois: `publica`,
  `em_dia` (a fonte serviu cache velho, mas o dashboard já tem aquele pregão —
  nada a fazer, saída 0) e `atrasado` (a fonte deve um pregão que o dashboard
  não tem — essa, sim, é falha).

Com essas duas correções a repetição deixou de custar: a segunda tentativa de
um mesmo pregão não reescreve o arquivo, não commita, não manda e-mail e não
alarma. Em outubro a grade foi reduzida a uma rodada porque, **sem elas**, cada
rodada extra rendia um commit e um alarme. Hoje o cálculo é o oposto — e duas
medições posteriores obrigaram a voltar a repetir:

- a fila do Actions atrasou **8 h 48** em 28/11, e a rodada única executou
  dentro do pregão, sem publicar nada;
- a fonte ainda mexe na barra horas depois do fechamento, o que estreita a
  janela segura para cinco horas por dia (ver *Três travas, não duas*).

Com uma janela de cinco horas e uma fila que varia dez, uma tentativa só é
aposta. Para recuperar na hora, o disparo manual continua na aba Actions.

A grade chegou a ter quatro horários (02:23, 04:11, 05:41 e 06:53) e voltou a
três em 12/12/2026, por duas razões medidas. A primeira: aqueles quatro cobriam
fila de 2,90 h a 17,45 h, e **fila curta ficava descoberta** — em quatro dos
nove dias medidos em dezembro o melhor atraso do dia foi menor que 2,63 h, e
nesses dias a grade inteira erraria a janela. A segunda: o atraso piorou quase
monotonicamente desde que a grade ganhou disparos (0,09 h em 02/12 a 10,13 h em
12/12). É correlação, não causa provada, mas inflar a grade não é resposta.

### Fonte atrasada não é rotina quebrada

Tirada a segunda rodada, sobraram duas falhas — #111 (27/10) e #113 (28/10) —
com a mesma assinatura: a fonte anuncia em `regularMarketTime` o pregão que
acabou de fechar, serve uma série que termina no anterior, e o dashboard está
justamente nesse anterior. Nas duas vezes a rodada seguinte publicou o pregão
normalmente. O dashboard nunca exibiu número errado; o que houve foi um e-mail
de erro sobre um fato alheio, numa noite em que não havia ação possível.

`situacao_da_coleta` passou a medir **há quanto tempo** a pendência existe:

| desfecho | quando | saída |
| --- | --- | --- |
| `publica` | a coleta avançou | 0 |
| `em_dia` | cache velho, dashboard já tem o pregão | 0 |
| `aguarda` | a pendência é do pregão que acabou de fechar | 0, com `::warning::` |
| `atrasado` | a mesma pendência sobreviveu à rodada seguinte | 2, e-mail de erro |

A idade é medida contra **hoje no fuso da B3**, não contra o que está
publicado. Entre dois pregões consecutivos cabem de 1 a 6 dias de calendário
(fim de semana, feriado, Carnaval), e medir contra o publicado exigiria o
calendário de feriados que este projeto faz questão de não ter. `pendente` é
uma data de pregão afirmada pela própria fonte: se é de hoje, é fresca. A
tolerância é de 1 dia, não 0, porque a rodada atrasa na fila e às vezes executa
depois da meia-noite de Brasília, quando a data da bolsa já virou e o pregão em
questão continua sendo o da véspera.

Nada é escrito no caso `aguarda` — e é por isso que ele não gera e-mail de
fechamento repetido: sem mudança em `data.js`, o passo de e-mail nem roda.

### O e-mail segue o `data.js`, não o commit

O acervo de manchetes cresce por conta própria, e uma rodada em que só
`noticias.json` muda não trouxe fechamento novo. O workflow separa os dois
casos: commita o que mudou, mas só manda o e-mail do pregão quando `data.js`
mudou. Sem essa distinção, um dia sem pregão novo mas com manchete nova
anunciaria de novo o fechamento da véspera.

### E o assunto do e-mail diz quando o dado está incompleto

"`data.js` mudou" ainda não é a pergunta toda. Em 26/11/2026 a fonte devia o
pregão de 25/11, serviu a série até 24/11, e a rotina publicou esse avanço
parcial — corretamente: avançar é melhor que ficar parado, e o dashboard já
sinaliza a pendência num aviso. O e-mail, que não sabia nada disso, saiu com o
assunto **"PETR4 R$ 40,55 (−1,82% no dia) — pregão de 2026-11-24"** numa noite
em que o pregão do dia era o de 25/11.

O número nunca esteve errado e a data sempre esteve no assunto. O problema é de
leitura: chegando de madrugada, com a cotação em destaque, esse assunto se lê
como "o fechamento de ontem" — e era o de dois dias antes. Em notificação de
celular, que mostra só o começo, não havia como perceber.

A ressalva passou a vir **na frente**:

```
⚠️ PETR4 incompleto — a fonte ainda deve o pregão de 2026-11-25;
   o dashboard vai até 2026-11-24 (R$ 40.55)
```

e o corpo ganha um bloco de aviso antes de qualquer número, dizendo o que falta,
o que há, e que nada ali foi estimado. Sem pendência, assunto e corpo seguem
exatamente como eram.

Assunto e título são montados em `emit_summary.py`, não em expressão de YAML —
que é o que permite ter teste para os dois estados. Expressão de YAML não se
testa, e foi justamente no assunto, onde não havia teste, que o defeito morou.

### O pregão que a fonte anuncia e não entrega

É o defeito mais frequente da fonte, e o mais caro: **21% das rodadas entre
15/09 e 27/11 publicaram um pregão atrás** — sempre exatamente um, sempre
porque o Yahoo reportava o pregão em `meta.regularMarketTime` e omitia a barra
diária. Diferente do incidente de 28/08, aqui a barra não vem incompleta: ela
não existe, não há nem `timestamp` para o dia.

Medido em 27/11, com o pregão de 26/11 ainda faltando às 00:55 de Brasília e já
presente às 14:30: a fonte leva horas para consolidar, e nenhuma espera razoável
dentro de uma rodada cobre isso.

**O `meta` já traz quatro dos cinco campos**, e já consolidados, depois do
leilão: `regularMarketPrice`, `regularMarketDayHigh`, `regularMarketDayLow` e
`regularMarketVolume`. Faltava só a abertura — e os 29 campos do `meta`,
conferidos um a um em 27/11, não têm nenhum de abertura. Era por isso que a
recomposição não existia.

A abertura veio da **série intradiária da mesma fonte**. Comparando a primeira
barra de 5 min com a abertura oficial em 60 pregões:

| | |
| --- | --- |
| pregões comparados | 60 |
| abertura idêntica à oficial | **59** |
| maior divergência | 0,22% (2026-11-16) |

O único desvio é justamente aquele em que a primeira barra só aparece às 10:50 —
a série perdeu a abertura, e o primeiro negócio disponível já não era o do
leilão. As barras boas começam às 10:00 (39×), 10:05 (18×) e 10:10 (1×); as
ruins, às 10:45 e 10:50. Daí a guarda: a primeira barra precisa começar dentro
de **15 minutos** do início do pregão, lido da própria resposta.

**Só a abertura vem do intradiário**, e isso é medido, não suposto. No pregão de
26/11 a série de 5 min termina às 16:55 e perde o leilão de fechamento:

| campo | oficial | derivado do intradiário | erro |
| --- | ---: | ---: | ---: |
| abertura | 42,61 | 42,61 | **0,00%** |
| máxima | 44,00 | 43,39 | −1,39% |
| mínima | 42,32 | 42,32 | 0,00% |
| fechamento | 43,19 | 42,53 | −1,53% |
| volume | 43.533.300 | 32.793.000 | −24,67% |

Reconstruir o dia inteiro a partir do intradiário é a armadilha óbvia aqui. A
abertura é a única coisa que o leilão de fechamento não contamina.

Nada é estimado: cada campo continua sendo um número que a fonte publicou para
aquele pregão. O que muda é de qual resposta ele vem. A barra recomposta sai
marcada (`c_de_meta`, `o_de_intradiario`), e as coerências de sempre valem entre
as duas respostas — máxima ≥ mínima, fechamento e abertura dentro da faixa. Se
não fecharem, a barra não é montada e a pendência permanece.

A quarta requisição (o intradiário) só acontece quando falta pregão. Rodada
saudável não paga por ela.

### Por que não uma segunda fonte

A pergunta natural é trocar ou duplicar a fonte. Avaliado em 27/11:

| candidata | veredito |
| --- | --- |
| **Stooq** | o endpoint de CSV responde `Access denied` a acesso automatizado. Fora. |
| **Alpha Vantage, brapi.dev** | revendem o mesmo dado de origem. Acrescentam disponibilidade, não autoridade — e exigem chave, sem evidência de que sejam mais rápidas para a B3. |
| **COTAHIST da B3** | a única genuinamente **a montante** do Yahoo, e a única que seria autoridade de verdade. Integração pesada (ZIP de registros de largura fixa) e não validada daqui. |

Nenhuma delas é necessária se o buraco pode ser tapado com o que a fonte atual
já publica — e podia: faltava **um campo**, e a mesma API o tinha em outro
intervalo. Antes de acrescentar fornecedor, esgote o que o atual já entrega. A
porta para a COTAHIST fica aberta se um dia o problema deixar de ser um campo e
passar a ser a fonte inteira.

### O painel que passou sete semanas pela metade

Este é o incidente mais incômodo do projeto, porque não houve erro de número:
houve um painel errado que ninguém viu.

Em 24/10/2026 a série do Brent em reais cobria **98,6%** dos pontos
publicados. Em 25/10 caiu para **43,1%**, e ficou lá: **25 de 25 publicações
seguintes** saíram assim. Nenhuma trava reclamou, e com razão — nenhum valor
ficou impossível. Só faltavam pontos, e falta de ponto não era medida em
lugar nenhum.

**A causa não era a fonte.** Medido na API em 11/12/2026, `BRL=X` devolvia
4.409 fechamentos válidos em 4.420 pontos, e `BZ=F`, 4.231 em 4.268. A fonte
estava íntegra. O defeito era de alinhamento, e em dois degraus:

| | |
| --- | --- |
| Brent ∩ câmbio ∩ pregões da B3 | **84,3%** dos pregões |
| …nas datas de **fim de semana de pregão** | **35,9%** |

A série em reais só existe onde Brent e câmbio têm cotação no mesmo dia
(`serie_em_reais` cruza as duas, de propósito: converter o Brent de ontem pelo
câmbio de hoje produziria um movimento que não aconteceu). Esse conjunto não é
o dos pregões da B3 — e os carimbos de hora do Yahoo para câmbio e futuro, que
ora vêm às 00:00 ora às 23:00, jogam parte das barras para o dia anterior.

O segundo degrau é o que transforma 84% em 36%: `amostra_semanal` lê
**exatamente a última data da semana**, e é justamente aí que o buraco cai com
mais frequência. Um dado presente em 5 de cada 6 dias virava um ponto
publicado a cada 3 semanas.

**O conserto.** `indice_base_100` passou a repetir o último valor conhecido nas
datas sem cotação, como `alinha_referencia` já fazia para o Ibovespa desde
sempre. Nunca interpola, e nunca inventa nada antes do primeiro dado. Isso é
preenchimento para **desenhar linha**, e continua proibido na estatística:
`corr` e `beta` saem de `pares_de_retornos`, que só usa as datas em que as duas
séries negociaram.

**E uma medida, para a próxima não demorar sete semanas.**
`stats.cobertura_auxiliar` publica quanto cada série auxiliar de fato cobre,
medido antes de qualquer repetição. `suprime_paineis_rarefeitos` compara com o
publicado e, numa queda acima de 10 pontos, tira o painel do payload e emite
`::warning::` — **sem falhar**. Painel que some é honesto de um jeito que
painel pela metade não é, e alarme que toca sete semanas seguidas sobre algo
que não se pode consertar daqui é alarme que se aprende a ignorar.

Uma ressalva sobre o que **não** se afirma aqui. No mesmo período o beta ao
Brent exibido no topo caiu de 0,352 para 0,125, e a correlação de 0,441 para
0,166. É tentador atribuir isso à rarefação, e pode ser — `estatisticas_moveis`
usa janela de 60 **pares**, então com datas faltando ela ainda tem 60 pares,
só que de retornos de vários dias em vez de diários, o que muda o que o número
mede. Mas mercado também muda, e daqui não dá para separar as duas coisas. O
que está medido é a cobertura; o beta fica registrado como coincidente, não
como explicado.

### Três travas, não duas

A rotina só escreve quando **as três** deixam, e elas respondem perguntas
diferentes. A distinção não é acadêmica: confundir as duas primeiras mandou
dois e-mails com fechamentos diferentes para o mesmo pregão, e a falta da
terceira mandou um e-mail às 14:00 de Brasília.

**`pregao_em_curso` — "o dia ainda está em movimento?"** Lê
`currentTradingPeriod` da própria resposta da fonte e considera o dia aberto
durante o pregão regular mais uma hora, que cobre o after-market da B3 (até
17:55 BRT). A B3 negocia das 13:00 às 20:00 UTC, então esta trava libera às
21:00 UTC.

**`fechamento_consolidado` — "a fonte já terminou de fechar o dia?"** Mede
12 horas contra `regularMarketTime`. Existe porque a primeira não basta: o
Yahoo publica a barra diária **antes** de incorporar o leilão de fechamento.

**`dentro_da_janela` — "que horas são aqui?"** Compara o relógio UTC contra
`JANELA_PUBLICACAO` (08:00–13:00 UTC = 05:00–10:00 BRT). Existe porque as duas
primeiras **dependem de haver pregão**, e no sábado e no feriado não há.

#### O incidente de 10/12/2026

| | 21:19 UTC | 01:32 UTC |
| --- | --- | --- |
| fechamento | R$ 41,66 | **R$ 41,42** |
| volume | 35,2 M | **38,3 M** |
| variação no dia | 1,17% | **0,58%** |

Os 3,1 M de diferença no volume são o leilão de fechamento entrando na barra.
Às 21:19 o after-market tinha encerrado havia 24 minutos — `pregao_em_curso`
liberou corretamente — e mesmo assim o dado não estava pronto. Foram dois
e-mails, e o primeiro trazia um fechamento que nunca existiu.

Não é caso isolado: em 25/09/2026 a barra ainda estava errada **seis horas**
depois do fechamento (R$ 47,99 às +4 h09 e +6 h02; R$ 48,07 às +18 h57). Não
há margem curta que resolva, e por isso a margem é de 12 horas.

Um aviso sobre a medição: só se descobre que um valor estava errado quando o
pregão é republicado por acaso. Dos 19 pregões republicados na história do
repositório, 2 mudaram de fechamento — entre os publicados uma única vez não
há como saber. A taxa real é desconhecida e maior que 2/19, o que é razão a
mais para a margem larga.

#### O incidente de 12/12/2026

Dos quatro disparos daquele sábado o GitHub executou **um**: o das 06:53, às
17:00 UTC, 10 h 08 depois. Os outros três não dispararam — que é falha
diferente de disparar atrasado, e que nenhum horário de cron conserta.

A rodada que sobrou encontrou as duas travas satisfeitas: sem pregão no
sábado, `pregao_em_curso` não tinha o que barrar, e a barra de sexta já havia
consolidado havia muito. Publicou. **O e-mail chegou às 14:00 de Brasília** —
sobre um pregão de sexta, com a B3 reabrindo na segunda. Num dia útil o mesmo
atraso teria caído dentro do pregão seguinte e a rodada sairia em silêncio pelo
código 9; foi o sábado que expôs o flanco.

A correção é a terceira trava, e ela tem preço: **quando toda a grade erra a
janela, o pregão não vai por e-mail naquele dia.** O fechamento entra na série
na publicação seguinte, mas o e-mail daquele dia falará de outro pregão. É
e-mail na hora certa ou e-mail nenhum — troca assumida de propósito, depois de
o e-mail fora de hora ter sido o defeito relatado.

#### A janela que sobra

As travas recortam cinco horas por dia em que publicar é seguro:

| | |
| --- | --- |
| antes de **08:00 UTC** | a barra ainda pode mudar — a consolidação segura — e o e-mail chegaria de madrugada |
| **08:00–13:00 UTC** | janela útil |
| depois de **13:00 UTC** | o pregão seguinte abriu (10:00 BRT) |

Nenhum cron cai lá dentro com certeza, dada a fila. Então a grade não escolhe
horário: escolhe, para cada cron, **que faixa de fila ele converte em execução
dentro da janela**. Três crons espaçados de 4 h 45 cobrem de 0 a 14 h 18 de
fila sem buraco, com 15 min de sobreposição em cada emenda:

| cron (UTC) | dias | cobre fila de | e-mail sai entre |
| --- | --- | --- | --- |
| 22:42 | seg–sex | 9,30 h a 14,30 h | 05:00–10:00 BRT |
| 03:27 | ter–sáb | 4,55 h a 9,55 h | 05:00–10:00 BRT |
| 08:12 | ter–sáb | 0,00 h a 4,80 h | 05:00–10:00 BRT |

`tests/test_grade_de_crons.py` lê o YAML do workflow e refaz essa conta — a
grade não muda sem a aritmética fechar.

Sob os nove atrasos diários medidos em dezembro, isto é onde o e-mail cairia:

| fila medida | 0,09 h | 0,65 h | 1,94 h | 2,63 h | 5,14 h | 6,79 h | 8,71 h | 10,10 h | 10,13 h |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| e-mail (BRT) | 05:17 | 05:51 | 07:08 | 07:49 | 05:35 | 07:14 | 09:09 | 05:48 | 05:49 |

Quem cai fora sai por `SAIDA_PREGAO_EM_CURSO` (9) **antes de escrever qualquer
coisa**. A saída 9 não é falha: o workflow pula o commit e os e-mails e termina
verde. Uma desistência esperada que disparasse alerta todo dia seria a forma
mais rápida de treinar alguém a ignorar o alarme.

E o custo de publicar só na manhã seguinte é aceito de propósito. Um e-mail
certo às 6 h vale mais do que dois na véspera, um deles errado.

Para publicar no meio do dia sabendo o que se está fazendo, o disparo manual na
aba Actions tem a opção **Publicar mesmo com a bolsa operando** (variável
`FORCAR_PREGAO_ABERTO`). Mesmo forçada, a barra parcial do dia continua sendo
descartada — forçar muda quando a rotina publica, nunca o que ela aceita como
dado.

### Por que a rotina se recusa a publicar dado defasado

Em 22/08/2026 o endpoint do Yahoo respondeu HTTP 200 com a série terminando em
20/08 (quinta), embora o pregão de 21/08 (sexta) já estivesse fechado havia
horas. A rotina antiga publicou assim mesmo, e o dashboard ficou uma semana
exibindo o penúltimo pregão.

A rotina atual compara duas informações que vêm na **própria resposta** do
Yahoo:

| campo | significa |
| --- | --- |
| `meta.regularMarketTime` | qual foi o último pregão, na visão da fonte |
| último item de `timestamp` | qual foi o último pregão realmente entregue |

Se o segundo for anterior ao primeiro, a série está defasada. A rotina então
reconsulta (`query1`/`query2` e uma janela curta, que têm caches independentes).
Se o pregão continuar faltando **e a coleta não avançar em relação ao que já
está publicado**, o job falha sem escrever nada — o dashboard mantém o último
dado íntegro e um e-mail de alerta é enviado. Se a coleta avançou mas ainda
deve um pregão, o avanço é publicado com a pendência sinalizada em
`stats.pending_session`, e o dashboard mostra o aviso. Uma segunda trava impede
que o novo `data.js` termine antes, ou tenha menos pregões, do que o já
publicado.

Nenhum calendário de feriados é necessário: `regularMarketTime` já responde
"qual foi o último pregão" mesmo em feriados e emendas.

### O terceiro incidente: a barra zerada (31/08/2026)

O Yahoo entregou a barra do pregão com `open`, `high`, `low` e `volume` iguais a
**`0`** — não `null` — e o fechamento correto. A peneira de então só testava
`None`, os zeros passaram inteiros, e o `data.js` publicou abertura, máxima,
mínima e volume zerados. Pior: como zero passou a ser o menor valor da série
desde 2010, o cartão "Mínima" do dashboard foi ao ar exibindo **R$ 0,00**.

Três travas, em camadas independentes:

1. `preco_possivel()` só aceita número finito e maior que zero. `barra_coerente()`
   recusa máxima abaixo da mínima. A barra que falhar em qualquer um dos dois é
   descartada inteira.
2. A barra descartada **não é reinventada**. O `meta` traz
   `regularMarketDayHigh/Low/Volume` mas **não** traz a abertura — não há de
   onde tirar esse campo sem inventá-lo. A série fica sem aquele pregão, a
   pendência é sinalizada, e a rodada do dia seguinte pega a barra consolidada.
3. `confere_precos_possiveis()` reexamina o **payload pronto** e recusa qualquer
   preço ≤ 0 em `stats`, `D` ou `W`. Por olhar o resultado e não o caminho, essa
   trava vale também para código que venha a ser acrescentado depois.

Uma nota sobre a primeira versão dessa correção, que também exigia abertura e
fechamento dentro da faixa `[low, high]`: rodada contra a série inteira, ela
reprovava **2014-04-02** — pregão real, 66 M de volume, em que o Yahoo publica
`close` 15,56 contra `low` 15,70. Defeito antigo do histórico da fonte, não
barra suja. A trava de regressão barrou a publicação antes que o buraco entrasse
no `data.js`, e a checagem foi afrouxada para só o que é absurdo em qualquer
leitura. Inconsistência leve agora rende `::warning::` no log, sem remover nem
corrigir nada.

### O segundo incidente: a barra com `close` nulo (28/08/2026)

Nos dias 28 e 29/08 a rotina falhou (runs #16 e #17). A causa não foi série
truncada: o Yahoo passou a servir a barra do pregão com `open`, `high`, `low` e
`volume` preenchidos e `close` (e `adjclose`) **nulos**, e assim ficou por mais
de 24 horas. A barra caía fora na extração, a série ficava um pregão atrás do
que o próprio `meta.regularMarketTime` reportava, e a trava acima — corretamente
— se recusava a publicar. Só que nenhum retry resolve um defeito persistente da
fonte.

O fechamento estava na mesma resposta, em `meta.regularMarketPrice`, ao lado de
`regularMarketDayHigh/Low/Volume` que batiam com a própria barra.
`recupera_fechamento_do_meta()` usa esse valor, e **só** quando todas estas
condições valem ao mesmo tempo:

- o pregão já terminou (`regularMarketTime` ≥ fim do horário regular);
- a barra faltante é a **última** da série — buraco no meio nunca é preenchido;
- ela é a barra do pregão que o `meta` reporta;
- `open`, `high` e `low` da barra estão preenchidos;
- o preço cai **dentro** da faixa `[low, high]` da própria barra.

Fora disso, nada é recomposto. Nenhum preço é estimado, interpolado ou
extrapolado em nenhum caminho do código. Quando o fechamento vem por essa via, o
`data.js` registra `stats.close_source = "meta"` e o rodapé do dashboard diz de
onde o número veio.

O dashboard também exibe um aviso quando os dados carregados são mais antigos
do que os dias úteis já decorridos, para o caso de a própria rotina ter parado
de rodar.

## Como rodar

Instale as dependências:

```bash
pip install -r requirements.txt              # pipeline ETL completo
pip install -r requirements-dashboard.txt    # só a rotina do dashboard
pip install -r requirements-dev.txt          # lint e testes
```

As versões são **fixadas com `==`**. Com `>=`, o pip instalava sempre a mais
recente e não havia como saber em que versão a rotina rodou num dia específico —
uma quebra a montante chegaria sem aviso, direto em produção. Com o pin, cada
atualização vira um PR do Dependabot (agrupado, semanal) que passa pelo CI antes
de entrar.

### Atualizar o dashboard localmente

```bash
python scripts/update_dashboard.py
```

Códigos de saída: `0` sucesso — publicou, ou não havia o que publicar (nada
mudou desde a última vez; a fonte serviu cache velho com o dashboard já em dia;
ou a fonte ainda deve o pregão que acabou de fechar e a rotina aguarda a
próxima rodada) · `2` a fonte deve um pregão e o dashboard **está parado atrás
dele há mais de uma rodada** — nada foi escrito · `3` fonte indisponível · `9` a
bolsa ainda estava operando, **ou o pregão fechou há menos de 12 h e a fonte
ainda pode mexer na barra**, **ou a execução caiu fora da janela de 08:00–13:00
UTC**, e a rotina desistiu sem escrever nada (rodar de novo mais tarde, ou
`FORCAR_PREGAO_ABERTO=1` para publicar mesmo assim).

Rodando à mão fora da janela — à tarde, por exemplo — a saída será `9` e nada
será escrito. É esperado: a trava de janela não distingue rodada agendada de
rodada manual, e é `FORCAR_PREGAO_ABERTO=1` que a dispensa.

Nos casos de saída `0` em que nada foi escrito, o workflow não commita e não
manda e-mail. O e-mail do pregão só sai quando o `data.js` de fato mudou — uma
manchete nova para um pregão fora da janela publicada versiona o
`noticias.json` sem disparar e-mail.

### Pipeline ETL (Alpha Vantage)

1. **(Opcional) Para coletar dados novos**, obtenha uma chave gratuita da
   [Alpha Vantage](https://www.alphavantage.co/support/#api-key), copie
   `.env.example` para `.env` e preencha `ALPHA_VANTAGE_API_KEY`. Depois:
   ```bash
   cd scripts && python run_etl_pipeline.py
   ```

2. **Para testar sem chave de API**, o projeto já inclui um arquivo de dados
   brutos de exemplo em `data/raw/`. Basta rodar a partir do transform:
   ```bash
   python scripts/transform_petr4.py
   python scripts/load_petr4.py
   python scripts/query_petr4.py
   ```

### Testes

```bash
pip install -r requirements-dev.txt
pytest        # 230 testes, nenhum acessa a rede
ruff check .
```

Dez deles cobrem as duas travas de fonte, incluindo os dois incidentes de
fechamento não consolidado (25/09 e 10/12 de 2026) como regressão. Outros
quatorze cobrem o painel rarefeito de 25/10 — a repetição no desenho, a
medida de cobertura da origem e a supressão que avisa sem falhar. Os dezoito
mais recentes cobrem a trava de janela e a aritmética da grade de crons, com o
e-mail das 14:00 de 12/12 como regressão: `tests/test_grade_de_crons.py` lê o
YAML do workflow e refaz a conta de cobertura de fila, de modo que mexer na
grade sem fechar a aritmética derruba o CI.

## Estrutura do `data.js`

```js
window.PETR4 = {
  stats: { last_date, last_close, prev_close, day_change_pct, day_open,
           day_high, day_low, day_volume_M, ret_annual_pct, div_yield_ttm_pct,
           vol_pct, vol_annual_pct, avg_vol_M, updated_utc,
           // drawdown
           max_drawdown_pct, max_drawdown_de, max_drawdown_ate,
           max_drawdown_recuperado, drawdown_atual_pct, ath_close, ath_date,
           // procedência do dado
           pending_session,   // pregão que a fonte deve, ou null
           close_source,      // "chart" (barra) ou "meta" (regularMarketPrice)
           cobertura_auxiliar, // quanto cada série auxiliar de fato cobre
           ... },
  D:   { d, o, h, l, c, v, e },   // últimos ~520 pregões (candles diários)
  W:   { d, o, h, l, c, v, e },   // séries semanais desde 2010
  M:   { d, r },                  // retorno % mês a mês, para o heatmap
  DIV: { y, v },                  // proventos por ano (R$/ação)
  REF: { D, W },                  // Ibovespa alinhado às datas de D e W

  // --- blocos analíticos, em resolução semanal ---
  TR:    { d, preco, total, yd, y },      // retorno total x preço; yield TTM
  BRENT: { d, p, b, md, corr, beta },     // PETR4 x Brent em R$; corr/beta móveis
  PARES: { d, onpn, adr },                // PETR3÷PETR4; prêmio do ADR (%)
  RISCO: { d, v21, v63, v252,             // vol. realizada anualizada por prazo
           md, corr_ref, beta_ref },      // corr/beta móveis contra o Ibovespa
  SESSAO: { d, o, h, l, c, v, prev, var_pct,
            gap_pct, intradia_pct, fecha_em, vol_vs_mediana, amplitude_vs_atr,
            atr_fatores: { ... },         // decomposição do dia (ver abaixo)
            noticias: [{h, t, v, u}] },   // manchetes daquele pregão
  SESSOES: [{ d, c, var, gap, intra, vol, // triagem dos últimos 30 pregões
              res, z, ref, com,           // resíduo e movimento dos fatores
              n: [{h, t, v, u}] }]        // manchetes daquele dia
}
```

### Metodologia dos blocos analíticos

Estão em `scripts/analitica.py`, que é código puro — sem rede, sem estado, e
testado com números conferiíveis à mão. Quatro decisões valem ser lidas antes de
usar os números:

**Retornos logarítmicos** em correlação, beta e volatilidade; aritméticos em
tudo que se compara com um extrato. Log é aditivo no tempo, o que faz a
volatilidade escalar por `√252` sem viés.

**Nada é interpolado.** Os pares usados em correlação e beta são só as datas em
que **as duas** séries negociaram. Repetir o último valor conhecido produziria
retorno zero num dia em que o ativo de fato andou, e retorno zero artificial
derruba correlação e beta. O preenchimento por repetição existe, mas só para
desenhar linha em gráfico — nunca para alimentar estatística.

**Janela incompleta não é publicada.** Correlação de 60 pregões precisa de 60
pregões; antes disso o valor é `null` e o gráfico não desenha. Beta com 8
observações é ruído com casas decimais.

**As séries longas saem amostradas por semana** (a última observação de cada
uma). Amostrar não é suavizar: nenhum valor é recalculado ou misturado com o
vizinho, e cada ponto publicado existiu naquele pregão. Em resolução diária
esses blocos dobrariam o `data.js` sem mudar nada do que se vê.

Sobre o **ADR**: cada ADR da Petrobras representa 2 ações, mas a rotina não
confia nessa constante — mede a razão implícita nos próprios preços e só publica
o painel se as duas baterem, para que um reagrupamento futuro não faça o painel
mentir em silêncio. E o prêmio deve ser lido com cuidado: o ADR negocia em Nova
York cerca de duas horas depois do fechamento da B3, então parte do desvio é
notícia que chegou depois, não arbitragem aberta.

### O pregão do dia, e até onde dá para falar de causa

O painel do último pregão tenta responder à pergunta que o leitor faz primeiro —
*por que a ação andou hoje?* — separando o que é aritmética do que é
julgamento.

**A parte aritmética.** `atribuicao_do_dia()` regride os retornos logarítmicos
da PETR4 sobre **Ibovespa e Brent em reais ao mesmo tempo**, e decompõe o
retorno do dia em quatro parcelas que somam exatamente o total: contribuição do
índice, contribuição do petróleo, intercepto da janela e resíduo.

São dois fatores numa regressão múltipla, e não dois betas univariados somados,
porque índice e petróleo são correlacionados entre si — somar betas univariados
conta o mesmo movimento duas vezes e produz uma "explicação" que passa de 100%
do dia sem que nada de errado apareça na conta. Há teste cobrindo exatamente
esse caso.

O modelo é estimado nos **120 pregões anteriores** ao dia analisado, nunca
incluindo o próprio dia: incluí-lo faria o modelo se ajustar ao movimento que se
quer explicar, encolhendo o resíduo artificialmente.

**Onde a causalidade se resolve, ou não.** O resíduo é reportado em desvios-padrão
dos resíduos da própria janela (`z_residuo`). Abaixo de 1σ, o dia é beta de
mercado e de commodity e não pede explicação específica da companhia — atribuí-lo
a uma manchete seria ler sinal em ruído. Acima de 2σ, houve componente
idiossincrático: isso estabelece **que** algo fora dos dois fatores atuou, e não
**o quê**.

**A triagem dos últimos 30 pregões.** O mesmo cálculo aplicado a cada dia, com
janela deslizante própria — o beta que explica terça é o que vigorava até
segunda, não um beta médio do período. Cada pregão sai com um selo: *beta de
mercado* (|z| < 1), *misto* (1 ≤ |z| < 2) ou *idiossincrático* (|z| ≥ 2), ao lado
das manchetes daquele dia.

A ordem importa. Ler manchete por manchete procurando causa é procurar padrão em
ruído: sempre se acha. O resíduo filtra antes — nos dias em que índice e petróleo
dão conta do movimento, a manchete ao lado é coincidência de data, e a leitura
causal ali é erro de raciocínio, não informação a mais.

O painel também informa **quantos dias marcados o acaso sozinho produziria**: a
2σ, cerca de 4,6% dos pregões cruzam o limiar por sorte, o que num conjunto de 30
dá ~1,4. Se o número observado não excede isso, o painel diz explicitamente que o
que se vê é compatível com ruído puro. Sem essa correção para comparações
múltiplas, qualquer janela longa o bastante produziria "achados" garantidos.

**A anatomia complementa.** `anatomia_do_pregao()` separa o **gap** (abertura
contra fechamento anterior) do **intradiário** (fechamento contra abertura). É o
teste mais barato de quando a informação chegou: notícia da véspera aparece no
gap, fluxo formado durante a sessão aparece no intradiário. Junto vêm onde o
fechamento caiu na faixa do dia, o volume contra a mediana de 21 pregões e a
amplitude contra o ATR.

**Duas ressalvas que ficam escritas no painel.** O modelo mede associação, não
causa — a direção econômica entre petróleo e petroleira é evidente, mas o modelo
em si não a prova. E Brent e câmbio negociam além do horário da B3, então o
alinhamento diário é imperfeito.

### Manchetes: o que a rotina faz e o que ela não faz

`scripts/noticias.py` coleta manchetes reais, datadas e atribuídas — título,
veículo, horário e link — e as guarda por data de pregão em `noticias.json`. O
dashboard as exibe ao lado da variação daquele dia.

Ela **não** afirma que a ação subiu ou caiu *por causa* de nenhuma delas.
Coincidência de data não estabelece causa, e uma rotina automática que
escrevesse "a ação caiu porque X" estaria produzindo análise inventada com
aparência de fato. O que se entrega é contexto datado e a fonte primária a um
clique; a leitura causal é de quem tem o resto do quadro.

O acervo é acumulado porque o endpoint de busca do Yahoo só devolve manchetes
recentes — não há arquivo consultável para trás. Cada rodada mescla o que
encontrou ao que já estava guardado, deduplicando por link, e o item já guardado
prevalece sobre uma reescrita posterior do título. Nos primeiros dias há pouca
coisa, e isso aparece como está: "sem manchete guardada para este pregão".

A relevância é filtrada mecanicamente, em três regras: entra o que menciona a
empresa no título, **ou** o que tem poucos tickers relacionados *e* usa
vocabulário do setor no título; e sai, em qualquer caso, o que for compilação de
mercado enfileirando companhias.

As duas últimas regras vieram dos dados, não de hipótese. Nas primeiras semanas
de coleta o acervo guardou 7 manchetes em 30 pregões, e 3 delas não eram sobre a
companhia: duas da KNOT Offshore — armadora que fretea navios à Petrobras, e que
o Yahoo por isso marca com o ticker PBR — e uma lista de dez recomendações de
analista que citava "Petrobras" no meio do título. `depura` reaplica a peneira
ao acervo a cada rodada, para que uma correção no filtro limpe o histórico em
vez de valer só dali para a frente.

O custo dessa precisão é conhecido: um fato relevante cujo título não use nenhum
termo do setor nem o nome da empresa não entra. A peneira erra para menos.

`M` omite o primeiro mês da série: não há fechamento anterior que sirva de base,
e uma base parcial daria um número não comparável com os demais.

`REF` só existe quando a coleta do Ibovespa deu certo — ela nunca derruba a
rotina. Sem o bloco, o painel de comparação simplesmente não aparece no
dashboard. O alinhamento repete o último valor conhecido do índice nas datas em
que ele não negociou; **não interpola**, e deixa `null` antes do primeiro dado.

## O dashboard

A página é organizada em quatro seções, com uma faixa fixa no topo trazendo o
que se confere primeiro: fechamento, variação no dia, yield de 12 meses, beta ao
Brent em reais, volatilidade de 21 pregões e posição na faixa de 52 semanas.

| seção | o que responde |
| --- | --- |
| **Preço & técnico** | candles diário e semanal, médias móveis, suporte/resistência, RSI, volume, e a anatomia do **último** pregão com a decomposição do retorno em fatores |
| **Pregões & notícias** | os últimos 30 pregões, cada um com o seu resíduo, o selo de triagem e as manchetes daquele dia |
| **Drivers setoriais** | PETR4 × Brent em reais com correlação e beta móveis; PETR3/PETR4 e paridade do ADR; PETR4 × Ibovespa |
| **Retorno & proventos** | retorno total × retorno de preço, yield TTM ao longo do tempo, proventos por ano, heatmap mensal |
| **Risco** | drawdown, estrutura a termo da volatilidade realizada, beta e correlação móveis ao Ibovespa |

Os painéis ficam todos no DOM e são escondidos por atributo, não removidos: o
`Ctrl+F` do navegador continua achando o conteúdo das outras seções, e o link
com âncora (`#risco`) abre direto na seção. Os gráficos são construídos com
tudo visível e só então as abas escondem o que não é da seção ativa — o
Chart.js mede o canvas na criação, e canvas dentro de container escondido mede
zero.

Além disso, o dashboard traz:

- **volume diário** em barras, sincronizado com a janela do gráfico de preço;
- **drawdown** — a série do recuo desde o topo, mais a pior queda histórica
  (com as datas de pico, fundo e recuperação) e o drawdown atual;
- **heatmap de retornos mensais** (ano × mês), como tabela de verdade, com a
  intensidade da cor proporcional à magnitude do retorno;
- **PETR4 × Ibovespa em base 100**, com janelas de 1, 2, 5 e 10 anos ou a série
  inteira.

As cores foram escolhidas com simulação de daltonismo: o par azul/roxo usado
antes nas médias móveis ficava a ΔE 2,7 sob deuteranopia — praticamente
indistinguível — e foi trocado por azul/amarelo, que fica a ΔE 16,0 no pior caso
simulado.

## Secrets usados pela rotina

| secret | uso |
| --- | --- |
| `MAIL_USERNAME` | conta Gmail remetente do resumo diário |
| `MAIL_PASSWORD` | senha de app do Gmail |

Sem esses secrets a rotina continua atualizando o dashboard; só não envia
e-mail (e registra um aviso no log).

---

Os preços de fechamento não são ajustados por proventos: o indicador "Retorno
no período" soma separadamente os dividendos e JCP pagos por ação. Este projeto
é um exercício de engenharia de dados e **não é recomendação de investimento**.
