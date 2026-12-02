"""Mandatory checklist steps (config-driven) and Lark group-creation request.

Nothing here uses AI: mandatory steps and the Lark request are deterministic, so they
can't be forgotten or rephrased away by the model.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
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
    block = "#### Step obbligatori aggiunti dal sistema (non presenti nell'output AI)\n" + "\n".join(
        f"- [ ] [{s['id']}] {s['testo']} — {s['responsabile']} — {s['scadenza']}" for s in missing) + "\n\n"
    # keep them inside the checklist, i.e. before the EMAIL section when there is one
    idx = ai_text.find("### EMAIL")
    text = ai_text[:idx] + block + ai_text[idx:] if idx >= 0 else ai_text + "\n\n" + block
    return text, [s["id"] for s in missing]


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


# ---------- links, guides and contacts (config-driven) ----------

RESOURCES_TOKEN = "[[LINK_E_CONTATTI]]"
URL_RE = re.compile(r"https?://[^\s)>\]]+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _applies(item: dict, dealer_type: str, ecobonus: bool) -> bool:
    tipi = item.get("tipi", ["all"])
    cond_ok = {"always": True, "ecobonus": ecobonus}.get(item.get("condizione", "always"), False)
    return cond_ok and ("all" in tipi or dealer_type in tipi)


def select_resources(cfg_path: Path, card: dict) -> dict:
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    dtype = card["anagrafica"]["tipo_dealer"]
    eco = card["precheck_ateco"]["accesso_ecobonus"]
    return {"tools": [t for t in cfg["tools"] if _applies(t, dtype, eco)],
            "contacts": [c for c in cfg["contacts"] if _applies(c, dtype, eco)]}


def render_resources(res: dict, sales_niu: str) -> str:
    lines = ["**Link utili e guide**"]
    lines += [f"- {t['nome']}: {t['url']} (guida: {t['guida']})" for t in res["tools"]]
    lines += ["", "**Contatti utili**", f"- Il suo referente commerciale NIU: {sales_niu}"]
    lines += [f"- {c['ruolo']}: {c['email']} · {c['telefono']}" for c in res["contacts"]]
    return "\n".join(lines)


def insert_resources(ai_text: str, block: str) -> tuple[str, bool]:
    """Replace the token the AI was told to place before the signature; append if missing.
    Returns (text, token_found)."""
    if RESOURCES_TOKEN in ai_text:
        return ai_text.replace(RESOURCES_TOKEN, "\n" + block + "\n", 1).replace(RESOURCES_TOKEN, ""), True
    return ai_text + "\n\n" + block, False


def unknown_urls(ai_text: str, res: dict, extra_allowed: set[str] = frozenset()) -> list[str]:
    """URLs/emails the AI wrote on its own (not from config): to be flagged, never trusted."""
    allowed = ({t["url"] for t in res["tools"]} | {t["guida"] for t in res["tools"]}
               | {c["email"] for c in res["contacts"]} | set(extra_allowed))
    found = {u.rstrip(".,;") for u in URL_RE.findall(ai_text)}
    found |= {e.rstrip(".") for e in EMAIL_RE.findall(URL_RE.sub(" ", ai_text))}
    return sorted(found - allowed)


# ---------- relative deadlines (G = contract signature) -> real dates ----------

REL_DATE_RE = re.compile(r"(?<![\w\[/-])G([+-]\d{1,3})?(?![\w/])")


def resolve_relative_dates(ai_text: str, signature_date: str | None) -> str:
    """Date arithmetic is done by code, not by the model.
    Checklist: 'G+5' -> 'G+5 (20/12/2026)' (keeps the relative reference for ops).
    Email:     'G+5' -> '20/12/2026' (the dealer only sees real dates)."""
    if not signature_date:
        return ai_text
    base = date.fromisoformat(signature_date)

    def to_date(m: re.Match) -> str:
        offset = int(m.group(1) or 0)
        d = base + timedelta(days=offset)
        if offset:  # G itself is the agreed signature date: never moved
            d = shift_to_working_day(d, forward=offset > 0)
        return d.strftime("%d/%m/%Y")

    idx = ai_text.find("### EMAIL")
    checklist, email = (ai_text[:idx], ai_text[idx:]) if idx >= 0 else (ai_text, "")
    checklist = REL_DATE_RE.sub(lambda m: f"{m.group(0)} ({to_date(m)})", checklist)
    email = REL_DATE_RE.sub(to_date, email)
    return checklist + email


# ---------- Italian working days ----------

FIXED_HOLIDAYS = {(1, 1), (6, 1), (25, 4), (1, 5), (2, 6), (15, 8), (1, 11), (8, 12), (25, 12), (26, 12)}


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def is_working_day(d: date) -> bool:
    if d.weekday() >= 5 or (d.day, d.month) in FIXED_HOLIDAYS:
        return False
    return d != easter_sunday(d.year) + timedelta(days=1)  # Pasquetta


def shift_to_working_day(d: date, forward: bool = True) -> date:
    step = timedelta(days=1 if forward else -1)
    while not is_working_day(d):
        d += step
    return d
