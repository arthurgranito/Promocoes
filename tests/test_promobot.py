import json
import re
from html import unescape

import httpx
import pytest

from promobot.banco import DIA, Banco
from promobot.bot import Bot
from promobot.fontes import FonteErro, Fontes, ler_detalhes, ler_vitrine
from promobot.ia import IA, achar_chave
from promobot.modelos import Oferta, centavos, ignorado, reais, relevante
from promobot.promocao import avaliar
from promobot.telegram import Telegram, TelegramErro

REGRAS = dict(queda_minima_pct=15, dias_minimos_historico=5, janela_dias=60,
              desconto_anunciado_minimo_pct=25, economia_minima=5, alertas_por_ronda=2,
              queda_para_repetir_pct=5, repetir_apos_dias=14)
AGORA = 1000 * DIA + 100.0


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
    ("Placa ESP32 comum", "esp32-s3", False)])
def test_relevante(titulo, busca, ok):
    assert relevante(titulo, busca) is ok


def test_ignorado():
    assert ignorado("Livro Arduino Básico", ["livro"])
    assert not ignorado("Placa Livre", ["livro"])


# --- o que conta como promocao ---

def test_queda_real_alerta():
    assert "20% abaixo" in avaliar(of(4000), None, com_historico([5000] * 5), REGRAS, AGORA)[1]


def test_desconto_inflado_nao_alerta_com_historico():
    assert avaliar(of(5000, 10000), None, com_historico([5000] * 5), REGRAS, AGORA) is None


def test_anunciado_vale_sem_historico():
    assert avaliar(of(5000, 10000), None, Banco(":memory:"), REGRAS, AGORA)[0] == 50


def test_economia_de_centavos_nao_alerta():
    assert avaliar(of(120, 390), None, Banco(":memory:"), REGRAS, AGORA) is None
    assert avaliar(of(100), None, com_historico([300] * 5), REGRAS, AGORA) is None


def test_nao_repete_ate_cair_mais_ou_passar_tempo():
    b = Banco(":memory:")
    b.marcar_alerta("x", "1", 3000, AGORA)
    assert avaliar(of(3000), 3500, b, REGRAS, AGORA + DIA) is None
    assert avaliar(of(2800), 3500, b, REGRAS, AGORA + DIA)
    assert avaliar(of(3000), 3500, b, REGRAS, AGORA + 15 * DIA)


# --- leitura das lojas: trechos reduzidos das paginas reais de dez/2026 ---

EG = """<div class="listagem-item" data-id="9"><a class="nome-produto" href="http://e/a">ESP32</a>
<s class="preco-venda">R$ 60,00</s><strong data-sell-price="30.00">R$ 30,00</strong></div>
<div class="listagem-item indisponivel" data-id="8"><a class="nome-produto" href="http://e/b">
Fora</a>indisponível</div>"""


@pytest.mark.parametrize("fonte,html,esperado", [
    ("eletrogate", EG, [("9", 3000, 6000)]),
    ("robocore", """<ul class="grid"><li><a href="/p/r4"><div class="lista_titulo">R4</div>
      <div class="lista_preco"><div>De <span>R$ 259,90</span></div><div>10%</div>
      <div><span>R$</span>233,91</div><span>3X R$ 77,97</span> R$ 222,21 no PIX</div></a></li>
      <li><a href="/p/leo"><div class="lista_titulo">Leo</div><div>Esgotado</div>
      <div class="lista_preco">R$ 129,00</div></a></li>
      <li><a href="/p/z"><div class="lista_titulo">Z</div>
      <div class="lista_preco">R$ 1.290,00 3X R$ 430,00</div></a></li></ul>""",
     [("/p/r4", 23391, 25990), ("/p/z", 129000, None)]),
    ("makerhero", """<li class="product"><a class="woocommerce-LoopProduct-link" href="http://m/n/">
      <h2>Nicla</h2></a><span class="electro-price"><del><span class="amount"><bdi>R$739,90</bdi>
      </span></del> <ins><span class="amount"><bdi>R$369,90</bdi></span></ins></span></li>
      <li class="product"><a class="woocommerce-LoopProduct-link" href="http://m/u/"><h2>Uno</h2></a>
      <span class="electro-price"><span class="amount"><bdi>R$50,00</bdi></span></span></li>""",
     [("/n/", 36990, 73990), ("/u/", 5000, None)]),
    ("saravati", """<li class="product-item"><a class="product-item-link" href="http://s/m">M</a>
      <span data-price-type="finalPrice">R$176,90</span>
      <span data-price-type="oldPrice">R$199,90</span></li>""", [("/m", 17690, 19990)]),
])
def test_ler_vitrine(fonte, html, esperado):
    assert [(o.id, o.preco, o.preco_de) for o in ler_vitrine(fonte, html)] == esperado


