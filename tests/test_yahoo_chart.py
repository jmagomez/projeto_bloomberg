"""Testes da coleta e da validação de atualidade — sem rede.

O caso central reproduz o incidente de 2026-08-22: a resposta vem com HTTP 200,
mas a série termina em 2026-08-20 enquanto o próprio `meta.regularMarketTime`
aponta o pregão de 2026-08-21 como o último fechado.
"""

import pytest
import yahoo_chart as yc

# Epochs reais da B3 (abertura às 10:00 BRT = 13:00 UTC), gmtoffset -10800.
TS_QUI_20 = 1787230800  # 2026-08-20
TS_SEX_21 = 1787317200  # 2026-08-21
FIM_PREGAO_SEX = 1787342400  # 2026-08-21 17:00 BRT
MARKET_TIME_SEX = 1787342739  # 2026-08-21 17:05 BRT
OFFSET = -10800


def resposta(timestamps, market_time, regular_start, regular_end, dividendos=None):
    n = len(timestamps)
    res = {
        "meta": {
            "gmtoffset": OFFSET,
            "regularMarketTime": market_time,
            "currentTradingPeriod": {"regular": {"start": regular_start, "end": regular_end}},
        },
        "timestamp": list(timestamps),
        "indicators": {
            "quote": [
                {
                    "open": [10.0 + i for i in range(n)],
                    "high": [11.0 + i for i in range(n)],
                    "low": [9.0 + i for i in range(n)],
                    "close": [10.5 + i for i in range(n)],
                    "volume": [1_000_000 + i for i in range(n)],
                }
            ]
        },
    }
    if dividendos:
        res["events"] = {"dividends": dividendos}
    return res


def test_data_da_bolsa_usa_o_fuso_da_bolsa():
    # A barra de 21/08 é carimbada às 13:00 UTC; no fuso da B3 ainda é 21/08.
    assert yc.data_da_bolsa(TS_SEX_21, OFFSET) == "2026-08-21"
    assert yc.data_da_bolsa(TS_QUI_20, OFFSET) == "2026-08-20"


def test_data_da_bolsa_nao_vaza_para_o_dia_seguinte():
    # Uma barra carimbada às 23:00 no fuso da bolsa continua sendo do mesmo dia.
    ts_23h_local = TS_SEX_21 + 13 * 3600  # 23:00 BRT
    assert yc.data_da_bolsa(ts_23h_local, OFFSET) == "2026-08-21"


def test_extrai_pregoes_descarta_barra_parcial():
    res = resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    res["indicators"]["quote"][0]["close"][1] = None  # barra em consolidação
    linhas = yc.extrai_pregoes(res)
    assert [linha["d"] for linha in linhas] == ["2026-08-20"]


def test_extrai_proventos_soma_por_data():
    dividendos = {
        "a": {"date": TS_SEX_21, "amount": 0.5},
        "b": {"date": TS_SEX_21, "amount": 0.25},
        "c": {"date": TS_QUI_20, "amount": "invalido"},
    }
    proventos = yc.extrai_proventos(
        resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX, dividendos)
    )
    assert proventos == {"2026-08-21": 0.75}


