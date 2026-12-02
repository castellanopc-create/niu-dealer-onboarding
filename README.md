# NIU Dealer Onboarding · Precheck ATECO + Checklist + Email

Tool locale (Docker) per l'onboarding dei nuovi dealer NIU in Italia.

1. **Step 0 – Precheck ATECO (pezzo centrale).** Il sales carica la visura camerale del dealer; il tool estrae i codici ATECO e dice subito se l'azienda è compatibile con **Business Scooter** e quindi se può avere accesso alla **piattaforma Ecobonus**.
2. **Step 1-3 – Onboarding.** Con l'esito del precheck, genera via API AI una checklist di onboarding passo-passo e un'email di benvenuto personalizzata in italiano.

> ⚠️ Tutti i dati nel repo (dealer, visure, whitelist ATECO) sono **fittizi**. Il repo è una copia di prova: i documenti reali non devono mai entrarci (`data/real/` è git-ignored).

## Perché l'idoneità NON la decide l'AI

Il precheck è **deterministico**: confronto tra i codici ATECO letti dalla visura e una whitelist versionata (`config/ateco_whitelist.yaml`). L'AI riceve l'esito già deciso e ha l'istruzione di non modificarlo; inoltre il blocco "Precheck" nel file finale è scritto dal codice, non dal modello. Così l'esito è ripetibile, testato e verificabile in caso di contestazione.

| Esito | Quando | Ecobonus |
|---|---|---|
| `IDONEO` | almeno un codice ATECO (prevalente **o** secondario) è in whitelist | sì (se solo secondario → avviso al sales) |
| `NON IDONEO` | nessun codice in whitelist | no |
| `VERIFICA MANUALE` | nessun codice leggibile (es. PDF scansionato) **oppure** P.IVA della visura ≠ P.IVA del dealer | no, finché un umano non verifica |

Il match è per prefisso a confine di punto: `53.20` in whitelist accetta `53.20.00`, non `53.21.00`. La policy (`any_code` / `primary_only`) si cambia nel YAML senza toccare il codice.

## Struttura

```
├── src/onboarding/
│   ├── precheck.py        # parsing visura + match whitelist (no AI)
│   └── main.py            # CLI: precheck → prompt → API → output/
├── config/ateco_whitelist.yaml    # PLACEHOLDER: sostituire con lista ufficiale NIU
├── prompts/
│   ├── onboarding_prompt.md       # template riutilizzabile ($variabili)
│   └── dealer_types.yaml          # profili dealer: aggiungi un tipo senza toccare codice
├── data/fake_dealers/*.json       # 3 dealer fittizi
├── data/fake_visure/*.pdf         # 4 visure fittizie (idoneo, secondaria, non idoneo, illeggibile)
├── scripts/make_fake_visure.py    # rigenera le visure fittizie
├── tests/test_precheck.py         # 12 test pytest
├── env_check.py                   # controllo ambiente
├── docs/env_check_sample_output.txt
├── requirements.txt               # dipendenze runtime pinnate (==)
├── requirements-dev.txt           # + pytest, reportlab
├── Dockerfile  .dockerignore  .env.example  .gitignore
```

## Setup

```bash
cp .env.example .env          # inserisci ANTHROPIC_API_KEY (mai nel codice, mai committata)
docker build -t niu-onboarding .
docker run --rm --env-file .env --entrypoint python niu-onboarding env_check.py --ping
```

Senza Docker:
```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export PYTHONPATH=src && set -a && . ./.env && set +a
python env_check.py && pytest -q
```

## Uso

**Solo precheck** (risposta rapida per il sales; exit code 0 = idoneo, 2 = non idoneo, 3 = verifica manuale):
```bash
docker run --rm niu-onboarding --precheck-only \
  --visura data/fake_visure/visura_fake_idoneo.pdf
```

**Onboarding completo** (precheck + checklist + email):
```bash
docker run --rm --env-file .env -v "$PWD/output:/app/output" niu-onboarding \
  --dealer data/fake_dealers/rapido_consegne.json \
  --visura data/fake_visure/visura_fake_idoneo.pdf
```
Il risultato è in `output/AAAA-MM-GG_<dealer>.md`.

**Dry-run** (mostra il prompt, nessuna chiamata API, nessuna chiave necessaria): aggiungere `--dry-run`.

Per una visura nuova (fittizia) montarla nel container: `-v "$PWD/miei_test:/app/miei_test"`.

## Adattare il template

- **Nuovo tipo di dealer** → aggiungere una voce in `prompts/dealer_types.yaml` (`name`, `focus`, `training`) e usarne la chiave in `tipo_dealer` del JSON.
- **Struttura checklist/email** → modificare `prompts/onboarding_prompt.md`; le variabili disponibili sono documentate in testa al file.
- **Regole di idoneità** → solo `config/ateco_whitelist.yaml`.

## Sicurezza

- Chiave API letta solo da `ANTHROPIC_API_KEY`; `.env` è in `.gitignore` e `.dockerignore`, mai copiata nell'immagine; `env_check.py` mostra solo la lunghezza.
- Gli errori API vengono riportati senza echo di header/chiave.
- Container eseguito come utente non-root.

## Limiti noti

- **La whitelist è fittizia.** Prima dell'uso reale serve la lista ufficiale approvata da NIU (sales ops + legal), verificata su ATECO 2025.
- Il parser legge visure PDF con testo selezionabile e righe che contengono "ATECO". Visure scansionate → `VERIFICA MANUALE` (scelta voluta: niente esiti indovinati). Va validato su visure reali anonimizzate dei diversi fornitori (InfoCamere, Telemaco, ecc.).
- Policy `any_code`: un'azienda è idonea anche solo per un'attività secondaria. È più permissiva; per questo l'esito porta un avviso al sales.
