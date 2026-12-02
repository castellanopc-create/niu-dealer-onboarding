import json
from pathlib import Path

from onboarding import checklist as ck
from onboarding import main as m

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "config" / "checklist_mandatory.yaml"
LARK = {"request_to": "x@example.invalid", "subject_prefix": "NIU-LARK-REQ",
        "group_name_pattern": "NIU Dealer · {ragione_sociale_breve} · {citta}", "group_type": "esterno",
        "internal_members": ["Ops"]}
DEALER = json.loads((ROOT / "data/fake_dealers/rapido_consegne.json").read_text())


def card(ecobonus: bool) -> dict:
    return {"precheck_ateco": {"accesso_ecobonus": ecobonus}, "abs": {"credito": None}}


def test_lark_steps_always_ecobonus_only_if_eligible():
    assert {s["id"] for s in ck.applicable_steps(CFG, card(False))} == {"LARK-01", "LARK-02", "LARK-03"}
    assert "ECO-01" in {s["id"] for s in ck.applicable_steps(CFG, card(True))}


def test_missing_mandatory_steps_are_appended():
    steps = ck.applicable_steps(CFG, card(True))
    text, added = ck.enforce_mandatory("### CHECKLIST\n- [ ] [LARK-01] richiesta gruppo", steps)
    assert added == ["LARK-02", "LARK-03", "ECO-01"]
    assert all(f"[{i}]" in text for i in added)


def test_group_name_strips_legal_form_and_fake_markers():
    assert ck.group_name(DEALER, LARK) == "NIU Dealer · Rapido Consegne Navigli · Milano"


def test_lark_request_has_no_credit_or_ateco_data():
    body = ck.build_lark_request(DEALER, LARK, {"name": "T", "email": "t@example.invalid"}).get_content()
    assert "contatto ESTERNO" in body and "giulia.esempio@example.invalid" in body
    for forbidden in ("fido", "rating", "ATECO", "credit"):
        assert forbidden.lower() not in body.lower()


def test_end_to_end_with_stubbed_ai(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "OUT", tmp_path)
    monkeypatch.setattr(m, "CARDS", tmp_path / "schede")
    monkeypatch.setattr(m, "call_ai", lambda prompt, max_tokens=3000: "### CHECKLIST\n- [ ] [LARK-01] x\n### EMAIL\nCiao")
    dealer = str(ROOT / "data/fake_dealers/rapido_consegne.json")
    assert m.main(["start", "--dealer", dealer, "--visura", str(ROOT / "data/fake_visure/visura_fake_idoneo.pdf")]) == 0
    assert m.main(["onboard", "--dealer", dealer]) == 0
    saved = json.loads((tmp_path / "schede" / "IT00000000001.json").read_text())
    assert saved["lark"]["stato"] == "RICHIESTA INVIATA"
    assert saved["step_obbligatori"]["aggiunti_dal_sistema"] == ["LARK-02", "LARK-03", "ECO-01"]
    assert len(list((tmp_path / "outbox").glob("NIU-LARK-REQ-*.eml"))) == 1
    # second run must not send a second Lark request
    m.main(["onboard", "--dealer", dealer])
    assert len(list((tmp_path / "outbox").glob("NIU-LARK-REQ-*.eml"))) == 1
