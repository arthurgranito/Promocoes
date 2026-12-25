import sqlite3
import time
from pathlib import Path

DIA = 86400


class Banco:
    def __init__(self, caminho: str):
        if caminho != ":memory:":
            Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(caminho, isolation_level=None)
        self.c.executescript("""
            CREATE TABLE IF NOT EXISTS produtos(
                id INTEGER PRIMARY KEY, busca TEXT UNIQUE NOT NULL, maximo INTEGER);
            CREATE TABLE IF NOT EXISTS precos(
                fonte TEXT, item TEXT, dia INTEGER, preco INTEGER NOT NULL,
                PRIMARY KEY(fonte, item, dia));
            CREATE TABLE IF NOT EXISTS alertas(
                fonte TEXT, item TEXT, preco INTEGER NOT NULL, quando REAL NOT NULL,
                PRIMARY KEY(fonte, item));
            CREATE TABLE IF NOT EXISTS estado(chave TEXT PRIMARY KEY, valor TEXT);
        """)

    def semear(self, produtos: list[dict]):
        """Importa a lista do config uma unica vez, para nao desfazer remocoes."""
        if self.c.execute("SELECT 1 FROM estado WHERE chave='semeado'").fetchone():
            return
        for p in produtos:
            m = p.get("maximo")
            self.adicionar(str(p["busca"]), round(m * 100) if m is not None else None)
        self.c.execute("INSERT INTO estado VALUES('semeado', '1')")

    def dono(self) -> str:
        r = self.c.execute("SELECT valor FROM estado WHERE chave='dono'").fetchone()
        return r[0] if r else ""

    def definir_dono(self, chat: str):
        self.c.execute("INSERT OR REPLACE INTO estado VALUES('dono', ?)", (chat,))

    def produtos(self) -> list[tuple[int, str, int | None]]:
        return self.c.execute("SELECT id, busca, maximo FROM produtos ORDER BY id").fetchall()

    def adicionar(self, busca: str, maximo: int | None):
        self.c.execute(
            "INSERT INTO produtos(busca, maximo) VALUES(?, ?) "
            "ON CONFLICT(busca) DO UPDATE SET maximo=excluded.maximo", (busca, maximo))

    def remover(self, id_: int) -> bool:
        return self.c.execute("DELETE FROM produtos WHERE id=?", (id_,)).rowcount > 0

    def historico(self, fonte: str, item: str, janela_dias: int, agora: float | None = None):
        """Menor preco de cada dia ANTERIOR a hoje, dentro da janela."""
        hoje = int((agora or time.time()) // DIA)
        return [r[0] for r in self.c.execute(
            "SELECT preco FROM precos WHERE fonte=? AND item=? AND dia>=? AND dia<?",
            (fonte, item, hoje - janela_dias, hoje))]

    def registrar(self, fonte: str, item: str, preco: int, agora: float | None = None):
        dia = int((agora or time.time()) // DIA)
        self.c.execute(
            "INSERT INTO precos VALUES(?,?,?,?) ON CONFLICT(fonte, item, dia) "
            "DO UPDATE SET preco=min(preco, excluded.preco)", (fonte, item, dia, preco))

    def ultimo_alerta(self, fonte: str, item: str):
        return self.c.execute("SELECT preco, quando FROM alertas WHERE fonte=? AND item=?",
                              (fonte, item)).fetchone()

    def marcar_alerta(self, fonte: str, item: str, preco: int, agora: float | None = None):
        self.c.execute("INSERT OR REPLACE INTO alertas VALUES(?,?,?,?)",
                       (fonte, item, preco, agora or time.time()))
