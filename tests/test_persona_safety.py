from vyasa.persona import Persona, split_sentences
from vyasa.safety import SafetyGate, Tier, is_yes
from vyasa.tools import registry


def test_filter_strips_banned_and_exclamations():
    p = Persona("sir")
    out = p.filter("Certainly! As an AI, I opened **Chrome**! It is ready. Anything else? More text.")
    assert "!" not in out and "Certainly" not in out and "As an AI" not in out and "*" not in out
    assert out.count(".") + out.count("?") <= 3           # three sentences max when spoken


def test_address_forms():
    assert Persona("sir").say("Done, {address}.") == "Done, sir."
    assert Persona("Veer").say("Done, {address}.") == "Done, Veer."
    assert Persona("").say("Done, {address}.") == "Done."


def test_system_prompt_mentions_traits_and_address():
    sp = Persona("sir").system_prompt()
    assert "Vyasa" in sp and '"sir"' in sp and "markdown" in sp


def test_split_sentences_keeps_remainder():
    done, rest = split_sentences("Opening Chrome. Volume is at 30. And then")
    assert done == ["Opening Chrome.", "Volume is at 30."] and rest == "And then"


def test_yes_detection():
    assert is_yes("Confirm.") and is_yes("yes please") and is_yes("haan")
    assert not is_yes("no") and not is_yes(None) and not is_yes("cancel")


def gate(tmp_path):
    return SafetyGate({"folders": [str(tmp_path / "ok")], "blocked_paths": [str(tmp_path / "ok" / "sys")],
                       "bulk_file_limit": 10}, tmp_path / "audit.jsonl")


def test_tiers(tmp_path):
    g = gate(tmp_path)
    assert g.decide(registry.get("get_time"), {}).action == "run"
    assert g.decide(registry.get("set_volume"), {"level": 3}).action == "run"
    d = g.decide(registry.get("shutdown"), {"minutes": 10})
    assert d.action == "confirm" and "in 10 minutes" in d.prompt and "confirm" in d.prompt.lower()


def test_never_tier_and_pause(tmp_path):
    class T:
        tier, description, confirm_text = Tier.NEVER, "Type a password", None
    g = gate(tmp_path)
    assert g.decide(T, {}).action == "refuse"
    g.paused = True
    assert g.decide(registry.get("get_time"), {}).action == "refuse"


def test_paths_and_bulk(tmp_path):
    g = gate(tmp_path)
    assert g.path_allowed(tmp_path / "ok" / "a.txt")
    assert not g.path_allowed(tmp_path / "elsewhere" / "a.txt")
    assert not g.path_allowed(tmp_path / "ok" / "sys" / "x.dll")

    class Move:
        tier, description, confirm_text = Tier.REVERSIBLE, "Move files", None
    assert g.decide(Move, {"path": str(tmp_path / "nope")}).action == "refuse"
    assert g.decide(Move, {"count": 25}).action == "confirm"
    assert g.decide(Move, {"count": 3}).action == "run"


def test_audit_log(tmp_path):
    g = gate(tmp_path)
    g.audit("set_volume", {"level": 30}, 1, "done", "Volume at 30.")
    rows = g.recent()
    assert rows[-1]["tool"] == "set_volume" and rows[-1]["outcome"] == "done"
