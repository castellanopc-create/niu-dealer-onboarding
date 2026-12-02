"""ATECO precheck on a visura camerale.

Design choice: eligibility is decided by deterministic code, never by the LLM.
The AI only writes the checklist/email *after* the decision, and is told the result.
That makes the outcome reproducible, testable and auditable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import yaml
from pypdf import PdfReader

# 2-digit division, 2-digit group/class, optional 1-2 digit subcategory: 53.20 / 53.20.0 / 53.20.00
ATECO_RE = re.compile(r"(?<![\d.])(\d{2}\.\d{2}(?:\.\d{1,2})?)(?![\d.])")
PRIMARY_RE = re.compile(r"prevalente|primari", re.IGNORECASE)
SECONDARY_RE = re.compile(r"secondari", re.IGNORECASE)
NAME_RE = re.compile(r"^\s*(?:denominazione|ragione sociale)\s*[:\-]\s*(.+)$", re.IGNORECASE | re.MULTILINE)
VAT_RE = re.compile(r"partita\s+iva\s*[:\-]?\s*([A-Z]{0,2}\s?\d{11})", re.IGNORECASE)


class Status(str, Enum):
    ELIGIBLE = "IDONEO"
    NOT_ELIGIBLE = "NON IDONEO"
    MANUAL_REVIEW = "VERIFICA MANUALE"


@dataclass
class AtecoCode:
    code: str
    role: str  # "prevalente" | "secondaria" | "non indicata"
    source_line: str


@dataclass
class PrecheckResult:
    status: Status
    company_name: str | None
    vat_number: str | None
    codes_found: list[AtecoCode]
    matched: list[tuple[AtecoCode, dict]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    whitelist_version: str = ""

    @property
    def ecobonus_access(self) -> bool:
        return self.status is Status.ELIGIBLE

    def summary_markdown(self) -> str:
        lines = [
            f"**Esito precheck ATECO: {self.status.value}**",
            f"- Azienda (da visura): {self.company_name or 'n/d'}",
            f"- Partita IVA (da visura): {self.vat_number or 'n/d'}",
            f"- Whitelist usata: {self.whitelist_version}",
            "- Codici ATECO trovati: "
            + (", ".join(f"{c.code} ({c.role})" for c in self.codes_found) or "nessuno"),
        ]
        if self.matched:
            lines.append(
                "- Codici compatibili Business Scooter: "
                + ", ".join(f"{c.code} ({c.role}) → {w['code']} {w['label']}" for c, w in self.matched)
            )
        lines += [f"- Nota: {r}" for r in self.reasons]
        lines.append(
            f"- Accesso piattaforma Ecobonus: {'SÌ' if self.ecobonus_access else 'NO (non abilitare)'}"
        )
        return "\n".join(lines)


def load_whitelist(path: str | Path) -> dict:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not data or not data.get("codes"):
        raise ValueError(f"Whitelist vuota o malformata: {path}")
    if data.get("policy", "any_code") not in {"any_code", "primary_only"}:
        raise ValueError("policy deve essere 'any_code' o 'primary_only'")
    return data


def extract_text(path: str | Path) -> str:
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    return path.read_text(encoding="utf-8")  # .txt allowed for tests / quick checks


def parse_ateco_codes(text: str) -> list[AtecoCode]:
    """Only look at lines mentioning ATECO, so dates/amounts are never read as codes."""
    found: dict[str, AtecoCode] = {}
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "ateco" not in line.lower():
            continue
        # role can be on the same line or on the next one ("Importanza: prevalente")
        context = line + " " + (lines[i + 1] if i + 1 < len(lines) else "")
        role = (
            "prevalente" if PRIMARY_RE.search(context)
            else "secondaria" if SECONDARY_RE.search(context)
            else "non indicata"
        )
        for code in ATECO_RE.findall(line):
            if code not in found or found[code].role == "non indicata":
                found[code] = AtecoCode(code=code, role=role, source_line=line.strip())
    return list(found.values())


def code_matches(visura_code: str, whitelist_code: str) -> bool:
    return visura_code == whitelist_code or visura_code.startswith(whitelist_code + ".")


def evaluate(codes: list[AtecoCode], whitelist: dict) -> tuple[Status, list, list[str]]:
    policy = whitelist.get("policy", "any_code")
    reasons: list[str] = []
    if not codes:
        return Status.MANUAL_REVIEW, [], [
            "Nessun codice ATECO leggibile nella visura (PDF scansionato o formato diverso): "
            "verificare a mano, l'esito NON è stato indovinato."
        ]

    candidates = codes if policy == "any_code" else [c for c in codes if c.role == "prevalente"]
    matched = [(c, w) for c in candidates for w in whitelist["codes"] if code_matches(c.code, w["code"])]

    if matched:
        if all(c.role != "prevalente" for c, _ in matched):
            reasons.append(
                "Idoneità basata solo su un'attività SECONDARIA: consigliato controllo del sales "
                "che l'attività sia effettivamente svolta con i veicoli."
            )
        return Status.ELIGIBLE, matched, reasons

    if policy == "primary_only" and not any(c.role == "prevalente" for c in codes):
        return Status.MANUAL_REVIEW, [], ["Attività prevalente non identificata nella visura."]
    reasons.append("Nessun codice ATECO della visura è nella whitelist Business Scooter.")
    return Status.NOT_ELIGIBLE, [], reasons


def _norm_vat(v: str | None) -> str | None:
    return re.sub(r"[^0-9]", "", v) if v else None


def run_precheck(
    visura_path: str | Path, whitelist_path: str | Path, expected_vat: str | None = None
) -> PrecheckResult:
    whitelist = load_whitelist(whitelist_path)
    text = extract_text(visura_path)
    codes = parse_ateco_codes(text)
    status, matched, reasons = evaluate(codes, whitelist)
    name = NAME_RE.search(text)
    vat = VAT_RE.search(text)
    vat_found = vat.group(1).replace(" ", "") if vat else None
    # Guard against the wrong visura being uploaded for this dealer.
    if expected_vat and _norm_vat(vat_found) != _norm_vat(expected_vat):
        if status is Status.ELIGIBLE:
            status, matched = Status.MANUAL_REVIEW, []
        reasons.append(
            f"La Partita IVA della visura ({vat_found or 'non trovata'}) non corrisponde a quella del "
            f"dealer ({expected_vat}): possibile visura sbagliata."
        )
    return PrecheckResult(
        status=status,
        company_name=name.group(1).strip() if name else None,
        vat_number=vat_found,
        codes_found=codes,
        matched=matched,
        reasons=reasons,
        whitelist_version=f"{whitelist.get('version')} ({whitelist.get('classification')}, policy={whitelist.get('policy')})",
    )
