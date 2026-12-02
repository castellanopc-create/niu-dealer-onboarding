#!/usr/bin/env bash
# Create the GitHub repository and push. Requires GitHub CLI logged in (gh auth login).
# Usage:  bash scripts/publish_github.sh [private|public]   (default: private)
set -euo pipefail
cd "$(dirname "$0")/.."

VIS="${1:-private}"
NAME="niu-dealer-onboarding"

command -v gh >/dev/null || { echo "Installa GitHub CLI: https://cli.github.com  poi: gh auth login"; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "Esegui prima: gh auth login"; exit 1; }

# Safety: never publish secrets or real documents
if git ls-files | grep -qE '(^|/)\.env$|^data/real/'; then
  echo "STOP: .env o data/real/ risultano tracciati da git. Rimuovili prima di pubblicare."; exit 1
fi
if git grep -nE 'sk-ant-[A-Za-z0-9_-]{20,}' -- . >/dev/null; then
  echo "STOP: trovata una possibile chiave API nei file tracciati."; exit 1
fi

OWNER=$(gh api user --jq .login)
echo "Creo $OWNER/$NAME ($VIS) e faccio push del branch main..."
read -r -p "Confermi? [s/N] " ok
[[ "$ok" =~ ^[sSyY] ]] || { echo "Annullato."; exit 0; }

gh repo create "$OWNER/$NAME" --"$VIS" --source . --remote origin --push \
  --description "NIU dealer onboarding: ATECO precheck, ABS credit check, Lark, checklist + welcome email (fake data)"
echo
echo "Link da incollare nel modulo d'esame: https://github.com/$OWNER/$NAME"
