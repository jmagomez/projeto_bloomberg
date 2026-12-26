"""Testes das agregações e estatísticas do data.js — sem rede."""

import json

import pytest
import update_dashboard as ud
from yahoo_chart import DadosDesatualizadosError


def pregao(d, o, h, low, c, v=1_000_000, e=0.0):
    return {"d": d, "o": o, "h": h, "l": low, "c": c, "v": v, "e": e}


# Duas semanas cheias: 10-14/08 (seg-sex) e 17-21/08 (seg-sex) de 2026.
SEMANA_1 = [
    pregao("2026-08-10", 10.0, 10.5, 9.8, 10.2),
    pregao("2026-08-11", 10.2, 10.9, 10.1, 10.8),
    pregao("2026-08-12", 10.8, 11.0, 10.4, 10.5),
    pregao("2026-08-13", 10.5, 10.6, 10.0, 10.1),
    pregao("2026-08-14", 10.1, 10.4, 9.9, 10.3),
]
SEMANA_2 = [
    pregao("2026-08-17", 10.3, 10.7, 10.2, 10.6),
    pregao("2026-08-18", 10.6, 11.2, 10.5, 11.0),
    pregao("2026-08-19", 11.0, 11.5, 10.9, 11.4),
    pregao("2026-08-20", 11.4, 11.6, 11.0, 11.1),
    pregao("2026-08-21", 11.1, 11.3, 10.8, 11.2),
]
SERIE = SEMANA_1 + SEMANA_2


def test_semanal_agrupa_de_segunda_a_sexta():
    W = ud.semanal([dict(p) for p in SERIE])
    assert W["d"] == ["2026-08-14", "2026-08-21"]  # rotulada pelo último pregão
    assert W["o"] == [10.0, 10.3]  # abertura da segunda
    assert W["c"] == [10.3, 11.2]  # fechamento da sexta
    assert W["h"] == [11.0, 11.6]
    assert W["l"] == [9.8, 10.2]
    assert W["v"] == [5.0, 5.0]  # em milhões


def test_semanal_nao_depende_do_fuso_da_maquina(monkeypatch):
    """A versão antiga usava datetime.timestamp() (fuso local) para agrupar."""
    monkeypatch.setenv("TZ", "Pacific/Kiritimati")  # UTC+14
    import time

    if hasattr(time, "tzset"):
        time.tzset()
    W = ud.semanal([dict(p) for p in SERIE])
    assert W["d"] == ["2026-08-14", "2026-08-21"]


def test_semana_parcial_termina_no_ultimo_pregao_disponivel():
    parcial = SEMANA_1 + SEMANA_2[:3]  # semana 2 só até quarta
    W = ud.semanal([dict(p) for p in parcial])
    assert W["d"][-1] == "2026-08-19"
    assert W["c"][-1] == 11.4


def test_diaria_recorta_a_janela_pedida():
    D = ud.diaria([dict(p) for p in SERIE], janela=3)
    assert D["d"] == ["2026-08-19", "2026-08-20", "2026-08-21"]
    assert D["c"] == [11.4, 11.1, 11.2]


def test_estatisticas_do_ultimo_pregao():
    stats = ud.estatisticas([dict(p) for p in SERIE], {})
    assert stats["last_date"] == "2026-08-21"
    assert stats["last_close"] == 11.2
    assert stats["prev_date"] == "2026-08-20"
    assert stats["prev_close"] == 11.1
    assert stats["day_change_pct"] == pytest.approx(0.9, abs=0.01)  # 11.2/11.1-1
    assert stats["day_open"] == 11.1
    assert stats["day_high"] == 11.3
    assert stats["day_low"] == 10.8
    assert stats["max_high"] == 11.6 and stats["max_high_date"] == "2026-08-20"
    assert stats["min_low"] == 9.8 and stats["min_low_date"] == "2026-08-10"
    assert stats["days"] == 10


def test_estatisticas_exigem_dois_pregoes():
    with pytest.raises(ValueError):
        ud.estatisticas([dict(SERIE[0])], {})


def test_proventos_no_periodo_e_em_12_meses():
    proventos = {
        "2025-01-15": 1.0,  # fora da janela de 12 meses
        "2026-03-10": 2.0,
        "2026-08-11": 0.5,
        "2027-01-01": 9.9,  # depois do fim do período — deve ser ignorado
    }
    total, ttm, por_ano = ud.calendario_de_proventos(proventos, "2026-01-01", "2026-08-21")
    assert total == 2.5
    assert ttm == 2.5
    assert por_ano == {"2026": 2.5}


def test_triagem_nao_acusa_o_dia_ex_provento():
    """O papel anda com o índice e cai o provento: não há nada a explicar."""
    import math
    import random
    from datetime import date, timedelta

    rng = random.Random(7)
    linhas, indice, brent, cambio = [], {}, {}, {}
    c, i, b, dia = 40.0, 100_000.0, 80.0, date(2026, 1, 5)
    proventos = {}
    for k in range(170):
        ri, rb, ruido = rng.gauss(0, 0.01), rng.gauss(0, 0.02), rng.gauss(0, 0.003)
        prov = 1.5 if k == 160 else 0.0
        d = (dia + timedelta(days=k)).isoformat()
        i, b = i * math.exp(ri), b * math.exp(rb)
        c = c * math.exp(0.8 * ri + 0.2 * rb + ruido) - prov
        if prov:
            proventos[d] = prov
        linhas.append(pregao(d, c, c * 1.01, c * 0.99, c))
        indice[d], brent[d], cambio[d] = i, b, 5.0
    blocos, _ = ud.blocos_analiticos(
        linhas, proventos, {"ref": indice, "brent": brent, "cambio": cambio}
    )
    dia_ex = next(s for s in blocos["SESSOES"] if s["prov"])
    assert dia_ex["prov"] == 1.5
    assert dia_ex["var"] < -2.5  # a cotação caiu de fato
    assert abs(dia_ex["z"]) < 2.5  # e o resíduo não atribui isso à companhia
    assert abs(dia_ex["res"]) < 1


