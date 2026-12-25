"""Leitura das lojas. Loja nova = uma entrada em LOJAS + categorias no config.yaml."""
import logging
import re
import threading
import time
from dataclasses import dataclass, replace
from html import unescape
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from .modelos import Oferta, centavos, relevante

log = logging.getLogger("promobot")

# O bot se identifica. Loja que recusar robo fica de fora ou entra por API oficial.
IDENTIDADE = {"User-Agent": "promobot/1.0", "Accept-Language": "pt-BR,pt;q=0.9"}
ML = "https://api.mercadolibre.com"
SEM_ESTOQUE = re.compile(r"esgotad|indispon|esse acabou|avise-me", re.I)
GENERICA = re.compile(r"melhores preços|mais informações", re.I)


class FonteErro(Exception):
    pass


@dataclass(frozen=True)
class Loja:
    nome: str
    base: str
    card: str  # seletores CSS
    titulo: str
    preco: str
    preco_de: str
    link: str = "a[href]"
    pausa: float = 4  # segundos entre paginas


def _loja_integrada(nome: str, base: str) -> Loja:  # crawl-delay 10 no robots.txt
    return Loja(nome, base, ".listagem-item[data-id]", "a.nome-produto", "[data-sell-price]",
                "s.preco-venda", "a.nome-produto", 10)


LOJAS = {
    "eletrogate": _loja_integrada("Eletrogate", "https://www.eletrogate.com/"),
    "baudaeletronica": _loja_integrada("Baú da Eletrônica", "https://www.baudaeletronica.com.br/"),
    # Preco e "de" ficam soltos no mesmo bloco: ver _precos_robocore.
    "robocore": Loja("RoboCore", "https://www.robocore.net/", "ul.grid > li", ".lista_titulo",
                     ".lista_preco", ".lista_preco"),
    "makerhero": Loja("MakerHero", "https://www.makerhero.com/", "li.product", "h2",
                      ".electro-price ins bdi, .electro-price > .amount bdi",
                      ".electro-price del bdi", "a.woocommerce-LoopProduct-link"),
    "usinainfo": Loja("UsinaInfo", "https://www.usinainfo.com.br/", "article.p-card",
                      ".p-title a", ".p-price-por strong", ".p-price-old", ".p-title a"),
    "saravati": Loja("Saravati", "https://www.saravati.com.br/", "li.product-item",
                     "a.product-item-link", "[data-price-type=finalPrice]",
                     "[data-price-type=oldPrice]", "a.product-item-link"),
    "casadarobotica": Loja("Casa da Robótica", "https://www.casadarobotica.com/",
                           "li.showcase__item", ".product-name", ".preco-por", ".preco-de"),
    "huinfinito": Loja("Hu Infinito", "https://www.huinfinito.com.br/",
                       "article.product-miniature", ".product-title a", ".product-price",
                       ".regular-price", ".product-title a"),
    "smartkits": Loja("SmartKits", "https://www.smartkits.com.br/", ".product[data-ga4-id]",
                      ".product-name", ".current-price", ".old-price, .preco-de"),
}
FONTES = {*LOJAS, "mercadolivre"}


def nome_da(fonte: str) -> str:
    return LOJAS[fonte].nome if fonte in LOJAS else "Mercado Livre"


def _preco(no) -> int | None:
    return centavos(no.get_text("", strip=True)) if no else None


def _precos_robocore(texto: str) -> tuple[int | None, int | None]:
    """'De R$ 259,90 10% R$ 233,91 3X R$ 77,97 ...' -> (23391, 25990)"""
    de = re.match(r"\s*De\s*R\$\s*([\d.,]+)", texto)
    resto = texto[de.end():] if de else texto
    atual = re.search(r"R\$\s*([\d.,]+)", resto)
    return (centavos(atual[1]) if atual else None), (centavos(de[1]) if de else None)


def ler_vitrine(fonte: str, html: str) -> list[Oferta]:
    loja = LOJAS[fonte]
    cards = BeautifulSoup(html, "html.parser").select(loja.card)
    if not cards:
        # Bloqueio e layout novo chegam como 200; nao tratar como "nada em promocao".
        raise FonteErro("nenhum produto na página")
    ofertas = {}
    for card in cards:
        titulo, link = card.select_one(loja.titulo), card.select_one(loja.link)
        if not titulo or not link or SEM_ESTOQUE.search(card.get_text(" ")):
            continue
        if fonte == "robocore":
            bloco = card.select_one(loja.preco)
            preco, de = _precos_robocore(bloco.get_text(" ", strip=True)) if bloco else (None, None)
        else:
            preco, de = _preco(card.select_one(loja.preco)), _preco(card.select_one(loja.preco_de))
        if not preco:
            continue
        url = urljoin(loja.base, link["href"]).split("#")[0]
        id_ = card.get("data-id") or urlsplit(url).path
        ofertas[id_] = Oferta(fonte, id_, titulo.get_text(" ", strip=True), preco, url, de)
    return list(ofertas.values())


