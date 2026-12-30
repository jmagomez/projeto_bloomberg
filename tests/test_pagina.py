"""Textos da página que já disseram mais do que os números sustentam."""

from pathlib import Path

PAGINA = (Path(__file__).resolve().parents[1] / "index.html").read_text(encoding="utf-8")


def test_intercepto_nao_e_creditado_aos_fatores():
    """Em 29/12/2026 a página dizia "os fatores cobrem 41% do retorno"; Ibovespa e
    Brent somavam 0,39 de 1,15 pp (34%), e o resto da conta era o intercepto."""
    assert "somaFatores = A.parte_indice_pct + A.parte_commodity_pct" in PAGINA
    assert "os fatores cobrem" not in PAGINA


def test_hora_da_publicacao_sai_em_brasilia():
    assert "dataHoraSP(S.updated_utc)} (Brasília)" in PAGINA