def test_provento_do_aniversario_fica_fora_dos_12_meses():
    # Pagador anual ex em 23/12: com o aniversário dentro, o yield dobraria.
    proventos = {"2025-12-23": 0.9521, "2025-12-24": 0.1, "2026-12-22": 1.1873}
    _, ttm, _ = ud.calendario_de_proventos(proventos, "2010-01-04", "2026-12-23")
    assert ttm == pytest.approx(1.2873)


def test_cartao_e_grafico_publicam_o_mesmo_yield():
    import analitica as an

    linhas = [
        pregao("2024-12-02", 40, 41, 39, 40.0),
        pregao("2025-12-23", 30, 31, 29, 30.0),
        pregao("2026-12-23", 41, 42, 40, 41.04),
    ]
    proventos = {"2025-12-23": 0.9521, "2026-12-22": 1.1873}
    cartao = ud.estatisticas(linhas, proventos)["div_yield_ttm_pct"]
    assert cartao == an.yield_ttm(linhas, proventos)["y"][-1] == 2.89


def test_dividend_yield_usa_o_ultimo_fechamento():
    stats = ud.estatisticas([dict(p) for p in SERIE], {"2026-08-11": 1.12})
    # 1.12 / 11.20 = 10%
    assert stats["div_yield_ttm_pct"] == pytest.approx(10.0, abs=0.01)


def test_payload_tem_os_blocos_esperados():
    payload = ud.monta_payload([dict(p) for p in SERIE], {"2026-08-11": 0.5})
    # TR, RISCO e SESSAO saem sempre: dependem só da própria série da PETR4.
    assert set(payload) == {"stats", "D", "W", "M", "DIV", "TR", "RISCO", "SESSAO"}
    assert payload["DIV"] == {"y": ["2026"], "v": [0.5]}
    assert payload["D"]["e"][1] == 0.5  # provento marcado no dia certo
    assert json.dumps(payload)  # serializável


def test_regressao_de_data_e_bloqueada():
    anterior = {"stats": {"last_date": "2026-08-21", "days": 10}}
    novas = {"last_date": "2026-08-20", "days": 10}
    with pytest.raises(DadosDesatualizadosError):
        ud.confere_sem_regressao(novas, anterior)


def test_regressao_de_quantidade_e_bloqueada():
    anterior = {"stats": {"last_date": "2026-08-21", "days": 4133}}
    novas = {"last_date": "2026-08-21", "days": 900}
    with pytest.raises(DadosDesatualizadosError):
        ud.confere_sem_regressao(novas, anterior)


def test_avanco_normal_passa():
    anterior = {"stats": {"last_date": "2026-08-20", "days": 9}}
    novas = {"last_date": "2026-08-21", "days": 10}
    ud.confere_sem_regressao(novas, anterior)  # não levanta


def test_le_payload_atual_ida_e_volta(tmp_path):
    payload = ud.monta_payload([dict(p) for p in SERIE], {})
    arquivo = tmp_path / "data.js"
    arquivo.write_text(
        ud.PREFIXO + json.dumps(payload, ensure_ascii=False) + ";\n", encoding="utf-8"
    )
    assert ud.le_payload_atual(arquivo)["stats"]["last_date"] == "2026-08-21"


def test_le_payload_atual_tolera_arquivo_invalido(tmp_path):
    arquivo = tmp_path / "data.js"
    arquivo.write_text("window.PETR4 = {quebrado;", encoding="utf-8")
    assert ud.le_payload_atual(arquivo) is None
    assert ud.le_payload_atual(tmp_path / "inexistente.js") is None


# ---------------------------------------------------------------------------
# Drawdown, série mensal, alinhamento do índice de referência e publicação
# parcial quando a fonte deve um pregão.
# ---------------------------------------------------------------------------


def serie_com_topo_e_fundo():
    """Sobe até 20, cai até 8 (-60%), volta a 21 (recupera e faz novo topo)."""
    precos = [10, 14, 20, 15, 8, 12, 19, 21]
    datas = [
        "2026-01-05",
        "2026-02-05",
        "2026-03-05",
        "2026-04-06",
        "2026-05-05",
        "2026-06-05",
        "2026-07-06",
        "2026-08-05",
    ]
    return [pregao(d, c, c + 1, c - 1, c) for d, c in zip(datas, precos, strict=True)]


def test_drawdown_encontra_pior_queda_e_recuperacao():
    dd = ud.drawdown(serie_com_topo_e_fundo())
    assert dd["max_drawdown_pct"] == pytest.approx(-60.0, abs=0.01)  # 8/20 - 1
    assert dd["max_drawdown_de"] == "2026-03-05"  # pico anterior à queda
    assert dd["max_drawdown_ate"] == "2026-05-05"  # fundo
    assert dd["max_drawdown_recuperado"] == "2026-08-05"  # primeiro fech. >= 20
    assert dd["ath_close"] == 21
    assert dd["ath_date"] == "2026-08-05"
    assert dd["drawdown_atual_pct"] == pytest.approx(0.0, abs=0.01)


def test_drawdown_sem_recuperacao_fica_none():
    serie = serie_com_topo_e_fundo()[:6]  # termina em 12, sem voltar aos 20
    dd = ud.drawdown(serie)
    assert dd["max_drawdown_recuperado"] is None
    assert dd["drawdown_atual_pct"] == pytest.approx(-40.0, abs=0.01)  # 12/20 - 1


