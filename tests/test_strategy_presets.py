import pytest

from app.strategies import strategy_class
from app.strategy_presets import StrategyPresets

A = strategy_class("amtbl")


def test_save_reset_restore_history(tmp_path):
    p = StrategyPresets(tmp_path / "sp.json")
    assert p.effective("amtbl", A.default_params) == A.default_params
    e1 = p.save(A, {"min_score": 80, "rr": "2.5", "sides": "buy"}, "stricter")
    assert e1["version"] == 1 and e1["changed"]["min_score"] == [70, 80] and e1["note"] == "stricter"
    cur = p.effective("amtbl", A.default_params)
    assert cur["min_score"] == 80 and isinstance(cur["min_score"], int) and cur["rr"] == 2.5 and cur["sides"] == "buy"
    # persisted
    assert StrategyPresets(tmp_path / "sp.json").effective("amtbl", A.default_params) == cur
    p.save(A, {**cur, "min_score": 75})
    r = p.reset(A)
    assert r["version"] == 3 and r["action"] == "reset"
    assert p.custom("amtbl") is None and p.effective("amtbl", A.default_params) == A.default_params
    back = p.restore(A, 1)
    assert back["version"] == 4 and back["restored"] == 1
    assert p.effective("amtbl", A.default_params) == cur
    info = p.info("amtbl", A.default_params)
    assert info["custom"] and info["version"] == 4 and [h["version"] for h in info["history"]] == [4, 3, 2, 1]
    assert A.default_params["min_score"] == 70          # built-in defaults never change


def test_validation(tmp_path):
    p = StrategyPresets(tmp_path / "sp.json")
    for bad in ({"nope": 1}, {"min_score": 150}, {"sides": "long"}, {"struct_bars": 2.5}, {"rr": "x"}, {"rr": True}):
        with pytest.raises(ValueError):
            p.save(A, bad)
    with pytest.raises(ValueError):
        p.save(A, {})                                    # nothing changed
    with pytest.raises(ValueError):
        p.reset(A)                                       # already built-in
    with pytest.raises(ValueError):
        p.restore(A, 9)
    assert p.info("amtbl", A.default_params)["history"] == []


def test_only_amtbl_is_editable():
    assert A.editable_defaults
    assert not strategy_class("sma_cross").editable_defaults
