# NIU Dealer Onboarding · Precheck ATECO + Credito ABS + Checklist + Email

Tool locale (Docker) per l'onboarding dei nuovi dealer NIU in Italia. La **scheda dealer** si compila prima di iniziare l'onboarding:

```
 start ───────────────────────────────┐        abs-ingest                 onboard
 visura PDF ─► precheck ATECO ─► scheda dealer ◄─ risposta ABS (.eml) ─► checklist + email (AI)
 dealer JSON ─► richiesta credito ─► ABS            (ore/giorni dopo)
```

1. **Precheck ATECO.** Il sales carica la visura camerale e sa subito se l'azienda è compatibile con **Business Scooter**, e quindi se avrà accesso alla **piattaforma Ecobonus**.
2. **Richiesta creditizia ad ABS.** Parte un'email ai contatti del partner finanziario ABS con ragione sociale, P.IVA e località, più un modulo di risposta strutturato.
3. **Lettura della risposta ABS.** Esito, fido, rating e protesti vengono scritti nella scheda dealer.
4. **Onboarding.** Con la scheda compilata, l'AI genera la checklist passo-passo e l'email di benvenuto in italiano. Nello stesso passaggio il tool prepara la **richiesta di creazione del gruppo Lark** per il dealer.

> ⚠️ Tutti i dati nel repo (dealer, visure, contatti ABS, whitelist ATECO) sono **fittizi**. Di default **nessuna email viene inviata**: le richieste ad ABS finiscono in `output/outbox/` come file `.eml`. I documenti reali non devono mai entrare nel repo (`data/real/` è git-ignored).

## Principio: il codice decide, l'AI scrive

| Decisione | Chi la prende | Perché |
|---|---|---|
| Idoneità Business Scooter / Ecobonus | codice (whitelist ATECO in YAML) | ripetibile, testabile, difendibile |
| Esito creditizio | ABS, letto da un modulo fisso | è un dato del partner, non un'opinione |
| Blocco onboarding se credito negativo | codice | serve approvazione umana tracciata (`--override-reason`) |
| Step obbligatori (registrazione Lark, gruppo Lark, Ecobonus) | codice (`config/checklist_mandatory.yaml`) | se l'AI li omette, il sistema li aggiunge e lo registra nella scheda |
| Richiesta creazione gruppo Lark | codice (`config/lark.yaml`) | nome gruppo e membri secondo convenzione, senza dati creditizi |
| Firma contratto (CONTR-01..03) | codice (`config/checklist_mandatory.yaml`) | sempre presenti; G = data firma |
| Link ai tool, guide, contatti utili | codice (`config/resources.yaml`) | filtrati per tipo dealer ed Ecobonus; inseriti nell'email al posto di `[[LINK_E_CONTATTI]]`. URL/email scritti dall'AI e non in config vengono segnalati nel report |
| Date delle scadenze | codice | l'AI scrive `G+n` (G = firma contratto); il codice lo converte in date reali, spostando weekend e festivi italiani (Pasquetta inclusa) al primo giorno lavorativo utile: nell'email solo la data, nella checklist `G+5 (21/12/2026)` |
| Risposta AI incompleta | codice | se la risposta viene troncata al limite di token, il tool si ferma e non salva nulla |
| Testo di checklist ed email | AI | è il compito in cui l'AI dà valore |

L'AI interviene sui dati ABS **solo come ripiego**, quando ABS risponde a testo libero anziché col modulo. In quel caso l'output dell'AI viene validato (esito ammesso solo tra 3 valori, fido in un intervallo plausibile) e la scheda resta in `DA VERIFICARE`. Il testo dell'email ABS è trattato come dato non affidabile: un'eventuale "istruzione" nascosta non può far approvare nulla.

### Esiti del precheck ATECO

| Esito | Quando | Ecobonus |
|---|---|---|
| `IDONEO` | almeno un codice (prevalente **o** secondario) in whitelist | sì; se il match è solo su un'attività secondaria, l'esito porta un avviso al sales |
| `NON IDONEO` | nessun codice in whitelist | no |
| `VERIFICA MANUALE` | nessun codice leggibile, oppure P.IVA della visura ≠ P.IVA del dealer | no |

