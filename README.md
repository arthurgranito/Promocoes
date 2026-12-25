# Promobot

Vigia preços de componentes de robótica e avisa no Telegram quando algo cai de verdade.

A cada 10 minutos ele lê as categorias de robótica de 9 lojas e manda sozinho o que achar
de bom, com foto, descrição, preço e link. Até 5 alertas por ronda, os maiores descontos primeiro.

É bom quando o preço cai 15% abaixo da mediana do histórico que o bot guarda. Nos primeiros
5 dias, sem histórico, vale o desconto de 25% ou mais anunciado pela loja.

Com `DEEPSEEK_API_KEY`, cada alerta traz também um resumo do que o item faz e ideias de
projeto. O deploy da Hostinger lê essa chave do `.env` do projeto Hermes, na mesma VPS.

## Subir na VPS

Precisa de Docker com o plugin compose.

1. No Telegram, fale com o @BotFather, mande `/newbot` e copie o token.
2. Na VPS, dentro da pasta do projeto: `cp .env.example .env` e preencha `TELEGRAM_TOKEN`.
3. `docker compose up -d --build`
4. `docker compose logs` mostra um código. Mande `/start CODIGO` pro bot e pronto.

No Docker Manager da Hostinger, use `deploy/hostinger.yml`: ele baixa o código do GitHub na
versão indicada em `VERSAO`, sem precisar de build. O token vai nas variáveis do projeto.

Regras ficam em `config.yaml`. Pelo Telegram dá para pedir aviso por preço máximo (`/add esp32-c3 | 25`).

## Lojas

Eletrogate, RoboCore, MakerHero, UsinaInfo, Saravati, Casa da Robótica, Baú da Eletrônica,
Hu Infinito e SmartKits. As categorias ficam em `config.yaml`.

- **Mercado Livre**: desligado. Usa a API oficial: crie um app em developers.mercadolivre.com.br,
  preencha `ML_CLIENT_ID` e `ML_CLIENT_SECRET` no `.env` e descomente a linha no `config.yaml`.
  Ainda não foi testado com credencial real.
- **Amazon, Pelando e Promobit**: fora, porque recusam robôs identificados.

Casa da Robótica, Baú e SmartKits quase não mostram preço "de/por" nas listagens, então
os alertas delas dependem do histórico. Preços não incluem frete.

## Testes

`pip install -r requirements.txt pytest && python -m pytest`
