# Promobot

Vigia preços de componentes de robótica e avisa no Telegram quando algo cai de verdade.

O bot guarda o preço de cada produto por dia e compara com a mediana desse histórico.
Nos primeiros 5 dias ainda não há histórico, então ele só avisa pelo limite que você
definiu ou por um desconto alto anunciado pela loja.

## Subir na VPS

Precisa de Docker com o plugin compose.

1. No Telegram, fale com o @BotFather, mande `/newbot` e copie o token.
2. Na VPS, dentro da pasta do projeto: `cp .env.example .env` e preencha `TELEGRAM_TOKEN`.
3. `docker compose up -d --build`
4. `docker compose logs` mostra um código. Mande `/start CODIGO` pro bot e pronto.

No Docker Manager da Hostinger, use `deploy/hostinger.yml`: ele baixa o código do GitHub na
versão indicada em `VERSAO`, sem precisar de build. O token vai nas variáveis do projeto.

Regras e lojas ficam em `config.yaml`; a lista de produtos você muda pelo Telegram (`/start` mostra os comandos).

## Lojas

- **Eletrogate**: lê as categorias listadas em `config.yaml`, uma vez por ronda.
- **Mercado Livre**: desligado. Usa a API oficial: crie um app em developers.mercadolivre.com.br,
  preencha `ML_CLIENT_ID` e `ML_CLIENT_SECRET` no `.env` e adicione `mercadolivre` em `fontes`.
  Ainda não foi testado com credencial real.
- **Amazon**: fora, porque recusa robôs identificados. O caminho é a API oficial de afiliados.

Preços não incluem frete.

## Testes

`pip install -r requirements.txt pytest && python -m pytest`