def test_mensal_ignora_o_primeiro_mes_por_falta_de_base():
    M = ud.mensal([dict(p) for p in SERIE])
    assert M["d"] == []  # SERIE inteira cabe em agosto/2026: nenhum retorno completo
    M2 = ud.mensal(serie_com_topo_e_fundo())
    assert M2["d"] == ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08"]
    assert M2["r"][0] == pytest.approx(40.0, abs=0.01)  # 14/10 - 1
    assert M2["r"][3] == pytest.approx(-46.67, abs=0.01)  # 8/15 - 1


def test_mensal_usa_o_ultimo_fechamento_de_cada_mes():
    serie = [
        pregao("2026-01-05", 10, 10, 10, 10),
        pregao("2026-01-30", 10, 10, 10, 20),  # fechamento do mês
        pregao("2026-02-27", 20, 20, 20, 30),
    ]
    M = ud.mensal(serie)
    assert M["d"] == ["2026-02"]
    assert M["r"] == [50.0]  # 30/20 - 1


def test_alinha_referencia_repete_ultimo_valor_e_nao_interpola():
    ref = {"2026-08-10": 100.0, "2026-08-12": 110.0}
    datas = ["2026-08-10", "2026-08-11", "2026-08-12", "2026-08-13"]
    assert ud.alinha_referencia(ref, datas) == [100.0, 100.0, 110.0, 110.0]


def test_alinha_referencia_deixa_nulo_antes_do_primeiro_dado():
    ref = {"2026-08-12": 110.0}
    assert ud.alinha_referencia(ref, ["2026-08-10", "2026-08-12"]) == [None, 110.0]


def test_alinha_referencia_sem_dados_devolve_vazio():
    assert ud.alinha_referencia({}, ["2026-08-10"]) == []


def test_payload_traz_os_blocos_novos():
    ref = {p["d"]: 100.0 + i for i, p in enumerate(SERIE)}
    payload = ud.monta_payload([dict(p) for p in SERIE], {}, ref, pendente="2026-08-24")
    assert set(payload) == {"stats", "D", "W", "M", "DIV", "REF", "TR", "RISCO", "SESSAO"}
    assert payload["stats"]["pending_session"] == "2026-08-24"
    assert payload["stats"]["close_source"] == "chart"
    assert payload["stats"]["max_drawdown_pct"] <= 0
    assert len(payload["REF"]["D"]) == len(payload["D"]["d"])
    assert len(payload["REF"]["W"]) == len(payload["W"]["d"])
    assert json.dumps(payload)


def test_payload_sem_referencia_omite_o_bloco():
    payload = ud.monta_payload([dict(p) for p in SERIE], {}, {}, None)
    assert "REF" not in payload
    # e sem as séries setoriais, os painéis delas também somem
    assert "BRENT" not in payload
    assert "PARES" not in payload
    assert payload["stats"]["pending_session"] is None


def test_close_source_marca_fechamento_vindo_do_meta():
    serie = [dict(p) for p in SERIE]
    serie[-1]["c_de_meta"] = True
    assert ud.monta_payload(serie, {})["stats"]["close_source"] == "meta"


# ---------------------------------------------------------------------------
# Travas de sanidade do payload pronto (incidente de 2026-08-31).
# ---------------------------------------------------------------------------


def test_payload_com_preco_zerado_nao_e_publicado():
    serie = [dict(p) for p in SERIE]
    serie[-1]["l"] = 0.0
    payload = ud.monta_payload(serie, {})
    with pytest.raises(DadosDesatualizadosError, match="impossível"):
        ud.confere_precos_possiveis(payload)


def test_payload_com_abertura_zerada_nao_e_publicado():
    serie = [dict(p) for p in SERIE]
    serie[-1]["o"] = 0.01  # baixo o bastante para ser absurdo, positivo o bastante
    serie[-1]["l"] = 0.0  # para a montagem chegar até a trava do payload
    with pytest.raises(DadosDesatualizadosError, match="impossível"):
        ud.confere_precos_possiveis(ud.monta_payload(serie, {}))


def test_payload_saudavel_passa_na_trava():
    ud.confere_precos_possiveis(ud.monta_payload([dict(p) for p in SERIE], {}))


def test_minima_que_despenca_e_barrada():
    anterior = {"stats": {"last_date": "2026-08-20", "days": 9, "min_low": 4.12}}
    novas = {"last_date": "2026-08-21", "days": 10, "min_low": 0.0}
    with pytest.raises(DadosDesatualizadosError, match="despencou"):
        ud.confere_sem_regressao(novas, anterior)


def test_minima_que_cai_dentro_do_razoavel_passa():
    anterior = {"stats": {"last_date": "2026-08-20", "days": 9, "min_low": 4.12}}
    novas = {"last_date": "2026-08-21", "days": 10, "min_low": 3.90}
    ud.confere_sem_regressao(novas, anterior)  # não levanta


def test_marca_fora_faixa_nao_vaza_para_o_payload():
    """A marca é para o log; o data.js publica só os campos de sempre."""
    serie = [dict(p) for p in SERIE]
    serie[-1]["fora_faixa"] = True
    payload = ud.monta_payload(serie, {})
    assert "fora_faixa" not in payload["D"]
    assert "fora_faixa" not in payload["W"]
    assert "fora_faixa" not in payload["stats"]
    ud.confere_precos_possiveis(payload)  # e continua publicável


# ---------------------------------------------------------------------------
# Amostragem semanal e blocos analíticos
# ---------------------------------------------------------------------------


