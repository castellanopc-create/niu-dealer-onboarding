"""Simulate a reply from ABS to a request in output/outbox/ (FAKE data, no real email).

  python scripts/make_fake_abs_reply.py --request output/outbox/NIU-ABS-REQ-XXXX.eml --scenario positivo
Scenarios: positivo | limiti | negativo | testo_libero
"""
import argparse
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate
from pathlib import Path

BODIES = {
    "positivo": "ESITO: POSITIVO\nFIDO_MAX_EUR: 60.000\nRATING: A\nPROTESTI_PREGIUDIZIEVOLI: NO\nNOTE: Pagamenti regolari ultimi 24 mesi (FITTIZIO)",
    "limiti": "ESITO: POSITIVO CON LIMITI\nFIDO_MAX_EUR: 15000\nRATING: C\nPROTESTI_PREGIUDIZIEVOLI: NO\nNOTE: Ritardi medi 45gg (FITTIZIO)",
    "negativo": "ESITO: NEGATIVO\nFIDO_MAX_EUR: 0\nRATING: D\nPROTESTI_PREGIUDIZIEVOLI: SI\nNOTE: Pregiudizievole in corso (FITTIZIO)",
    "testo_libero": ("Buongiorno, abbiamo verificato l'azienda: la situazione è buona, possiamo concedere "
                     "un fido fino a 40.000 euro, nessun protesto registrato. Cordiali saluti (FITTIZIO)"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True, type=Path)
    ap.add_argument("--scenario", choices=BODIES, default="positivo")
    ap.add_argument("--out-dir", type=Path, default=Path("data/fake_abs_replies"))
    a = ap.parse_args()
    req = BytesParser(policy=policy.default).parsebytes(a.request.read_bytes())
    reply = EmailMessage()
    reply["From"] = req["To"].split(",")[0].strip()
    reply["To"] = req["From"]
    reply["Subject"] = "R: " + req["Subject"]
    reply["Date"] = formatdate(localtime=True)
    quoted = "\n".join("> " + l for l in req.get_body(("plain",)).get_content().splitlines())
    reply.set_content(BODIES[a.scenario] + "\n\n" + quoted)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    out = a.out_dir / f"reply_{a.scenario}_{a.request.stem}.eml"
    out.write_bytes(bytes(reply))
    print(out)


if __name__ == "__main__":
    main()
