"""Generate FAKE visure camerali (PDF) for testing. All companies, people and numbers are invented.

Usage: python scripts/make_fake_visure.py   (requires requirements-dev.txt)
"""
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent.parent / "data" / "fake_visure"

VISURE = {
    # eligible via primary activity
    "visura_fake_idoneo.pdf": {
        "name": "Rapido Consegne Navigli S.r.l. (FITTIZIA)",
        "vat": "IT00000000001",
        "ateco": [("53.20.00", "Altre attività postali e di corriere", "prevalente"),
                  ("49.41.00", "Trasporto di merci su strada", "secondaria")],
    },
    # eligible only via a secondary activity -> eligible with warning
    "visura_fake_secondaria.pdf": {
        "name": "Moto Elettriche Vesuvio S.n.c. (FITTIZIA)",
        "vat": "IT00000000002",
        "ateco": [("47.19.10", "Commercio al dettaglio non specializzato", "prevalente"),
                  ("45.40.11", "Commercio di motocicli e ciclomotori", "secondaria")],
    },
    # not eligible
    "visura_fake_non_idoneo.pdf": {
        "name": "Studio Contabile Adige S.a.s. (FITTIZIA)",
        "vat": "IT00000000003",
        "ateco": [("69.20.01", "Attività degli studi commerciali", "prevalente")],
    },
    # no readable ATECO line -> manual review
    "visura_fake_illeggibile.pdf": {
        "name": "Officina Fantasma S.r.l. (FITTIZIA)",
        "vat": "IT00000000004",
        "ateco": [],
    },
}


def write_visura(path: Path, d: dict) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    y = 800
    def line(txt, size=10, dy=16):
        nonlocal y
        c.setFont("Helvetica", size)
        c.drawString(50, y, txt)
        y -= dy
    line("DOCUMENTO FITTIZIO - SOLO TEST - NON E' UNA VISURA REALE", 12, 24)
    line("VISURA ORDINARIA SOCIETA' DI CAPITALE (FAC-SIMILE)", 11, 22)
    line(f"Denominazione: {d['name']}")
    line(f"Partita IVA: {d['vat']}")
    line("Sede legale: Via dell'Esempio 1, 00000 Città Fittizia (XX)")
    line("Data iscrizione: 12.03.2020    Capitale sociale: 10.000,00 euro", dy=24)
    line("ATTIVITA'", 11, 20)
    if d["ateco"]:
        for code, label, role in d["ateco"]:
            line(f"Codice ATECO 2025: {code} - {label}")
            line(f"   Importanza: {role}", dy=20)
    else:
        line("Attività dichiarata: riparazione veicoli (codice non riportato in questo fac-simile)")
    c.showPage()
    c.save()


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for fname, data in VISURE.items():
        write_visura(OUT / fname, data)
        print("creato", OUT / fname)