def test_amostra_semanal_pega_a_ultima_observacao_de_cada_semana():
    datas = [p["d"] for p in SERIE]  # 10-14/08 e 17-21/08 de 2026
    valores = list(range(10))
    d, (v,) = ud.amostra_semanal(datas, valores)
    assert d == ["2026-08-14", "2026-08-21"]
    assert v == [4, 9]  # sexta de cada semana


def test_amostra_semanal_nao_recalcula_nada():
    """Amostrar não é suavizar: cada ponto publicado existiu naquele pregão."""
    datas = [p["d"] for p in SERIE]
    valores = [10.0, 99.0, 10.0, 10.0, 7.5, 1, 2, 3, 4, 42.0]
    _, (v,) = ud.amostra_semanal(datas, valores)
    assert v == [7.5, 42.0]
    assert all(x in valores for x in v)


def test_amostra_semanal_com_serie_vazia():
    assert ud.amostra_semanal([], []) == ([], [[]])


def test_amostra_semanal_preserva_varias_series_alinhadas():
    datas = [p["d"] for p in SERIE]
    a, b = list(range(10)), list(range(100, 110))
    d, (sa, sb) = ud.amostra_semanal(datas, a, b)
    assert len(d) == len(sa) == len(sb) == 2
    assert sb == [104, 109]


def test_blocos_sem_auxiliares_traz_so_o_que_depende_da_propria_serie():
    blocos, resumo = ud.blocos_analiticos([dict(p) for p in SERIE], {}, {})
    assert set(blocos) == {"TR", "RISCO", "SESSAO"}
    # sem índice nem Brent não há como decompor o dia em fatores
    assert "atr_fatores" not in blocos["SESSAO"]
    assert "faixa_pct" in resumo  # a faixa de 52 semanas sai da própria série


def test_bloco_brent_exige_brent_e_cambio():
    linhas = [dict(p) for p in SERIE]
    datas = [linha["d"] for linha in linhas]
    brent = {d: 80.0 + i for i, d in enumerate(datas)}
    blocos, _ = ud.blocos_analiticos(linhas, {}, {"brent": brent})
    assert "BRENT" not in blocos  # sem câmbio não há Brent em reais
    blocos, resumo = ud.blocos_analiticos(
        linhas, {}, {"brent": brent, "cambio": {d: 5.0 for d in datas}}
    )
    assert "BRENT" in blocos
    assert resumo["brent_usd"] == 89.0
    assert resumo["brent_brl"] == 445.0


def test_painel_do_adr_nao_sai_se_a_razao_nao_bater():
    """Se um reagrupamento mudasse a razão, o painel some em vez de mentir."""
    linhas = [dict(p) for p in SERIE]
    datas = [linha["d"] for linha in linhas]
    cambio = {d: 5.0 for d in datas}
    # ADR precificado como se fossem 5 ações por ADR, com a constante em 2
    adr = {d: linha["c"] * 5 / 5.0 for d, linha in zip(datas, linhas, strict=True)}
    blocos, resumo = ud.blocos_analiticos(linhas, {}, {"cambio": cambio, "adr": adr})
    assert "PARES" not in blocos
    assert "adr_premio_pct" not in resumo


def test_bloco_pares_sai_com_a_ordinaria_mesmo_sem_adr():
    linhas = [dict(p) for p in SERIE]
    datas = [linha["d"] for linha in linhas]
    on = {d: linha["c"] * 1.1 for d, linha in zip(datas, linhas, strict=True)}
    blocos, resumo = ud.blocos_analiticos(linhas, {}, {"on": on})
    assert blocos["PARES"]["adr"] is None
    assert resumo["on_pn"] == pytest.approx(1.1, abs=0.001)


def test_resumo_traz_a_volatilidade_por_prazo():
    linhas = [dict(p) for p in SERIE]
    _, resumo = ud.blocos_analiticos(linhas, {}, {})
    # a série de teste tem 10 pregões: só a janela de 21 seria curta demais
    assert "faixa_max" in resumo and "faixa_min" in resumo


def test_so_as_manchetes_do_pregao_analisado_sao_publicadas():
    """O acervo inteiro fica em noticias.json; o payload leva só o dia."""
    do_dia = [{"h": "10:00", "t": "Do dia", "v": "V", "u": "https://x"}]
    manchetes = {
        "2026-08-21": do_dia,
        "2026-08-20": [{"h": "09:00", "t": "Da véspera", "v": "V", "u": "https://y"}],
    }
    payload = ud.monta_payload([dict(p) for p in SERIE], {}, None, None, None, manchetes)
    assert payload["SESSAO"]["d"] == "2026-08-21"
    assert payload["SESSAO"]["noticias"] == do_dia
    assert "NEWS" not in payload


def test_sessao_traz_a_anatomia_do_ultimo_pregao():
    payload = ud.monta_payload([dict(p) for p in SERIE], {})
    s = payload["SESSAO"]
    assert s["d"] == "2026-08-21"
    assert s["c"] == 11.2 and s["prev"] == 11.1
    assert s["var_pct"] == pytest.approx(0.9, abs=0.01)
    # abertura 11,1 contra fechamento anterior 11,1: sem gap
    assert s["gap_pct"] == pytest.approx(0.0, abs=0.01)
    assert s["intradia_pct"] == pytest.approx(0.9, abs=0.01)
    assert 0 <= s["fecha_em"] <= 100


# ---------------------------------------------------------------------------
# Triagem: os últimos pregões, cada um com o seu próprio resíduo
# ---------------------------------------------------------------------------


