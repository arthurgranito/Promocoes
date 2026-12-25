import json

import httpx
import pytest

from promobot.banco import DIA, Banco
from promobot.bot import Bot
from promobot.fontes import FonteErro, Lojas, ler_eletrogate
from promobot.modelos import Oferta, centavos, reais, relevante
from promobot.promocao import avaliar
from promobot.telegram import Telegram, TelegramErro

REGRAS = dict(queda_minima_pct=15, dias_minimos_historico=5, janela_dias=60,
              desconto_anunciado_minimo_pct=35, queda_para_repetir_pct=5, repetir_apos_dias=14)
AGORA = 1000 * DIA + 100.0
# Trecho reduzido no formato visto na pagina real em dez/2026.
EG = """<div class="listagem-item" data-id="9"><a class="nome-produto" href="http://e/a">ESP32</a>
<s class="preco-venda">R$ 60,00</s><strong data-sell-price="30.00">R$ 30,00</strong></div>
<div class="listagem-item indisponivel" data-id="8"><a class="nome-produto" href="http://e/b">
Esgotado</a></div>"""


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


def test_ler_eletrogate_ignora_esgotado_e_acusa_bloqueio():
    assert ler_eletrogate(EG) == [Oferta("eletrogate", "9", "ESP32", 3000, "http://e/a", 6000)]
    with pytest.raises(FonteErro):
        ler_eletrogate("Acesso Bloqueado")


def test_mercadolivre_menor_preco_novo_e_reusa_token():
    tokens = []

    def api(req):
        if req.url.path == "/oauth/token":
            tokens.append(1)
            return httpx.Response(200, json={"access_token": "t", "expires_in": 21600})
        assert req.headers["Authorization"] == "Bearer t"
        if req.url.path == "/products/search":
            return httpx.Response(200, json={"results": [{"id": "MLB1", "name": "ESP32"},
                                                         {"id": "MLB2", "name": "Sem anuncio"}]})
        if "MLB2" in req.url.path:
            return httpx.Response(404, json={})
        return httpx.Response(200, json={"results": [
            {"price": 40.5, "original_price": 60, "condition": "new"},
            {"price": 10, "condition": "used"}, {"price": 45, "condition": "new"}]})
    lojas = Lojas(httpx.Client(transport=httpx.MockTransport(api)), {}, "id", "s")
    assert lojas.buscar("mercadolivre", "esp32") == [
        Oferta("mercadolivre", "MLB1", "ESP32", 4050, "https://www.mercadolivre.com.br/p/MLB1", 6000)]
    assert len(tokens) == 1


def montar(tmp_path, chat="7", falha=False):
    enviados = []

    def tg(req):
        if falha:
            raise httpx.ConnectError("x", request=req)
        enviados.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "result": {}})
    loja = httpx.MockTransport(lambda r: httpx.Response(200, text=EG))
    cfg = dict(fontes=["eletrogate"], eletrogate=dict(categorias=["esp32"]), promocao=REGRAS, pausa_entre_buscas_segundos=0,
               produtos=[{"busca": "esp32"}])
    bot = Bot(cfg, str(tmp_path / "b.db"),
              Telegram("SEGREDO", httpx.Client(transport=httpx.MockTransport(tg))),
              chat, Lojas(httpx.Client(transport=loja), cfg))
    return bot, enviados


def test_ronda_envia_uma_vez(tmp_path):
    bot, enviados = montar(tmp_path)
    bot.ronda(bot.banco)
    bot.ronda(bot.banco)
    assert len(enviados) == 1 and "R$ 30,00" in enviados[0]["text"]


def test_falha_no_envio_tenta_de_novo_e_nao_vaza_token(tmp_path):
    bot, _ = montar(tmp_path, falha=True)
    bot.ronda(bot.banco)
    assert bot.banco.ultimo_alerta("eletrogate", "9") is None
    with pytest.raises(TelegramErro) as e:
        bot.tg.enviar(1, "x")
    assert "SEGREDO" not in str(e.value)


def test_so_o_dono_comanda(tmp_path):
    bot, enviados = montar(tmp_path)
    bot.tratar({"chat": {"id": 99}, "text": "/remover 1"})
    assert not enviados and len(bot.banco.produtos()) == 1
    bot.tratar({"chat": {"id": 7}, "text": "/add esp32-c3 | 25"})
    assert bot.banco.produtos()[1][1:] == ("esp32-c3", 2500)


def test_loja_que_recusa_descansa_ate_a_proxima_ronda(tmp_path):
    pedidos = []

    def loja(req):
        pedidos.append(1)
        return httpx.Response(503)
    bot, _ = montar(tmp_path)
    bot.cfg["fontes"] = ["mercadolivre"]
    bot.lojas = Lojas(httpx.Client(transport=httpx.MockTransport(loja)), bot.cfg, "id", "s")
    for i in range(6):
        bot.banco.adicionar(f"p{i}", None)
    bot.ronda(bot.banco)
    assert len(pedidos) == 3 and "HTTP 503" in bot.status
    bot.ronda(bot.banco)
    assert len(pedidos) == 6


def test_so_vira_dono_com_o_codigo(tmp_path):
    bot, _ = montar(tmp_path, chat="")
    bot.iniciar_rondas = lambda: None
    bot.tratar({"chat": {"id": 99}, "text": "/start"})
    assert bot.chat == "" and bot.banco.dono() == ""
    bot.tratar({"chat": {"id": 7}, "text": f"/start {bot.codigo}"})
    assert bot.chat == "7"
    assert montar(tmp_path, chat="")[0].chat == "7"  # sobrevive a reinicio
