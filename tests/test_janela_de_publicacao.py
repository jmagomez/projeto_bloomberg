"""Testes da trava de janela de publicação — sem rede.

A terceira trava da rotina, e a única que funciona num dia sem pregão. As duas
primeiras — ``pregao_em_curso`` e ``fechamento_consolidado`` — perguntam algo
sobre a fonte e dependem de haver pregão; no sábado e no feriado não há, e
então nada segura uma rodada que saiu da fila fora de hora.

Foi o defeito de 12/12/2026: dos quatro disparos daquele sábado o GitHub
executou um, com 10 h 08 de fila, às 17:00 UTC. Sem pregão para barrá-la e com
a barra de sexta havia muito consolidada, a rodada publicou — e o e-mail chegou
às 14:00 de Brasília.

Os helpers de coleta falsa vêm de ``test_update_dashboard``, que é onde moram as
travas irmãs; duplicá-los aqui só criaria duas verdades sobre a mesma série.
"""

import datetime as _dt
import json

import pytest
import update_dashboard as ud
from test_update_dashboard import SERIE, _coleta_falsa


def _relogio(monkeypatch, hora, minuto=0):
    """Congela o relógio UTC que ``dentro_da_janela`` consulta."""

    class _Fixo(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return _dt.datetime(2026, 12, 12, hora, minuto, tzinfo=_dt.UTC)

    monkeypatch.setattr(ud, "datetime", _Fixo)


@pytest.mark.respeita_a_janela
@pytest.mark.parametrize(
    "hora,minuto,dentro",
    [
        (7, 59, False),  # madrugada: e-mail às 04:59 de Brasília
        (8, 0, True),  # piso, inclusive
        (8, 12, True),  # o cron de fila curta
        (10, 30, True),  # meio da janela
        (13, 0, True),  # teto, inclusive: a B3 abre neste instante
        (13, 1, False),  # pregão seguinte correndo
        (17, 0, False),  # a rodada de 12/12/2026, que mandou o e-mail às 14:00
        (22, 42, False),  # o disparo da véspera, se a fila estiver zerada
    ],
)
def test_dentro_da_janela_nos_dois_extremos(monkeypatch, hora, minuto, dentro):
    _relogio(monkeypatch, hora, minuto)
    assert ud.dentro_da_janela() is dentro


@pytest.mark.respeita_a_janela
def test_main_nao_publica_fora_da_janela_mesmo_sem_pregao_algum(monkeypatch, tmp_path, capsys):
    """O defeito de 12/12/2026, como regressão.

    Sábado: não há pregão, logo ``operando`` é False; a barra de sexta fechou
    há mais de 12 h, logo ``consolidado`` é True. As duas travas antigas estão
    satisfeitas e nada impede publicar. A rodada, porém, saiu da fila 10 h 08
    depois do disparo e está executando às 17:00 UTC — publicar aqui é mandar
    o e-mail às 14:00 de Brasília, que foi exatamente o que aconteceu.
    """
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(False, consolidado=True))
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)
    _relogio(monkeypatch, 17, 0)

    assert ud.main() == ud.SAIDA_PREGAO_EM_CURSO
    assert not (tmp_path / "data.js").exists()
    assert not (tmp_path / "noticias.json").exists()
    saida = capsys.readouterr().out.lower()
    assert "fora da janela" in saida
    assert "nada foi escrito" in saida


@pytest.mark.respeita_a_janela
def test_main_publica_dentro_da_janela(monkeypatch, tmp_path):
    """A mesma coleta da regressão acima, na hora certa, publica."""
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(False, consolidado=True))
    monkeypatch.setattr(ud, "busca_fechamentos", lambda *a, **k: {})
    monkeypatch.setattr(ud.nt, "busca_manchetes", lambda: [])
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)
    _relogio(monkeypatch, 8, 12)

    assert ud.main() == 0
    assert (tmp_path / "data.js").exists()


@pytest.mark.respeita_a_janela
def test_o_escape_explicito_tambem_vale_para_a_janela(monkeypatch, tmp_path, capsys):
    """Disparo manual fora de hora publica, e o log diz que foi pelo escape."""
    monkeypatch.setattr(ud, "busca_serie_diaria", _coleta_falsa(False, consolidado=True))
    monkeypatch.setattr(ud, "busca_fechamentos", lambda *a, **k: {})
    monkeypatch.setattr(ud.nt, "busca_manchetes", lambda: [])
    monkeypatch.setattr(ud, "OUT", tmp_path / "data.js")
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.setenv(ud.VAR_FORCAR, "1")
    _relogio(monkeypatch, 17, 0)

    assert ud.main() == 0
    assert (tmp_path / "data.js").exists()
    assert "fora da janela de publicação" in capsys.readouterr().out


@pytest.mark.respeita_a_janela
def test_fonte_atrasada_continua_alarmando_fora_da_janela(monkeypatch, tmp_path, capsys):
    """A trava de janela não pode calar o alarme sobre a fonte.

    Foi o defeito das rodadas #111 e #113 — alarme que não alarma. Dashboard
    parado atrás da fonte é código 2 mesmo numa rodada que saiu da fila fora de
    hora, porque a tentativa final precisa poder reclamar.
    """

    def coleta(symbol, period1):
        return (
            [dict(p) for p in SERIE],
            {},
            {
                "ultimo_pregao": "2026-08-24",
                "aberto": False,
                "operando": False,
                "consolidado": True,
                "pendente": "2026-08-24",
            },
            [],
        )

    # O dashboard já publicou tudo o que a fonte serviu: o avanço não existe,
    # e a pendência sobreviveu à rodada seguinte. É o desfecho "atrasado".
    arquivo = tmp_path / "data.js"
    arquivo.write_text(
        ud.PREFIXO
        + json.dumps(ud.monta_payload([dict(p) for p in SERIE], {}), ensure_ascii=False)
        + ";\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(ud, "busca_serie_diaria", coleta)
    monkeypatch.setattr(ud, "OUT", arquivo)
    monkeypatch.setattr(ud, "ARQUIVO_NOTICIAS", tmp_path / "noticias.json")
    monkeypatch.delenv(ud.VAR_FORCAR, raising=False)
    _relogio(monkeypatch, 17, 0)

    assert ud.main() == 2
    assert "está parado em" in capsys.readouterr().err
