import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


@pytest.fixture(autouse=True)
def _dentro_da_janela(request, monkeypatch):
    """Põe a suíte dentro da janela de publicação, salvo quando o teste recusa.

    ``update_dashboard.dentro_da_janela`` compara o relógio real contra
    ``JANELA_PUBLICACAO`` (08:00–13:00 UTC). Sem isto, todo teste que chama
    ``main()`` e espera publicação passaria entre 05:00 e 10:00 de Brasília e
    falharia no resto do dia — a suíte diria coisas diferentes de manhã e de
    tarde, que é a pior forma de teste que existe.

    A trava em si é testada de propósito, nos testes marcados com
    ``@pytest.mark.respeita_a_janela``, que recebem o relógio de verdade.
    """
    if request.node.get_closest_marker("respeita_a_janela"):
        return
    try:
        import update_dashboard as ud
    except Exception:  # pragma: no cover - módulo não importável neste teste
        return
    monkeypatch.setattr(ud, "dentro_da_janela", lambda *a, **k: True)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "respeita_a_janela: o teste usa a trava de janela de verdade, sem o atalho do conftest",
    )
