"""NIU dealer onboarding tool.

Flusso (ogni comando è idempotente e aggiorna la scheda dealer in output/schede/<PIVA>.json):

  start       precheck ATECO sulla visura + crea scheda dealer + richiesta creditizia ad ABS
  abs-ingest  legge la risposta ABS (.eml), la collega alla scheda e compila la parte credito
  onboard     genera checklist + email di benvenuto via AI usando la scheda già compilata
  precheck    solo precheck ATECO (risposta rapida per il sales)
  scheda      mostra la scheda dealer

Esempio:
  python -m onboarding.main start --dealer data/fake_dealers/rapido_consegne.json \
                                  --visura data/fake_visure/visura_fake_idoneo.pdf
  python -m onboarding.main abs-ingest --reply data/fake_abs_replies/<file>.eml
  python -m onboarding.main onboard --dealer data/fake_dealers/rapido_consegne.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from string import Template

import yaml

from onboarding import abs_credit as abs_
from onboarding import checklist as ck
from onboarding.precheck import Status, run_precheck

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "claude-sonnet-5-5"
OUT = ROOT / "output"
CARDS = OUT / "schede"

ECOBONUS_INSTRUCTIONS = {
    Status.ELIGIBLE.value: (
        "Istruzione Ecobonus: il dealer È idoneo Business Scooter. Cita l'attivazione della piattaforma "
        "Ecobonus nell'email come prossimo passo."
    ),
    Status.NOT_ELIGIBLE.value: (
        "Istruzione Ecobonus: il dealer NON è idoneo Business Scooter. NON includere l'accesso alla "
        "piattaforma Ecobonus e NON menzionarlo nell'email."
    ),
    Status.MANUAL_REVIEW.value: (
        "Istruzione Ecobonus: idoneità DA VERIFICARE. Aggiungi come primo step della fase 1 "
        "'Verifica manuale codice ATECO (NIU sales)'. NON promettere l'accesso Ecobonus nell'email."
    ),
}

CREDIT_INSTRUCTIONS = {
    "POSITIVO": "Istruzione credito: esito positivo. Nella fase 1 includi 'Configurazione condizioni di "
                "pagamento standard entro il fido approvato (NIU ops)'.",
    "POSITIVO CON LIMITI": "Istruzione credito: esito positivo con limiti. Nella fase 1 includi 'Approvazione "
                           "condizioni di pagamento ridotte da parte del credit manager NIU' PRIMA dell'apertura "
                           "dell'account ordini.",
    None: "Istruzione credito: verifica ABS non completata. Il primo step della fase 1 deve essere "
          "'Completare verifica creditizia ABS (NIU sales)'; nessun ordine prima del completamento.",
}
CREDIT_CONFIDENTIAL = ("I dati creditizi sono INTERNI: non menzionare mai al dealer esito, fido, rating o "
                       "protesti, né nell'email né in step assegnati al dealer.")


# ---------------- helpers ----------------

def load_dealer(path: Path) -> dict:
    if not path.exists():
        sys.exit(f"Errore: file non trovato: {path}")
    dealer = json.loads(path.read_text(encoding="utf-8"))
    missing = [k for k in ("ragione_sociale", "partita_iva", "tipo_dealer", "referente", "sales_niu") if k not in dealer]
    if missing:
        sys.exit(f"Errore: campi mancanti nel file dealer: {', '.join(missing)}")
    return dealer


def load_card(vat: str) -> tuple[Path, dict]:
    path = abs_.card_path(CARDS, vat)
    if not path.exists():
        sys.exit(f"Errore: nessuna scheda per {vat}. Esegui prima il comando 'start'.")
    return path, json.loads(path.read_text(encoding="utf-8"))


def update_onboarding_state(card: dict) -> None:
    credit = (card.get("abs") or {}).get("credito")
    if not credit:
        card["stato_onboarding"] = "IN ATTESA RISPOSTA ABS"
    elif credit.get("esito") == "NEGATIVO":
        card["stato_onboarding"] = "BLOCCATA – CREDITO NEGATIVO"
    elif credit.get("da_verificare"):
        card["stato_onboarding"] = "DA VERIFICARE – dati ABS incompleti o estratti da AI"
    else:
        card["stato_onboarding"] = "PRONTA PER ONBOARDING"


def call_ai(prompt: str, max_tokens: int | None = None) -> str:
    max_tokens = max_tokens or int(os.environ.get("ANTHROPIC_MAX_TOKENS", "8000"))
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        sys.exit("Errore: ANTHROPIC_API_KEY non impostata. Copia .env.example in .env e passala al container "
                 "(docker run --env-file .env ...). La chiave non va mai scritta nel codice.")
    import anthropic  # lazy import: precheck/dry-run work offline

    client = anthropic.Anthropic(api_key=api_key)
    try:
        msg = client.messages.create(
            model=os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL),
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AuthenticationError:
        sys.exit("Errore: chiave API non valida (401). Controlla ANTHROPIC_API_KEY.")
    except anthropic.APIError as e:  # never echo request headers / key
        sys.exit(f"Errore API Anthropic: {type(e).__name__}: {getattr(e, 'message', str(e))}")
    if msg.stop_reason == "max_tokens":
        # Never save a half-written email: fail loudly instead.
        sys.exit(f"Errore: risposta AI troncata al limite di {max_tokens} token. Nessun file salvato. "
                 "Aumenta ANTHROPIC_MAX_TOKENS in .env e rilancia.")
    return "".join(block.text for block in msg.content if block.type == "text")


def build_prompt(card: dict, template_path: Path, types_path: Path, mandatory: list[dict]) -> str:
    dealer = card["anagrafica"]
    types = yaml.safe_load(types_path.read_text(encoding="utf-8"))
    dtype = types.get(dealer["tipo_dealer"])
    if not dtype:
        sys.exit(f"Errore: tipo_dealer '{dealer['tipo_dealer']}' non presente in {types_path}. "
                 f"Disponibili: {', '.join(types)}")
    credit = (card.get("abs") or {}).get("credito")
    credit_md = abs_.credit_from_dict(credit).summary_markdown() if credit else "Verifica ABS non ancora ricevuta."
    esito = credit.get("esito") if credit and not credit.get("da_verificare") else None
    raw = template_path.read_text(encoding="utf-8")
    raw = re.sub(r"<!--.*?-->\s*", "", raw, flags=re.DOTALL)  # strip maintainer comments
    return Template(raw).substitute(
        dealer_type_name=dtype["name"],
        dealer_type_focus="\n".join(f"- {f}" for f in dtype["focus"]),
        training_modules="\n".join(f"- {t}" for t in dtype["training"]),
        dealer_json=json.dumps(dealer, ensure_ascii=False, indent=2),
        precheck_summary=card["precheck_ateco"]["riepilogo_md"],
        ecobonus_instruction=ECOBONUS_INSTRUCTIONS[card["precheck_ateco"]["esito"]],
        credit_summary=credit_md,
        credit_instruction=CREDIT_INSTRUCTIONS.get(esito, CREDIT_INSTRUCTIONS[None]) + "\n" + CREDIT_CONFIDENTIAL,
        mandatory_steps=ck.steps_for_prompt(mandatory),
    )


def confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print("Nessun terminale interattivo: usa --yes per confermare esplicitamente.")
        return False
    return input(f"{question} [s/N] ").strip().lower() in {"s", "si", "sì", "y", "yes"}


# ---------------- commands ----------------

def cmd_precheck(a) -> int:
    dealer = load_dealer(a.dealer) if a.dealer else None
    r = run_precheck(a.visura, a.whitelist, expected_vat=dealer["partita_iva"] if dealer else None)
    print(r.summary_markdown())
    return {Status.ELIGIBLE: 0, Status.NOT_ELIGIBLE: 2, Status.MANUAL_REVIEW: 3}[r.status]


def cmd_start(a) -> int:
    dealer = {k: v for k, v in load_dealer(a.dealer).items() if not k.startswith("_")}
    if not a.visura.exists():
        sys.exit(f"Errore: file non trovato: {a.visura}")

    # 1) precheck ATECO
    r = run_precheck(a.visura, a.whitelist, expected_vat=dealer["partita_iva"])
    print("=== 1 · PRECHECK ATECO ===\n" + r.summary_markdown() + "\n")

    path = abs_.card_path(CARDS, dealer["partita_iva"])
    card = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"_note": "DATI FITTIZI - SOLO TEST"}
    card["anagrafica"] = dealer
    card["visura"] = {
        "file": a.visura.name,
        "denominazione": r.company_name,
        "partita_iva": r.vat_number,
        "codici_ateco": [{"codice": c.code, "importanza": c.role} for c in r.codes_found],
    }
    card["precheck_ateco"] = {
        "esito": r.status.value,
        "accesso_ecobonus": r.ecobonus_access,
        "note": r.reasons,
        "whitelist": r.whitelist_version,
        "riepilogo_md": r.summary_markdown(),
    }

    # 2) richiesta ABS (una sola richiesta aperta per dealer, salvo --resend)
    abs_state = card.get("abs") or {}
    if abs_state.get("request_id") and not a.resend:
        print(f"=== 2 · ABS: richiesta già inviata ({abs_state['request_id']}, stato {abs_state.get('stato')}). "
              "Usa --resend per inviarne una nuova. ===")
    else:
        contacts = abs_.load_contacts(a.abs_contacts)
        rid = abs_.request_id_for(dealer["partita_iva"])
        msg = abs_.build_request(dealer, contacts, rid)
        mode = os.environ.get("EMAIL_MODE", "outbox")
        print("=== 2 · RICHIESTA SITUAZIONE CREDITIZIA AD ABS ===")
        print(f"Modalità: {mode}\nA: {msg['To']}\nCc: {msg.get('Cc', '-')}\nOggetto: {msg['Subject']}")
        print("Dati condivisi: ragione sociale, partita IVA, località\n")
        if mode == "smtp" and not confirm("Inviare DAVVERO questa email ad ABS?", a.yes):
            print("Invio annullato. Scheda salvata senza richiesta ABS.")
            abs_state = {}
        else:
            esito_invio = abs_.send(msg, OUT / "outbox", mode)
            print(esito_invio)
            abs_state = {"request_id": rid, "stato": "RICHIESTA INVIATA",
                         "inviata_il": datetime.now().isoformat(timespec="seconds"),
                         "esito_invio": esito_invio, "credito": None}
    card["abs"] = abs_state
    update_onboarding_state(card)
    abs_.save_card(path, card)
    print(f"\n=== 3 · SCHEDA DEALER ===\n{path}\nStato: {card['stato_onboarding']}")
    return 0


def cmd_abs_ingest(a) -> int:
    contacts = abs_.load_contacts(a.abs_contacts)
    ai = None if a.no_ai else (lambda p: call_ai(p, max_tokens=1000)) if os.environ.get("ANTHROPIC_API_KEY") else None
    info = abs_.parse_reply(a.reply, contacts["subject_prefix"], ai_call=ai)
    card_file = abs_.find_card_by_request(CARDS, info.request_id)
    if not card_file:
        sys.exit(f"Errore: nessuna scheda con richiesta {info.request_id}. Risposta non collegata (nessuna modifica).")
    card = json.loads(card_file.read_text(encoding="utf-8"))

    # Il testo della risposta cita una P.IVA diversa? -> segnala, non fidarsi
    _, text, _ = abs_.read_eml(a.reply)
    vats = {re.sub(r"\D", "", v) for v in re.findall(r"\b(?:IT)?\s?\d{11}\b", text)}
    own = re.sub(r"\D", "", card["anagrafica"]["partita_iva"])
    if vats and own not in vats:
        info.da_verificare.append("P.IVA citata nella risposta diversa da quella del dealer")

    if info.esito is None and ai is None:
        info.da_verificare.append("risposta non nel formato concordato e AI non disponibile")
    card["abs"].update(stato="RISPOSTA RICEVUTA", credito=abs_.credit_to_dict(info))
    update_onboarding_state(card)
    abs_.save_card(card_file, card)
    print(info.summary_markdown())
    print(f"\nScheda aggiornata: {card_file}\nStato: {card['stato_onboarding']}")
    return 0


def cmd_onboard(a) -> int:
    dealer = load_dealer(a.dealer)
    path, card = load_card(dealer["partita_iva"])
    print(f"Scheda: {path}\nStato: {card['stato_onboarding']}\n")
    if card["stato_onboarding"].startswith("BLOCCATA") and not a.override_reason:
        print("Onboarding BLOCCATO: esito creditizio ABS negativo. Serve approvazione della direzione "
              "commerciale; per procedere comunque: --override-reason \"<chi ha approvato e perché>\".")
        return 4
    if a.override_reason:
        card.setdefault("override", []).append({"motivo": a.override_reason,
                                                "il": datetime.now().isoformat(timespec="seconds")})
        abs_.save_card(path, card)

    mandatory = ck.applicable_steps(a.mandatory_steps, card)
    prompt = build_prompt(card, a.template, a.dealer_types, mandatory)

    # Richiesta gruppo Lark (deterministica, una sola volta per dealer)
    lark_cfg = yaml.safe_load(a.lark_config.read_text(encoding="utf-8"))
    if (card.get("lark") or {}).get("stato") != "RICHIESTA INVIATA":
        lmsg = ck.build_lark_request(dealer, lark_cfg, abs_.load_contacts(a.abs_contacts)["sender"])
        print(f"Richiesta gruppo Lark → {lmsg['To']}\nOggetto: {lmsg['Subject']}")
        if a.dry_run:
            print("(dry-run: richiesta Lark non salvata)\n")
        elif os.environ.get("EMAIL_MODE", "outbox") == "smtp" and not confirm("Inviare DAVVERO la richiesta Lark?", a.yes):
            print("Richiesta Lark annullata.\n")
        else:
            esito = abs_.send(lmsg, OUT / "outbox")
            print(esito + "\n")
            card["lark"] = {"stato": "RICHIESTA INVIATA", "gruppo": ck.group_name(dealer, lark_cfg),
                            "tipo": lark_cfg["group_type"], "esito_invio": esito,
                            "inviata_il": datetime.now().isoformat(timespec="seconds")}
            abs_.save_card(path, card)
    else:
        print(f"Gruppo Lark già richiesto: {card['lark']['gruppo']}\n")

    if a.dry_run:
        print("=== PROMPT (dry-run, nessuna chiamata API) ===\n" + prompt)
        return 0

    print("Generazione checklist ed email via API...")
    raw_ai = call_ai(prompt)
    resources = ck.select_resources(a.resources, card)
    stray_urls = ck.unknown_urls(raw_ai, resources, {dealer["referente"].get("email", "")})   # checked BEFORE inserting the official links
    ai_text, added = ck.enforce_mandatory(raw_ai, mandatory)
    if added:
        print(f"Attenzione: l'AI ha omesso gli step obbligatori {', '.join(added)} → aggiunti dal sistema.")
    ai_text = ck.resolve_relative_dates(ai_text, dealer.get("data_firma_contratto"))
    ai_text, token_ok = ck.insert_resources(ai_text, ck.render_resources(resources, dealer["sales_niu"]))
    if not token_ok:
        print("Attenzione: segnaposto link/contatti non trovato nell'email → blocco aggiunto in fondo.")
    if stray_urls:
        print(f"ATTENZIONE: l'AI ha scritto link/email non presenti in config: {', '.join(stray_urls)} → da rimuovere.")
        ai_text += ("\n\n> ⚠️ Link/email scritti dall'AI e NON presenti in config/resources.yaml (rimuovere prima "
                    "dell'invio): " + ", ".join(stray_urls))
    OUT.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", dealer["ragione_sociale"].lower()).strip("_")[:50]
    out = OUT / f"{date.today().isoformat()}_{slug}.md"
    credit = card["abs"].get("credito")
    out.write_text(
        f"# Onboarding · {dealer['ragione_sociale']}\n\n> DATI FITTIZI - SOLO TEST · Stato scheda: "
        f"{card['stato_onboarding']}\n\n"
        f"## Precheck ATECO (deterministico)\n\n{card['precheck_ateco']['riepilogo_md']}\n\n"
        f"## Situazione creditizia ABS (USO INTERNO)\n\n"
        f"{abs_.credit_from_dict(credit).summary_markdown() if credit else 'In attesa di risposta ABS.'}\n\n"
        f"## Output AI\n\n{ai_text}\n",
        encoding="utf-8",
    )
    card["step_obbligatori"] = {"previsti": [m["id"] for m in mandatory], "aggiunti_dal_sistema": added}
    card["risorse_inviate"] = {"tool": [t["nome"] for t in resources["tools"]],
                               "contatti": [c["ruolo"] for c in resources["contacts"]],
                               "link_non_autorizzati_ai": stray_urls}
    card["stato_onboarding"] = "ONBOARDING GENERATO"
    card["output"] = f"output/{out.name}"
    abs_.save_card(path, card)
    print(f"Fatto: {out}")
    return 0


def cmd_scheda(a) -> int:
    path, card = load_card(a.piva)
    print(json.dumps({k: v for k, v in card.items() if k != "precheck_ateco"} |
                     {"precheck_ateco": {k: v for k, v in card["precheck_ateco"].items() if k != "riepilogo_md"}},
                     ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="NIU dealer onboarding")
    p.add_argument("--whitelist", type=Path, default=ROOT / "config" / "ateco_whitelist.yaml")
    p.add_argument("--abs-contacts", type=Path, default=ROOT / "config" / "abs_contacts.yaml")
    p.add_argument("--template", type=Path, default=ROOT / "prompts" / "onboarding_prompt.md")
    p.add_argument("--dealer-types", type=Path, default=ROOT / "prompts" / "dealer_types.yaml")
    p.add_argument("--mandatory-steps", type=Path, default=ROOT / "config" / "checklist_mandatory.yaml")
    p.add_argument("--lark-config", type=Path, default=ROOT / "config" / "lark.yaml")
    p.add_argument("--resources", type=Path, default=ROOT / "config" / "resources.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("precheck", help="solo precheck ATECO")
    s.add_argument("--visura", required=True, type=Path)
    s.add_argument("--dealer", type=Path)
    s.set_defaults(func=cmd_precheck)

    s = sub.add_parser("start", help="precheck + scheda + richiesta ABS")
    s.add_argument("--dealer", required=True, type=Path)
    s.add_argument("--visura", required=True, type=Path)
    s.add_argument("--resend", action="store_true", help="invia una nuova richiesta ABS")
    s.add_argument("--yes", action="store_true", help="conferma invio SMTP senza prompt")
    s.set_defaults(func=cmd_start)

    s = sub.add_parser("abs-ingest", help="importa la risposta ABS (.eml) nella scheda")
    s.add_argument("--reply", required=True, type=Path)
    s.add_argument("--no-ai", action="store_true", help="non usare l'AI come fallback di estrazione")
    s.set_defaults(func=cmd_abs_ingest)

    s = sub.add_parser("onboard", help="genera checklist + email dalla scheda")
    s.add_argument("--dealer", required=True, type=Path)
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--override-reason", help="procedi nonostante credito negativo (tracciato in scheda)")
    s.add_argument("--yes", action="store_true", help="conferma invio SMTP senza prompt")
    s.set_defaults(func=cmd_onboard)

    s = sub.add_parser("scheda", help="mostra la scheda dealer")
    s.add_argument("--piva", required=True)
    s.set_defaults(func=cmd_scheda)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    raise SystemExit(main())