def _serie_longa(n=200, semente=17):
    """Série com histórico suficiente para a janela de 120 pregões."""
    import math
    from datetime import date, timedelta

    estado = semente

    def proximo():
        nonlocal estado
        estado = (1103515245 * estado + 12345) % (2**31)
        return (estado / 2**31 - 0.5) * 0.04

    d = date(2025, 1, 6)
    linhas, ref, brent, cambio = [], {}, {}, {}
    p, i, b = 30.0, 120000.0, 80.0
    while len(linhas) < n:
        if d.weekday() < 5:
            ri, rb = proximo(), proximo()
            i *= math.exp(ri)
            b *= math.exp(rb)
            p *= math.exp(0.9 * ri + 0.4 * rb)
            k = d.isoformat()
            linhas.append(
                {
                    "d": k,
                    "o": p * 0.996,
                    "h": p * 1.01,
                    "l": p * 0.99,
                    "c": round(p, 2),
                    "v": 40_000_000,
                }
            )
            ref[k] = round(i, 2)
            brent[k] = round(b, 2)
            cambio[k] = 5.0
        d += timedelta(days=1)
    return linhas, ref, brent, cambio


def test_triagem_sai_com_um_registro_por_pregao_recente():
    linhas, ref, brent, cambio = _serie_longa()
    blocos, resumo = ud.blocos_analiticos(
        linhas, {}, {"ref": ref, "brent": brent, "cambio": cambio}
    )
    sessoes = blocos["SESSOES"]
    assert 0 < len(sessoes) <= ud.PREGOES_NA_TRIAGEM
    assert [s["d"] for s in sessoes] == sorted(s["d"] for s in sessoes)
    assert resumo["triagem_pregoes"] == len(sessoes)
    assert "triagem_idiossincraticos" in resumo
    # o último da triagem é o mesmo pregão do painel do dia
    assert sessoes[-1]["d"] == blocos["SESSAO"]["d"]
    assert sessoes[-1]["res"] == blocos["SESSAO"]["atr_fatores"]["residuo_pct"]


def test_triagem_nao_sai_sem_indice_ou_brent():
    linhas, ref, _, _ = _serie_longa()
    blocos, _ = ud.blocos_analiticos(linhas, {}, {"ref": ref})
    assert "SESSOES" not in blocos


def test_manchetes_sao_anexadas_a_cada_pregao_da_triagem():
    linhas, ref, brent, cambio = _serie_longa()
    alvo = linhas[-1]["d"]
    manchetes = {alvo: [{"h": "10:00", "t": "T", "v": "V", "u": "https://x"}]}
    payload = ud.monta_payload(
        linhas, {}, ref, None, {"ref": ref, "brent": brent, "cambio": cambio}, manchetes
    )
    por_data = {s["d"]: s for s in payload["SESSOES"]}
    assert por_data[alvo]["n"] == manchetes[alvo]
    outro = payload["SESSOES"][0]["d"]
    assert por_data[outro]["n"] == []  # dia sem manchete guardada vem vazio, não ausente


# --- a rotina só publica com o dia encerrado ---------------------------------


def _coleta_falsa(operando, consolidado=True):
    """Substitui a coleta de rede por uma resposta pronta, com o estado pedido."""

    def falsa(symbol, period1):
        return (
            [dict(p) for p in SERIE],
            {},
            {
                "ultimo_pregao": "2026-08-21",
                "aberto": operando,
                "operando": operando,
                "consolidado": consolidado,
            },
            [],
        )

    return falsa


def test_main_desiste_com_a_bolsa_operando(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(True))
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)

    assert ud.main() == ud.SAIDA_PREGAO_EM_CURSO
    # Nada escrito: nem o data.js, nem o acervo de manchetes.
    assert not (tmp_path / "data.js").exists()
    assert not (tmp_path / "noticias.json").exists()
    assert "nada foi escrito" in capsys.readouterr().out.lower()


def test_main_respeita_o_escape_explicito(monkeypatch, tmp_path):
    """Com a variável posta, publica — e diz no log que foi por causa dela."""
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(True))
    monkeypatch.setattr(ud, "busca_fechamentos", lambda *a, **k: {})
    monkeypatch.setattr(ud.nt, "busca_manchetes", lambda: [])
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.setenv(ud.VAR_FORCAR, "1")

    assert ud.main() == 0
    assert (tmp_path / "data.js").exists()


def test_trava_dispensada_so_com_valor_afirmativo(monkeypatch):
    for valor in ("1", "true", "TRUE", "sim", "yes", "on"):
        monkeypatch.setenv(ud.VAR_FORCAR, valor)
        assert ud.trava_dispensada() is True
    for valor in ("", "0", "false", "nao", "talvez"):
        monkeypatch.setenv(ud.VAR_FORCAR, valor)
        assert ud.trava_dispensada() is False
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)
    assert ud.trava_dispensada() is False


# --- uma publicação por pregão, e alarme só quando há o que alarmar ----------


def test_situacao_sem_pendencia_publica():
    assert ud.situacao_da_coleta("2026-10-23", "2026-10-22", None) == "publica"


def test_situacao_cache_velho_com_dashboard_em_dia():
    """O caso real das rodadas #91 e #106: 24 falhas com o dashboard correto.

    A fonte diz que o último pregão fechado é 13/10 e serve uma série que
    termina em 09/10 — cache velho de um nó do Yahoo. O dashboard já publicou
    13/10. Não há o que fazer, e não há nada errado.
    """
    assert ud.situacao_da_coleta("2026-10-09", "2026-10-13", "2026-10-13") == "em_dia"


