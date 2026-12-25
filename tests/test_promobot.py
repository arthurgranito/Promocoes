import json

import httpx
import pytest

from promobot.banco import DIA, Banco
from promobot.bot import Bot
from promobot.fontes import FonteErro, buscar, ler_amazon, ler_mercadolivre
from promobot.modelos import Oferta, centavos, reais, relevante
from promobot.promocao import avaliar
from promobot.telegram import Telegram, TelegramErro

REGRAS = dict(queda_minima_pct=15, dias_minimos_historico=5, janela_dias=60,
              desconto_anunciado_minimo_pct=35, queda_para_repetir_pct=5, repetir_apos_dias=14)
AGORA = 1000 * DIA + 100.0
# HTML sintetico: testa a logica do parser, nao prova que o site usa este layout hoje.
AMAZON = """<div data-component-type="s-search-result" data-asin="B0X"><h2>ESP32 DevKit</h2>
<span class="a-price"><span class="a-offscreen">R$ 30,00</span></span>
<span class="a-price a-text-price"><span class="a-offscreen">R$ 60,00</span></span></div>"""


def of(preco, de=None):
    return Oferta("x", "1", "ESP32", preco, "http://x", de)


def com_historico(precos):
    b = Banco(":memory:")
    for i, p in enumerate(precos, 1):
        b.registrar("x", "1", p, AGORA - i * DIA)
    return b


@pytest.mark.parametrize("t,c", [("R$ 1.234,56", 123456), ("R$39,90", 3990), ("25", 2500),
                                 ("R$ 1.299", 129900), ("grátis", None)])
def test_centavos(t, c):
    assert centavos(t) == c


def test_reais():
    assert reais(123456) == "R$ 1.234,56"


@pytest.mark.parametrize("titulo,busca,ok", [
    ("Placa ESP32-S3 DevKit", "esp32-s3", True), ("Módulo MPU-6050", "mpu6050", True),
    ("Placa ESP32 comum", "esp32-s3", False), ("Case para Arduino Uno", "arduino uno", False)])
def test_relevante(titulo, busca, ok):
    assert relevante(titulo, busca, ["case"]) is ok


def test_queda_real_alerta():
    assert "20% abaixo" in avaliar(of(4000), None, com_historico([5000] * 5), REGRAS, AGORA)


def test_desconto_inflado_nao_alerta_com_historico():
    assert avaliar(of(5000, 10000), None, com_historico([5000] * 5), REGRAS, AGORA) is None


def test_anunciado_vale_sem_historico():
    assert "sem histórico" in avaliar(of(5000, 10000), None, Banco(":memory:"), REGRAS, AGORA)


def test_nao_repete_ate_cair_mais_ou_passar_tempo():
    b = Banco(":memory:")
    b.marcar_alerta("x", "1", 3000, AGORA)
    assert avaliar(of(3000), 3500, b, REGRAS, AGORA + DIA) is None
    assert avaliar(of(2800), 3500, b, REGRAS, AGORA + DIA)
    assert avaliar(of(3000), 3500, b, REGRAS, AGORA + 15 * DIA)


def test_semear_nao_ressuscita_removido():
    b = Banco(":memory:")
    b.semear([{"busca": "a"}])
    b.remover(1)
    b.semear([{"busca": "a"}])
    assert b.produtos() == []


def test_parsers():
    assert ler_amazon(AMAZON) == [Oferta("amazon", "B0X", "ESP32 DevKit", 3000,
                                         "https://www.amazon.com.br/dp/B0X", 6000)]
    ml = """<li class="ui-search-layout__item"><a class="poly-component__title"
      href="https://produto.mercadolivre.com.br/MLB-123-esp32?x=1">ESP32</a>
      <s class="andes-money-amount">R$<span>50</span></s><div class="poly-price__current">
      <span class="andes-money-amount">R$<span>29</span>,<span>90</span></span></div></li>"""
    assert ler_mercadolivre(ml) == [Oferta("mercadolivre", "MLB123", "ESP32", 2990,
                                           "https://produto.mercadolivre.com.br/MLB-123-esp32", 5000)]


def test_pagina_sem_produto_e_erro():
    c = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="captcha")))
    with pytest.raises(FonteErro):
        buscar(c, "amazon", "esp32")


def montar(tmp_path, chat="7", falha=False):
    enviados = []

    def tg(req):
        if falha:
            raise httpx.ConnectError("x", request=req)
        enviados.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "result": {}})
    loja = httpx.MockTransport(lambda r: httpx.Response(200, text=AMAZON))
    cfg = dict(fontes=["amazon"], promocao=REGRAS, pausa_entre_buscas_segundos=0,
               produtos=[{"busca": "esp32"}])
    bot = Bot(cfg, str(tmp_path / "b.db"),
              Telegram("SEGREDO", httpx.Client(transport=httpx.MockTransport(tg))),
              chat, httpx.Client(transport=loja))
    return bot, enviados


def test_ronda_envia_uma_vez(tmp_path):
    bot, enviados = montar(tmp_path)
    bot.ronda(bot.banco)
    bot.ronda(bot.banco)
    assert len(enviados) == 1 and "R$ 30,00" in enviados[0]["text"]


def test_falha_no_envio_tenta_de_novo_e_nao_vaza_token(tmp_path):
    bot, _ = montar(tmp_path, falha=True)
    bot.ronda(bot.banco)
    assert bot.banco.ultimo_alerta("amazon", "B0X") is None
    with pytest.raises(TelegramErro) as e:
        bot.tg.enviar(1, "x")
    assert "SEGREDO" not in str(e.value)


def test_so_o_dono_comanda(tmp_path):
    bot, enviados = montar(tmp_path)
    bot.tratar({"chat": {"id": 99}, "text": "/remover 1"})
    assert not enviados and len(bot.banco.produtos()) == 1
    bot.tratar({"chat": {"id": 7}, "text": "/add esp32-c3 | 25"})
    assert bot.banco.produtos()[1][1:] == ("esp32-c3", 2500)