def test_pregao_faltando_e_sinalizado_como_pendente():
    """O incidente de 2026-08-22, reproduzido.

    A validação não derruba mais a rotina: marca a pendência e deixa a decisão
    para update_dashboard, que só desiste se a coleta também não avançar.
    """
    res = resposta([TS_QUI_20], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    linhas = yc.extrai_pregoes(res)
    estado = yc.estado_do_mercado(res)

    assert estado["ultimo_pregao"] == "2026-08-21"
    assert estado["aberto"] is False
    linhas, avisos, pendente = yc.valida_atualidade(linhas, estado)
    assert pendente == "2026-08-21"
    assert linhas[-1]["d"] == "2026-08-20"
    assert any("2026-08-21" in a and "2026-08-20" in a for a in avisos)


def test_serie_vazia_ainda_levanta():
    with pytest.raises(yc.DadosDesatualizadosError):
        yc.valida_atualidade([], {"ultimo_pregao": "2026-08-21", "aberto": False})


def test_serie_completa_e_aceita():
    res = resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    linhas, avisos, pendente = yc.valida_atualidade(
        yc.extrai_pregoes(res), yc.estado_do_mercado(res)
    )
    assert linhas[-1]["d"] == "2026-08-21"
    assert avisos == []
    assert pendente is None


def test_pregao_em_andamento_descarta_a_barra_do_dia(monkeypatch):
    # Congela "agora" dentro do horário do pregão de 21/08.
    meio_do_pregao = TS_SEX_21 + 3 * 3600
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(meio_do_pregao))

    res = resposta([TS_QUI_20, TS_SEX_21], meio_do_pregao, TS_SEX_21, FIM_PREGAO_SEX)
    estado = yc.estado_do_mercado(res)
    assert estado["aberto"] is True

    linhas, avisos, pendente = yc.valida_atualidade(yc.extrai_pregoes(res), estado)
    assert [linha["d"] for linha in linhas] == ["2026-08-20"]
    assert any("em andamento" in aviso for aviso in avisos)
    assert pendente is None


def test_sem_regular_market_time_apenas_avisa():
    res = resposta([TS_QUI_20], None, TS_SEX_21, FIM_PREGAO_SEX)
    linhas, avisos, pendente = yc.valida_atualidade(
        yc.extrai_pregoes(res), yc.estado_do_mercado(res)
    )
    assert linhas[-1]["d"] == "2026-08-20"
    assert any("regularMarketTime" in aviso for aviso in avisos)
    assert pendente is None


def test_mescla_prefere_a_serie_mais_recente():
    longa = [{"d": "2026-08-20", "c": 1.0}]
    curta = [{"d": "2026-08-20", "c": 2.0}, {"d": "2026-08-21", "c": 3.0}]
    assert yc._mescla(longa, curta) == [
        {"d": "2026-08-20", "c": 2.0},
        {"d": "2026-08-21", "c": 3.0},
    ]


def _relogio_fixo(epoch):
    """datetime com now() congelado, preservando o resto da API."""
    import datetime as _dt

    class _Fixo(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return _dt.datetime.fromtimestamp(epoch, tz=tz or _dt.UTC)

    return _Fixo


# ---------------------------------------------------------------------------
# Recomposição do fechamento a partir do meta (incidente de 2026-08-28: o Yahoo
# passou a servir a barra do pregão com close nulo e assim ficou por mais de um
# dia; os demais campos, e o fechamento em meta.regularMarketPrice, estavam lá).
# ---------------------------------------------------------------------------


def resposta_close_nulo(preco_meta, low=42.62, high=43.60):
    res = resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    q = res["indicators"]["quote"][0]
    q["open"][1], q["high"][1], q["low"][1] = 42.72, high, low
    q["close"][1] = None
    q["volume"][1] = 46064700
    res["meta"]["regularMarketPrice"] = preco_meta
    return res


def test_recompoe_fechamento_nulo_a_partir_do_meta():
    res = resposta_close_nulo(43.55)
    linhas = yc.extrai_pregoes(res)
    assert [linha["d"] for linha in linhas] == ["2026-08-20"]  # barra caiu fora

    linhas, recomposta = yc.recupera_fechamento_do_meta(res, linhas)
    assert recomposta == "2026-08-21"
    assert linhas[-1]["d"] == "2026-08-21"
    assert linhas[-1]["c"] == 43.55
    assert linhas[-1]["v"] == 46064700
    assert linhas[-1]["c_de_meta"] is True

    # e aí a validação passa a considerar a série completa
    _, _, pendente = yc.valida_atualidade(linhas, yc.estado_do_mercado(res))
    assert pendente is None


def test_nao_recompoe_se_preco_do_meta_sai_da_faixa_da_barra():
    # 50,00 está fora de [42,62; 43,60]: incoerente com a própria barra
    res = resposta_close_nulo(50.00)
    linhas, recomposta = yc.recupera_fechamento_do_meta(res, yc.extrai_pregoes(res))
    assert recomposta is None
    assert linhas[-1]["d"] == "2026-08-20"


def test_nao_recompoe_com_pregao_em_andamento(monkeypatch):
    meio = TS_SEX_21 + 3 * 3600
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(meio))
    res = resposta_close_nulo(43.55)
    res["meta"]["regularMarketTime"] = meio  # antes do fim do horário regular
    linhas, recomposta = yc.recupera_fechamento_do_meta(res, yc.extrai_pregoes(res))
    assert recomposta is None


