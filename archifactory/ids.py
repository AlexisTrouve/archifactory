"""Stable identifiers of the archifactory model.

WHAT : one function per kind of element, building its id from QUALIFIED NAMES only.
WHY  : designed layouts, districts and chain anchors point at extracted elements by id. A re-extraction
       renumbers everything an index would give, but a qualified name only changes when the code itself
       renames the thing — and then the reference SHOULD break and be shown broken.
HOW  : `<kind>:<qualified name>` for units and carriers; ports and flows compose those ids with the
       module name and direction. Member overloads share one id (the name, not the signature) so that a
       parameter edit does not break an anchor. Every adapter MUST build ids through this module.
"""

UNIT_KINDS = ("module", "class", "function", "member")
CARRIER_KINDS = ("topic", "view", "packet", "call", "include")


def module_id(name: str) -> str:
    return f"module:{name}"


def class_id(qualified: str) -> str:
    return f"class:{qualified}"


def function_id(qualified: str) -> str:
    return f"function:{qualified}"


def member_id(class_qualified: str, member: str) -> str:
    return f"member:{class_qualified}::{member}"


def carrier_id(kind: str, name: str) -> str:
    assert kind in CARRIER_KINDS, kind
    return f"{kind}:{name}"


def port_id(module: str, direction: str, carrier: str) -> str:
    assert direction in ("in", "out"), direction
    return f"port:{module}/{direction}/{carrier}"


def flow_id(carrier: str, from_module: str, to_module: str) -> str:
    return f"flow:{carrier}/{from_module}->{to_module}"


def relation_id(kind: str, from_unit: str, to_unit: str, label: str = "") -> str:
    return f"rel:{kind}/{from_unit}->{to_unit}/{label}"


def module_name(unit_id: str) -> str:
    """`module:OvenModule` -> `OvenModule`."""
    assert unit_id.startswith("module:"), unit_id
    return unit_id[len("module:"):]
