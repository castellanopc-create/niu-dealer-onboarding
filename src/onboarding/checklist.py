"""Mandatory checklist steps (config-driven) and Lark group-creation request.

Nothing here uses AI: mandatory steps and the Lark request are deterministic, so they
can't be forgotten or rephrased away by the model.
"""
from __future__ import annotations

import re
from email.message import EmailMessage
from pathlib import Path

import yaml

LEGAL_SUFFIX_RE = re.compile(r"\s*(\(.*?\)|s\.?r\.?l\.?s?|s\.?n\.?c\.?|s\.?a\.?s\.?|s\.?p\.?a\.?)\s*$", re.I)


# ---------- mandatory steps ----------

def applicable_steps(cfg_path: Path, card: dict) -> list[dict]:
    steps = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))["steps"]
    ecobonus = card["precheck_ateco"]["accesso_ecobonus"]
    credit = (card.get("abs") or {}).get("credito") or {}
    credit_ok = credit.get("esito") in {"POSITIVO", "POSITIVO CON LIMITI"} and not credit.get("da_verificare")
    cond = {"always": True, "ecobonus": ecobonus, "credit_ok": credit_ok}
    return [s for s in steps if cond.get(s.get("condizione", "always"), False)]


def steps_for_prompt(steps: list[dict]) -> str:
    return "\n".join(f"- [{s['id']}] ({s['fase']}) {s['testo']} — {s['responsabile']} — {s['scadenza']}"
                     for s in steps)


def enforce_mandatory(ai_text: str, steps: list[dict]) -> tuple[str, list[str]]:
    """Return text with any missing mandatory step appended, plus the list of IDs that were missing."""
    missing = [s for s in steps if f"[{s['id']}]" not in ai_text]
    if not missing:
        return ai_text, []
    block = "\n\n#### Step obbligatori aggiunti dal sistema (non presenti nell'output AI)\n" + "\n".join(
        f"- [ ] [{s['id']}] {s['testo']} — {s['responsabile']} — {s['scadenza']}" for s in missing)
    return ai_text + block, [s["id"] for s in missing]


# ---------- Lark group request ----------

def short_name(ragione_sociale: str) -> str:
    name = ragione_sociale
    while (new := LEGAL_SUFFIX_RE.sub("", name)) != name:
        name = new
    return name.strip()


def group_name(dealer: dict, cfg: dict) -> str:
    citta = re.sub(r"\s*\(.*?\)", "", dealer.get("citta", "")).strip() or "n/d"
    return cfg["group_name_pattern"].format(ragione_sociale_breve=short_name(dealer["ragione_sociale"]), citta=citta)


def build_lark_request(dealer: dict, cfg: dict, sender: dict) -> EmailMessage:
    ref = dealer["referente"]
    name = group_name(dealer, cfg)
    vat_id = re.sub(r"[^A-Z0-9]", "", dealer["partita_iva"].upper())
    msg = EmailMessage()
    msg["From"] = f"{sender['name']} <{sender['email']}>"
    msg["To"] = cfg["request_to"]
    msg["Subject"] = f"[{cfg['subject_prefix']}-{vat_id}] Creazione gruppo Lark – {name}"
    members = [f"{dealer['sales_niu']} (NIU sales, owner)", *cfg["internal_members"],
               f"{ref.get('nome', '')} {ref.get('cognome', '')} <{ref.get('email', '[da completare]')}> (dealer, contatto ESTERNO)"]
    # Only what is needed to create the group: no credit data, no ATECO details.
    msg.set_content(
        "Ciao,\n\nper l'onboarding di un nuovo dealer chiediamo la creazione del seguente gruppo Lark:\n\n"
        f"  Nome gruppo:  {name}\n"
        f"  Tipo:         {cfg['group_type']}\n"
        f"  Owner:        {dealer['sales_niu']}\n"
        "  Membri:\n" + "\n".join(f"    - {m}" for m in members) + "\n\n"
        f"Data prevista firma contratto: {dealer.get('data_firma_contratto', '[da completare]')}\n"
        "Il referente del dealer va registrato come contatto esterno (non utente del tenant).\n\n"
        "Grazie,\nNIU Italia – Dealer Onboarding\n\n[MESSAGGIO DI TEST – DATI FITTIZI]\n"
    )
    return msg