def test_nao_recompoe_barra_do_meio_da_serie():
    # buraco no meio nunca é preenchido: só a última barra pode ser recomposta
    res = resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    res["indicators"]["quote"][0]["close"][0] = None
    res["meta"]["regularMarketPrice"] = 10.5
    linhas, recomposta = yc.recupera_fechamento_do_meta(res, yc.extrai_pregoes(res))
    assert recomposta is None
    assert [linha["d"] for linha in linhas] == ["2026-08-21"]


def test_nao_recompoe_sem_preco_no_meta():
    res = resposta_close_nulo(None)
    _, recomposta = yc.recupera_fechamento_do_meta(res, yc.extrai_pregoes(res))
    assert recomposta is None


# ---------------------------------------------------------------------------
# Valores impossíveis (incidente de 2026-08-31: o Yahoo entregou a barra do
# pregão com open/high/low/volume iguais a 0 — não nulos — e o fechamento
# correto. A peneira de então só olhava None, o zero passou, e o dashboard
# publicou "mínima histórica R$ 0,00").
# ---------------------------------------------------------------------------


def test_preco_possivel_recusa_zero_negativo_e_nao_numero():
    assert yc.preco_possivel(43.55) == 43.55
    assert yc.preco_possivel("43.55") == 43.55
    for ruim in (None, 0, 0.0, -1, -0.01, float("nan"), float("inf"), "", "abc", True, False):
        assert yc.preco_possivel(ruim) is None, ruim


def test_barra_coerente_recusa_maxima_abaixo_da_minima():
    assert yc.barra_coerente(10.0, 11.0, 9.0, 10.5)
    assert not yc.barra_coerente(10.0, 9.0, 11.0, 10.5)


def test_preco_fora_da_faixa_e_marcado_mas_nao_reprova_a_barra():
    """2014-04-02 existe: close 15,56 contra low 15,70, com 66 M de volume.

    É defeito antigo do histórico do Yahoo, não barra suja. Descartar abriria um
    buraco de um dia na série desde 2010, então a barra fica — só marcada.
    """
    assert yc.barra_coerente(15.71, 16.60, 15.70, 15.56)
    assert yc.fora_da_faixa(15.71, 16.60, 15.70, 15.56)
    assert [linha["d"] for linha in yc.extrai_pregoes(_resposta_de_2014())] == ["2014-04-02"]


