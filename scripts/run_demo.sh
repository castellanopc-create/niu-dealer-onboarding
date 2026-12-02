#!/usr/bin/env bash
# Full demo with FAKE data, real Anthropic API call, everything inside Docker.
# Produces the evidence for the exam in docs/:
#   docs/env_check_sample_output.txt   (with --ping: real key validation)
#   docs/sample_run_idoneo.md          (eligible dealer, ABS positive: checklist + welcome email)
#   docs/sample_run_bloccato.txt       (negative credit: onboarding blocked)
#
# Requirements: Docker running, a .env file with ANTHROPIC_API_KEY (see .env.example).
# Usage (from the repo root):  bash scripts/run_demo.sh
# Windows: run it from Git Bash.
set -euo pipefail
export MSYS_NO_PATHCONV=1   # Git Bash on Windows: don't mangle /app paths

cd "$(dirname "$0")/.."
IMG=niu-onboarding

[ -f .env ] || { echo "Manca .env: copia .env.example in .env e inserisci ANTHROPIC_API_KEY"; exit 1; }
grep -q '^ANTHROPIC_API_KEY=.\+' .env || { echo "ANTHROPIC_API_KEY vuota in .env"; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker non è avviato"; exit 1; }

echo "==> 1/6 docker build"
docker build -t "$IMG" .

# fresh demo state (fake data only)
rm -rf output/schede output/outbox output/*.md data/fake_abs_replies
mkdir -p output docs

RUN=(docker run --rm --env-file .env -v "$PWD/output:/app/output" -v "$PWD/data:/app/data" "$IMG")
PY=(docker run --rm --env-file .env -v "$PWD/output:/app/output" -v "$PWD/data:/app/data" --entrypoint python "$IMG")

echo "==> 2/6 env check (con ping reale all'API)"
"${PY[@]}" env_check.py --ping | tee docs/env_check_sample_output.txt

request_id() {  # $1 = P.IVA
  "${PY[@]}" -c "import json;print(json.load(open('/app/output/schede/$1.json'))['abs']['request_id'])" | tr -d '\r'
}

echo "==> 3/6 dealer idoneo: start (precheck ATECO + scheda + richiesta ABS)"
"${RUN[@]}" start --dealer data/fake_dealers/rapido_consegne.json --visura data/fake_visure/visura_fake_idoneo.pdf
RID=$(request_id IT00000000001)
REPLY=$("${PY[@]}" scripts/make_fake_abs_reply.py --request "output/outbox/NIU-ABS-REQ-$RID.eml" --scenario positivo | tr -d '\r')

echo "==> 4/6 risposta ABS simulata + onboarding con chiamata AI reale"
"${RUN[@]}" abs-ingest --reply "$REPLY"
"${RUN[@]}" onboard --dealer data/fake_dealers/rapido_consegne.json
cp "$(ls -t output/*rapido_consegne*.md | head -1)" docs/sample_run_idoneo.md

echo "==> 5/6 dealer con credito negativo: deve essere bloccato"
{
  "${RUN[@]}" start --dealer data/fake_dealers/studio_adige.json --visura data/fake_visure/visura_fake_non_idoneo.pdf
  RID3=$(request_id IT00000000003)
  REPLY3=$("${PY[@]}" scripts/make_fake_abs_reply.py --request "output/outbox/NIU-ABS-REQ-$RID3.eml" --scenario negativo | tr -d '\r')
  "${RUN[@]}" abs-ingest --reply "$REPLY3"
  "${RUN[@]}" onboard --dealer data/fake_dealers/studio_adige.json || echo "(exit code $? = onboarding bloccato, come previsto)"
} 2>&1 | tee docs/sample_run_bloccato.txt

echo "==> 6/6 commit delle evidenze"
git add docs/
GN=$(git config user.name || echo "Michael Castellano")
GE=$(git config user.email || echo "noreply@example.invalid")
git -c user.name="$GN" -c user.email="$GE" commit -q -m "Add real sample run (fake data, real API call)" || echo "(niente da committare)"

echo
echo "FATTO. Evidenze in docs/: env_check_sample_output.txt, sample_run_idoneo.md, sample_run_bloccato.txt"
echo "Ora: bash scripts/publish_github.sh"
