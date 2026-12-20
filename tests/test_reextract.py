"""Re-extraction keeps the designed layer and the chains, and re-verifies every anchor.

WHAT : simulates the code moving under a saved model: elements removed, renamed back, lines shifted,
       symbols deleted — and checks what survives and what turns broken.
"""
import copy

from archifactory.reextract import reextract
from archifactory.validate import validate


def _without(extracted: dict, *ids: str) -> dict:
    """A new extraction where the given units vanished, with everything that pointed at them."""
    ex = copy.deepcopy(extracted)
    gone = set(ids)
    ex["units"] = [u for u in ex["units"] if u["id"] not in gone and u["parent"] not in gone]
    ex["relations"] = [r for r in ex["relations"] if r["from"] not in gone and r["to"] not in gone]
    return ex


def _anchors(doc):
    return {(c["id"], s["id"], a["element"]): a for c in doc["chains"] for s in c["steps"] for a in s["anchors"]}


def test_same_extraction_changes_nothing(bakery):
    out, summary = reextract(bakery, bakery["extracted"])
    assert out == bakery
    assert summary.repaired == [] and summary.moved == []


def test_designed_and_chains_survive_a_new_commit(bakery):
    new = _without(bakery["extracted"], "class:bakery::Oven")
    new["source"]["commit"] = "4567def"
    out, summary = reextract(bakery, new)

    # designed layer carried over byte for byte, including the placement of the vanished class
    assert out["designed"] == bakery["designed"]
    # chains keep their ids, order, texts and HUMAN status; only anchor statuses moved
    assert [c["id"] for c in out["chains"]] == [c["id"] for c in bakery["chains"]]
    assert out["chains"][0]["status"] == "validated"
    assert [s["id"] for s in out["chains"][0]["steps"]] == [s["id"] for s in bakery["chains"][0]["steps"]]

    heat = _anchors(out)[("chain:cuire-le-pain", "cuisson", "member:bakery::Oven::heat")]
    assert heat["status"] == "broken" and heat["reason"] == "element-gone"
    assert summary.broken == [
        "chain:cuire-le-pain/cuisson -> member:bakery::Oven::heat: element-gone",
        "chain:vendre/encaisser -> member:bakery::Till::ring: element-gone",
    ]
    assert all(a["checkedAt"] == "4567def" for a in _anchors(out).values())

    report = validate(out)
    assert report.ok, report.errors
    assert any("class:bakery::Oven is not extracted any more" in w for w in report.warnings)


def test_an_anchor_whose_element_comes_back_is_repaired(bakery):
    new = copy.deepcopy(bakery["extracted"])
    new["units"].append({"id": "class:bakery::Till", "kind": "class", "name": "Till", "parent": "module:ShopModule",
                         "stereotype": "class", "attachment": "deduced", "origin": {"file": "src/Till.h", "line": 3}})
    new["units"].append({"id": "member:bakery::Till::ring", "kind": "member", "name": "ring", "parent": "class:bakery::Till",
                         "memberKind": "method", "origin": {"file": "src/Till.cpp", "line": 8}})
    out, summary = reextract(bakery, new)
    ring = _anchors(out)[("chain:vendre", "encaisser", "member:bakery::Till::ring")]
    assert ring["status"] == "ok" and "reason" not in ring
    assert summary.repaired == ["chain:vendre/encaisser -> member:bakery::Till::ring"]
    assert validate(out).ok


def test_source_tree_moves_lines_and_breaks_deleted_code(bakery, tmp_path):
    # A checkout of the new commit: the tick moved 3 lines down, heat() was deleted, the rest is absent.
    clock = tmp_path / "src" / "modules" / "Clock" / "ClockModule.cpp"
    clock.parent.mkdir(parents=True)
    clock.write_text("\n" * 22 + "    io->publish(clock_topics::kTick, msg);\n", encoding="utf-8")
    oven = tmp_path / "src" / "Oven.cpp"
    oven.write_text("void Oven::warm(int degrees) {}\n", encoding="utf-8")

    out, summary = reextract(bakery, bakery["extracted"], source_root=tmp_path)
    a = _anchors(out)
    tick = a[("chain:cuire-le-pain", "tick", "flow:topic:clock:tick/ClockModule->OvenModule")]
    assert tick["status"] == "ok" and tick["code"]["line"] == 23
    assert summary.moved == ["chain:cuire-le-pain/tick -> flow:topic:clock:tick/ClockModule->OvenModule: "
                             "src/modules/Clock/ClockModule.cpp:20 -> 23"]
    heat = a[("chain:cuire-le-pain", "cuisson", "member:bakery::Oven::heat")]
    assert heat["status"] == "broken" and heat["reason"] == "code-gone"
    # a file missing from the checkout is code-gone too, never silently ok
    bake = a[("chain:cuire-le-pain", "cuisson", "member:bakery::OvenModule::bake")]
    assert bake["status"] == "broken" and bake["reason"] == "code-gone"
    assert validate(out).ok
