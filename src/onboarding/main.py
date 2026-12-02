"""NIU dealer onboarding tool.

Step 0  ATECO precheck on the visura camerale (deterministic, no AI)
Step 1  Build the prompt from the reusable template
Step 2  Call the Anthropic API (key from ANTHROPIC_API_KEY env var only)
Step 3  Write checklist + welcome email to output/<dealer>.md

Usage:
  python -m onboarding.main --dealer data/fake_dealers/rapido_consegne.json \
                            --visura data/fake_visure/visura_fake_idoneo.pdf
  add --dry-run to print the prompt without calling the API.
  add --precheck-only to run just step 0 (quick answer for the sales rep).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from string import Template

import yaml

from onboarding.precheck import PrecheckResult, Status, run_precheck

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "claude-sonnet-4-5"

ECOBONUS_INSTRUCTIONS = {
    Status.ELIGIBLE: (
        "Istruzione Ecobonus: il dealer È idoneo Business Scooter. Includi nella fase 2 lo step "
        "'Attivazione account piattaforma Ecobonus' e citalo nell'email come prossimo passo."
    ),
    Status.NOT_ELIGIBLE: (
        "Istruzione Ecobonus: il dealer NON è idoneo Business Scooter. NON includere l'accesso alla "
        "piattaforma Ecobonus e NON menzionarlo nell'email."
    ),
    Status.MANUAL_REVIEW: (
        "Istruzione Ecobonus: idoneità DA VERIFICARE. Aggiungi come primo step della fase 1 "
        "'Verifica manuale codice ATECO (NIU sales)'. NON promettere l'accesso Ecobonus nell'email."
    ),
}


def load_dealer(path: Path) -> dict:
    dealer = json.loads(path.read_text(encoding="utf-8"))
    missing = [k for k in ("ragione_sociale", "partita_iva", "tipo_dealer", "referente", "sales_niu") if k not in dealer]
    if missing:
        sys.exit(f"Errore: campi mancanti nel file dealer: {', '.join(missing)}")
    return dealer


def build_prompt(dealer: dict, precheck: PrecheckResult, template_path: Path, types_path: Path) -> str:
    types = yaml.safe_load(types_path.read_text(encoding="utf-8"))
    dtype = types.get(dealer["tipo_dealer"])
    if not dtype:
        sys.exit(f"Errore: tipo_dealer '{dealer['tipo_dealer']}' non presente in {types_path}. "
                 f"Disponibili: {', '.join(types)}")
    raw = template_path.read_text(encoding="utf-8")
    raw = re.sub(r"<!--.*?-->\s*", "", raw, flags=re.DOTALL)  # strip maintainer comments
    return Template(raw).substitute(
        dealer_type_name=dtype["name"],
        dealer_type_focus="\n".join(f"- {f}" for f in dtype["focus"]),
        training_modules="\n".join(f"- {t}" for t in dtype["training"]),
        dealer_json=json.dumps({k: v for k, v in dealer.items() if not k.startswith("_")}, ensure_ascii=False, indent=2),
        precheck_summary=precheck.summary_markdown(),
        ecobonus_instruction=ECOBONUS_INSTRUCTIONS[precheck.status],
    )


def call_ai(prompt: str) -> str:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        sys.exit("Errore: ANTHROPIC_API_KEY non impostata. Copia .env.example in .env e passala al container "
                 "(docker run --env-file .env ...). La chiave non va mai scritta nel codice.")
    import anthropic  # imported here so --dry-run/--precheck-only work without network

    client = anthropic.Anthropic(api_key=api_key)
    try:
        msg = client.messages.create(
            model=os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL),
            max_tokens=3000,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AuthenticationError:
        sys.exit("Errore: chiave API non valida (401). Controlla ANTHROPIC_API_KEY.")
    except anthropic.APIError as e:  # never echo request headers / key
        sys.exit(f"Errore API Anthropic: {type(e).__name__}: {getattr(e, 'message', str(e))}")
    return "".join(block.text for block in msg.content if block.type == "text")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="NIU dealer onboarding: precheck ATECO + checklist + email")
    p.add_argument("--dealer", type=Path, help="JSON dealer (dati fittizi); facoltativo con --precheck-only")
    p.add_argument("--visura", required=True, type=Path, help="Visura camerale PDF (o .txt)")
    p.add_argument("--whitelist", type=Path, default=ROOT / "config" / "ateco_whitelist.yaml")
    p.add_argument("--template", type=Path, default=ROOT / "prompts" / "onboarding_prompt.md")
    p.add_argument("--dealer-types", type=Path, default=ROOT / "prompts" / "dealer_types.yaml")
    p.add_argument("--out-dir", type=Path, default=ROOT / "output")
    p.add_argument("--precheck-only", action="store_true", help="Esegue solo il precheck ATECO")
    p.add_argument("--dry-run", action="store_true", help="Stampa il prompt senza chiamare l'API")
    args = p.parse_args(argv)

    if not args.dealer and not args.precheck_only:
        p.error("--dealer è obbligatorio (tranne con --precheck-only)")
    for f in (args.dealer, args.visura):
        if f and not f.exists():
            sys.exit(f"Errore: file non trovato: {f}")

    dealer = load_dealer(args.dealer) if args.dealer else None

    # Step 0 — precheck (central gate)
    precheck = run_precheck(args.visura, args.whitelist,
                            expected_vat=dealer["partita_iva"] if dealer else None)
    print("=== STEP 0 · PRECHECK ATECO ===")
    print(precheck.summary_markdown(), "\n")
    if args.precheck_only:
        return {Status.ELIGIBLE: 0, Status.NOT_ELIGIBLE: 2, Status.MANUAL_REVIEW: 3}[precheck.status]

    # Step 1 — prompt
    prompt = build_prompt(dealer, precheck, args.template, args.dealer_types)
    if args.dry_run:
        print("=== PROMPT (dry-run, nessuna chiamata API) ===")
        print(prompt)
        return 0

    # Step 2 — AI
    print("=== STEP 2 · Generazione checklist ed email via API ===")
    ai_text = call_ai(prompt)

    # Step 3 — output (precheck block is written by code, not by the model)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", dealer["ragione_sociale"].lower()).strip("_")[:50]
    out = args.out_dir / f"{date.today().isoformat()}_{slug}.md"
    out.write_text(
        f"# Onboarding · {dealer['ragione_sociale']}\n\n> DATI FITTIZI - SOLO TEST\n\n"
        f"## Precheck ATECO (deterministico)\n\n{precheck.summary_markdown()}\n\n"
        f"## Output AI\n\n{ai_text}\n",
        encoding="utf-8",
    )
    print(f"Fatto: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