Il match funziona per prefisso, fermandosi ai punti: `53.20` accetta `53.20.00` ma non `53.21.00`.

### Stati della scheda dealer

`IN ATTESA RISPOSTA ABS` → `PRONTA PER ONBOARDING` / `DA VERIFICARE` / `BLOCCATA – CREDITO NEGATIVO` → `ONBOARDING GENERATO`

### Contratto, link e contatti

- **CONTR-01** (NIU sales, G-5): invio del contratto per firma elettronica, solo dopo esito ABS non negativo. **CONTR-02** (dealer, G): firma. **CONTR-03** (NIU ops, G+1): controfirma e archiviazione nel CRM.
- L'email di benvenuto contiene un blocco **Link utili e guide** e un blocco **Contatti utili** presi da `config/resources.yaml`:
  - tutti i dealer ricevono portale dealer/CRM, Lark, formazione e materiali brand;
  - in più: ricambi e garanzie solo per il concessionario completo, portale flotte solo per i partner B2B, piattaforma e supporto Ecobonus solo se idoneo.
- L'AI ha l'istruzione di non scrivere link, email o telefoni. Se lo fa comunque, il report li segnala da rimuovere prima dell'invio, e la scheda dealer li registra in `risorse_inviate.link_non_autorizzati_ai`.

### Lark

- **LARK-01** (NIU sales, G+1): inviare la richiesta del gruppo. Il tool la genera in `output/outbox/NIU-LARK-REQ-<PIVA>.eml`, una sola volta per dealer.
- **LARK-02** (NIU ops, G+2): registrare il referente del dealer come **contatto esterno** e aggiungerlo al gruppo.
- **LARK-03** (dealer, G+3): il referente accetta l'invito.

Scelta di progetto: il dealer entra in un gruppo **esterno**, non come utente del tenant NIU, così non vede chat e documenti interni. Lo step **ECO-01** (attivazione Ecobonus) compare solo se il precheck ATECO dà `IDONEO`.

I dati creditizi sono a **uso interno**: compaiono nel report per NIU, ma l'AI ha l'istruzione di non citarli mai nell'email al dealer.

## Struttura

```
├── src/onboarding/
│   ├── precheck.py        # visura → codici ATECO → esito (no AI)
│   ├── abs_credit.py      # email richiesta ABS, parsing risposta, scheda dealer
│   ├── checklist.py       # step obbligatori + richiesta gruppo Lark (no AI)
│   └── main.py            # CLI: precheck | start | abs-ingest | onboard | scheda
├── config/
│   ├── ateco_whitelist.yaml       # PLACEHOLDER: sostituire con lista ufficiale NIU
│   ├── abs_contacts.yaml          # contatti ABS fittizi (.invalid)
│   ├── checklist_mandatory.yaml   # step obbligatori (contratto, Lark, Ecobonus)
│   ├── resources.yaml             # link tool + guide + contatti (fittizi) per tipo dealer
│   └── lark.yaml                  # convenzione gruppo Lark, membri interni, destinatario
├── prompts/
│   ├── onboarding_prompt.md       # template riutilizzabile ($variabili documentate in testa)
│   └── dealer_types.yaml          # profili dealer: aggiungi un tipo senza toccare codice
├── data/fake_dealers/*.json       # 3 dealer fittizi
├── data/fake_visure/*.pdf         # 4 visure fittizie
├── scripts/make_fake_visure.py    # rigenera le visure
├── scripts/make_fake_abs_reply.py # simula una risposta ABS (positivo|limiti|negativo|testo_libero)
├── tests/                         # 35 test pytest (precheck, ABS, contratto, Lark, link/contatti, end-to-end con AI simulata)
├── env_check.py  docs/env_check_sample_output.txt
├── requirements.txt (pinnate)  requirements-dev.txt
└── Dockerfile  .dockerignore  .env.example  .gitignore
```

## Setup

```bash
cp .env.example .env     # ANTHROPIC_API_KEY qui; .env è git-ignored e non entra nell'immagine
docker build -t niu-onboarding .
docker run --rm --env-file .env --entrypoint python niu-onboarding env_check.py --ping
```

Senza Docker: `python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt && export PYTHONPATH=src && pytest -q`

## Demo in un comando

