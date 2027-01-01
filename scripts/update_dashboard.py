"""Gera o data.js do dashboard PETR4 a partir da série diária do Yahoo Finance.

Blocos publicados:

* ``stats`` — resumo do período inteiro (desde 2010), do último pregão e do
  drawdown; carrega também ``pending_session`` e ``close_source``, que contam ao
  dashboard o que a fonte deixou de entregar e de onde veio o fechamento;
* ``D``    — série diária das últimas sessões (candles e volume diários);
* ``W``    — série semanal OHLCV desde 2010 (gráficos de longo prazo);
* ``M``    — retornos mensais desde 2010 (heatmap ano × mês);
* ``DIV``  — proventos (dividendos + JCP) por ano;
* ``REF``  — fechamentos do índice de referência alinhados às datas da PETR4,
  para a comparação base 100. Some do payload se a coleta do índice falhar;
* ``SESSAO`` — o último pregão por dentro: gap contra intradiário, onde fechou
  na faixa, volume contra a mediana, a decomposição do retorno em Ibovespa,
  Brent em reais e resíduo, e as manchetes daquele dia;
* ``SESSOES`` — a mesma decomposição aplicada aos últimos 30 pregões, cada um
  com a sua janela deslizante, mais as manchetes de cada dia. Serve de triagem:
  mostra quais pregões sequer pedem explicação específica da companhia.

A coleta e a validação de atualidade ficam em ``yahoo_chart.py``. Este módulo
não estima nem completa preço nenhum. Se a fonte deve um pregão mas a coleta
ainda assim avança em relação ao publicado, o avanço é publicado com a pendência
sinalizada; se o dashboard fica parado atrás da fonte, o job falha e o data.js
fica como está.

**Uma publicação por pregão.** ``mesmo_conteudo`` compara o payload novo com o
publicado ignorando ``CAMPOS_VOLATEIS``, e a rotina simplesmente não reescreve o
arquivo quando nada mudou — rodar duas vezes no mesmo pregão tem o mesmo efeito
que rodar uma. ``situacao_da_coleta`` separa "a fonte serviu cache velho e o
dashboard já está em dia" de "o dashboard está atrasado": só a segunda é falha.

**A rotina só publica com o pregão encerrado.** Com a bolsa operando — regular
ou after-market dentro da margem — ela sai por ``SAIDA_PREGAO_EM_CURSO`` sem
escrever nada. Isso não é redundância do cron: o horário do disparo não está sob
o nosso controle (fila do Actions, disparo manual), e publicar no meio do dia
significaria mandar por e-mail um "fechamento" que ainda vai mudar.

**E só publica o pregão que a fonte já consolidou.** Esta é a segunda de três
travas, e cada uma responde a uma pergunta diferente: ``operando`` pergunta se
o dia ainda está em movimento; ``consolidado`` pergunta se o Yahoo já terminou
de fechar a barra.
Em 10/12/2026 a primeira estava satisfeita e a segunda não existia — o pregão
foi publicado às 21:19 UTC a R$ 41,66 e republicado às 01:32 a R$ 41,42, porque
o leilão de fechamento entrou na barra depois. Dois e-mails, dois fechamentos,
o mesmo pregão. Ver ``yahoo_chart.fechamento_consolidado``.

**E só publica dentro da janela da manhã.** A terceira trava não pergunta nada
sobre a fonte: pergunta que horas são. As duas primeiras dependem de haver
pregão, e no sábado não há — em 12/12/2026 a única rodada que o GitHub chegou a
executar saiu com 10 h 08 de fila, às 17:00 UTC, não encontrou pregão algum
para barrá-la e mandou o e-mail às 14:00 de Brasília. ``dentro_da_janela``
fecha esse flanco comparando o relógio contra ``JANELA_PUBLICACAO``.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import analitica as an  # noqa: E402
import noticias as nt  # noqa: E402
from yahoo_chart import (  # noqa: E402
    MARGEM_CONSOLIDACAO,
    DadosDesatualizadosError,
    ErroTransitorio,
    busca_fechamentos,
    busca_serie_diaria,
)

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "data.js"
ARQUIVO_NOTICIAS = BASE / "noticias.json"
PREFIXO = "window.PETR4 = "

# Escape da trava de pregão em curso, para rodar à mão no meio do dia sabendo o
# que se está fazendo. O padrão é não rodar: a variável tem de ser posta de
# propósito, e a rotina diz no log que foi por ela que publicou.
VAR_FORCAR = "FORCAR_PREGAO_ABERTO"
VALORES_VERDADEIROS = {"1", "true", "sim", "yes", "on"}

# Código de saída da desistência deliberada: a rotina não fez nada porque o dia
# ainda não acabou. Não é sucesso (nada foi publicado) nem falha (nada quebrou),
# e o workflow o trata à parte — senão a desistência dispararia o e-mail de erro
# todo dia, que é a forma mais rápida de treinar alguém a ignorar o alarme.
SAIDA_PREGAO_EM_CURSO = 9

# Janela de publicação, em segundos do dia UTC. É a terceira trava, e ela não
# pergunta nada sobre a fonte: pergunta que horas são aqui.
#
# As outras duas travas dependem do pregão. Quando não há pregão nenhum — no
# sábado, no feriado —, ``operando`` é falso o dia inteiro e nada segura uma
# rodada que chegou tarde. Foi exatamente isso em 12/12/2026: dos quatro
# disparos do dia o GitHub só executou um, com 10 h 08 de fila, às 17:00 UTC.
# Era sábado; não havia pregão para `pregao_em_curso` barrar; a rodada publicou
# e o e-mail chegou às 14:00 de Brasília. Num dia útil o mesmo atraso teria
# caído dentro do pregão seguinte e saído pelo código 9, em silêncio.
#
# O teto das 13:00 UTC é a abertura da B3 (10:00 BRT): publicar depois disso é
# anunciar a véspera com o dia novo já correndo. O piso das 08:00 UTC (05:00
# BRT) não existe para proteger o dado — disso cuida a trava de consolidação —,
# existe para o e-mail não chegar de madrugada.
#
# Note o que a trava custa: quando toda a grade de crons erra a janela, o
# pregão não é publicado nesse dia e espera o seguinte. É uma troca deliberada
# — e-mail certo na hora certa, ou nenhum e-mail — tomada depois de o e-mail
# fora de hora ter sido o defeito relatado. `FORCAR_PREGAO_ABERTO` dispensa.
JANELA_PUBLICACAO = (8 * 3600, 13 * 3600)

# Campos que a própria rotina carimba com a hora de execução. Entram no data.js
# como procedência, mas não dizem nada sobre o mercado — e é por isso que eles
# têm de sair da comparação antes de decidir se há o que publicar. Enquanto
# contavam, duas rodadas no mesmo pregão produziam dois commits idênticos em
# conteúdo e dois e-mails com os mesmos números: o `git diff --cached --quiet`
# do workflow nunca podia ser verdadeiro, porque "agora" muda sempre.
CAMPOS_VOLATEIS = ("updated", "updated_utc")

SYMBOL = "PETR4.SA"
# Índice de referência para a comparação relativa do dashboard. É opcional: se
# a coleta dele falhar, o painel some e a rotina segue normalmente.
SYMBOL_REF = "^BVSP"
NOME_REF = "Ibovespa"
PERIOD1 = 1262304000  # 2010-01-01

# Séries auxiliares. Todas opcionais pelo mesmo motivo do índice: nenhuma delas
# pode derrubar a publicação da cotação da PETR4, que é o dado principal.
SYMBOL_BRENT = "BZ=F"  # Brent futuro, em dólar por barril
SYMBOL_CAMBIO = "BRL=X"  # USD/BRL
SYMBOL_ON = "PETR3.SA"  # ordinária, para o spread ON/PN
SYMBOL_ADR = "PBR-A"  # ADR da preferencial

# Cada ADR da Petrobras representa 2 ações. A rotina não confia nesta constante:
# confere_razao_do_adr mede a razão implícita nos próprios preços e o painel só
# sai se as duas baterem. Medianas anuais de 2010 a 2026 ficaram entre 1,988 e
# 2,025 — mas um reagrupamento futuro passaria despercebido sem a conferência.
ACOES_POR_ADR = 2

# Quantos dias de calendário uma pendência da fonte pode ter antes de virar
# alarme. 1, e não 0, porque a rodada atrasa na fila do GitHub e às vezes
# executa depois da meia-noite de Brasília, quando a data da bolsa já virou e o
# pregão em questão continua sendo o da véspera. Dois dias já significam que a
# rodada seguinte também não conseguiu — aí o dashboard está parado de verdade.
DIAS_DE_TOLERANCIA_DA_PENDENCIA = 1

# Quantos pregões entram na triagem histórica (bloco SESSOES). ~6 semanas: o
# bastante para o analista ver quais dias tiveram componente idiossincrático sem
# transformar o painel numa lista infinita.
PREGOES_NA_TRIAGEM = 30

# Quantos pregões diários acompanham o payload. ~2 anos de sessões: suficiente
# para o candlestick diário e as médias móveis curtas sem inchar o data.js.
JANELA_DIARIA = 520


def calendario_de_proventos(
    proventos: dict[str, float], primeira_data: str, ultima_data: str
) -> tuple[float, float, dict[str, float]]:
    """(total no período, total em 12 meses, total por ano) dentro da janela.

    A janela de 12 meses exclui o próprio aniversário, como ``analitica.yield_ttm``.
    Com ``>=`` ela tinha 366 dias: em 23/12/2026 somou o provento de 23/12/2025 e o
    cartão publicou 14,77% enquanto o gráfico, na mesma página, terminava em 12,45%.
    """
    corte_12m = (datetime.strptime(ultima_data, "%Y-%m-%d") - timedelta(days=365)).strftime(
        "%Y-%m-%d"
    )
    total = ttm = 0.0
    por_ano: dict[str, float] = {}
    for data, valor in proventos.items():
        if primeira_data <= data <= ultima_data:
            total += valor
            por_ano[data[:4]] = round(por_ano.get(data[:4], 0.0) + valor, 4)
        if corte_12m < data <= ultima_data:
            ttm += valor
    return round(total, 4), round(ttm, 4), por_ano


def estatisticas(linhas: list[dict], proventos: dict[str, float]) -> dict:
    if len(linhas) < 2:
        raise ValueError("são necessários ao menos dois pregões para calcular estatísticas")

    maxima = max(linhas, key=lambda r: r["h"])
    minima = min(linhas, key=lambda r: r["l"])
    variacoes = [(linhas[i]["c"] / linhas[i - 1]["c"] - 1) * 100 for i in range(1, len(linhas))]
    i_melhor = max(range(len(variacoes)), key=lambda i: variacoes[i])
    i_pior = min(range(len(variacoes)), key=lambda i: variacoes[i])
    primeiro, ultimo, penultimo = linhas[0], linhas[-1], linhas[-2]

    total_div, ttm_div, _ = calendario_de_proventos(proventos, primeiro["d"], ultimo["d"])

    dias_periodo = (
        datetime.strptime(ultimo["d"], "%Y-%m-%d") - datetime.strptime(primeiro["d"], "%Y-%m-%d")
    ).days
    anos = max(dias_periodo / 365.25, 1 / 365.25)

    ret_preco = (ultimo["c"] / primeiro["c"] - 1) * 100
    # Retorno total = variação de preço + proventos por ação, sem reinvestimento.
    ret_total = ((ultimo["c"] + total_div) / primeiro["c"] - 1) * 100
    ret_anual = (((1 + ret_total / 100) ** (1 / anos)) - 1) * 100
    dy_ttm = (ttm_div / ultimo["c"]) * 100 if ultimo["c"] else 0.0

    return {
        "symbol": SYMBOL,
        "source": "Yahoo Finance",
        "days": len(linhas),
        "first_date": primeiro["d"],
        "last_date": ultimo["d"],
        "first_close": round(primeiro["c"], 2),
        "last_close": round(ultimo["c"], 2),
        # --- último pregão em detalhe (o que o dashboard passa a destacar) ---
        "prev_date": penultimo["d"],
        "prev_close": round(penultimo["c"], 2),
        "day_change_pct": round((ultimo["c"] / penultimo["c"] - 1) * 100, 2),
        "day_open": round(ultimo["o"], 2),
        "day_high": round(ultimo["h"], 2),
        "day_low": round(ultimo["l"], 2),
        "day_volume_M": round(ultimo["v"] / 1e6, 1),
        # --- período completo ---
        "ret_pct": round(ret_preco, 2),
        "total_dividends": round(total_div, 2),
        "div_yield_ttm_pct": round(dy_ttm, 2),
        "ret_total_pct": round(ret_total, 2),
        "ret_annual_pct": round(ret_anual, 2),
        "years_period": round(anos, 2),
        "max_high": round(maxima["h"], 2),
        "max_high_date": maxima["d"],
        "min_low": round(minima["l"], 2),
        "min_low_date": minima["d"],
        "vol_pct": round(statistics.stdev(variacoes), 2),
        "vol_annual_pct": round(statistics.stdev(variacoes) * (252**0.5), 1),
        "avg_vol_M": round(sum(r["v"] for r in linhas) / len(linhas) / 1e6, 1),
        "best_day": linhas[i_melhor + 1]["d"],
        "best_pct": round(variacoes[i_melhor], 2),
        "worst_day": linhas[i_pior + 1]["d"],
        "worst_pct": round(variacoes[i_pior], 2),
        "updated": datetime.now(UTC).strftime("%Y-%m-%d"),
        "updated_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ"),
    }


def semanal(linhas: list[dict]) -> dict:
    """Agrega os pregões em semanas (segunda a domingo).

    A chave da semana vem de ``date.toordinal()``. A versão anterior usava
    ``datetime.strptime(...).timestamp()``, que interpreta a data no fuso da
    máquina — em um runner fora do UTC as semanas podiam ser quebradas no dia
    errado. ``toordinal()`` não depende de fuso nenhum.
    """
    semanas: list[dict] = []
    atual: dict | None = None
    chave_atual = None
    for linha in linhas:
        # ordinal 1 = 0001-01-01, uma segunda-feira; //7 agrupa de segunda a domingo.
        chave = (date.fromisoformat(linha["d"]).toordinal() - 1) // 7
        if atual is None or chave != chave_atual:
            if atual:
                semanas.append(atual)
            atual, chave_atual = dict(linha), chave
        else:
            atual["d"] = linha["d"]
            atual["h"] = max(atual["h"], linha["h"])
            atual["l"] = min(atual["l"], linha["l"])
            atual["c"] = linha["c"]
            atual["v"] += linha["v"]
            atual["e"] = atual.get("e", 0.0) + linha.get("e", 0.0)
    if atual:
        semanas.append(atual)
    return {
        "d": [s["d"] for s in semanas],
        "o": [round(s["o"], 2) for s in semanas],
        "h": [round(s["h"], 2) for s in semanas],
        "l": [round(s["l"], 2) for s in semanas],
        "c": [round(s["c"], 2) for s in semanas],
        "v": [round(s["v"] / 1e6, 1) for s in semanas],
        "e": [round(s.get("e", 0.0), 4) for s in semanas],
    }


def diaria(linhas: list[dict], janela: int = JANELA_DIARIA) -> dict:
    """Últimos ``janela`` pregões, em arrays paralelos."""
    recorte = linhas[-janela:]
    return {
        "d": [r["d"] for r in recorte],
        "o": [round(r["o"], 2) for r in recorte],
        "h": [round(r["h"], 2) for r in recorte],
        "l": [round(r["l"], 2) for r in recorte],
        "c": [round(r["c"], 2) for r in recorte],
        "v": [round(r["v"] / 1e6, 1) for r in recorte],
        "e": [round(r.get("e", 0.0), 4) for r in recorte],
    }


def drawdown(linhas: list[dict]) -> dict:
    """Estatísticas de queda desde o topo, sobre os fechamentos diários.

    Para uma ação com a volatilidade da PETR4 o drawdown diz mais sobre risco
    do que o desvio-padrão: mostra quanto se perdeu do pico até o fundo e
    quanto tempo levou para voltar.
    """
    pico = linhas[0]["c"]
    pico_data = linhas[0]["d"]
    pior = 0.0
    pior_de = pior_ate = linhas[0]["d"]
    pior_pico = pico
    for linha in linhas:
        if linha["c"] > pico:
            pico, pico_data = linha["c"], linha["d"]
        queda = linha["c"] / pico - 1
        if queda < pior:
            pior, pior_de, pior_ate, pior_pico = queda, pico_data, linha["d"], pico

    # Data em que o preço voltou ao pico anterior à pior queda (se voltou).
    recuperado = None
    for linha in linhas:
        if linha["d"] > pior_ate and linha["c"] >= pior_pico:
            recuperado = linha["d"]
            break

    topo = max(linhas, key=lambda r: r["c"])
    atual = linhas[-1]["c"] / topo["c"] - 1
    return {
        "max_drawdown_pct": round(pior * 100, 2),
        "max_drawdown_de": pior_de,
        "max_drawdown_ate": pior_ate,
        "max_drawdown_recuperado": recuperado,
        "drawdown_atual_pct": round(atual * 100, 2),
        "ath_close": round(topo["c"], 2),
        "ath_date": topo["d"],
    }


def mensal(linhas: list[dict]) -> dict:
    """Retornos mensais, do fechamento de um mês para o do seguinte.

    O primeiro mês da série fica de fora de propósito: não existe fechamento do
    mês anterior para servir de base, e inventar uma base parcial produziria um
    número que não é comparável com os demais.
    """
    fechamento_do_mes: dict[str, float] = {}
    for linha in linhas:
        fechamento_do_mes[linha["d"][:7]] = linha["c"]
    meses = sorted(fechamento_do_mes)
    return {
        "d": meses[1:],
        "r": [
            round((fechamento_do_mes[m] / fechamento_do_mes[a] - 1) * 100, 2)
            # strict=False de propósito: os dois lados têm tamanhos diferentes,
            # já que cada retorno compara um mês com o anterior.
            for a, m in zip(meses, meses[1:], strict=False)
        ],
    }


def alinha_referencia(fechamentos: dict[str, float], datas: list[str]) -> list[float | None]:
    """Alinha a série do índice às datas da PETR4.

    Feriado só de um dos dois, ou pregão sem negócio no índice, viram repetição
    do último valor conhecido — nunca interpolação. Antes do primeiro dado
    disponível o valor fica nulo e o gráfico simplesmente não desenha ali.
    """
    if not fechamentos:
        return []
    ordenadas = sorted(fechamentos)
    saida: list[float | None] = []
    i = 0
    ultimo: float | None = None
    for data in datas:
        while i < len(ordenadas) and ordenadas[i] <= data:
            ultimo = fechamentos[ordenadas[i]]
            i += 1
        saida.append(ultimo)
    return saida


def amostra_semanal(datas: list[str], *series: list) -> tuple[list[str], list[list]]:
    """Reduz séries longas a uma observação por semana (a última de cada uma).

    As séries analíticas — retorno total, yield, volatilidade, correlação móvel
    — cobrem 4.100 pregões desde 2010. Publicá-las em resolução diária dobraria
    o ``data.js`` sem mudar nada do que se vê: num gráfico de 1.100 px, 4.100
    pontos são 4 por pixel. Uma observação semanal é o mesmo desenho com um
    sétimo do peso.

    Amostrar (pegar a última observação da semana) não é o mesmo que suavizar:
    nenhum valor é recalculado ou misturado com o vizinho. Cada ponto publicado
    é um número que existiu de fato naquele pregão.
    """
    if not datas:
        return [], [[] for _ in series]
    indices = []
    chave_anterior = None
    for i, d in enumerate(datas):
        chave = (date.fromisoformat(d).toordinal() - 1) // 7
        if chave_anterior is not None and chave != chave_anterior:
            indices.append(i - 1)
        chave_anterior = chave
    indices.append(len(datas) - 1)
    return [datas[i] for i in indices], [[s[i] for i in indices] for s in series]


def le_payload_atual(caminho: Path) -> dict | None:
    """Lê o data.js já publicado, se existir e for legível."""
    if not caminho.exists():
        return None
    texto = caminho.read_text(encoding="utf-8").strip()
    if not texto.startswith(PREFIXO):
        return None
    try:
        return json.loads(texto[len(PREFIXO) :].rstrip(";\n"))
    except json.JSONDecodeError:
        return None


def confere_sem_regressao(novas_stats: dict, anterior: dict | None) -> None:
    """Barra publicações que andariam para trás.

    Rede de segurança independente da validação de atualidade: se o payload
    novo terminar antes do que já está publicado, ou tiver menos pregões, algo
    está errado na fonte e é melhor falhar do que sobrescrever dado bom.
    """
    if not anterior or "stats" not in anterior:
        return
    antes = anterior["stats"]
    if novas_stats["last_date"] < antes.get("last_date", ""):
        raise DadosDesatualizadosError(
            f"regressão detectada: o data.js publicado vai até {antes['last_date']} "
            f"e a nova coleta só alcança {novas_stats['last_date']}"
        )
    if novas_stats["days"] < antes.get("days", 0):
        raise DadosDesatualizadosError(
            f"regressão detectada: {novas_stats['days']} pregões coletados contra "
            f"{antes['days']} já publicados"
        )
    # A mínima da série só cai quando a ação de fato negocia mais baixo do que
    # em qualquer pregão desde 2010. Um tombo grande aí é sinal de barra suja,
    # não de mercado: foi assim que um zero virou "mínima histórica R$ 0,00".
    minima_antes = antes.get("min_low")
    minima_agora = novas_stats.get("min_low")
    if minima_antes and minima_agora is not None and minima_agora < minima_antes * 0.5:
        raise DadosDesatualizadosError(
            f"mínima da série despencou de R$ {minima_antes:.2f} para "
            f"R$ {minima_agora:.2f} em uma única coleta — quase certamente barra suja"
        )


# Campos de ``stats`` que são preço ou volume e, portanto, nunca podem ser
# negativos; os de preço também não podem ser zero.
PRECOS_EM_STATS = (
    "last_close",
    "prev_close",
    "first_close",
    "day_open",
    "day_high",
    "day_low",
    "max_high",
    "min_low",
    "ath_close",
)


def confere_precos_possiveis(payload: dict) -> None:
    """Última trava antes de escrever: nenhum preço publicado pode ser ≤ 0.

    A coleta já peneira barras impossíveis. Isto aqui é a rede embaixo da rede,
    e existe porque em 2026-08-31 um zero atravessou a coleta, entrou no
    ``data.js`` e virou a "mínima histórica" exibida no dashboard. Uma trava que
    olha o payload **pronto** não depende de nenhum caminho específico da
    coleta — vale também para os que forem acrescentados depois.
    """
    stats = payload["stats"]
    ruins = [campo for campo in PRECOS_EM_STATS if (stats.get(campo) or 0) <= 0]
    if ruins:
        raise DadosDesatualizadosError(
            "preço impossível em stats: " + ", ".join(f"{c}={stats.get(c)!r}" for c in ruins)
        )
    if stats.get("day_volume_M", 0) < 0:
        raise DadosDesatualizadosError(f"volume negativo: {stats['day_volume_M']}")

    for bloco in ("D", "W"):
        serie = payload.get(bloco) or {}
        for campo in ("o", "h", "l", "c"):
            for data, valor in zip(serie.get("d", []), serie.get(campo, []), strict=True):
                if valor is None or valor <= 0:
                    raise DadosDesatualizadosError(
                        f"preço impossível em {bloco}.{campo} no pregão de {data}: {valor!r}"
                    )


# Painéis que dependem de um símbolo externo, e a série de origem de cada um.
# O terceiro campo diz se o painel pode ser suprimido quando a série rarefaz:
# `REF` fica de fora porque o dashboard já trata a sua ausência há muito tempo,
# e porque o Ibovespa nunca foi a série que falhou.
PAINEIS_AUXILIARES = (
    ("BRENT", "brent_brl", True),
    ("PARES", "adr", True),
    ("PARES", "on", True),
)

# Quanto de preenchimento uma série auxiliar pode perder de uma publicação para
# a outra. Buraco novo aparece aos poucos — um pregão sem negócio do outro lado.
# Perder uma fatia grande de uma vez é a fonte mudando de comportamento.
QUEDA_MAXIMA_DE_COBERTURA = 0.10


def cobertura_nas_datas(serie: dict[str, float], datas: list[str]) -> float:
    """Fração das datas do dashboard em que a série auxiliar tem cotação."""
    if not datas:
        return 0.0
    return round(sum(1 for d in datas if serie.get(d) is not None) / len(datas), 4)


def suprime_paineis_rarefeitos(novo: dict, anterior: dict | None) -> list[str]:
    """Tira do payload o painel cuja série de origem rarefez, e avisa.

    **Não falha, por desenho.** A versão anterior desta checagem devolvia o
    código 2 — job vermelho e e-mail de erro. Aplicada ao caso real, ela teria
    alarmado todo dia por sete semanas, porque a degradação de 25/10/2026 durou
    isso: nenhuma ação daqui a resolvia. É exatamente o que a regra 7 proíbe, e
    o mesmo defeito que as rodadas #111 e #113 expuseram. Alarme sem ação
    possível é alarme que se aprende a ignorar.

    O desfecho é publicar o resto e **sumir com o painel afetado**. Painel que
    some é honesto de um jeito que painel pela metade não é: a ausência se vê,
    o buraco não — e o dashboard já trata bloco ausente como caso normal.

    A comparação é contra o publicado e **só para baixo**. Série que melhora
    passa, que é como o dashboard se recupera sozinho de uma publicação ruim.
    Sem cobertura anterior registrada não há o que comparar, e a primeira
    rodada depois desta mudança apenas estabelece a linha de base.
    """
    avisos: list[str] = []
    if not anterior:
        return avisos
    antes = (anterior.get("stats") or {}).get("cobertura_auxiliar") or {}
    agora = (novo.get("stats") or {}).get("cobertura_auxiliar") or {}

    for bloco, chave, pode_sumir in PAINEIS_AUXILIARES:
        a, b = antes.get(chave), agora.get(chave)
        if a is None or b is None or b >= a - QUEDA_MAXIMA_DE_COBERTURA:
            continue
        sumiu = ""
        if pode_sumir and bloco in novo:
            novo.pop(bloco)
            sumiu = f" O painel {bloco} sai desta publicação."
        avisos.append(
            f"::warning::A série '{chave}' rarefez: a fonte cobria {a:.1%} dos pregões "
            f"na última publicação e cobre {b:.1%} agora.{sumiu} O resto do dashboard "
            "foi publicado normalmente; a rodada não falha porque não há ação daqui "
            "que resolva uma fonte incompleta."
        )
    return avisos


def mesmo_conteudo(novo: dict, anterior: dict | None) -> bool:
    """Os dois payloads dizem a mesma coisa sobre o mercado?

    Compara tudo menos ``CAMPOS_VOLATEIS``. Serve para a rotina ser
    **idempotente**: rodar de novo no mesmo pregão não reescreve o arquivo, não
    gera commit e não dispara e-mail. Sem isto, qualquer rodada extra — uma
    repescagem, um disparo manual, um *re-run* — publicava um commit cujo único
    conteúdo era a hora em que ela rodou.

    O ida-e-volta por JSON nos dois lados não é desperdício: o payload em
    memória pode ter tuplas onde o arquivo lido tem listas, e sem normalizar os
    dois do mesmo jeito a comparação acusaria diferença que não existe.
    """
    if not anterior:
        return False

    def limpo(payload: dict) -> dict:
        copia = json.loads(json.dumps(payload, ensure_ascii=False))
        for campo in CAMPOS_VOLATEIS:
            copia.get("stats", {}).pop(campo, None)
        return copia

    return limpo(novo) == limpo(anterior)


def data_de_hoje_na_b3() -> str:
    """A data de calendário de agora, no fuso da B3.

    Não serve para datar pregão — isso vem da fonte. Serve só para medir há
    quanto tempo uma pendência existe, e por isso precisa ser a data da bolsa:
    uma rodada que atrasa na fila e executa às 00:20 de Brasília ainda está
    tratando do pregão da véspera.
    """
    return (datetime.now(UTC) + timedelta(seconds=nt.OFFSET_B3)).strftime("%Y-%m-%d")


def _dias_entre(de: str, ate: str) -> int:
    return (date.fromisoformat(ate) - date.fromisoformat(de)).days


def situacao_da_coleta(
    ultimo_coletado: str,
    publicado: str,
    pendente: str | None,
    hoje: str = "",
    tolerancia: int = DIAS_DE_TOLERANCIA_DA_PENDENCIA,
) -> str:
    """O que fazer quando a fonte diz dever um pregão: ``publica``, ``em_dia``,
    ``aguarda`` ou ``atrasado``. Só o último é falha.

    A primeira distinção que faltava. A pergunta certa não é "a coleta
    avançou?", e sim **"o dashboard está atrás da fonte?"**. Quando o Yahoo
    serve um nó com cache velho — devolvendo uma série que termina dias antes do
    pregão que ele mesmo reporta — a coleta de fato não avança; mas se o
    dashboard já publicou aquele pregão, não há nada errado e nada a fazer
    (``em_dia``).

    A segunda distinção, que faltava depois dessa: **há quanto tempo** a
    pendência existe. Nas rodadas #111 (27/10) e #113 (28/10) a fonte anunciou
    um pregão, serviu uma série terminando no anterior, e o dashboard estava
    justamente nesse anterior. A rotina chamou isso de falha e mandou e-mail de
    erro — nas duas vezes a rodada seguinte publicou o pregão normalmente. Fonte
    atrasada não é rotina quebrada: é fato alheio, sobre o qual não há ação
    possível naquela noite, e alarme sem ação possível é alarme que se aprende a
    ignorar.

    Por isso ``aguarda``: a pendência é do pregão que acabou de fechar, a
    próxima rodada resolve, e o desfecho é aviso, não falha. ``atrasado`` fica
    para quando a mesma pendência sobrevive à rodada seguinte — aí o dashboard
    está de fato parado, e aí o alarme tem o que informar.

    A medida é contra **hoje**, não contra o que está publicado: entre dois
    pregões consecutivos pode haver de 1 a 6 dias de calendário (fim de semana,
    feriado, Carnaval), e comparar com o publicado exigiria um calendário de
    feriados que este projeto faz questão de não ter. ``pendente`` é uma data de
    pregão que a própria fonte afirma; se ela é de hoje, é fresca.
    """
    if not pendente:
        return "publica"
    if publicado and publicado >= pendente:
        return "em_dia"
    if ultimo_coletado <= publicado:
        if hoje and _dias_entre(pendente, hoje) <= tolerancia:
            return "aguarda"
        return "atrasado"
    return "publica"


def blocos_analiticos(
    linhas: list[dict], proventos: dict[str, float], aux: dict[str, dict[str, float]]
) -> tuple[dict, dict]:
    """Monta os blocos de análise setorial e de risco, e o que vai para os cartões.

    Devolve ``(blocos, resumo)``. Cada bloco é opcional: se a série auxiliar de
    que ele depende não veio, ele simplesmente não entra no payload e o painel
    correspondente some do dashboard. Nenhuma ausência derruba a rotina.

    Todas as séries longas saem em resolução semanal (ver ``amostra_semanal``).
    """
    blocos: dict = {}
    resumo: dict = {}
    fechamentos = {linha["d"]: linha["c"] for linha in linhas}
    # Retorno contra fator (beta, correlação, resíduo) usa a série com proventos;
    # `fechamentos` fica para o que é nível de preço (ON/PN, paridade do ADR).
    com_proventos = an.fechamentos_com_proventos(linhas, proventos)
    datas_diarias = [linha["d"] for linha in linhas]

    referencia = aux.get("ref") or {}
    brent, cambio = aux.get("brent") or {}, aux.get("cambio") or {}
    brent_brl = an.serie_em_reais(brent, cambio) if brent and cambio else {}

    blocos["TR"], parte = _bloco_retorno_total(linhas, proventos)
    resumo.update(parte)
    if brent_brl:
        blocos["BRENT"], parte = _bloco_brent(
            fechamentos, com_proventos, datas_diarias, brent, cambio, brent_brl
        )
        resumo.update(parte)
    pares, parte = _bloco_pares(fechamentos, datas_diarias, aux)
    if pares:
        blocos["PARES"] = pares
        resumo.update(parte)
    blocos["RISCO"], parte = _bloco_risco(linhas, proventos, com_proventos, referencia)
    resumo.update(parte)
    blocos["SESSAO"] = _bloco_sessao(linhas, proventos, com_proventos, referencia, brent_brl)
    if referencia and brent_brl:
        sessoes, parte = _bloco_triagem(linhas, proventos, com_proventos, referencia, brent_brl)
        if sessoes is not None:
            blocos["SESSOES"] = sessoes
            resumo.update(parte)

    # Quanto de cada série auxiliar a fonte de fato entregou, medido contra os
    # pregões da PETR4 e **antes** de qualquer repetição de desenho. É o número
    # que faltava: a degradação de 25/10/2026 passou sete semanas sem ser vista
    # porque nada no payload dizia quanto do painel era dado e quanto era vazio.
    resumo["cobertura_auxiliar"] = {
        chave: cobertura_nas_datas(serie, datas_diarias)
        for chave, serie in (
            ("brent_brl", brent_brl),
            ("adr", aux.get("adr") or {}),
            ("on", aux.get("on") or {}),
            ("ref", referencia),
        )
        if serie
    }

    resumo.update(an.posicao_na_faixa(linhas))
    return blocos, resumo


def _bloco_retorno_total(linhas: list[dict], proventos: dict[str, float]) -> tuple[dict, dict]:
    """Retorno total contra preço, e o yield de 12 meses ao longo do tempo."""
    tr = an.indice_retorno_total(linhas, proventos)
    y = an.yield_ttm(linhas, proventos)
    d_tr, (preco, total) = amostra_semanal(tr["d"], tr["preco"], tr["total"])
    d_y, (yy,) = amostra_semanal(y["d"], y["y"])
    resumo: dict = {}
    if total and preco and preco[-1]:
        # Quanto do retorno acumulado veio de distribuição e não de preço.
        resumo["parcela_proventos_pct"] = (
            round((total[-1] - preco[-1]) / (total[-1] - 100) * 100, 1) if total[-1] > 100 else None
        )
        resumo["tr_indice"] = total[-1]
        resumo["preco_indice"] = preco[-1]
    if yy:
        resumo["div_yield_ttm_serie_ultimo"] = yy[-1]
        ordenado = sorted(v for v in yy if v is not None)
        resumo["div_yield_mediana_pct"] = ordenado[len(ordenado) // 2] if ordenado else None
    return {"d": d_tr, "preco": preco, "total": total, "yd": d_y, "y": yy}, resumo


def _bloco_brent(
    fechamentos: dict[str, float],
    com_proventos: dict[str, float],
    datas_diarias: list[str],
    brent: dict[str, float],
    cambio: dict[str, float],
    brent_brl: dict[str, float],
) -> tuple[dict, dict]:
    """Brent em reais, o driver de receita: nível, correlação e beta móveis."""
    idx_datas, (p_idx, b_idx) = amostra_semanal(
        datas_diarias,
        an.indice_base_100(fechamentos, datas_diarias),
        an.indice_base_100(brent_brl, datas_diarias),
    )
    movel = an.estatisticas_moveis(com_proventos, brent_brl)
    d_mov, (corr, beta) = amostra_semanal(movel["d"], movel["corr"], movel["beta"])
    bloco = {
        "d": idx_datas,
        "p": p_idx,
        "b": b_idx,
        "md": d_mov,
        "corr": corr,
        "beta": beta,
        "symbol": SYMBOL_BRENT,
        "cambio": SYMBOL_CAMBIO,
        "janela": an.JANELA_MOVEL,
    }
    resumo: dict = {}
    # Ancorado no último pregão da PETR4, não no último dia do Brent. Em
    # 25/12/2026 a B3 estava fechada e o Brent não: só estes números
    # mudaram, o data.js foi reescrito e o e-mail do pregão de 23/12 saiu
    # de novo. De manhã, a barra mais nova do Brent ainda nem fechou.
    comuns = set(brent) & set(cambio)
    ultimo_dia = max((d for d in comuns if d <= datas_diarias[-1]), default=None)
    if ultimo_dia:
        resumo["brent_usd"] = round(brent[ultimo_dia], 2)
        resumo["brent_brl"] = round(brent_brl[ultimo_dia], 2)
        resumo["usdbrl"] = round(cambio[ultimo_dia], 4)
        resumo["brent_data"] = ultimo_dia
    validos_corr = [c for c in movel["corr"] if c is not None]
    validos_beta = [b for b in movel["beta"] if b is not None]
    if validos_corr:
        resumo["corr_brent"] = validos_corr[-1]
    if validos_beta:
        resumo["beta_brent"] = validos_beta[-1]
    return bloco, resumo


def _bloco_pares(
    fechamentos: dict[str, float], datas_diarias: list[str], aux: dict[str, dict[str, float]]
) -> tuple[dict | None, dict]:
    """ON/PN e paridade do ADR; ``None`` quando nenhuma das duas séries serve."""
    on, adr, cambio = (aux.get(chave) or {} for chave in ("on", "adr", "cambio"))
    razao_ok = bool(adr and cambio) and an.confere_razao_do_adr(
        adr, cambio, fechamentos, ACOES_POR_ADR
    )
    if not (on or razao_ok):
        return None, {}
    d_par, (on_pn, premio) = amostra_semanal(
        datas_diarias,
        an.razao_entre_series(on, fechamentos, datas_diarias)
        if on
        else [None] * len(datas_diarias),
        an.paridade_adr(adr, cambio, fechamentos, ACOES_POR_ADR, datas_diarias)
        if razao_ok
        else [None] * len(datas_diarias),
    )
    bloco = {
        "d": d_par,
        "onpn": on_pn if on else None,
        "adr": premio if razao_ok else None,
        "on_symbol": SYMBOL_ON,
        "adr_symbol": SYMBOL_ADR,
        "acoes_por_adr": ACOES_POR_ADR,
    }
    resumo: dict = {}
    atuais_onpn = [v for v in on_pn if v is not None]
    if atuais_onpn:
        resumo["on_pn"] = atuais_onpn[-1]
        ordenado = sorted(atuais_onpn)
        resumo["on_pn_mediana"] = ordenado[len(ordenado) // 2]
    atuais_adr = [v for v in premio if v is not None]
    if atuais_adr:
        resumo["adr_premio_pct"] = atuais_adr[-1]
    return bloco, resumo


def _bloco_risco(
    linhas: list[dict],
    proventos: dict[str, float],
    com_proventos: dict[str, float],
    referencia: dict[str, float],
) -> tuple[dict, dict]:
    """Volatilidade realizada em três janelas e, com o índice, correlação e beta."""
    vol = an.volatilidade_realizada(linhas, proventos=proventos)
    campos = [f"v{j}" for j in an.JANELAS_VOL]
    d_vol, series_vol = amostra_semanal(vol["d"], *(vol[c] for c in campos))
    risco: dict = {"d": d_vol, **dict(zip(campos, series_vol, strict=True))}
    resumo: dict = {}
    for campo in campos:
        atuais = [v for v in vol[campo] if v is not None]
        if atuais:
            resumo[f"vol_{campo[1:]}d_pct"] = atuais[-1]

    if referencia:
        movel_ibov = an.estatisticas_moveis(com_proventos, referencia)
        d_mi, (corr_i, beta_i) = amostra_semanal(
            movel_ibov["d"], movel_ibov["corr"], movel_ibov["beta"]
        )
        risco.update({"md": d_mi, "corr_ref": corr_i, "beta_ref": beta_i, "ref_nome": NOME_REF})
        validos = [b for b in movel_ibov["beta"] if b is not None]
        if validos:
            resumo["beta_ibov"] = validos[-1]
    return risco, resumo


def _bloco_sessao(
    linhas: list[dict],
    proventos: dict[str, float],
    com_proventos: dict[str, float],
    referencia: dict[str, float],
    brent_brl: dict[str, float],
) -> dict:
    """O último pregão por dentro."""
    sessao: dict = {
        "d": linhas[-1]["d"],
        "o": round(linhas[-1]["o"], 2),
        "h": round(linhas[-1]["h"], 2),
        "l": round(linhas[-1]["l"], 2),
        "c": round(linhas[-1]["c"], 2),
        "v": round(linhas[-1]["v"] / 1e6, 1),
        "prev": round(linhas[-2]["c"], 2) if len(linhas) > 1 else None,
        "var_pct": round((linhas[-1]["c"] / linhas[-2]["c"] - 1) * 100, 2)
        if len(linhas) > 1
        else None,
    }
    sessao["prov"] = round(proventos.get(linhas[-1]["d"], 0.0), 4)
    sessao.update(an.anatomia_do_pregao(linhas))
    if referencia and brent_brl:
        atribuicao = an.atribuicao_do_dia(com_proventos, referencia, brent_brl)
        if atribuicao:
            sessao["atr_fatores"] = atribuicao
            sessao["ref_nome"] = NOME_REF
            sessao["commodity_nome"] = "Brent em reais"
    return sessao


def _bloco_triagem(
    linhas: list[dict],
    proventos: dict[str, float],
    com_proventos: dict[str, float],
    referencia: dict[str, float],
    brent_brl: dict[str, float],
) -> tuple[list[dict] | None, dict]:
    """Os últimos pregões, cada um com o seu próprio resíduo; ``None`` sem atribuição."""
    serie_atr = an.atribuicao_serie(
        com_proventos, referencia, brent_brl, quantos=PREGOES_NA_TRIAGEM
    )
    if not serie_atr:
        return None, {}
    por_data = {linha["d"]: i for i, linha in enumerate(linhas)}
    sessoes = []
    for atr in serie_atr:
        k = por_data.get(atr["data"])
        if k is None or k == 0:
            continue
        anatomia = an.anatomia_do_pregao(linhas[: k + 1])
        sessoes.append(
            {
                "d": atr["data"],
                "c": round(linhas[k]["c"], 2),
                "var": round((linhas[k]["c"] / linhas[k - 1]["c"] - 1) * 100, 2),
                "prov": round(proventos.get(atr["data"], 0.0), 4),
                "gap": anatomia.get("gap_pct"),
                "intra": anatomia.get("intradia_pct"),
                "vol": anatomia.get("vol_vs_mediana"),
                "res": atr["residuo_pct"],
                "z": atr["z_residuo"],
                "ref": atr["indice_ret_pct"],
                "com": atr["commodity_ret_pct"],
            }
        )
    return sessoes, {
        "triagem_pregoes": len(sessoes),
        "triagem_idiossincraticos": sum(
            1 for s in sessoes if s["z"] is not None and abs(s["z"]) >= 2
        ),
    }


def monta_payload(
    linhas: list[dict],
    proventos: dict[str, float],
    referencia: dict[str, float] | None = None,
    pendente: str | None = None,
    auxiliares: dict[str, dict[str, float]] | None = None,
    manchetes: dict | None = None,
) -> dict:
    for linha in linhas:
        linha["e"] = proventos.get(linha["d"], 0.0)

    stats = estatisticas(linhas, proventos)
    stats.update(drawdown(linhas))
    stats["pending_session"] = pendente
    stats["close_source"] = "meta" if linhas[-1].get("c_de_meta") else "chart"

    _, _, por_ano = calendario_de_proventos(proventos, stats["first_date"], stats["last_date"])
    anos = sorted(por_ano)

    D = diaria(linhas)
    W = semanal(linhas)
    payload = {
        "stats": stats,
        "D": D,
        "W": W,
        "M": mensal(linhas),
        "DIV": {"y": anos, "v": [por_ano[a] for a in anos]},
    }

    if referencia:
        payload["REF"] = {
            "nome": NOME_REF,
            "symbol": SYMBOL_REF,
            "D": alinha_referencia(referencia, D["d"]),
            "W": alinha_referencia(referencia, W["d"]),
        }

    aux = dict(auxiliares or {})
    aux.setdefault("ref", referencia or {})
    blocos, resumo = blocos_analiticos(linhas, proventos, aux)
    payload.update(blocos)
    stats.update(resumo)

    # As manchetes publicadas são só as do pregão analisado. O acervo inteiro
    # continua versionado em noticias.json; o que o dashboard mostra é o dia,
    # porque é dele que a análise trata.
    if manchetes:
        payload["SESSAO"]["noticias"] = manchetes.get(payload["SESSAO"]["d"], [])
        for sessao in payload.get("SESSOES", []):
            sessao["n"] = manchetes.get(sessao["d"], [])
    return payload


def trava_dispensada() -> bool:
    """Alguém pediu explicitamente para rodar com o pregão em curso."""
    return (os.environ.get(VAR_FORCAR) or "").strip().lower() in VALORES_VERDADEIROS


def dentro_da_janela(agora: datetime | None = None) -> bool:
    """A hora de execução cai na janela em que publicar faz sentido?

    Compara o relógio UTC contra ``JANELA_PUBLICACAO``, inclusive nos dois
    extremos. Não olha a fonte, não olha o dia da semana: é a única trava que
    funciona no sábado e no feriado, quando não existe pregão para barrar
    ninguém. Ver o comentário de ``JANELA_PUBLICACAO``.
    """
    agora = agora or datetime.now(UTC)
    segundos = agora.hour * 3600 + agora.minute * 60 + agora.second
    piso, teto = JANELA_PUBLICACAO
    return piso <= segundos <= teto


def trava_do_dia(linhas: list[dict], estado: dict) -> int | None:
    """Bolsa operando ou pregão ainda não consolidado: código de saída, ou None para seguir."""
    # A rotina só publica com o dia encerrado. O cron pede isso; esta trava é
    # que garante, porque o horário do disparo não está sob o nosso controle: a
    # fila do GitHub Actions já atrasou rodada em horas, e um disparo manual
    # cai a qualquer momento. A checagem vem antes de qualquer escrita —
    # noticias.json inclusive — para que desistir não deixe rastro.
    if estado.get("operando"):
        if not trava_dispensada():
            print(
                "[update] a bolsa ainda está operando (pregão regular ou after-market). "
                "A rotina só publica com o dia encerrado; nada foi escrito."
            )
            return SAIDA_PREGAO_EM_CURSO
        print(
            f"[update] aviso: pregão em curso, mas {VAR_FORCAR} foi definida — "
            "publicando mesmo assim. A barra parcial do dia continua descartada."
        )

    # Segunda trava, e ela responde a outra pergunta. ``operando`` pergunta "o
    # dia ainda está em movimento?"; esta pergunta "a fonte já terminou de
    # consolidar o dia?". São coisas diferentes, e confundi-las custou o
    # incidente de 10/12/2026: às 21:19 UTC — com o after-market encerrado há
    # 24 minutos, portanto fora de ``operando`` — a rotina publicou o pregão de
    # 10/12 a R$ 41,66 com 35,2 M de volume, e às 01:32 republicou o mesmo
    # pregão a R$ 41,42 com 38,3 M. Os 3,1 M de diferença são o leilão de
    # fechamento. Dois e-mails, dois fechamentos, o primeiro errado.
    #
    # A trava só vale para o pregão que a fonte acabou de anunciar. Uma série
    # que termina num pregão anterior já está consolidada havia muito, e
    # bloqueá-la seria parar a rotina sem motivo.
    if (
        estado.get("ultimo_pregao")
        and linhas[-1]["d"] == estado["ultimo_pregao"]
        and not estado.get("consolidado", True)
    ):
        if not trava_dispensada():
            print(
                f"::notice::O pregão de {linhas[-1]['d']} fechou há menos de "
                f"{MARGEM_CONSOLIDACAO // 3600} h e a fonte ainda pode mexer na barra — "
                "o leilão de fechamento costuma entrar depois. A rodada não publica; "
                "a próxima tentativa resolve. Nada foi escrito."
            )
            return SAIDA_PREGAO_EM_CURSO
        print(
            f"[update] aviso: o pregão de {linhas[-1]['d']} pode não estar consolidado, "
            f"mas {VAR_FORCAR} foi definida — publicando mesmo assim."
        )
    return None


def trava_da_fonte(linhas: list[dict], publicado: str, pendente: str | None) -> int | None:
    """Pregão que a fonte anunciou e não entregou: código de saída, ou None para seguir."""
    # Pregão pendente na fonte. Quatro desfechos possíveis, e só um é falha.
    situacao = situacao_da_coleta(linhas[-1]["d"], publicado, pendente, data_de_hoje_na_b3())
    if situacao == "em_dia":
        print(
            f"::notice::A fonte informa o pregão de {pendente} e serviu uma série que "
            f"termina em {linhas[-1]['d']} — cache velho de um nó do Yahoo. O dashboard "
            f"já publicou até {publicado}, então não há o que fazer. Nada foi escrito."
        )
        return 0
    if situacao == "aguarda":
        print(
            f"::warning::A fonte informa que o pregão de {pendente} fechou e não o "
            f"entregou; o dashboard segue em {publicado}. Como a pendência é do pregão "
            "que acabou de fechar, a rodada apenas aguarda — a próxima publica. Nada "
            "foi escrito, e o dashboard continua exibindo o último dado íntegro."
        )
        return 0
    if situacao == "atrasado":
        print(
            f"[update] ERRO: a fonte informa o pregão de {pendente}, não o entregou, "
            f"e o dashboard está parado em {publicado} há mais de uma rodada. "
            "Nada foi escrito.",
            file=sys.stderr,
        )
        return 2
    return None


def trava_da_janela() -> int | None:
    """Fora do horário de publicação: código de saída, ou None para seguir."""
    # Terceira trava: que horas são aqui. Vem depois das checagens de fonte, de
    # propósito — fonte devendo pregão continua virando aviso ou código 2 na
    # tentativa final, mesmo que ela chegue fora de hora, porque calar o alarme
    # sobre a fonte é o defeito que as rodadas #111 e #113 expuseram. O que a
    # janela barra é publicar, e por isso ela fica antes das coletas auxiliares
    # e de qualquer escrita.
    if not dentro_da_janela():
        piso, teto = JANELA_PUBLICACAO
        if not trava_dispensada():
            print(
                f"::notice::Fora da janela de publicação ({piso // 3600:02d}:00–"
                f"{teto // 3600:02d}:00 UTC, isto é {piso // 3600 - 3:02d}:00–"
                f"{teto // 3600 - 3:02d}:00 em Brasília): são "
                f"{datetime.now(UTC).strftime('%H:%M')} UTC. Publicar agora poria o "
                "e-mail de madrugada ou com o pregão seguinte já correndo. Nada foi "
                "escrito; o próximo disparo da grade resolve."
            )
            return SAIDA_PREGAO_EM_CURSO
        print(
            f"[update] aviso: fora da janela de publicação, mas {VAR_FORCAR} foi "
            "definida — publicando mesmo assim."
        )
    return None


def coleta_auxiliares() -> dict[str, dict[str, float]]:
    """Séries de comparação e dos painéis setoriais. A que falhar só tira o seu painel."""
    referencia = busca_fechamentos(SYMBOL_REF, PERIOD1)
    if not referencia:
        print(f"[update] aviso: sem dados de {SYMBOL_REF}; painel de comparação sai do data.js")

    # Séries auxiliares dos painéis setoriais. Nenhuma é obrigatória: o painel
    # que depender de uma que falhou some do data.js, e a cotação da PETR4 —
    # que é o dado principal — publica do mesmo jeito.
    auxiliares: dict[str, dict[str, float]] = {"ref": referencia}
    for chave, simbolo in (
        ("brent", SYMBOL_BRENT),
        ("cambio", SYMBOL_CAMBIO),
        ("on", SYMBOL_ON),
        ("adr", SYMBOL_ADR),
    ):
        auxiliares[chave] = busca_fechamentos(simbolo, PERIOD1)
        if not auxiliares[chave]:
            print(
                f"[update] aviso: sem dados de {simbolo}; o painel que depende dele sai do data.js"
            )
    return auxiliares


def coleta_manchetes() -> list[dict]:
    """Acervo de manchetes já com as de hoje, gravado em disco."""
    # Manchetes: acumuladas em arquivo porque o endpoint de busca só devolve as
    # recentes. Falha de rede aqui não impede nada — o acervo já gravado segue
    # sendo publicado.
    acervo = nt.le_arquivo(ARQUIVO_NOTICIAS)
    antes = len(acervo)
    try:
        acervo = nt.mescla(acervo, nt.busca_manchetes())
    except Exception as exc:  # noqa: BLE001 — notícia nunca derruba a cotação
        print(f"[update] aviso: coleta de manchetes falhou ({exc}); usando o acervo gravado")
    if acervo:
        nt.grava_arquivo(ARQUIVO_NOTICIAS, acervo)
    print(f"[update] manchetes: {antes} no acervo, {len(acervo)} depois da coleta")
    return acervo


def anuncia_publicacao(payload: dict, linhas: list[dict], estado: dict) -> None:
    """Log e anotações do Actions depois de o data.js ser escrito."""
    s = payload["stats"]
    pendente = estado.get("pendente")
    if pendente:
        print(
            f"::warning::Publicado até {s['last_date']}, mas a fonte informa que o pregão "
            f"de {pendente} já fechou e não o entregou. O dashboard sinaliza a pendência."
        )
    if linhas[-1].get("fora_faixa"):
        print(
            f"::warning::A barra de {s['last_date']} veio da fonte com abertura ou "
            f"fechamento fora da própria faixa do dia (A {s['day_open']} · F "
            f"{s['last_close']} · faixa {s['day_low']}–{s['day_high']}). Publicada "
            "como veio — nenhum campo foi corrigido."
        )
    if s["close_source"] == "meta":
        print(
            f"::notice::O fechamento de {s['last_date']} veio de 'meta.regularMarketPrice' "
            "porque a barra do Yahoo estava com 'close' nulo."
        )
    print(
        f"[update] {s['days']} pregões até {s['last_date']} "
        f"(fonte confirma último pregão em {estado.get('ultimo_pregao') or 'n/d'}) | "
        f"fechamento R$ {s['last_close']:.2f} ({s['day_change_pct']:+.2f}% no dia) | "
        f"drawdown atual {s['drawdown_atual_pct']:+.2f}% | "
        f"proventos no período R$ {s['total_dividends']:.2f}/ação | "
        f"retorno total {s['ret_annual_pct']:+.2f}% a.a. | data.js atualizado"
    )


def main() -> int:
    try:
        linhas, proventos, estado, avisos = busca_serie_diaria(SYMBOL, PERIOD1)
    except DadosDesatualizadosError as exc:
        print(f"[update] ERRO: {exc}", file=sys.stderr)
        return 2
    except ErroTransitorio as exc:
        print(f"[update] ERRO: {exc}", file=sys.stderr)
        return 3

    for aviso in avisos:
        print(f"[update] aviso: {aviso}")

    if (codigo := trava_do_dia(linhas, estado)) is not None:
        return codigo

    anterior = le_payload_atual(OUT)
    publicado = (anterior or {}).get("stats", {}).get("last_date", "")
    pendente = estado.get("pendente")
    if (codigo := trava_da_fonte(linhas, publicado, pendente)) is not None:
        return codigo
    if (codigo := trava_da_janela()) is not None:
        return codigo

    auxiliares = coleta_auxiliares()
    acervo = coleta_manchetes()
    manchetes = nt.por_pregao(acervo, [linha["d"] for linha in linhas])
    payload = monta_payload(linhas, proventos, auxiliares["ref"], pendente, auxiliares, manchetes)

    try:
        confere_precos_possiveis(payload)
        confere_sem_regressao(payload["stats"], anterior)
    except DadosDesatualizadosError as exc:
        print(f"[update] ERRO: {exc}", file=sys.stderr)
        return 2

    # Painel auxiliar rarefeito é aviso, não falha — e sai do payload antes da
    # comparação de conteúdo, para que suprimi-lo conte como mudança e o
    # dashboard deixe de exibir o painel na mesma rodada.
    for aviso in suprime_paineis_rarefeitos(payload, anterior):
        print(aviso)

    # Idempotência: se o payload novo diz exatamente o mesmo que o publicado,
    # reescrever o arquivo só trocaria o carimbo de hora — e isso viraria um
    # commit e um e-mail sem nenhum número novo dentro.
    if mesmo_conteudo(payload, anterior):
        print(
            f"::notice::Nada mudou desde a última publicação (pregão de "
            f"{payload['stats']['last_date']}). O data.js não foi reescrito."
        )
        return 0

    OUT.write_text(PREFIXO + json.dumps(payload, ensure_ascii=False) + ";\n", encoding="utf-8")
    anuncia_publicacao(payload, linhas, estado)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
