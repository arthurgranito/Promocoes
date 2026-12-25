import logging
import os
import re
import secrets
import threading
import time
from collections import Counter
from html import escape

import httpx
import yaml

from .banco import Banco
from .fontes import FONTES, IDENTIDADE, FonteErro, Lojas
from .modelos import Oferta, centavos, reais, relevante
from .promocao import avaliar
from .telegram import Telegram, TelegramErro

log = logging.getLogger("promobot")

AJUDA = """<b>Caçador de promoções</b>
/lista - o que estou vigiando
/add esp32-c3 - vigiar um produto
/add esp32-c3 | 25 - avisar em qualquer preço até R$ 25
/remover 3 - parar de vigiar o número 3
/buscar esp32 - menores preços agora
/verificar - rodar a ronda agora
/status - como foi a última ronda"""


class Bot:
    def __init__(self, cfg: dict, caminho_banco: str, tg: Telegram, chat: str, lojas: Lojas):
        self.cfg, self.caminho, self.tg, self.chat, self.lojas = cfg, caminho_banco, tg, chat, lojas
        self.acordar = threading.Event()
        self.status = "Ainda não terminei nenhuma ronda."
        self.banco = Banco(caminho_banco)
        self.banco.semear(cfg.get("produtos") or [])
        self.chat = chat or self.banco.dono()
        self.codigo = secrets.token_hex(4)

    def _coletar(self, termo: str, erros: dict[str, str],
                 seguidas: Counter | None = None) -> list[Oferta]:
        """`seguidas` conta falhas em sequencia: apos 3, a loja descansa ate a outra ronda."""
        achadas = []
        seguidas = Counter() if seguidas is None else seguidas
        for fonte in self.cfg["fontes"]:
            if seguidas[fonte] >= 3:
                continue
            seguidas[fonte] += 1
            try:
                achadas += [o for o in self.lojas.buscar(fonte, termo)
                            if relevante(o.titulo, termo, self.cfg.get("ignorar") or [])]
                seguidas[fonte] = 0
            except FonteErro as e:
                erros[fonte] = f"{termo}: {e}"
                log.warning("%s / %s: %s", fonte, termo, e)
            except Exception as e:  # um parser quebrado nao derruba as outras lojas
                erros[fonte] = f"{termo}: {type(e).__name__}"
                log.exception("falha em %s / %s", fonte, termo)
        return achadas

    def ronda(self, banco: Banco):
        erros: dict[str, str] = {}
        seguidas: Counter = Counter()
        vistas: dict[tuple[str, str], tuple[Oferta, int | None]] = {}
        falha_catalogo = None
        if "eletrogate" in self.cfg["fontes"]:
            try:
                self.lojas.atualizar_catalogo()
            except FonteErro as e:
                falha_catalogo = str(e)
                log.warning("eletrogate: %s", e)
        for _, termo, maximo in banco.produtos():
            for o in self._coletar(termo, erros, seguidas):
                _, m = vistas.get((o.fonte, o.id), (None, None))
                limites = [x for x in (m, maximo) if x is not None]
                vistas[(o.fonte, o.id)] = (o, max(limites) if limites else None)
            time.sleep(self.cfg.get("pausa_entre_buscas_segundos", 2))
        if falha_catalogo:
            erros["eletrogate"] = falha_catalogo
        enviados = 0
        for o, maximo in sorted(vistas.values(), key=lambda v: v[0].preco):
            motivo = avaliar(o, maximo, banco, self.cfg["promocao"])
            banco.registrar(o.fonte, o.id, o.preco)
            if not motivo:
                continue
            try:
                self.tg.enviar(self.chat, f"🔥 <b>{reais(o.preco)}</b> - {self._link(o)}\n"
                                          f"{escape(motivo)}\n<i>{o.fonte}</i>")
            except TelegramErro as e:
                log.error("alerta nao enviado: %s", e)
                continue  # sem marcar: tenta de novo na proxima ronda
            banco.marcar_alerta(o.fonte, o.id, o.preco)
            enviados += 1
            time.sleep(1)
        linhas = [f"Última ronda: {time.strftime('%d/%m %H:%M')}",
                  f"{len(vistas)} produtos lidos, {enviados} alertas"]
        linhas += [f"⚠️ {f}: {escape(e)}" for f, e in erros.items()]
        self.status = "\n".join(linhas)
        log.info("%s", self.status.replace("\n", " | "))

    @staticmethod
    def _link(o: Oferta) -> str:
        return f'<a href="{escape(o.url)}">{escape(o.titulo[:120])}</a>'

    def rondas(self):
        banco = Banco(self.caminho)  # conexao sqlite propria desta thread
        while True:
            self.acordar.clear()
            try:
                self.ronda(banco)
            except Exception:
                log.exception("ronda falhou")
                self.status = "⚠️ A última ronda falhou, veja os logs."
            self.acordar.wait(self.cfg["intervalo_minutos"] * 60)

    def responder(self, texto: str) -> str:
        cmd, _, arg = texto.strip().partition(" ")
        cmd, arg = cmd.split("@")[0].lower(), arg.strip()
        if cmd == "/lista":
            return "\n".join(
                f"{i}. {escape(b)}" + (f" (até {reais(m)})" if m is not None else "")
                for i, b, m in self.banco.produtos()) or "Lista vazia. Use /add."
        if cmd == "/add":
            busca, barra, limite = (p.strip() for p in arg.partition("|"))
            m = centavos(limite) if barra else None
            if not re.search(r"\w", busca) or (barra and m is None):
                return "Use: /add esp32-c3 ou /add esp32-c3 | 25"
            self.banco.adicionar(busca, m)
            return f"Vigiando <b>{escape(busca)}</b>" + (f" até {reais(m)}" if m else "")
        if cmd == "/remover":
            ok = arg.isdecimal() and self.banco.remover(int(arg))
            return "Removido." if ok else "Não achei. Veja o número em /lista."
        if cmd == "/buscar":
            if not arg:
                return "Use: /buscar esp32"
            erros: dict[str, str] = {}
            achadas = sorted(self._coletar(arg, erros), key=lambda o: o.preco)[:10]
            linhas = [f"{reais(o.preco)} - {self._link(o)} <i>({o.fonte})</i>" for o in achadas]
            linhas += [f"⚠️ {f}: {escape(e)}" for f, e in erros.items()]
            return "\n".join(linhas) or "Nada encontrado."
        if cmd == "/verificar":
            self.acordar.set()
            return "Beleza, vou rodar a ronda. Veja o resultado em /status."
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
    if ruins := set(cfg["fontes"]) - set(FONTES):
        raise SystemExit(f"Fontes desconhecidas no config: {ruins}")
    http = httpx.Client(headers=IDENTIDADE, timeout=25, follow_redirects=True)
    lojas = Lojas(http, cfg, os.environ.get("ML_CLIENT_ID", "").strip(),
                  os.environ.get("ML_CLIENT_SECRET", "").strip())
    Bot(cfg, os.environ.get("BANCO", "data/promobot.db"), Telegram(token),
        os.environ.get("TELEGRAM_CHAT_ID", "").strip(), lojas).rodar()