def test_situacao_dashboard_realmente_atrasado_e_falha():
    """A pendência que importa: velha, e o dashboard parado nela.

    Dois dias depois do pregão pendente já significa que a rodada seguinte
    também não conseguiu. Aí o alarme tem o que informar.
    """
    assert (
        ud.situacao_da_coleta("2026-10-09", "2026-10-09", "2026-10-13", "2026-10-15") == "atrasado"
    )


def test_situacao_avanco_parcial_ainda_publica():
    """Coleta avançou mas ainda deve um pregão: publica o avanço sinalizado."""
    assert ud.situacao_da_coleta("2026-10-12", "2026-10-09", "2026-10-13") == "publica"


def test_situacao_primeira_execucao_sem_nada_publicado():
    assert ud.situacao_da_coleta("2026-10-13", "", "2026-10-13") == "publica"


def test_mesmo_conteudo_ignora_so_o_carimbo_de_hora():
    a = ud.monta_payload([dict(p) for p in SERIE], {})
    b = ud.monta_payload([dict(p) for p in SERIE], {})
    b["stats"]["updated"] = "2999-01-01"
    b["stats"]["updated_utc"] = "2999-01-01T00:00Z"
    assert ud.mesmo_conteudo(b, a)


def test_mesmo_conteudo_enxerga_mudanca_de_preco():
    a = ud.monta_payload([dict(p) for p in SERIE], {})
    serie = [dict(p) for p in SERIE]
    serie[-1]["c"] = serie[-1]["c"] + 0.01
    b = ud.monta_payload(serie, {})
    assert not ud.mesmo_conteudo(b, a)


def test_mesmo_conteudo_enxerga_manchete_nova():
    """Manchete nova num pregão já publicado conta como conteúdo novo."""
    a = ud.monta_payload([dict(p) for p in SERIE], {})
    manchetes = {"2026-08-21": [{"h": "10:00", "t": "T", "v": "V", "u": "https://x"}]}
    b = ud.monta_payload([dict(p) for p in SERIE], {}, None, None, None, manchetes)
    assert not ud.mesmo_conteudo(b, a)


def test_brent_de_feriado_da_b3_nao_muda_a_publicacao():
    """25/12/2026: B3 fechada desde 23/12, Brent aberto em 24/12. O e-mail do
    mesmo pregão saiu duas vezes porque o Brent do resumo era o de 24/12."""
    linhas, ref, brent, cambio = _serie_longa()
    antes = ud.monta_payload(linhas, {}, ref, None, {"ref": ref, "brent": brent, "cambio": cambio})
    brent, cambio = {**brent, "2099-12-24": 90.8}, {**cambio, "2099-12-24": 5.6}
    depois = ud.monta_payload(linhas, {}, ref, None, {"ref": ref, "brent": brent, "cambio": cambio})
    assert depois["stats"]["brent_data"] <= depois["stats"]["last_date"]
    assert ud.mesmo_conteudo(depois, antes)


def test_mesmo_conteudo_sem_publicacao_anterior():
    a = ud.monta_payload([dict(p) for p in SERIE], {})
    assert not ud.mesmo_conteudo(a, None)


def test_main_nao_reescreve_quando_nada_mudou(monkeypatch, tmp_path, capsys):
    """Rodar duas vezes no mesmo pregão escreve o arquivo uma vez só."""
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(False))
    monkeypatch.setattr(ud, "busca_fechamentos", lambda *a, **k: {})
    monkeypatch.setattr(ud.nt, "busca_manchetes", lambda: [])
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)

    assert ud.main() == 0
    primeira = (tmp_path / "data.js").read_text(encoding="utf-8")

    assert ud.main() == 0
    assert (tmp_path / "data.js").read_text(encoding="utf-8") == primeira
    assert "Nada mudou desde a última publicação" in capsys.readouterr().out


def test_main_nao_falha_com_cache_velho_e_dashboard_em_dia(monkeypatch, tmp_path, capsys):
    """A reprodução da falha diária: termina em 0, sem escrever e sem alarme."""

    def coleta(symbol, period1):
        return (
            [dict(p) for p in SERIE[:-1]],  # a fonte serviu uma série curta
            {},
            {
                "ultimo_pregao": "2026-08-21",
                "aberto": False,
                "operando": False,
                "pendente": "2026-08-21",
            },
            [],
        )

    arquivo = tmp_path / "data.js"
    payload = ud.monta_payload([dict(p) for p in SERIE], {})
    arquivo.write_text(
        ud.PREFIXO + json.dumps(payload, ensure_ascii=False) + ";\n", encoding="utf-8"
    )
    antes = arquivo.read_text(encoding="utf-8")

    monkeypatch.setattr(ud, "busca_serie_diaria", coleta)
    monkeypatch.setattr(ud, "OUT", arquivo)
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)

    assert ud.main() == 0  # não é falha
    assert arquivo.read_text(encoding="utf-8") == antes  # e nada foi escrito
    assert "cache velho" in capsys.readouterr().out


def test_main_ainda_falha_com_o_dashboard_atrasado(monkeypatch, tmp_path, capsys):
    """O alarme que deve continuar tocando: a fonte deve um pregão que falta."""

    def coleta(symbol, period1):
        return (
            [dict(p) for p in SERIE],
            {},
            {
                "ultimo_pregao": "2026-08-24",
                "aberto": False,
                "operando": False,
                "pendente": "2026-08-24",
            },
            [],
        )

    arquivo = tmp_path / "data.js"
    payload = ud.monta_payload([dict(p) for p in SERIE], {})
    arquivo.write_text(
        ud.PREFIXO + json.dumps(payload, ensure_ascii=False) + ";\n", encoding="utf-8"
    )

    monkeypatch.setattr(ud, "busca_serie_diaria", coleta)
    monkeypatch.setattr(ud, "OUT", arquivo)
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)

    assert ud.main() == 2
    assert "está parado em" in capsys.readouterr().err


