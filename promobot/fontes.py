"""Uma funcao de leitura de HTML por loja. Loja nova = parser + linha em FONTES."""
import re
from urllib.parse import quote, quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup

from .modelos import Oferta, centavos

CABECALHOS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "pt-BR,pt;q=0.9",
}


class FonteErro(Exception):
    pass


def _preco(no) -> int | None:
    return centavos(no.get_text("", strip=True)) if no else None


def ler_mercadolivre(html: str) -> list[Oferta]:
    ofertas = []
    for card in BeautifulSoup(html, "html.parser").select("li.ui-search-layout__item"):
        link = card.select_one("a.poly-component__title, h3 a, a.ui-search-link")
        atual = card.select_one(".poly-price__current .andes-money-amount")
        if not link or not atual:
            continue
        url = link.get("href", "")
        m = re.search(r"MLBU?-?\d+", url)
        preco = _preco(atual)
        if not m or not preco:
            continue
        # Link de anuncio patrocinado e um redirecionador: mantem inteiro.
        limpo = url if "click1." in url else re.split(r"[?#]", url)[0]
        ofertas.append(Oferta("mercadolivre", m.group().replace("-", ""),
                              link.get_text(" ", strip=True), preco, limpo,
                              _preco(card.select_one("s.andes-money-amount"))))
    return ofertas


def ler_amazon(html: str) -> list[Oferta]:
    ofertas = []
    for card in BeautifulSoup(html, "html.parser").select(
            'div[data-component-type="s-search-result"][data-asin]'):
        asin, titulo = card["data-asin"], card.select_one("h2")
        preco = _preco(card.select_one(".a-price:not(.a-text-price) .a-offscreen"))
        if asin and titulo and preco:
            ofertas.append(Oferta("amazon", asin, titulo.get_text(" ", strip=True), preco,
                                  f"https://www.amazon.com.br/dp/{asin}",
                                  _preco(card.select_one(".a-price.a-text-price .a-offscreen"))))
    return ofertas


def ler_eletrogate(html: str) -> list[Oferta]:
    """Leitura generica de vitrine: link de produto com preco em R$ no mesmo bloco."""
    ofertas = {}
    for card in BeautifulSoup(html, "html.parser").select(
            "[class*=product-item], [class*=productItem], [class*=product-card], li.product"):
        link = next((a for a in card.select("a[href]")
                     if a.get("title") or a.get_text(strip=True)), None)
        precos = [centavos(p) for p in re.findall(r"R\$\s*[\d.]+,\d{2}", card.get_text(" "))]
        if not link or not precos:
            continue
        url = urljoin("https://www.eletrogate.com/", link["href"]).split("?")[0]
        ofertas.setdefault(url, Oferta("eletrogate", url,
                                       link.get("title") or link.get_text(" ", strip=True),
                                       min(precos[:2]), url,
                                       max(precos[:2]) if len(precos) > 1 else None))
    return list(ofertas.values())


FONTES = {
    "mercadolivre": (lambda q: "https://lista.mercadolivre.com.br/" + quote(q.replace(" ", "-")),
                     ler_mercadolivre),
    "amazon": (lambda q: "https://www.amazon.com.br/s?k=" + quote_plus(q), ler_amazon),
    "eletrogate": (lambda q: "https://www.eletrogate.com/busca?q=" + quote_plus(q),
                   ler_eletrogate),
}


def buscar(cliente: httpx.Client, fonte: str, termo: str) -> list[Oferta]:
    montar, ler = FONTES[fonte]
    try:
        r = cliente.get(montar(termo))
    except httpx.HTTPError as e:
        raise FonteErro(f"sem resposta ({type(e).__name__})") from e
    if r.status_code != 200:
        raise FonteErro(f"HTTP {r.status_code}")
    ofertas = ler(r.text)
    if not ofertas:
        # Bloqueio e layout novo chegam como 200; nao tratar como "nada em promocao".
        raise FonteErro("nenhum produto lido (sem resultado, bloqueio ou layout novo)")
    return ofertas
