import time
from statistics import median

from .banco import DIA, Banco
from .modelos import Oferta, reais


def avaliar(o: Oferta, maximo: int | None, banco: Banco, regras: dict,
            agora: float | None = None) -> str | None:
    """Retorna o motivo do alerta, ou None se nao vale avisar."""
    agora = agora or time.time()
    motivo = None
    hist = banco.historico(o.fonte, o.id, regras["janela_dias"], agora)
    if maximo is not None and o.preco <= maximo:
        motivo = f"dentro do seu limite de {reais(maximo)}"
    elif len(hist) >= regras["dias_minimos_historico"]:
        # Com historico real, o "de/por" da loja deixa de contar.
        normal = median(hist)
        queda = 100 * (1 - o.preco / normal)
        if queda >= regras["queda_minima_pct"]:
            motivo = f"{queda:.0f}% abaixo do normal ({reais(round(normal))} em {len(hist)} dias)"
            if o.preco < min(hist):
                motivo += ", menor preço que já vi"
    elif o.preco_de and o.preco_de > o.preco:
        desc = 100 * (1 - o.preco / o.preco_de)
        if desc >= regras["desconto_anunciado_minimo_pct"]:
            motivo = f"loja anuncia {desc:.0f}% off (de {reais(o.preco_de)}), ainda sem histórico meu"
    if not motivo:
        return None
    ultimo = banco.ultimo_alerta(o.fonte, o.id)
    if ultimo:
        preco, quando = ultimo
        recente = agora - quando < regras["repetir_apos_dias"] * DIA
        if recente and o.preco > preco * (1 - regras["queda_para_repetir_pct"] / 100):
            return None
    return motivo