def ler_detalhes(html: str, url: str, titulo: str) -> tuple[str | None, str | None]:
    """(foto, descricao) das metatags ou, se elas forem genericas, do corpo da pagina."""
    sopa = BeautifulSoup(html, "html.parser")
    fotos = [t.get("content") for t in sopa.select(
        'meta[property="og:image"], meta[name="twitter:image"]')]
    foto = next((f for f in fotos if f and not re.search(r"\.svg|logo", f, re.I)), None)
    descricao = None
    for tag in sopa.select('meta[name="description"], meta[property="og:description"]') + \
            sopa.select("[itemprop=description], .product.attribute.description"):
        # Ha loja que publica HTML escapado dentro da metatag.
        texto = re.sub(r"<[^>]+>", " ", unescape(tag.get("content") or tag.get_text(" ")))
        texto = " ".join(texto.split()).removeprefix("Descrição ").removeprefix(titulo).strip(" -:")
        if len(texto) >= 40 and not GENERICA.search(texto):
            descricao = texto
            break
    return (urljoin(url, foto) if foto else None), descricao


class Fontes:
    def __init__(self, http: httpx.Client, ml_id: str = "", ml_segredo: str = "",
                 dormir=time.sleep):
        self.http, self.dormir = http, dormir
        self.ml_id, self.ml_segredo = ml_id, ml_segredo
        self._ml_token, self._ml_expira = "", 0.0
        # As lojas sao lidas em paralelo; interpretar uma pagina por vez segura a memoria.
        self._leitura = threading.Lock()

    def _pedir(self, metodo: str, url: str, **kw) -> httpx.Response:
        try:
            r = self.http.request(metodo, url, **kw)
        except httpx.HTTPError as e:
            raise FonteErro(f"sem resposta ({type(e).__name__})") from None
        if r.status_code != 200:
            raise FonteErro(f"HTTP {r.status_code}")
        return r

    def varrer(self, fonte: str, alvos: list[str]) -> tuple[list[Oferta], str | None]:
        """Le todas as categorias (ou buscas) da loja. Retorna ofertas e resumo das falhas."""
        ofertas, falhas, seguidas = {}, [], 0
        for i, alvo in enumerate(alvos):
            if i:
                self.dormir(LOJAS[fonte].pausa if fonte in LOJAS else 2)
            try:
                if fonte == "mercadolivre":
                    lidas = self._mercadolivre(alvo)
                else:
                    html = self._pedir("GET", LOJAS[fonte].base + alvo).text
                    with self._leitura:
                        lidas = ler_vitrine(fonte, html)
                ofertas.update((o.id, o) for o in lidas)
                seguidas = 0
            except FonteErro as e:
                falhas.append(f"{alvo}: {e}")
                seguidas += 1
                if seguidas == 3:  # a loja esta recusando: descansa ate a proxima ronda
                    falhas.append("parei por aqui")
                    break
        return list(ofertas.values()), "; ".join(falhas) or None

    def detalhar(self, o: Oferta) -> Oferta:
        """Foto e descricao, so para o que vai virar alerta. Falha aqui nao impede o aviso."""
        if o.fonte not in LOJAS:
            return o
        try:
            html = self._pedir("GET", o.url).text
        except FonteErro:
            return o
        with self._leitura:
            foto, descricao = ler_detalhes(html, o.url, o.titulo)
        return replace(o, foto=foto, descricao=descricao)

    def baixar(self, url: str) -> bytes | None:
        """A foto vai como arquivo: algumas lojas recusam o download feito pelo Telegram."""
        try:
            return self._pedir("GET", url).content
        except FonteErro as e:
            log.warning("foto nao baixou: %s", e)
            return None

    def _ml(self, caminho: str, **params) -> dict:
        if time.time() >= self._ml_expira:
            t = self._pedir("POST", ML + "/oauth/token", data={
                "grant_type": "client_credentials", "client_id": self.ml_id,
                "client_secret": self.ml_segredo}).json()
            self._ml_token = t["access_token"]
            self._ml_expira = time.time() + t["expires_in"] - 300
        return self._pedir("GET", ML + caminho, params=params,
                           headers={"Authorization": f"Bearer {self._ml_token}"}).json()

    def _mercadolivre(self, termo: str) -> list[Oferta]:
        """API oficial: catalogo de produtos e o menor preco entre os anuncios de cada um."""
        if not (self.ml_id and self.ml_segredo):
            raise FonteErro("faltam ML_CLIENT_ID e ML_CLIENT_SECRET no .env")
        achados = self._ml("/products/search", site_id="MLB", status="active", q=termo, limit=10)
        ofertas = []
        for p in achados.get("results", []):
            if not relevante(p["name"], termo):  # a busca deles traz muita coisa parecida
                continue
            try:
                anuncios = self._ml(f"/products/{p['id']}/items").get("results", [])
            except FonteErro as e:
                if str(e) == "HTTP 404":  # produto de catalogo sem ninguem vendendo
                    continue
                raise
            validos = [a for a in anuncios if a.get("price") and a.get("condition") != "used"]
            if validos:
                a = min(validos, key=lambda x: x["price"])
                de, fotos = a.get("original_price"), p.get("pictures") or [{}]
                ofertas.append(Oferta("mercadolivre", p["id"], p["name"], round(a["price"] * 100),
                                      f"https://www.mercadolivre.com.br/p/{p['id']}",
                                      round(de * 100) if de else None, fotos[0].get("url")))
        return ofertas
