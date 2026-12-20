"""The examples are the language's proof: they must validate, and cover every notion of docs/langage.md."""
from archifactory.validate import schema_validator, validate


def test_schema_is_a_valid_draft_2020_12_schema():
    # check_schema runs inside schema_validator(); reaching here means the meta-schema accepted it.
    assert schema_validator().META_SCHEMA["$id"].startswith("https://json-schema.org/draft/2020-12")


def test_synthetic_example_validates_without_warning(bakery):
    report = validate(bakery)
    assert report.errors == []
    assert report.warnings == []


def test_synthetic_example_covers_every_notion(bakery):
    ex, designed = bakery["extracted"], bakery["designed"]
    assert {u["kind"] for u in ex["units"]} == {"module", "class", "function", "member"}
    assert {u["memberKind"] for u in ex["units"] if u["kind"] == "member"} == {"method", "field"}
    assert {u["attachment"] for u in ex["units"] if u["kind"] == "class"} == {"declared", "deduced"}
    assert {p["kind"] for p in ex["ports"]} == {"topic", "view", "packet", "call"}
    assert {p["direction"] for p in ex["ports"]} == {"in", "out"}
    assert {f["kind"] for f in ex["flows"]} == {"topic", "view", "packet", "call"}
    assert any(p.get("outsidePeers") for p in ex["ports"])
    assert {r["kind"] for r in ex["relations"]} == {"own", "agg", "assoc", "inh", "uses", "call"}
    assert {d["status"] for d in designed["districts"]} == {"proposed", "validated"}
    assert {u["unit"].split(":")[0] for u in designed["layout"]["placements"]} == {"module", "class"}
    assert designed["layout"]["portSides"] and designed["layout"]["pins"] and designed["decisions"]
    assert {c["status"] for c in bakery["chains"]} == {"proposed", "validated"}
    statuses = {a["status"] for c in bakery["chains"] for s in c["steps"] for a in s["anchors"]}
    assert statuses == {"ok", "broken"}
    # a track shared by two trains: the clock tick leaves ClockModule twice (thickness 2 on the shared stretch)
    assert sum(f["from"] == "port:ClockModule/out/topic:clock:tick" for f in ex["flows"]) == 2


def test_private_example_validates(private_example):
    # A real code base: districts and at least one anchored chain must hold on it, not only on the bakery.
    report = validate(private_example)
    assert report.errors == []
    assert private_example["designed"]["districts"] and private_example["chains"]


def test_public_demo_validates_with_its_chain_anchored():
    # The SFML demo (examples/demo, rebuilt by fetch_and_build.py) is the README's showcase of the generic
    # C++ adapter: it must validate, carry both station kinds of that adapter, and its hand-written chain
    # must stay anchored on units the extraction really produced.
    import json
    from pathlib import Path

    demo = json.loads((Path(__file__).resolve().parent.parent / "examples" / "demo" / "sfml.archifactory.json")
                      .read_text(encoding="utf-8"))
    report = validate(demo)
    assert report.errors == [] and report.warnings == []
    assert {p["kind"] for p in demo["extracted"]["ports"]} == {"call", "include"}
    ex = demo["extracted"]
    elements = {x["id"] for key in ("units", "ports", "flows") for x in ex[key]}   # an anchor may name any of them
    chain = next(c for c in demo["chains"] if c["id"] == "chain:draw-a-sprite")
    anchors = [a for s in chain["steps"] for a in s["anchors"]]
    assert anchors and all(a["status"] == "ok" and a["element"] in elements for a in anchors)