def test_pagina_sem_produto_e_erro():
    with pytest.raises(FonteErro):
        ler_vitrine("eletrogate", "Acesso Bloqueado")


def test_detalhes_pula_logo_e_texto_generico():
    html = """<meta property="og:image" content="http://m/logo.svg">
    <meta name="twitter:image" content="/foto.jpg">
    <meta name="description" content="Compre ESP32 na loja com os melhores preços do mercado agora">
    <div itemprop="description">Descrição Placa com WiFi e Bluetooth, ideal para projetos de IoT.</div>"""
    assert ler_detalhes(html, "http://m/p", "ESP32") == (
        "http://m/foto.jpg", "Placa com WiFi e Bluetooth, ideal para projetos de IoT.")


def test_loja_que_recusa_para_na_terceira():
    pedidos = []

    def loja(req):
        pedidos.append(1)
        return httpx.Response(503)
    f = Fontes(httpx.Client(transport=httpx.MockTransport(loja)), dormir=lambda s: None)
    ofertas, falha = f.varrer("robocore", ["a", "b", "c", "d", "e"])
    assert ofertas == [] and "HTTP 503" in falha and len(pedidos) == 3


def test_mercadolivre_menor_preco_novo_e_reusa_token():
    tokens = []

    def api(req):
        if req.url.path == "/oauth/token":
            tokens.append(1)
            return httpx.Response(200, json={"access_token": "t", "expires_in": 21600})
        assert req.headers["Authorization"] == "Bearer t"
        if req.url.path == "/products/search":
            return httpx.Response(200, json={"results": [
                {"id": "MLB1", "name": "ESP32", "pictures": [{"url": "http://f"}]},
                {"id": "MLB2", "name": "ESP32 sem anuncio"},
                {"id": "MLB3", "name": "Capinha de celular"}]})
        if "MLB2" in req.url.path:
            return httpx.Response(404, json={})
        return httpx.Response(200, json={"results": [
            {"price": 40.5, "original_price": 60, "condition": "new"},
            {"price": 10, "condition": "used"}, {"price": 45, "condition": "new"}]})
    f = Fontes(httpx.Client(transport=httpx.MockTransport(api)), "id", "s", lambda s: None)
    assert f.varrer("mercadolivre", ["esp32"]) == ([Oferta(
        "mercadolivre", "MLB1", "ESP32", 4050, "https://www.mercadolivre.com.br/p/MLB1", 6000,
        "http://f")], None)
    assert len(tokens) == 1


# --- bot ---

def montar(tmp_path, chat="7", recusar=(), itens=1):
    enviados = []

    def tg(req):
        metodo = req.url.path.rsplit("/", 1)[1]
        if "tudo" in recusar:
            raise httpx.ConnectError("x", request=req)
        if metodo in recusar:
            return httpx.Response(400, json={"ok": False, "description": "nao"})
        corpo = req.content.decode()
        enviados.append((metodo, corpo if metodo == "sendPhoto" else json.loads(corpo)))
        return httpx.Response(200, json={"ok": True, "result": {}})

    def loja(req):
        if req.url.path == "/f.jpg":
            return httpx.Response(200, content=b"BYTES-DA-FOTO")
        if req.url.host == "e":
            return httpx.Response(200, text='<meta property="og:image" content="http://e/f.jpg">'
                                  '<meta name="description" content="Placa com WiFi & Bluetooth para '
                                  'projetos de robótica.">')
        return httpx.Response(200, text="".join(EG.replace('"9"', f'"9{i}"') for i in range(itens)))
    fontes = Fontes(httpx.Client(transport=httpx.MockTransport(loja)), dormir=lambda s: None)
    bot = Bot(dict(lojas={"eletrogate": ["esp32"]}, promocao=REGRAS), str(tmp_path / "b.db"),
              Telegram("SEGREDO", httpx.Client(transport=httpx.MockTransport(tg))), chat, fontes)
    return bot, enviados