def _resposta_de_2014():
    res = resposta([TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    res["timestamp"] = [1396407600]  # 2014-04-02 10:00 BRT
    q = res["indicators"]["quote"][0]
    q["open"], q["high"], q["low"], q["close"] = [15.71], [16.60], [15.70], [15.56]
    q["volume"] = [66007000]
    return res


def test_fora_da_faixa_tolera_arredondamento_da_fonte():
    # 9,00 de mínima com fechamento 8,99 é arredondamento, não anomalia.
    assert not yc.fora_da_faixa(10.0, 11.0, 9.0, 8.99)
    assert yc.fora_da_faixa(10.0, 11.0, 9.0, 20.0)


def test_barra_com_ohlv_zerado_e_descartada():
    """O incidente de 2026-08-31, reproduzido com os números reais do dia."""
    res = resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    q = res["indicators"]["quote"][0]
    q["open"][1] = q["high"][1] = q["low"][1] = 0
    q["volume"][1] = 0
    q["close"][1] = 45.02  # o fechamento veio certo; o resto veio zerado
    linhas = yc.extrai_pregoes(res)
    assert [linha["d"] for linha in linhas] == ["2026-08-20"]

    # E não é recomposta pelo meta: o meta não traz a abertura do pregão.
    res["meta"]["regularMarketPrice"] = 45.02
    linhas, recomposta = yc.recupera_fechamento_do_meta(res, linhas)
    assert recomposta is None
    assert [linha["d"] for linha in linhas] == ["2026-08-20"]

    # A pendência é sinalizada, e a repescagem seguinte é quem resolve.
    _, _, pendente = yc.valida_atualidade(linhas, yc.estado_do_mercado(res))
    assert pendente == "2026-08-21"


def test_barra_boa_ao_lado_de_barra_zerada_sobrevive():
    res = resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    res["indicators"]["quote"][0]["low"][0] = 0
    assert [linha["d"] for linha in yc.extrai_pregoes(res)] == ["2026-08-21"]


# --- a trava de "só depois do fechamento" ------------------------------------


def _resposta_do_dia():
    return resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)


def test_pregao_em_curso_no_meio_da_sessao(monkeypatch):
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(TS_SEX_21 + 3 * 3600))  # 13:00 BRT
    assert yc.pregao_em_curso(_resposta_do_dia()) is True


def test_pregao_em_curso_durante_o_after_market(monkeypatch):
    """17:30 BRT: o regular fechou, o after não. É o caso que `aberto` não pega."""
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(FIM_PREGAO_SEX + 1800))
    res = _resposta_do_dia()
    assert yc.estado_do_mercado(res)["aberto"] is False
    assert yc.pregao_em_curso(res) is True


def test_dia_encerrado_depois_da_margem(monkeypatch):
    """18:05 BRT: passou a margem de uma hora. O dia pode ser publicado."""
    monkeypatch.setattr(
        yc, "datetime", _relogio_fixo(FIM_PREGAO_SEX + yc.MARGEM_POS_FECHAMENTO + 300)
    )
    res = _resposta_do_dia()
    assert yc.pregao_em_curso(res) is False
    assert yc.estado_do_mercado(res)["operando"] is False


def test_antes_da_abertura_nao_e_pregao_em_curso(monkeypatch):
    """09:00 BRT: a bolsa abre às 10:00. Cedo não é 'em curso' — é véspera."""
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(TS_SEX_21 - 3600))
    assert yc.pregao_em_curso(_resposta_do_dia()) is False


# --- a trava de "a fonte já consolidou o dia?" -------------------------------
#
# Incidente de 10/12/2026: às 21:19 UTC, com o after-market encerrado havia 24
# minutos, a rotina publicou o pregão de 10/12 a R$ 41,66 com 35,2 M de volume.
# Às 01:32 republicou o mesmo pregão a R$ 41,42 com 38,3 M — os 3,1 M são o
# leilão de fechamento. Dois e-mails, dois fechamentos, o primeiro errado.


def test_logo_apos_o_after_market_o_dia_ainda_nao_esta_consolidado(monkeypatch):
    """18:05 BRT: `pregao_em_curso` já liberou, mas a barra ainda pode mudar."""
    monkeypatch.setattr(
        yc, "datetime", _relogio_fixo(MARKET_TIME_SEX + yc.MARGEM_POS_FECHAMENTO + 300)
    )
    res = _resposta_do_dia()
    assert yc.pregao_em_curso(res) is False  # a trava antiga deixa passar
    assert yc.fechamento_consolidado(res) is False  # a nova segura


def test_seis_horas_depois_ainda_nao_consolida(monkeypatch):
    """O caso de 25/09/2026: a fonte ainda estava errada seis horas depois."""
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(MARKET_TIME_SEX + 6 * 3600))
    assert yc.fechamento_consolidado(_resposta_do_dia()) is False


