import httpx


class TelegramErro(Exception):
    pass


class Telegram:
    def __init__(self, token: str, cliente: httpx.Client | None = None):
        self._base = f"https://api.telegram.org/bot{token}/"
        self.http = cliente or httpx.Client(timeout=40)

    def _chamar(self, metodo: str, _arquivos: dict | None = None, **dados):
        # As excecoes do httpx carregam a URL, que contem o token: nao propagar.
        try:
            corpo = {"data": dados, "files": _arquivos} if _arquivos else {"json": dados}
            r = self.http.post(self._base + metodo, **corpo)
            corpo = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise TelegramErro(f"{metodo}: {type(e).__name__}") from None
        if not corpo.get("ok"):
            raise TelegramErro(f"{metodo}: {corpo.get('description')}")
        return corpo["result"]

    def enviar(self, chat: str | int, html: str):
        self._chamar("sendMessage", chat_id=chat, text=html, parse_mode="HTML",
                     link_preview_options={"is_disabled": True})

    def enviar_foto(self, chat: str | int, foto: bytes | str, html: str):
        """foto: o arquivo, ou uma URL para o proprio Telegram baixar."""
        dados = dict(chat_id=chat, caption=html, parse_mode="HTML")
        if isinstance(foto, bytes):
            self._chamar("sendPhoto", {"photo": ("foto.jpg", foto)}, **dados)
        else:
            self._chamar("sendPhoto", photo=foto, **dados)

    def atualizacoes(self, offset: int, espera: int) -> list[dict]:
        return self._chamar("getUpdates", offset=offset, timeout=espera,
                            allowed_updates=["message"])