# --- fonte atrasada não é rotina quebrada (runs #111 e #113) ------------------


def test_situacao_pendencia_do_dia_apenas_aguarda():
    """O caso real das rodadas #111 (27/10) e #113 (28/10).

    A fonte anuncia o pregão que acabou de fechar, serve uma série terminando no
    anterior, e o dashboard está nesse anterior. Nas duas vezes a rodada seguinte
    publicou normalmente. Isso é fonte atrasada, não rotina quebrada.
    """
    assert (
        ud.situacao_da_coleta("2026-10-27", "2026-10-27", "2026-10-28", "2026-10-28") == "aguarda"
    )


def test_situacao_aguarda_sobrevive_a_rodada_que_vira_a_meia_noite():
    """A rodada atrasa na fila e executa às 00:20 de Brasília: ainda é fresca."""
    assert (
        ud.situacao_da_coleta("2026-10-27", "2026-10-27", "2026-10-28", "2026-10-29") == "aguarda"
    )


def test_situacao_pendencia_que_sobrevive_a_rodada_seguinte_e_falha():
    """Dois dias é uma rodada que já tentou e não conseguiu."""
    assert (
        ud.situacao_da_coleta("2026-10-27", "2026-10-27", "2026-10-28", "2026-10-30") == "atrasado"
    )


def test_situacao_feriado_longo_nao_muda_nada():
    """A medida é contra hoje, não contra o publicado — Carnaval não interfere.

    Sexta publicada, pregão seguinte só na quinta (seis dias de calendário): a
    pendência da quinta, vista na quinta, continua sendo fresca.
    """
    assert (
        ud.situacao_da_coleta("2026-02-13", "2026-02-13", "2026-02-19", "2026-02-19") == "aguarda"
    )


def test_situacao_sem_hoje_mantem_o_comportamento_antigo():
    """Sem a data de hoje não dá para medir idade; na dúvida, alarma."""
    assert ud.situacao_da_coleta("2026-10-27", "2026-10-27", "2026-10-28") == "atrasado"


def test_data_de_hoje_na_b3_usa_o_fuso_da_bolsa(monkeypatch):
    """23:30 UTC ainda é o dia anterior em Brasília."""
    import datetime as _dt

    class _Fixo(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return _dt.datetime(2026, 10, 29, 1, 30, tzinfo=_dt.UTC)

    monkeypatch.setattr(ud, "datetime", _Fixo)
    assert ud.data_de_hoje_na_b3() == "2026-10-28"


# --- a trava de consolidação, no nível do main ------------------------------


def test_main_nao_publica_pregao_que_a_fonte_ainda_pode_mexer(monkeypatch, tmp_path, capsys):
    """O incidente de 10/12/2026, como regressão.

    Bolsa fechada, after-market encerrado — `operando` é False e a trava antiga
    deixaria publicar. A barra, porém, fechou há pouco e a fonte ainda vai
    incorporar o leilão. Nada é escrito, e a saída é a mesma desistência
    deliberada: job verde, nenhum e-mail.
    """
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(False, consolidado=False))
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)

    assert ud.main() == ud.SAIDA_PREGAO_EM_CURSO
    assert not (tmp_path / "data.js").exists()
    assert not (tmp_path / "noticias.json").exists()
    saida = capsys.readouterr().out.lower()
    assert "leilão de fechamento" in saida
    assert "nada foi escrito" in saida


def test_main_publica_quando_o_pregao_ja_consolidou(monkeypatch, tmp_path):
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(False, consolidado=True))
    monkeypatch.setattr(ud, "busca_fechamentos", lambda *a, **k: {})
    monkeypatch.setattr(ud.nt, "busca_manchetes", lambda: [])
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)

    assert ud.main() == 0
    assert (tmp_path / "data.js").exists()


def test_a_trava_de_consolidacao_so_vale_para_o_pregao_recem_anunciado(monkeypatch, tmp_path):
    """Série que termina num pregão anterior já consolidou havia muito.

    Bloqueá-la seria parar a rotina sem motivo — e deixaria o dashboard parado
    atrás de um dado que está pronto.
    """

    def coleta(symbol, period1):
        return (
            [dict(p) for p in SERIE],
            {},
            {
                "ultimo_pregao": "2026-08-24",  # a fonte já anunciou outro pregão
                "aberto": False,
                "operando": False,
                "consolidado": False,
                "pendente": None,
            },
            [],
        )

    monkeypatch.setattr(ud, "busca_serie_diaria", coleta)
    monkeypatch.setattr(ud, "busca_fechamentos", lambda *a, **k: {})
    monkeypatch.setattr(ud.nt, "busca_manchetes", lambda: [])
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)

    # A série termina em 2026-08-21 e a fonte anuncia 2026-08-24: quem decide
    # aqui é `situacao_da_coleta`, não a trava de consolidação.
    assert ud.main() != ud.SAIDA_PREGAO_EM_CURSO


def test_o_escape_explicito_tambem_vale_para_a_consolidacao(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(False, consolidado=False))
    monkeypatch.setattr(ud, "busca_fechamentos", lambda *a, **k: {})
    monkeypatch.setattr(ud.nt, "busca_manchetes", lambda: [])
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.setenv(ud.VAR_FORCAR, "1")

    assert ud.main() == 0
    assert "pode não estar consolidado" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Painel auxiliar rarefeito — o incidente de 25/10/2026.
