from pathlib import Path

import pytest

from onboarding.precheck import Status, code_matches, evaluate, parse_ateco_codes, run_precheck, load_whitelist

ROOT = Path(__file__).resolve().parents[1]
WL = ROOT / "config" / "ateco_whitelist.yaml"
VISURE = ROOT / "data" / "fake_visure"


@pytest.mark.parametrize("visura,wl,expected", [
    ("53.20.00", "53.20", True),
    ("53.20", "53.20", True),
    ("53.21.00", "53.20", False),
    ("53.20.00", "53.2", False),
])
def test_code_matches_on_dot_boundary(visura, wl, expected):
    assert code_matches(visura, wl) is expected


def test_dates_and_amounts_are_not_codes():
    text = "Data iscrizione: 12.03.2020\nCapitale: 10.000,00\nCodice ATECO 2025: 53.20.00 - Corriere\n Importanza: prevalente"
    codes = parse_ateco_codes(text)
    assert [c.code for c in codes] == ["53.20.00"]
    assert codes[0].role == "prevalente"


@pytest.mark.parametrize("fname,status", [
    ("visura_fake_idoneo.pdf", Status.ELIGIBLE),
    ("visura_fake_secondaria.pdf", Status.ELIGIBLE),
    ("visura_fake_non_idoneo.pdf", Status.NOT_ELIGIBLE),
    ("visura_fake_illeggibile.pdf", Status.MANUAL_REVIEW),
])
def test_fake_visure(fname, status):
    assert run_precheck(VISURE / fname, WL).status is status


def test_secondary_only_match_is_flagged():
    r = run_precheck(VISURE / "visura_fake_secondaria.pdf", WL)
    assert any("SECONDARIA" in reason for reason in r.reasons)


def test_primary_only_policy_rejects_secondary_match():
    wl = load_whitelist(WL) | {"policy": "primary_only"}
    codes = parse_ateco_codes("Codice ATECO: 47.19.10\nImportanza: prevalente\nCodice ATECO: 45.40.11\nImportanza: secondaria")
    assert evaluate(codes, wl)[0] is Status.NOT_ELIGIBLE


def test_vat_mismatch_downgrades_to_manual_review():
    r = run_precheck(VISURE / "visura_fake_idoneo.pdf", WL, expected_vat="IT00000000999")
    assert r.status is Status.MANUAL_REVIEW
    assert not r.ecobonus_access