def test_na_manha_seguinte_esta_consolidado(monkeypatch):
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(MARKET_TIME_SEX + 13 * 3600))
    res = _resposta_do_dia()
    assert yc.fechamento_consolidado(res) is True
    assert yc.estado_do_mercado(res)["consolidado"] is True


def test_consolidacao_mede_contra_o_ultimo_negocio_nao_contra_o_fim_do_periodo(monkeypatch):
    """No fim de semana `currentTradingPeriod` pode apontar a sessão seguinte.

    Medir contra ele prenderia a trava até segunda; `regularMarketTime` continua
    marcando a sexta que de fato aconteceu.
    """
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(MARKET_TIME_SEX + 30 * 3600))
    res = _resposta_do_dia()
    res["meta"]["currentTradingPeriod"] = {
        "regular": {"start": TS_SEX_21 + 3 * 86400, "end": FIM_PREGAO_SEX + 3 * 86400}
    }
    assert yc.fechamento_consolidado(res) is True


def test_sem_market_time_a_trava_de_consolidacao_nao_decide():
    res = _resposta_do_dia()
    del res["meta"]["regularMarketTime"]
    assert yc.fechamento_consolidado(res) is True


def test_margem_de_consolidacao_configuravel(monkeypatch):
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(MARKET_TIME_SEX + 2 * 3600))
    res = _resposta_do_dia()
    assert yc.fechamento_consolidado(res, margem=3600) is True
    assert yc.fechamento_consolidado(res, margem=10 * 3600) is False


def test_sem_periodo_de_negociacao_a_trava_nao_bloqueia():
    """Falta de informação não pode parar a rotina; quem valida o dado é outro."""
    res = _resposta_do_dia()
    res["meta"]["currentTradingPeriod"] = {}
    assert yc.pregao_em_curso(res) is False
    assert yc.estado_do_mercado(res)["operando"] is False


def test_margem_configuravel(monkeypatch):
    """Com margem zero, o after-market deixa de contar — o padrão é que decide."""
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(FIM_PREGAO_SEX + 1800))
    assert yc.pregao_em_curso(_resposta_do_dia(), margem=0) is False


def test_trava_sobrevive_a_resposta_sem_regular_market_time(monkeypatch):
    """Sem `regularMarketTime` o estado é descartado — a trava não pode ser.

    `estado_melhor` só é escolhido entre respostas que trouxeram o campo. Se a
    única resposta que disse "o dia está em movimento" for justamente uma sem
    ele, a rotina não pode acabar publicando no meio do pregão.
    """
    monkeypatch.setattr(yc, "datetime", _relogio_fixo(TS_SEX_21 + 3 * 3600))
    res = resposta([TS_QUI_20, TS_SEX_21], None, TS_SEX_21, FIM_PREGAO_SEX)
    estado = yc.estado_do_mercado(res)
    assert estado["ultimo_pregao"] is None  # seria descartado por busca_serie_diaria
    assert estado["operando"] is True  # mas a trava enxerga o pregão correndo


# --- a repetição precisa repetir diferente -----------------------------------


def test_ordem_dos_hosts_rotaciona_a_cada_tentativa():
    """Sem isto, as 4 tentativas batiam sempre no mesmo nó de cache."""
    primeiros = [yc.ordem_dos_hosts(i)[0] for i in range(4)]
    assert primeiros[0] != primeiros[1]
    assert primeiros[0] == primeiros[2]
    assert set(primeiros) == set(yc.HOSTS)


def test_ordem_dos_hosts_preserva_todos_os_hosts():
    for i in range(5):
        assert sorted(yc.ordem_dos_hosts(i)) == sorted(yc.HOSTS)
        assert len(yc.ordem_dos_hosts(i)) == len(yc.HOSTS)


