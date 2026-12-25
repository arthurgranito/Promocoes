import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Oferta:
    fonte: str
    id: str
    titulo: str
    preco: int  # centavos
    url: str
    preco_de: int | None = None  # preco "de" anunciado pela loja, centavos


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", sem_acento.lower()))


def relevante(titulo: str, busca: str, ignorar: list[str]) -> bool:
    """Todas as palavras da busca no titulo, e nenhuma ignorada."""
    t = normalizar(titulo)
    palavras = set(t.split())
    if any(f" {normalizar(i)} " in f" {t} " for i in ignorar if normalizar(i)):
        return False
    junto = t.replace(" ", "")
    # Palavras longas aceitam grafia colada ou separada ("MPU-6050", "ESP32S3").
    return all(p in palavras or (len(p) >= 4 and p in junto) for p in normalizar(busca).split())


def centavos(texto: str) -> int | None:
    """Le o primeiro preco em formato brasileiro: 'R$ 1.234,56' -> 123456."""
    m = re.search(r"\d{1,3}(?:\.\d{3})+(?:,\d{2})?|\d+(?:,\d{2})?", texto)
    if not m:
        return None
    inteiro, _, dec = m.group().partition(",")
    return int(inteiro.replace(".", "")) * 100 + int(dec or 0)


def reais(c: int) -> str:
    return "R$ " + f"{c / 100:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