```bash
cp .env.example .env              # inserisci ANTHROPIC_API_KEY
bash scripts/run_demo.sh          # build Docker, env check con ping, flusso completo, evidenze in docs/
bash scripts/publish_github.sh    # crea il repo GitHub (privato di default) e fa push
```

`run_demo.sh` esegue due casi:

- un dealer idoneo con credito positivo, che porta a checklist ed email (`docs/sample_run_idoneo.md`);
- un dealer con credito negativo, il cui onboarding viene bloccato (`docs/sample_run_bloccato.txt`).

`publish_github.sh` rifiuta di pubblicare se trova `.env`, `data/real/` o una chiave API tra i file tracciati.

## Uso passo per passo (dati fittizi)

Montare sempre `output/`, che contiene schede, outbox e report:

```bash
alias niu='docker run --rm -it --env-file .env -v "$PWD/output:/app/output" -v "$PWD/data:/app/data" niu-onboarding'

# 0. risposta rapida al sales (exit 0 idoneo · 2 non idoneo · 3 verifica manuale)
niu precheck --visura data/fake_visure/visura_fake_idoneo.pdf

# 1. precheck + scheda + richiesta ad ABS (finisce in output/outbox/)
niu start --dealer data/fake_dealers/rapido_consegne.json --visura data/fake_visure/visura_fake_idoneo.pdf

# 2. simula la risposta di ABS e importala nella scheda
docker run --rm -v "$PWD/output:/app/output" -v "$PWD/data:/app/data" --entrypoint python niu-onboarding \
  scripts/make_fake_abs_reply.py --request output/outbox/NIU-ABS-REQ-<id>.eml --scenario positivo
niu abs-ingest --reply data/fake_abs_replies/reply_positivo_NIU-ABS-REQ-<id>.eml

# 3. checklist + email (aggiungi --dry-run per vedere il prompt senza chiamare l'API)
niu onboard --dealer data/fake_dealers/rapido_consegne.json

niu scheda --piva IT00000000001
```

Invio reale (solo fuori dall'esame, con contatti e accordi ABS reali): `EMAIL_MODE=smtp` più le variabili `SMTP_*` in `.env`. Prima di ogni invio il tool mostra destinatari e dati condivisi e chiede conferma.

## Adattare il template

- **Nuovo tipo di dealer** → nuova voce in `prompts/dealer_types.yaml`.
- **Struttura checklist/email** → `prompts/onboarding_prompt.md`.
- **Regole ATECO** → `config/ateco_whitelist.yaml`, anche per passare a `policy: primary_only`.
- **Regole credito** → `CREDIT_INSTRUCTIONS` in `main.py`.
- **Link, guide, contatti** → `config/resources.yaml` (`tipi`, `condizione`).
- **Nuovo step obbligatorio** → nuova voce in `config/checklist_mandatory.yaml` (`condizione`: always | ecobonus | credit_ok).

## Sicurezza e dati

- Chiave API e credenziali SMTP solo da variabili d'ambiente; mai nel codice, nell'immagine o nei log.
- Verso ABS escono solo ragione sociale, P.IVA e località. I dati del referente non escono mai.
- Container eseguito come utente non-root.

## Limiti noti

- **Link, guide e contatti in `resources.yaml` sono fittizi** (domini `.invalid`, telefoni `000`): vanno sostituiti con quelli ufficiali.
- **Whitelist ATECO e contatti ABS sono fittizi.** Prima dell'uso reale servono la lista ufficiale NIU, verificata su ATECO 2025, e un accordo con ABS su formato e trattamento dati. Per le ditte individuali, ragione sociale e P.IVA sono dati personali: va verificata la base giuridica GDPR con legal.
- La lettura delle risposte funziona da file `.eml`. Il collegamento a una casella reale (IMAP/Graph) non è implementato.
- Visure scansionate → `VERIFICA MANUALE` (niente OCR, niente esiti indovinati).
- Il tool **non invia** il contratto in firma elettronica (nessuna integrazione con servizi di firma): lo pianifica come step.
- Il tool **non crea** il gruppo Lark e non registra il contatto esterno: prepara la richiesta per chi gestisce Lark. Lo stesso vale per utenze CRM, formazione ed email di benvenuto: il tool li pianifica e prepara i testi.