#
# Até 24/10 a série do Brent em reais cobria 98,6% dos pontos publicados; em
# 25/10 caiu para 43,1% e ficou lá: 25 de 25 publicações seguintes saíram
# assim. Nenhuma trava viu problema, porque nenhum valor ficou *impossível* —
# só faltavam pontos. Medido em 11/12/2026, a causa não era a fonte servir pela
# metade: `BRL=X` devolvia 4.409 fechamentos válidos de 4.420 pontos. O que
# falha é o alinhamento — a interseção de Brent, câmbio e pregões da B3 cobre
# 84,3% dos dias, e `amostra_semanal` lê justamente a última data da semana,
# onde o buraco cai com mais frequência. Daí 35,9% publicado sobre 84,3% real.
# ---------------------------------------------------------------------------


def _semanas_de_pregoes(n_semanas=6):
    """Datas de pregão de segunda a sexta, por n semanas."""
    from datetime import date, timedelta

    d = date(2026, 1, 5)  # uma segunda-feira
    datas = []
    for _ in range(n_semanas):
        for k in range(5):
            datas.append((d + timedelta(days=k)).isoformat())
        d += timedelta(days=7)
    return datas


def test_sexta_sem_cotacao_nao_esvazia_a_serie_semanal():
    """A forma exata do defeito: o buraco caía no ponto amostrado."""
    datas = _semanas_de_pregoes()
    # série auxiliar presente em todo dia menos nas sextas
    serie = {d: 80.0 for i, d in enumerate(datas) if (i % 5) != 4}

    indice = ud.an.indice_base_100(serie, datas)
    _, (amostrada,) = ud.amostra_semanal(datas, indice)

    assert len(amostrada) == 6
    assert amostrada.count(None) == 0, "a semana inteira sumia por causa da sexta"


def test_cobertura_mede_a_origem_e_nao_o_desenho():
    """O número publicado tem de ser o da fonte, antes de qualquer repetição."""
    datas = _semanas_de_pregoes()
    serie = {d: 80.0 for i, d in enumerate(datas) if (i % 5) != 4}
    assert ud.cobertura_nas_datas(serie, datas) == 0.8  # 4 de cada 5 dias
    # e o desenho, com a repetição, não tem buraco nenhum
    assert ud.an.indice_base_100(serie, datas).count(None) == 0


def test_cobertura_de_serie_vazia_e_zero():
    assert ud.cobertura_nas_datas({}, ["2026-01-05"]) == 0.0
    assert ud.cobertura_nas_datas({"2026-01-05": 1.0}, []) == 0.0


def _payload_com_cobertura(**cobs):
    return {
        "stats": {"cobertura_auxiliar": dict(cobs)},
        "BRENT": {"d": [], "b": []},
        "PARES": {"d": [], "adr": [], "onpn": []},
    }


def test_serie_que_rarefaz_suprime_o_painel_e_avisa_sem_falhar():
    anterior = _payload_com_cobertura(brent_brl=0.986)
    novo = _payload_com_cobertura(brent_brl=0.431)

    avisos = ud.suprime_paineis_rarefeitos(novo, anterior)

    assert "BRENT" not in novo, "painel pela metade não vai ao ar"
    assert "PARES" in novo, "o que não rarefez continua publicado"
    assert len(avisos) == 1
    assert avisos[0].startswith("::warning::")
    assert "98.6%" in avisos[0] and "43.1%" in avisos[0]
    assert "não falha" in avisos[0]


def test_queda_pequena_nao_suprime_nada():
    """Buraco novo aparece aos poucos; isso é pregão sem negócio, não defeito."""
    novo = _payload_com_cobertura(brent_brl=0.95)
    assert ud.suprime_paineis_rarefeitos(novo, _payload_com_cobertura(brent_brl=0.99)) == []
    assert "BRENT" in novo


def test_serie_que_melhora_passa():
    """É assim que o dashboard se recupera sozinho de uma publicação ruim."""
    novo = _payload_com_cobertura(brent_brl=0.986)
    assert ud.suprime_paineis_rarefeitos(novo, _payload_com_cobertura(brent_brl=0.431)) == []
    assert "BRENT" in novo


def test_sem_cobertura_anterior_apenas_estabelece_a_linha_de_base():
    novo = _payload_com_cobertura(brent_brl=0.4)
    assert ud.suprime_paineis_rarefeitos(novo, {"stats": {}}) == []
    assert ud.suprime_paineis_rarefeitos(novo, None) == []
    assert "BRENT" in novo


def test_supressao_de_painel_ausente_nao_quebra():
    novo = {"stats": {"cobertura_auxiliar": {"brent_brl": 0.1}}}  # sem o bloco BRENT
    avisos = ud.suprime_paineis_rarefeitos(novo, _payload_com_cobertura(brent_brl=0.9))
    assert len(avisos) == 1
    assert "O painel BRENT sai" not in avisos[0]


def test_cobertura_auxiliar_entra_no_payload():
    linhas = [dict(p) for p in SERIE]
    datas = [linha["d"] for linha in linhas]
    brent = {d: 80.0 for d in datas}
    cambio = {d: 5.0 for d in datas[:-2]}  # câmbio falta nos dois últimos dias
    _, resumo = ud.blocos_analiticos(linhas, {}, {"brent": brent, "cambio": cambio})
    assert resumo["cobertura_auxiliar"]["brent_brl"] == 0.8  # 8 de 10 pregões


def test_supressao_conta_como_mudanca_de_conteudo():
    """Suprimir o painel precisa gerar publicação, senão ele fica no ar."""
    a = ud.monta_payload([dict(p) for p in SERIE], {})
    b = ud.monta_payload([dict(p) for p in SERIE], {})
    b.pop("TR")
    assert not ud.mesmo_conteudo(b, a)
