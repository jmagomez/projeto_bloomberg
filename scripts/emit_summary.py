"""Extrai do data.js o resumo usado no e-mail diário da rotina.

Escreve pares ``chave=valor`` em stdout, no formato que o GitHub Actions espera
em ``$GITHUB_OUTPUT``. Ficava embutido como heredoc no YAML do workflow, onde
não era testável nem passava pelo lint.

**O assunto e o título do e-mail são montados aqui, não no YAML.** O motivo é o
incidente de 26/11/2026: a fonte devia o pregão de 25/11, entregou a série até
24/11, e a rotina publicou esse avanço parcial — corretamente, porque é melhor
avançar do que ficar parado, e o dashboard sinaliza a pendência. O e-mail, que
não sabia nada disso, saiu com o assunto "pregão de 2026-11-24" numa noite em
que o pregão do dia era 25/11. Chegando de madrugada, com a cotação em
destaque, ele se lê como "o fechamento de ontem" — e era o de dois dias antes.

O número nunca esteve errado, e a data sempre esteve no assunto. O que faltava
era o e-mail **saber** que não estava carregando o último pregão. Montar o
assunto em Python, e não em expressão de YAML, é o que torna isso testável:
há teste para os dois estados.
"""

from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DATA_JS = BASE / "data.js"
PREFIXO = "window.PETR4 = "


def carrega(caminho: Path = DATA_JS) -> dict:
    texto = caminho.read_text(encoding="utf-8").strip()
    if not texto.startswith(PREFIXO):
        raise ValueError(f"{caminho} não começa com {PREFIXO!r}")
    return json.loads(texto[len(PREFIXO) :].rstrip(";\n"))


def br(valor: float, casas: int = 2, sinal: bool = False) -> str:
    """1234.5 vira "1.234,50"; ``sinal=True`` escreve o "+" dos positivos."""
    texto = f"{valor:{'+' if sinal else ''},.{casas}f}"
    return texto.translate(str.maketrans(",.", ".,"))


def data_br(iso: str) -> str:
    """ "2026-12-23" vira "23/12/2026"."""
    return "/".join(reversed(iso.split("-")))


# O aviso vai em uma linha só: `$GITHUB_OUTPUT` usa `chave=valor` por linha e
# quebra com qualquer `\n` no valor. Há teste cobrindo isso para todos os campos.
BANNER_PENDENCIA = (
    '<p style="margin:0 0 16px;padding:12px;border-left:4px solid #bf8700;'
    'background:#fff8c5;color:#4d2d00;font-size:14px">'
    "<strong>Este não é o fechamento do último pregão.</strong> "
    "A fonte informa que o pregão de {pendente} já fechou e não o entregou. "
    "Os números abaixo são os do pregão de {publicado}, o último íntegro que ela "
    "serviu. A próxima rodada publica o que faltar; nada aqui foi estimado."
    "</p>"
)


def assunto_do_email(publicado: str, fechamento: str, variacao: str, pendente: str) -> str:
    """O assunto, com a ressalva **na frente** quando há pendência.

    Na frente de propósito: notificação de celular mostra o começo do assunto, e
    é exatamente aí que "PETR4 R$ 40,55" seguido de uma data antiga engana.
    """
    publicado = data_br(publicado)
    if pendente:
        pendente = data_br(pendente)
        return (
            f"⚠️ PETR4 incompleto — a fonte ainda deve o pregão de {pendente}; "
            f"o dashboard vai até {publicado} (R$ {fechamento})"
        )
    return f"PETR4 R$ {fechamento} ({variacao}% no dia) — pregão de {publicado}"


def resumo(payload: dict) -> dict[str, str]:
    s = payload["stats"]
    fechamentos = payload["W"]["c"]
    var_semana = (fechamentos[-1] / fechamentos[-2] - 1) * 100 if len(fechamentos) > 1 else 0.0

    publicado = s["last_date"]
    pendente = s.get("pending_session") or ""
    fechamento = br(s["last_close"])
    variacao = br(s["day_change_pct"], 2, sinal=True)

    return {
        "pendente": pendente,
        "assunto": assunto_do_email(publicado, fechamento, variacao, pendente),
        "titulo": (
            f"PETR4 — pregão de {data_br(publicado)} (a fonte ainda deve o de {data_br(pendente)})"
            if pendente
            else f"PETR4 — pregão de {data_br(publicado)}"
        ),
        "banner_pendencia": (
            BANNER_PENDENCIA.format(pendente=data_br(pendente), publicado=data_br(publicado))
            if pendente
            else ""
        ),
        "last_date": s["last_date"],
        "last_close": fechamento,
        "prev_close": br(s["prev_close"]),
        "var_dia": variacao,
        "seta_dia": "▲" if s["day_change_pct"] >= 0 else "▼",
        "cor_dia": "#1a7f37" if s["day_change_pct"] >= 0 else "#cf222e",
        "day_open": br(s["day_open"]),
        "day_high": br(s["day_high"]),
        "day_low": br(s["day_low"]),
        "day_volume": br(s["day_volume_M"], 1),
        "var_semana": br(var_semana, 2, sinal=True),
        "max_high": br(s["max_high"]),
        "min_low": br(s["min_low"]),
        "ret_pct": br(s["ret_pct"], 2, sinal=True),
        "ret_annual": br(s["ret_annual_pct"], 2, sinal=True),
        "div_yield": br(s["div_yield_ttm_pct"]),
        "days": str(s["days"]),
    }


def main() -> int:
    for chave, valor in resumo(carrega()).items():
        print(f"{chave}={valor}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