# --- a paciência que saiu do cron e entrou na rotina -------------------------
#
# A grade tinha duas rodadas por pregão: a segunda, duas horas depois, era quem
# cobria o cache velho de um nó do Yahoo. Com uma rodada só, essa espera precisa
# acontecer dentro da própria rodada.


def _coletor_falso(pendencias, monkeypatch):
    """Simula ``_uma_tentativa``: devolve pendência nas N primeiras tentativas.

    Registra as esperas pedidas a ``time.sleep``, sem dormir de verdade.
    """
    esperas = []
    chamadas = {"n": 0}
    monkeypatch.setattr(yc.time, "sleep", lambda s: esperas.append(s))

    def falsa(symbol, period1, tentativa):
        chamadas["n"] += 1
        # Enquanto "atrasada", a série termina na quinta e o meta aponta a
        # sexta — exatamente a forma do cache velho de um nó do Yahoo.
        atrasada = chamadas["n"] <= pendencias
        timestamps = [TS_QUI_20] if atrasada else [TS_QUI_20, TS_SEX_21]
        res = resposta(timestamps, MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
        return yc.extrai_pregoes(res), {}, yc.estado_do_mercado(res), []

    monkeypatch.setattr(yc, "_uma_tentativa", falsa)
    return esperas, chamadas


def test_pendencia_troca_para_a_fila_longa(monkeypatch):
    """Vista a pendência, as esperas deixam de ser de segundos."""
    esperas, chamadas = _coletor_falso(pendencias=99, monkeypatch=monkeypatch)
    _, _, estado, _ = yc.busca_serie_diaria("PETR4.SA", 0)
    assert estado["pendente"] == "2026-08-21"  # desistiu, mas sinalizou
    # A primeira tentativa não espera; a fila longa entra já na segunda.
    assert esperas == list(yc.ESPERAS_PENDENCIA)
    assert chamadas["n"] == len(yc.ESPERAS_PENDENCIA) + 1


def test_rodada_saudavel_nao_espera_nada(monkeypatch):
    esperas, chamadas = _coletor_falso(pendencias=0, monkeypatch=monkeypatch)
    _, _, estado, _ = yc.busca_serie_diaria("PETR4.SA", 0)
    assert estado["pendente"] is None
    assert esperas == []
    assert chamadas["n"] == 1


def test_pendencia_que_normaliza_em_minutos_e_recuperada(monkeypatch):
    """O caso que a segunda rodada diária cobria, agora coberto aqui dentro.

    Quatro tentativas (a fila antiga) não bastavam; a quinta pega a série já
    normalizada e a rotina publica o pregão na mesma noite.
    """
    esperas, chamadas = _coletor_falso(pendencias=4, monkeypatch=monkeypatch)
    linhas, _, estado, _ = yc.busca_serie_diaria("PETR4.SA", 0)
    assert estado["pendente"] is None
    assert linhas[-1]["d"] == "2026-08-21"
    assert chamadas["n"] == 5
    assert sum(esperas) <= 450  # o orçamento de paciência, ~7,5 min


def test_a_espera_total_e_limitada(monkeypatch):
    """Paciência é finita: a rotina não pode prender o runner indefinidamente."""
    esperas, _ = _coletor_falso(pendencias=99, monkeypatch=monkeypatch)
    yc.busca_serie_diaria("PETR4.SA", 0)
    assert sum(esperas) == sum(yc.ESPERAS_PENDENCIA)
    assert sum(esperas) < 600


def test_erro_transitorio_usa_a_fila_curta(monkeypatch):
    """Rede ruim resolve em segundos ou não resolve; não merece minutos."""
    esperas = []
    monkeypatch.setattr(yc.time, "sleep", lambda s: esperas.append(s))

    def sempre_falha(symbol, period1, tentativa):
        raise yc.ErroTransitorio("rede")

    monkeypatch.setattr(yc, "_uma_tentativa", sempre_falha)
    with pytest.raises(yc.ErroTransitorio):
        yc.busca_serie_diaria("PETR4.SA", 0)
    assert esperas == list(yc.ESPERAS_TRANSITORIO)


# --- a barra que a fonte anuncia e não entrega -------------------------------
#
# 21% das rodadas entre 15/09 e 27/11 publicaram um pregão atrás, sempre
# exatamente um, sempre porque o Yahoo reportava o pregão em
# `meta.regularMarketTime` e omitia a barra diária. Os números abaixo são os
# reais do pregão de 2026-11-26, colhidos da fonte em 27/11.

PREGAO_26 = {"o": 42.61, "h": 44.00, "l": 42.32, "c": 43.19, "v": 43_533_300}
# O mesmo dia reconstruído a partir das barras de 5 min: o leilão de fechamento
# não está lá, e por isso só a abertura coincide.
INTRA_26 = {"o": 42.61, "h": 43.39, "l": 42.32, "c": 42.53, "v": 32_793_000}


def resposta_intradiaria(primeira_em, aberturas, inicio=TS_SEX_21, fim=FIM_PREGAO_SEX):
    """Série de 5 min cuja primeira barra começa em ``primeira_em`` (epoch)."""
    n = len(aberturas)
    return {
        "meta": {
            "gmtoffset": OFFSET,
            "currentTradingPeriod": {"regular": {"start": inicio, "end": fim}},
        },
        "timestamp": [primeira_em + i * 300 for i in range(n)],
        "indicators": {"quote": [{"open": list(aberturas)}]},
    }


def resposta_sem_a_barra_do_dia(preco, alta, baixa, volume):
    """Diária que vai só até a quinta, com o meta anunciando a sexta."""
    res = resposta([TS_QUI_20], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    res["meta"]["regularMarketPrice"] = preco
    res["meta"]["regularMarketDayHigh"] = alta
    res["meta"]["regularMarketDayLow"] = baixa
    res["meta"]["regularMarketVolume"] = volume
    return res


def test_abertura_vem_da_primeira_barra_do_pregao():
    intra = resposta_intradiaria(TS_SEX_21, [42.61, 42.70, 42.55])
    assert yc.abertura_do_intradiario(intra, "2026-08-21") == 42.61


def test_abertura_aceita_atraso_de_poucos_minutos():
    """10:05 e 10:10 foram 19 dos 60 pregões medidos, e bateram todos."""
    for atraso in (300, 600):
        intra = resposta_intradiaria(TS_SEX_21 + atraso, [42.61, 42.70])
        assert yc.abertura_do_intradiario(intra, "2026-08-21") == 42.61


def test_abertura_recusada_quando_a_serie_perde_o_comeco_do_dia():
    """O caso real de 2026-11-16: primeira barra às 10:50, abertura 0,22% errada.

    Era o único dos 60 pregões em que o intradiário divergia do oficial — e é
    exatamente o que esta guarda recusa.
    """
    intra = resposta_intradiaria(TS_SEX_21 + 50 * 60, [45.10, 45.20])
    assert yc.abertura_do_intradiario(intra, "2026-08-21") is None


def test_abertura_recusada_para_dia_que_nao_esta_na_serie():
    intra = resposta_intradiaria(TS_SEX_21, [42.61])
    assert yc.abertura_do_intradiario(intra, "2026-08-20") is None


def test_recompoe_a_barra_que_a_fonte_nao_entregou():
    res = resposta_sem_a_barra_do_dia(
        PREGAO_26["c"], PREGAO_26["h"], PREGAO_26["l"], PREGAO_26["v"]
    )
    intra = resposta_intradiaria(TS_SEX_21, [PREGAO_26["o"], 42.80])

    linhas, recomposta = yc.recompoe_barra_ausente(res, intra, yc.extrai_pregoes(res))
    assert recomposta == "2026-08-21"
    barra = linhas[-1]
    assert (barra["o"], barra["h"], barra["l"], barra["c"]) == (42.61, 44.00, 42.32, 43.19)
    assert barra["v"] == 43_533_300
    assert barra["c_de_meta"] is True
    assert barra["o_de_intradiario"] is True

    # E a validação deixa de ver pendência.
    _, _, pendente = yc.valida_atualidade(linhas, yc.estado_do_mercado(res))
    assert pendente is None


def test_so_a_abertura_vem_do_intradiario():
    """A armadilha: reconstruir o dia inteiro das barras de 5 min.

    No pregão de 26/11 o intradiário erra o fechamento em -1,53%, a máxima em
    -1,39% e o volume em -24,7%, porque perde o leilão de fechamento. Fechamento,
    máxima, mínima e volume têm de vir do `meta`, que é pós-leilão.
    """
    res = resposta_sem_a_barra_do_dia(
        PREGAO_26["c"], PREGAO_26["h"], PREGAO_26["l"], PREGAO_26["v"]
    )
    intra = resposta_intradiaria(TS_SEX_21, [INTRA_26["o"], INTRA_26["c"]])
    linhas, _ = yc.recompoe_barra_ausente(res, intra, yc.extrai_pregoes(res))
    barra = linhas[-1]
    assert barra["c"] == PREGAO_26["c"] and barra["c"] != INTRA_26["c"]
    assert barra["h"] == PREGAO_26["h"] and barra["h"] != INTRA_26["h"]
    assert barra["v"] == PREGAO_26["v"] and barra["v"] != INTRA_26["v"]


def test_nao_recompoe_barra_ausente_com_pregao_em_andamento():
    res = resposta_sem_a_barra_do_dia(43.19, 44.00, 42.32, 1000)
    res["meta"]["regularMarketTime"] = TS_SEX_21 + 3600  # ainda dentro do pregão
    intra = resposta_intradiaria(TS_SEX_21, [42.61])
    _, recomposta = yc.recompoe_barra_ausente(res, intra, yc.extrai_pregoes(res))
    assert recomposta is None


def test_nao_recompoe_quando_a_barra_existe_e_so_esta_incompleta():
    """Barra presente com close nulo é trabalho de recupera_fechamento_do_meta."""
    res = resposta([TS_QUI_20, TS_SEX_21], MARKET_TIME_SEX, TS_SEX_21, FIM_PREGAO_SEX)
    res["indicators"]["quote"][0]["close"][1] = None
    res["meta"]["regularMarketPrice"] = 43.19
    res["meta"]["regularMarketDayHigh"] = 44.00
    res["meta"]["regularMarketDayLow"] = 42.32
    intra = resposta_intradiaria(TS_SEX_21, [42.61])
    _, recomposta = yc.recompoe_barra_ausente(res, intra, yc.extrai_pregoes(res))
    assert recomposta is None


def test_nao_recompoe_se_a_abertura_cai_fora_da_faixa_do_dia():
    """Duas respostas falando de coisas diferentes: não se junta."""
    res = resposta_sem_a_barra_do_dia(43.19, 44.00, 42.32, 1000)
    intra = resposta_intradiaria(TS_SEX_21, [50.00])  # fora de [42.32, 44.00]
    _, recomposta = yc.recompoe_barra_ausente(res, intra, yc.extrai_pregoes(res))
    assert recomposta is None


def test_nao_recompoe_sem_serie_intradiaria():
    """Sem a abertura não há barra — e a abertura não se inventa."""
    res = resposta_sem_a_barra_do_dia(43.19, 44.00, 42.32, 1000)
    _, recomposta = yc.recompoe_barra_ausente(res, None, yc.extrai_pregoes(res))
    assert recomposta is None


def test_nao_recompoe_sem_os_campos_do_meta():
    res = resposta_sem_a_barra_do_dia(43.19, None, 42.32, 1000)
    intra = resposta_intradiaria(TS_SEX_21, [42.61])
    _, recomposta = yc.recompoe_barra_ausente(res, intra, yc.extrai_pregoes(res))
    assert recomposta is None
