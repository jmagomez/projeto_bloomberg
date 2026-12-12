"""Testes da grade de crons do workflow do dashboard — sem rede.

Por que testar um arquivo de YAML. A grade de disparos é a peça do projeto que
mais vezes esteve errada, e todas as vezes o erro era aritmético, não de
sintaxe: um cron que, somado à fila do GitHub Actions, executava fora da janela
em que publicar é seguro. O YAML estava válido; a conta estava errada. Em
12/12/2026 o e-mail chegou às 14:00 de Brasília por causa disso.

O que estes testes verificam é a conta, contra a mesma janela que
``update_dashboard.JANELA_PUBLICACAO`` aplica em tempo de execução:

* cada cron cobre uma faixa de fila (a execução é disparo + fila);
* as faixas, juntas, cobrem de zero a pelo menos 14 h **sem buraco**;
* ``CRON_FINAL`` — o único disparo autorizado a virar o job vermelho — é de
  fato o último a disparar para um mesmo pregão;
* os minutos ficam fora de :00 e :30 e são distintos entre si.

O arquivo é lido com expressão regular, de propósito: acrescentar PyYAML a
``requirements-dev.txt`` só para ler três linhas seria dependência nova no CI
em troca de nada.
"""

import re
from pathlib import Path

import pytest
import update_dashboard as ud

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/update-dashboard.yml"

# Fila máxima que a grade se compromete a cobrir. O melhor atraso diário medido
# entre 02/12 e 12/12/2026 foi de 0,09 h a 10,13 h; 14 h deixa folga sobre o
# pior dia observado sem fingir que a cauda é conhecida.
FILA_COBERTA_H = 14.0


@pytest.fixture(scope="module")
def texto():
    return WORKFLOW.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def crons(texto):
    achados = re.findall(r'^\s*-\s*cron:\s*"([^"]+)"\s*$', texto, re.MULTILINE)
    assert achados, "nenhum cron encontrado no workflow"
    return achados


@pytest.fixture(scope="module")
def cron_final(texto):
    achado = re.search(r'^\s*CRON_FINAL:\s*"([^"]+)"\s*$', texto, re.MULTILINE)
    assert achado, "CRON_FINAL não encontrado no workflow"
    return achado.group(1)


def campos(cron):
    minuto, hora, _, _, semana = cron.split()
    return int(minuto), int(hora), semana


def faixa_de_fila(cron, piso, teto):
    """Faixa de fila (em horas) que faz esta rodada executar dentro da janela.

    A execução é ``disparo + fila``. Um cron que dispara **antes** do piso da
    janela cobre fila positiva; um que dispara na véspera — hora alta, dia da
    semana de segunda a sexta — cobre fila alta, com as 24 h do giro somadas.
    """
    minuto, hora, semana = campos(cron)
    disparo = hora * 3600 + minuto * 60
    giro = 86400 if semana == "1-5" else 0
    return max(0.0, (piso + giro - disparo) / 3600), (teto + giro - disparo) / 3600


def test_janela_de_publicacao_e_a_manha_antes_da_abertura():
    """A janela precisa terminar na abertura da B3 e começar fora da madrugada."""
    piso, teto = ud.JANELA_PUBLICACAO
    assert teto == 13 * 3600, "o teto é a abertura da B3: 13:00 UTC = 10:00 BRT"
    assert piso == 8 * 3600, "o piso é 08:00 UTC = 05:00 BRT"
    assert teto - piso >= 4 * 3600, "janela estreita demais para três tentativas"


def test_a_grade_cobre_de_zero_a_quatorze_horas_de_fila_sem_buraco(crons):
    piso, teto = ud.JANELA_PUBLICACAO
    faixas = sorted(faixa_de_fila(c, piso, teto) for c in crons)

    assert faixas[0][0] == pytest.approx(0.0), (
        "nenhum cron cobre fila curta: num dia em que o Actions dispara na hora, "
        "a grade inteira cai fora da janela e o pregão não é publicado"
    )

    alcance = faixas[0][1]
    for inicio, fim in faixas[1:]:
        assert inicio <= alcance, (
            f"buraco na cobertura: nenhum cron cobre fila entre {alcance:.2f} h e "
            f"{inicio:.2f} h — nesse atraso a grade inteira erra a janela"
        )
        alcance = max(alcance, fim)

    assert alcance >= FILA_COBERTA_H, (
        f"a grade cobre fila só até {alcance:.2f} h; o compromisso é "
        f"{FILA_COBERTA_H:.2f} h, e a fila já chegou a 10,13 h em 12/12/2026"
    )


def test_cada_cron_executa_dentro_da_janela_na_sua_faixa(crons):
    """A faixa de cada cron tem de ser verdadeira ponta a ponta, pela trava real."""
    piso, teto = ud.JANELA_PUBLICACAO
    for cron in crons:
        minuto, hora, _ = campos(cron)
        disparo = hora * 3600 + minuto * 60
        inicio, fim = faixa_de_fila(cron, piso, teto)
        assert fim > inicio, f"{cron} não cobre faixa alguma de fila"
        for fila in (inicio, (inicio + fim) / 2, fim):
            segundos = int(disparo + fila * 3600) % 86400
            assert piso <= segundos <= teto, (
                f"{cron} com fila de {fila:.2f} h executaria às "
                f"{segundos // 3600:02d}:{segundos % 3600 // 60:02d} UTC, fora da janela"
            )


def test_cron_final_e_o_ultimo_disparo_do_mesmo_pregao(crons, cron_final):
    """Só a tentativa final alarma; se não for a última, o alarme vem cedo.

    "Último" não é a maior hora do dia: ``22:42`` dispara de segunda a sexta,
    pela véspera do pregão que publica. A ordem correta é a da fila que cada um
    cobre — quem cobre fila mais curta é quem dispara mais tarde.
    """
    assert cron_final in crons, f"CRON_FINAL ({cron_final}) não está na grade"
    piso, teto = ud.JANELA_PUBLICACAO
    final = faixa_de_fila(cron_final, piso, teto)
    outros = [faixa_de_fila(c, piso, teto) for c in crons if c != cron_final]
    assert all(final[0] <= o[0] for o in outros), (
        f"CRON_FINAL ({cron_final}) não é o último a disparar para um mesmo pregão: "
        "o job alarmaria antes de as outras tentativas acontecerem"
    )


def test_minutos_fora_dos_horarios_disputados_e_distintos(crons):
    minutos = [campos(c)[0] for c in crons]
    assert len(set(minutos)) == len(minutos), f"minutos repetidos na grade: {minutos}"
    for m in minutos:
        assert m not in (0, 30), f"minuto :{m:02d} é dos mais disputados na fila do Actions"


def test_dias_da_semana_acompanham_o_pregao_que_cada_cron_publica(crons):
    """Quem dispara na véspera roda seg–sex; quem dispara na manhã, ter–sáb."""
    for cron in crons:
        _, _, semana = campos(cron)
        _, hora, _ = campos(cron)
        esperado = "1-5" if hora >= 13 else "2-6"
        assert semana == esperado, (
            f"{cron} dispara às {hora:02d}h e deveria rodar em {esperado}, não em {semana}"
        )
