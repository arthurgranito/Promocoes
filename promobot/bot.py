import logging
import os
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from html import escape
from textwrap import shorten

import httpx
import yaml

from .banco import Banco
from .fontes import FONTES, IDENTIDADE, Fontes, nome_da
from .ia import IA, achar_chave
from .modelos import Oferta, centavos, ignorado, reais, relevante
from .promocao import avaliar
from .telegram import Telegram, TelegramErro

log = logging.getLogger("promobot")

AJUDA = """<b>Caçador de promoções</b>
Fico olhando as lojas sozinho e te mando o que achar de bom. Não precisa pedir nada.

Se quiser:
/add esp32-c3 | 25 - avisar em qualquer preço até R$ 25
/lista - seus limites de preço
/remover 3 - apagar o limite número 3
/buscar esp32 - menores preços da última ronda
/status - como foi a última ronda"""


class Bot:
    def __init__(self, cfg: dict, caminho_banco: str, tg: Telegram, chat: str, fontes: Fontes,
                 ia: IA | None = None):
        self.cfg, self.caminho, self.tg, self.fontes, self.ia = cfg, caminho_banco, tg, fontes, ia
        self.status = "Ainda estou na primeira ronda, leva uns 3 minutos."
        self.catalogo: dict[str, list[Oferta]] = {}
        self.banco = Banco(caminho_banco)
        self.chat = chat or self.banco.dono()
        self.codigo = secrets.token_hex(4)

    def _varrer(self, fonte: str, alvos: list[str]) -> str | None:
        try:
            ofertas, falha = self.fontes.varrer(fonte, alvos)
        except Exception as e:  # um leitor quebrado nao derruba as outras lojas
            log.exception("falha em %s", fonte)
            ofertas, falha = [], type(e).__name__
        self.catalogo[fonte] = [o for o in ofertas
                                if not ignorado(o.titulo, self.cfg.get("ignorar") or [])]
        if falha:
            log.warning("%s: %s", fonte, falha)
        return falha

    def _limite(self, o: Oferta, limites: list[tuple[int, str, int]]) -> int | None:
        return max((m for _, busca, m in limites if relevante(o.titulo, busca)), default=None)

    def _alertar(self, o: Oferta, motivo: str):
        o = self.fontes.detalhar(o)
        explicacao = self.ia.explicar(o) if self.ia else None
        # A legenda da foto aceita 1024 caracteres: os limites abaixo somam menos que isso.
        partes = [f"🔥 <b>{escape(o.titulo[:150])}</b>"]
        if explicacao:
            resumo, ideias = explicacao
            partes.append(f"📦 {escape(resumo)}")
            if ideias:
                partes.append("💡 <b>Dá pra fazer:</b>\n" + "\n".join(f"• {escape(i)}" for i in ideias))
        elif o.descricao:
            partes.append(escape(shorten(o.descricao, 220, placeholder="...")))
        partes.append(f"💰 <b>{reais(o.preco)}</b>\n{escape(motivo)}")
        partes.append(f'🛒 <a href="{escape(o.url)}">Ver na {escape(nome_da(o.fonte))}</a>')
        texto = "\n\n".join(partes)
        foto = o.foto and (self.fontes.baixar(o.foto) or o.foto)
        if foto:
            try:
                return self.tg.enviar_foto(self.chat, foto, texto)
            except TelegramErro as e:
                log.warning("foto recusada, mando so texto: %s", e)
        self.tg.enviar(self.chat, texto)

    def ronda(self, banco: Banco):
        lojas, regras = self.cfg["lojas"], self.cfg["promocao"]
        with ThreadPoolExecutor(len(lojas)) as pool:
            falhas = dict(zip(lojas, pool.map(self._varrer, lojas, lojas.values())))
        limites, boas = banco.produtos(), []
        for o in (o for fonte in lojas for o in self.catalogo[fonte]):
            achado = avaliar(o, self._limite(o, limites), banco, regras)
            banco.registrar(o.fonte, o.id, o.preco)
            if achado:
                boas.append((*achado, o))
        boas.sort(key=lambda b: b[0], reverse=True)
        enviados = 0
        for _, motivo, o in boas[:regras["alertas_por_ronda"]]:
            try:
                self._alertar(o, motivo)
            except TelegramErro as e:
                log.error("alerta nao enviado: %s", e)
                continue  # sem marcar: tenta de novo na proxima ronda
            banco.marcar_alerta(o.fonte, o.id, o.preco)
            enviados += 1
            self.fontes.dormir(1)
        banco.podar(regras["janela_dias"])
        linhas = [f"Última ronda: {time.strftime('%d/%m %H:%M')}",
                  f"{enviados} alertas enviados, {len(boas) - enviados} na fila"]
        for fonte in lojas:
            linhas.append(f"{'⚠️' if falhas[fonte] else '✅'} {nome_da(fonte)}: "
                          f"{len(self.catalogo[fonte])} produtos"
                          + (f" ({escape(shorten(falhas[fonte], 150))})" if falhas[fonte] else ""))
        self.status = "\n".join(linhas)
        log.info("%s", self.status.replace("\n", " | "))

    def rondas(self):
        banco = Banco(self.caminho)  # conexao sqlite propria desta thread
        while True:
            inicio = time.monotonic()
            try:
                self.ronda(banco)
            except Exception:
                log.exception("ronda falhou")
                self.status = "⚠️ A última ronda falhou, veja os logs."
            time.sleep(max(60, self.cfg["intervalo_minutos"] * 60 - (time.monotonic() - inicio)))

    def responder(self, texto: str) -> str:
        cmd, _, arg = texto.strip().partition(" ")
        cmd, arg = cmd.split("@")[0].lower(), arg.strip()
        if cmd == "/lista":
            return "\n".join(f"{i}. {escape(b)} até {reais(m)}" for i, b, m in
                             self.banco.produtos()) or "Nenhum limite. Exemplo: /add esp32-c3 | 25"
        if cmd == "/add":
            busca, _, limite = (p.strip() for p in arg.partition("|"))
            m = centavos(limite)
            if not re.search(r"\w", busca) or m is None:
                return "Use: /add esp32-c3 | 25\nPromoções eu já aviso sem precisar disso."
            self.banco.adicionar(busca, m)
            return f"Aviso quando achar <b>{escape(busca)}</b> até {reais(m)}."
        if cmd == "/remover":
            ok = arg.isdecimal() and self.banco.remover(int(arg))
            return "Removido." if ok else "Não achei. Veja o número em /lista."
        if cmd == "/buscar":
            if not arg:
                return "Use: /buscar esp32"
            achadas = sorted((o for l in list(self.catalogo.values()) for o in l
                              if relevante(o.titulo, arg)), key=lambda o: o.preco)[:10]
            return "\n".join(f'{reais(o.preco)} - <a href="{escape(o.url)}">'
                             f"{escape(o.titulo[:120])}</a> <i>({nome_da(o.fonte)})</i>"
                             for o in achadas) or "Nada encontrado na última ronda."
        if cmd == "/status":
            return self.status
        return AJUDA

    def tratar(self, msg: dict):
        chat, texto = str(msg["chat"]["id"]), msg.get("text")
        if not texto:
            return
        if not self.chat:
            # Sem o codigo do log ninguem vira dono, mesmo achando o bot antes.
            if secrets.compare_digest(texto.strip().encode(), f"/start {self.codigo}".encode()):
                self.banco.definir_dono(chat)
                self.chat = chat
                self.tg.enviar(chat, "Conectado! A primeira ronda começou.\n\n" + AJUDA)
                self.iniciar_rondas()
            else:
                self.tg.enviar(chat, "Mande /start seguido do código que aparece no log do bot.")
        elif chat == self.chat:
            self.tg.enviar(chat, self.responder(texto))

    def iniciar_rondas(self):
        threading.Thread(target=self.rondas, daemon=True).start()

    def rodar(self):
        if self.chat:
            self.iniciar_rondas()
        else:
            log.warning("Sem dono ainda. Mande ao bot: /start %s", self.codigo)
        offset = 0
        while True:
            try:
                novas = self.tg.atualizacoes(offset, 25)
            except TelegramErro as e:
                log.warning("%s", e)
                time.sleep(5)
                continue
            for u in novas:
                offset = u["update_id"] + 1
                try:
                    self.tratar(u.get("message") or {"chat": {"id": 0}})
                except Exception:
                    log.exception("falha ao tratar mensagem")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # o log dele mostra o token na URL
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token:
        raise SystemExit("Falta TELEGRAM_TOKEN no .env")
    with open(os.environ.get("CONFIG", "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    if ruins := set(cfg["lojas"]) - set(FONTES):
        raise SystemExit(f"Lojas desconhecidas no config: {ruins}")
    http = httpx.Client(headers=IDENTIDADE, timeout=25, follow_redirects=True)
    fontes = Fontes(http, os.environ.get("ML_CLIENT_ID", "").strip(),
                    os.environ.get("ML_CLIENT_SECRET", "").strip())
    chave = achar_chave()
    log.info("IA %s", "ligada" if chave else "desligada")
    ia = IA(chave, cfg.get("modelo_ia", "deepseek-flash")) if chave else None
    Bot(cfg, os.environ.get("BANCO", "data/promobot.db"), Telegram(token),
        os.environ.get("TELEGRAM_CHAT_ID", "").strip(), fontes, ia).rodar()
