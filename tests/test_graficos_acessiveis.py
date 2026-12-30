"""O canvas é invisível para leitor de tela: cada gráfico precisa de nome."""

from pathlib import Path

PAGINA = (Path(__file__).resolve().parents[1] / "index.html").read_text(encoding="utf-8")


def test_descricao_registrada_antes_do_primeiro_grafico():
    # Registrado depois, os gráficos da primeira carga ficariam sem descrição.
    assert PAGINA.index("id: 'descricao'") < PAGINA.index("new Chart(")


def test_descricao_da_nome_ao_canvas():
    assert "setAttribute('role', 'img')" in PAGINA
    assert "setAttribute('aria-label', 'Gráfico: '" in PAGINA