def test_alerta_sozinho_com_foto_descricao_preco_e_link(tmp_path):
    bot, enviados = montar(tmp_path)
    bot.ronda(bot.banco)
    bot.ronda(bot.banco)
    assert len(enviados) == 1
    metodo, corpo = enviados[0]
    assert metodo == "sendPhoto" and "BYTES-DA-FOTO" in corpo
    for trecho in ("ESP32", "WiFi &amp; Bluetooth", "R$ 30,00", 'href="http://e/a"', "Eletrogate"):
        assert trecho in corpo


def test_foto_recusada_vai_como_texto(tmp_path):
    bot, enviados = montar(tmp_path, recusar=("sendPhoto",))
    bot.ronda(bot.banco)
    assert [m for m, _ in enviados] == ["sendMessage"]


def test_excesso_sai_nas_rondas_seguintes(tmp_path):
    bot, enviados = montar(tmp_path, itens=5)
    quantos = []
    for _ in range(4):
        bot.ronda(bot.banco)
        quantos.append(len(enviados))
    assert quantos == [2, 4, 5, 5]


def test_falha_no_envio_tenta_de_novo_e_nao_vaza_token(tmp_path):
    bot, _ = montar(tmp_path, recusar=("tudo",))
    bot.ronda(bot.banco)
    assert bot.banco.ultimo_alerta("eletrogate", "90") is None
    with pytest.raises(TelegramErro) as e:
        bot.tg.enviar(1, "x")
    assert "SEGREDO" not in str(e.value)


def test_so_o_dono_comanda(tmp_path):
    bot, enviados = montar(tmp_path)
    bot.tratar({"chat": {"id": 99}, "text": "/add esp32 | 10"})
    assert not enviados and bot.banco.produtos() == []
    bot.tratar({"chat": {"id": 7}, "text": "/add esp32-c3 | 25"})
    assert bot.banco.produtos()[0][1:] == ("esp32-c3", 2500)


def test_so_vira_dono_com_o_codigo(tmp_path):
    bot, _ = montar(tmp_path, chat="")
    bot.iniciar_rondas = lambda: None
    bot.tratar({"chat": {"id": 99}, "text": "/start"})
    assert bot.chat == "" and bot.banco.dono() == ""
    bot.tratar({"chat": {"id": 7}, "text": f"/start {bot.codigo}"})
    assert bot.chat == "7"
    assert montar(tmp_path, chat="")[0].chat == "7"  # sobrevive a reinicio


def test_foto_que_nao_baixa_vai_como_link(tmp_path):
    bot, enviados = montar(tmp_path)
    bot.fontes.baixar = lambda url: None
    bot.ronda(bot.banco)
    assert enviados[0][0] == "sendPhoto" and "http://e/f.jpg" in enviados[0][1]


# --- IA ---

def ia_falsa(conteudo, status=200):
    return IA("CHAVE", "m", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(
        status, json={"choices": [{"message": {"content": conteudo}}]}))))


def test_alerta_com_resumo_e_ideias_cabe_na_legenda(tmp_path):
    bot, enviados = montar(tmp_path)
    bot.ia = ia_falsa(json.dumps({"resumo": "palavra " * 90, "ideias": ["Robô <legal> " * 30] * 5}))
    legendas = []
    bot.tg.enviar_foto = lambda chat, foto, html: legendas.append(html)
    bot.ronda(bot.banco)
    assert "Dá pra fazer" in legendas[0] and "&lt;legal&gt;" in legendas[0]
    assert legendas[0].count("•") == 3
    assert len(unescape(re.sub(r"<[^>]+>", "", legendas[0]))) <= 1024


@pytest.mark.parametrize("conteudo,status", [("nao e json", 200), ("[]", 200), ("{}", 402),
                                             ('{"resumo": null, "ideias": []}', 200)])
def test_ia_com_problema_nao_impede_o_alerta(tmp_path, conteudo, status):
    bot, enviados = montar(tmp_path)
    bot.ia = ia_falsa(conteudo, status)
    bot.ronda(bot.banco)
    assert len(enviados) == 1 and "WiFi" in enviados[0][1]


def test_chave_vem_do_env_do_hermes(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    arq = tmp_path / ".env"
    monkeypatch.setenv("DEEPSEEK_ENV_FILE", str(arq))
    arq.write_text('OUTRA=1\nDEEPSEEK_API_KEY="sk-abc"\n')
    assert achar_chave() == "sk-abc"
    arq.write_text("DEEPSEEK_KEY=sk-segredo\n")
    assert achar_chave() == "" and "sk-segredo" not in caplog.text and "DEEPSEEK_KEY" in caplog.text
