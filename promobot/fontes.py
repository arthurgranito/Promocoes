"""Lojas. Loja nova = metodo _nome(termo) em Lojas + nome em FONTES."""
import time

import httpx
from bs4 import BeautifulSoup

from .modelos import Oferta, centavos

# O bot se identifica. Loja que recusar robo fica de fora ou entra por API oficial.
IDENTIDADE = {"User-Agent": "promobot/1.0", "Accept-Language": "pt-BR,pt;q=0.9"}
ML = "https://api.mercadolibre.com"


class FonteErro(Exception):
    pass


def _preco(no) -> int | None:
    return centavos(no.get_text("", strip=True)) if no else None


def ler_eletrogate(html: str) -> list[Oferta]:
    """Vitrine de categoria. Item esgotado vem sem preco e fica de fora."""
    cards = BeautifulSoup(html, "html.parser").select(".listagem-item[data-id]")
    if not cards:
        raise FonteErro("categoria sem vitrine (bloqueio ou layout novo)")
    ofertas = []
    for card in cards:
        nome, preco = card.select_one("a.nome-produto"), card.select_one("[data-sell-price]")
        if nome and preco:
            ofertas.append(Oferta("eletrogate", card["data-id"], nome.get_text(" ", strip=True),
                                  round(float(preco["data-sell-price"]) * 100), nome["href"],
                                  _preco(card.select_one("s.preco-venda"))))
    return ofertas


class Lojas:
    def __init__(self, http: httpx.Client, cfg: dict, ml_id: str = "", ml_segredo: str = ""):
        self.http, self.cfg = http, cfg
        self.ml_id, self.ml_segredo = ml_id, ml_segredo
        self._ml_token, self._ml_expira = "", 0.0
        self._catalogo: list[Oferta] = []

    def _pedir(self, metodo: str, url: str, **kw) -> httpx.Response:
        try:
            r = self.http.request(metodo, url, **kw)
        except httpx.HTTPError as e:
            raise FonteErro(f"sem resposta ({type(e).__name__})") from None
        if r.status_code != 200:
            raise FonteErro(f"HTTP {r.status_code}")
        return r

    def buscar(self, fonte: str, termo: str) -> list[Oferta]:
        ofertas = getattr(self, "_" + fonte)(termo)
        if not ofertas:
            # Bloqueio e layout novo chegam como 200; nao tratar como "nada em promocao".
            raise FonteErro("nenhum produto lido (sem resultado, bloqueio ou layout novo)")
        return ofertas

    def atualizar_catalogo(self):
        """A busca da Eletrogate e fechada a robos; as categorias sao liberadas no
        robots.txt, com 10s entre paginas. Le tudo uma vez por ronda."""
        eg = self.cfg["eletrogate"]
        catalogo, falhas = {}, []
        for i, cat in enumerate(eg["categorias"]):
            if i:
                time.sleep(eg.get("pausa_segundos", 10))
            try:
                pagina = self._pedir("GET", f"https://www.eletrogate.com/{cat}").text
                catalogo.update((o.id, o) for o in ler_eletrogate(pagina))
            except FonteErro as e:
                falhas.append(f"{cat}: {e}")
        self._catalogo = list(catalogo.values())
        if falhas:
            raise FonteErro("; ".join(falhas))

    def _eletrogate(self, termo: str) -> list[Oferta]:
        if not self._catalogo:
            raise FonteErro("catálogo ainda não carregado")
        return self._catalogo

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
            try:
                anuncios = self._ml(f"/products/{p['id']}/items").get("results", [])
            except FonteErro as e:
                if str(e) == "HTTP 404":  # produto de catalogo sem ninguem vendendo
                    continue
                raise
            validos = [a for a in anuncios if a.get("price") and a.get("condition") != "used"]
            if validos:
                a = min(validos, key=lambda x: x["price"])
                de = a.get("original_price")
                ofertas.append(Oferta("mercadolivre", p["id"], p["name"], round(a["price"] * 100),
                                      f"https://www.mercadolivre.com.br/p/{p['id']}",
                                      round(de * 100) if de else None))
        return ofertas


FONTES = ("eletrogate", "mercadolivre")
