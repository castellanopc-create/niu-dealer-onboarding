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
    assert {s["id"] for s in ck.applicable_steps(CFG, card(False))} == {"CONTR-01", "CONTR-02", "CONTR-03", "LARK-01", "LARK-02", "LARK-03"}
    assert "ECO-01" in {s["id"] for s in ck.applicable_steps(CFG, card(True))}


def test_missing_mandatory_steps_are_appended():
    steps = ck.applicable_steps(CFG, card(True))
    text, added = ck.enforce_mandatory("### CHECKLIST\n- [ ] [LARK-01] richiesta gruppo", steps)
    assert added == ["CONTR-01", "CONTR-02", "CONTR-03", "LARK-02", "LARK-03", "ECO-01"]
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
    assert saved["step_obbligatori"]["aggiunti_dal_sistema"] == ["CONTR-01", "CONTR-02", "CONTR-03", "LARK-02", "LARK-03", "ECO-01"]
    assert "Portale flotte" in saved["risorse_inviate"]["tool"]
    assert len(list((tmp_path / "outbox").glob("NIU-LARK-REQ-*.eml"))) == 1
    # second run must not send a second Lark request
    m.main(["onboard", "--dealer", dealer])
    assert len(list((tmp_path / "outbox").glob("NIU-LARK-REQ-*.eml"))) == 1


# ---------- contract, links, contacts ----------
RES = ROOT / "config" / "resources.yaml"


def full_card(dtype: str, eco: bool) -> dict:
    return {"anagrafica": {"tipo_dealer": dtype}, "precheck_ateco": {"accesso_ecobonus": eco}, "abs": {"credito": None}}


def test_contract_steps_always_present_and_first():
    ids = [s["id"] for s in ck.applicable_steps(CFG, card(False))]
    assert ids[:3] == ["CONTR-01", "CONTR-02", "CONTR-03"]


def test_resources_filtered_by_type_and_ecobonus():
    r = ck.select_resources(RES, full_card("punto_vendita", False))
    names = {t["nome"] for t in r["tools"]}
    assert "Piattaforma Ecobonus" not in names and "Portale ricambi e garanzie" not in names
    assert "Supporto Ecobonus" not in {c["ruolo"] for c in r["contacts"]}
    r = ck.select_resources(RES, full_card("flotte_b2b", True))
    assert {"Piattaforma Ecobonus", "Portale flotte"} <= {t["nome"] for t in r["tools"]}


def test_all_configured_links_are_https_and_have_guide():
    import yaml
    cfg = yaml.safe_load(RES.read_text())
    assert all(t["url"].startswith("https://") and t["guida"].startswith("https://") for t in cfg["tools"])


def test_resources_replace_token_or_append():
    block = ck.render_resources(ck.select_resources(RES, full_card("flotte_b2b", True)), "Marco Prova")
    text, ok = ck.insert_resources("Ciao\n[[LINK_E_CONTATTI]]\nFirma: Marco", block)
    assert ok and "[[LINK_E_CONTATTI]]" not in text
    assert text.index("Portale flotte") < text.index("Firma: Marco")  # links before the signature
    text, ok = ck.insert_resources("Ciao", block)
    assert not ok and text.endswith(block)


def test_invented_links_and_emails_are_flagged():
    res = ck.select_resources(RES, full_card("flotte_b2b", True))
    ai = "Vai su https://www.niu-fake-sito.it/login o scrivi a info@niu-inventato.it; referente g@example.invalid"
    assert ck.unknown_urls(ai, res, {"g@example.invalid"}) == ["https://www.niu-fake-sito.it/login", "info@niu-inventato.it"]
    assert ck.unknown_urls("https://fleet.niu-it.example.invalid", res) == []


def test_missing_steps_inserted_before_email():
    steps = ck.applicable_steps(CFG, card(False))
    text, _ = ck.enforce_mandatory("### CHECKLIST\n- [ ] x\n### EMAIL\nCiao", steps)
    assert text.index("[CONTR-01]") < text.index("### EMAIL")


# ---------- dates and truncation ----------

def test_relative_dates_resolved_by_code():
    ai = ("### CHECKLIST\n- [ ] [CONTR-02] Firma — dealer — G\n- [ ] [ECO-01] Ecobonus — NIU ops — entro G+5\n"
          "- [ ] [CONTR-01] Invio — NIU sales — entro G-5\n### EMAIL\nFirma il contratto entro G, Ecobonus entro G+5.")
    out = ck.resolve_relative_dates(ai, "2026-12-15")
    checklist, email = out.split("### EMAIL")
    assert "G (15/12/2026)" in checklist and "G+5 (21/12/2026)" in checklist and "G-5 (10/12/2026)" in checklist
    assert "entro 15/12/2026" in email and "entro 21/12/2026" in email and "G+5" not in email
    assert "[LARK-01]" in ck.resolve_relative_dates("[LARK-01] x", "2026-12-15")  # IDs untouched


def test_truncated_ai_answer_is_never_saved(monkeypatch):
    import sys, types
    import pytest
    class Msg:
        stop_reason = "max_tokens"
        content = [types.SimpleNamespace(type="text", text="### CHECKLIST\n- [ ] x\n### EMAIL\nGentile Giulia,\n-")]
    fake = types.SimpleNamespace(
        Anthropic=lambda api_key: types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **k: Msg())),
        AuthenticationError=type("AE", (Exception,), {}), APIError=type("APIE", (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    with pytest.raises(SystemExit) as e:
        m.call_ai("prompt")
    assert "troncata" in str(e.value)


def test_deadlines_skip_weekends_and_italian_holidays():
    out = ck.resolve_relative_dates("### CHECKLIST\nentro G+5\nentro G+10\nentro G+17\nentro G-3\nfirma G", "2026-12-15")
    assert "G+5 (21/12/2026)" in out    # 20/12 is Sunday -> Monday
    assert "G+10 (28/12/2026)" in out   # 25/12 Christmas, 26/12 Santo Stefano, 27/12 Sunday -> Monday
    assert "G+17 (04/01/2027)" in out   # 01/01 holiday, 2-3/01 weekend -> Monday
    assert "G-3 (11/12/2026)" in out    # 12/12 Saturday -> moved BACK to Friday (stays before signature)
    assert "firma G (15/12/2026)" in out


def test_easter_monday_is_a_holiday():
    from datetime import date
    assert ck.easter_sunday(2027) == date(2027, 3, 28)
    assert not ck.is_working_day(date(2027, 3, 29))


def test_dealer_type_focus_has_no_customer_ateco_check():
    import yaml
    text = yaml.safe_dump(yaml.safe_load((ROOT / "prompts" / "dealer_types.yaml").read_text()), allow_unicode=True)
    assert "precheck ATECO" not in text
