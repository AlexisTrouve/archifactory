"""Source scan: the C++ facts an adapter reads in the code itself, with tree-sitter (shared by every C++ adapter).

WHAT : `scan_source(bytes)` returns, for one file, plain JSON-able facts:
         - `constants`: string constants (`constexpr const char* kX = "a.b"`) -> how a packet/view name written
           as `cargo_topics::kLotsPacket` resolves to "cargo.lots";
         - `functions`: every function DEFINITION (free, in-class, out-of-line) with its qualified name, span,
           parameters, local declarations and, inside its body, the calls (receiver expression + name), the
           packet bindings (`outbox<T>(name)` / `inbox<T>(name)`) and the view bindings (`provide<T>` /
           `handle<T>` on a receiver named like `views`, grove_map's own rule).
         - `classes`: every class / struct / union DEFINITION (a body, a name) with its qualified name, span, outer
           class, bases, fields (name, declared type, static) and methods (declared or defined in the body: name,
           return type, parameter types, pure virtual) — the class model when no grove-map gives one (adapters/cpp);
         - `includes`: every `#include` (path as written, line, quoted or angle).
       `scan_tree(root, files, commit, jobs)` runs it over a project in parallel and returns {file: facts}.
WHY  : grove-map/3 attributes code to a module by FILE only and does not see packets, free functions or
       calls between blocks. Those gaps are filled here, in archifactory, without touching GroveEngine.
HOW  : one tree-sitter-cpp parse per file, an explicit stack (no recursion limit on deep expressions).
       Receivers are kept as small trees (`["id", n]`, `["field", r, n]`, `["call", r, n]`, `["this"]`…) so
       that type resolution (code_index.py) can follow `m_direct->berths().front().free()` through fields and return
       types. Nothing here knows about modules: ownership is decided later, on the merged facts.
"""
from __future__ import annotations

import hashlib
import os
import re
from concurrent.futures import ProcessPoolExecutor

import tree_sitter as ts
import tree_sitter_cpp

_PARSER: ts.Parser | None = None
CLASS_NODES = ("class_specifier", "struct_specifier", "union_specifier")
PACKET_OPS = ("outbox", "inbox")
VIEW_OPS = ("provide", "handle")
_TEMPLATE_ARGS = re.compile(r"<[^<>]*>")


def _parser() -> ts.Parser:
    global _PARSER
    if _PARSER is None:
        _PARSER = ts.Parser(ts.Language(tree_sitter_cpp.language()))
    return _PARSER


def _text(node) -> str:
    return node.text.decode("utf-8", errors="replace")


def strip_templates(name: str) -> str:
    """`Foo<Bar<int>>::baz` -> `Foo::baz` (template arguments are not part of a qualified name)."""
    name = name.replace(" ", "")
    while True:
        stripped = _TEMPLATE_ARGS.sub("", name)
        if stripped == name:
            return stripped
        name = stripped


def _line(node) -> int:
    return node.start_point[0] + 1


def _declared_name(decl) -> str | None:
    """Identifier a declarator declares, through pointer / reference / array / init declarators."""
    while decl is not None:
        if decl.type in ("identifier", "field_identifier"):
            return _text(decl)
        inner = decl.child_by_field_name("declarator")
        if inner is None:
            named = [c for c in decl.named_children if c.type in ("identifier", "field_identifier")]
            return _text(named[0]) if named else None
        decl = inner
    return None


def _string_value(node) -> str | None:
    """Text of a string literal (or of the first literal inside an initializer such as `std::string_view{"x"}`)."""
    if node is None:
        return None
    stack = [node]
    while stack:
        n = stack.pop()
        if n.type == "string_literal":
            return "".join(_text(c) for c in n.named_children if c.type in ("string_content", "escape_sequence"))
        if n.type == "concatenated_string":
            return "".join(_string_value(c) or "" for c in n.named_children)
        if n.type in ("initializer_list", "call_expression", "argument_list", "compound_literal_expression"):
            stack.extend(reversed(n.named_children))
    return None


def _receiver(node) -> list:
    """A receiver expression as a small tree the type resolver can follow."""
    t = node.type
    if t == "identifier":
        return ["id", _text(node)]
    if t == "this":
        return ["this"]
    if t == "qualified_identifier":
        return ["qid", strip_templates(_text(node))]
    if t in ("parenthesized_expression", "pointer_expression"):
        inner = node.child_by_field_name("argument") or (node.named_children[0] if node.named_children else None)
        return _receiver(inner) if inner is not None else ["?"]
    if t == "field_expression":
        field = node.child_by_field_name("field")
        return ["field", _receiver(node.child_by_field_name("argument")), _field_name(field)]
    if t == "call_expression":
        fn = node.child_by_field_name("function")
        if fn is not None and fn.type == "field_expression":
            return ["call", _receiver(fn.child_by_field_name("argument")), _field_name(fn.child_by_field_name("field"))]
        if fn is not None and fn.type in ("identifier", "qualified_identifier", "template_function"):
            return ["fcall", strip_templates(_text(fn))]
    return ["?"]


def _field_name(field) -> str:
    if field is None:
        return ""
    if field.type == "template_method":
        return _text(field.child_by_field_name("name"))
    return _text(field)


def _template_arg(field) -> str | None:
    if field is not None and field.type == "template_method":
        args = field.child_by_field_name("arguments")
        if args is not None and args.named_children:
            return strip_templates(_text(args.named_children[0]))
    return None


def _function_declarator(node):
    decl = node.child_by_field_name("declarator")
    while decl is not None and decl.type != "function_declarator":
        decl = decl.child_by_field_name("declarator")
    return decl


def _params(fdecl) -> list[list[str]]:
    out = []
    plist = fdecl.child_by_field_name("parameters")
    for p in plist.named_children if plist is not None else ():
        if p.type in ("parameter_declaration", "optional_parameter_declaration"):
            ty, name = p.child_by_field_name("type"), _declared_name(p.child_by_field_name("declarator"))
            if ty is not None and name:
                out.append([name, _decl_type_of(p, ty, p.child_by_field_name("declarator"))])
    return out


def _scan_body(fn_node, fact: dict) -> None:
    """Calls, packet / view bindings and local declarations inside one function definition."""
    calls, packets, views, locals_ = fact["calls"], fact["packets"], fact["views"], fact["locals"]
    skip = fn_node.child_by_field_name("declarator")
    stack = [c for c in fn_node.named_children if c != skip]
    while stack:
        n = stack.pop()
        t = n.type
        if t == "function_definition":
            continue  # a local class's method: not this function's code
        if t == "call_expression":
            fn = n.child_by_field_name("function")
            args = n.child_by_field_name("arguments")
            first = args.named_children[0] if args is not None and args.named_children else None
            line = _line(n)
            if fn is not None and fn.type == "field_expression":
                field = fn.child_by_field_name("field")
                name = _field_name(field)
                recv_node = fn.child_by_field_name("argument")
                calls.append([line, "member", _receiver(recv_node), name])
                if name in PACKET_OPS and first is not None:
                    packets.append([name, line, _arg(first), _template_arg(field)])
                elif name in VIEW_OPS and first is not None and "views" in _text(recv_node).lower():
                    views.append([name, line, _arg(first), _template_arg(field)])
            elif fn is not None and fn.type in ("qualified_identifier", "template_function", "identifier"):
                name = strip_templates(_text(fn))
                calls.append([line, "qual" if "::" in name else "plain", name])
        elif t in ("declaration", "for_range_loop", "condition_clause"):
            ty = n.child_by_field_name("type")
            if ty is not None:
                for d in ([n.child_by_field_name("declarator")] if t == "for_range_loop"
                          else n.children_by_field_name("declarator")):
                    name = _declared_name(d)
                    if name:
                        locals_.append([name, _decl_type_of(n, ty, d)])
        stack.extend(reversed(n.named_children))


def _decl_type_of(decl, ty, d) -> str:
    """Declared type with its qualifiers and pointer / reference marks (`const Dock*`)."""
    quals = " ".join(_text(c) for c in decl.children if c.type == "type_qualifier")
    marks = ""
    while d is not None and d.type in ("pointer_declarator", "reference_declarator", "init_declarator"):
        marks += "*" if d.type == "pointer_declarator" else "&" if d.type == "reference_declarator" else ""
        nxt = d.child_by_field_name("declarator")
        if nxt is None and d.named_children:
            nxt = d.named_children[0]
        d = nxt
    return f"{quals} {_text(ty)}{marks}".strip()


def _arg(node) -> list:
    """A packet/view name argument: ["str", value] when literal, ["sym", qualified name] when a constant."""
    s = _string_value(node) if node.type in ("string_literal", "concatenated_string") else None
    if s is not None:
        return ["str", s]
    if node.type in ("identifier", "qualified_identifier"):
        return ["sym", strip_templates(_text(node))]
    if node.type == "call_expression":  # std::string(kX) and the like: the symbol inside
        args = node.child_by_field_name("arguments")
        if args is not None and args.named_children:
            return _arg(args.named_children[0])
    return ["expr", _text(node)[:80]]


# `class SFML_GRAPHICS_API Sprite : public Drawable {`: an export macro between the keyword and the name makes
# tree-sitter read the MACRO as the class name and the rest as errors (no preprocessor). An ALL-CAPS identifier in
# that slot, followed by a name and `:` / `{` (optionally `final`), is blanked with spaces of the same length, so
# every line and column of the file stays where it was.
_EXPORT_MACRO = re.compile(rb"\b(?:class|struct|union)\s+([A-Z][A-Z0-9_]+)\s+(?=[A-Za-z_]\w*\s*(?:final\b\s*)?[:{])")


def _blank_export_macros(data: bytes) -> bytes:
    return _EXPORT_MACRO.sub(lambda m: m.group(0)[:m.start(1) - m.start(0)] + b" " * len(m.group(1))
                             + m.group(0)[m.end(1) - m.start(0):], data)


def scan_source(data: bytes) -> dict:
    tree = _parser().parse(_blank_export_macros(data))
    out = {"constants": [], "functions": [], "usings": [], "classes": [], "includes": []}
    by_q: dict[str, dict] = {}       # qualified class name -> its record in out["classes"] (first definition)
    # stack items: (node, namespace parts, class parts, internal linkage)
    stack = [(tree.root_node, (), (), False)]
    while stack:
        node, ns, cls, internal = stack.pop()
        t = node.type
        if t == "namespace_definition":
            name = node.child_by_field_name("name")
            body = node.child_by_field_name("body")
            if body is not None:
                parts = tuple(_text(name).replace(" ", "").split("::")) if name is not None else ()
                stack.append((body, ns + parts, cls, internal or name is None))
            continue
        if t in CLASS_NODES:
            name, body = node.child_by_field_name("name"), node.child_by_field_name("body")
            if body is not None and name is not None:
                inner = cls + tuple(strip_templates(_text(name)).split("::"))
                _class(node, ns, cls, inner, out, by_q)
                stack.append((body, ns, inner, internal))
            continue
        if t == "function_definition":
            fact = _function(node, ns, cls, internal, out)
            if fact is not None and cls and "::".join(ns + cls) in by_q:   # defined in its class body
                by_q["::".join(ns + cls)]["methods"].append(_method_record(fact["q"].rsplit("::", 1)[-1], fact["returns"],
                                                                           fact["params"], node, pure=False))
            continue
        if t == "preproc_include":
            path = node.child_by_field_name("path")
            if path is not None:
                angle = path.type == "system_lib_string"
                text = _text(path)[1:-1] if angle else (_string_value(path) or "")
                if text:
                    out["includes"].append([text, _line(node), "angle" if angle else "quote"])
            continue
        if t in ("declaration", "field_declaration"):
            _constant(node, ns, cls, out)
            if cls and node.parent is not None and node.parent.type == "field_declaration_list":
                _member_declaration(node, by_q.get("::".join(ns + cls)))
        elif t == "using_declaration" and any(c.type == "namespace" for c in node.children):
            target = [c for c in node.named_children if c.type in ("identifier", "qualified_identifier")]
            if target:
                out["usings"].append(strip_templates(_text(target[0])))
        for c in reversed(node.named_children):
            if c.type != "compound_statement":  # a block outside any function: nothing architectural inside
                stack.append((c, ns, cls, internal))
    _expand_aliases(tree.root_node, out)
    return out


def _expand_aliases(root, out: dict) -> None:
    """`namespace ct = harbor::cargo_topics;` then `ct::kLotsPacket` -> `harbor::cargo_topics::kLotsPacket`.

    Aliases are file-wide here (a file rarely re-uses an alias name for two namespaces)."""
    aliases, stack = {}, [root]
    while stack:
        n = stack.pop()
        if n.type == "namespace_alias_definition":
            name = n.child_by_field_name("name")
            target = [c for c in n.named_children if c != name]
            if name is not None and target:
                aliases[_text(name)] = strip_templates(_text(target[-1])).lstrip(":")
        else:
            stack.extend(n.named_children)
    if not aliases:
        return
    for f in out["functions"]:
        for rec in f["packets"] + f["views"]:
            arg = rec[2]
            head = arg[1].split("::", 1)[0] if arg[0] == "sym" else None
            if head in aliases:
                arg[1] = aliases[head] + arg[1][len(head):]


def _constant(node, ns, cls, out) -> None:
    if not any(_text(c) in ("constexpr", "const") for c in node.children
               if c.type in ("type_qualifier", "storage_class_specifier")):
        return
    # namespace scope: `T k = v` is an init_declarator; class scope: the value is the field's default_value
    pairs = [(d.child_by_field_name("declarator"), d.child_by_field_name("value"))
             for d in node.children_by_field_name("declarator") if d.type == "init_declarator"]
    if node.type == "field_declaration" and node.child_by_field_name("default_value") is not None:
        pairs.append((node.child_by_field_name("declarator"), node.child_by_field_name("default_value")))
    for decl, val in pairs:
        value, name = _string_value(val), _declared_name(decl)
        if value is not None and name:
            out["constants"].append(["::".join(ns + cls + (name,)), value, _line(node)])


def _function(node, ns, cls, internal, out) -> dict | None:
    fdecl = _function_declarator(node)
    if fdecl is None:
        return None
    name_node = fdecl.child_by_field_name("declarator")
    if name_node is None:
        return None
    name = strip_templates(_text(name_node))
    if not name or "operator" in name or name.startswith("~") or "(" in name:
        return None  # operators and destructors are never anchors nor stations; keep the table small
    static = any(c.type == "storage_class_specifier" and _text(c) == "static" for c in node.children)
    fact = {
        "q": "::".join(ns + cls + tuple(name.split("::"))),
        "ns": "::".join(ns),
        "inClass": "::".join(ns + cls) if cls else None,
        "internal": internal or (static and not cls),
        "line": _line(node), "end": node.end_point[0] + 1,
        "params": _params(fdecl), "locals": [], "calls": [], "packets": [], "views": [],
    }
    ret = node.child_by_field_name("type")
    fact["returns"] = _text(ret) if ret is not None else None
    _scan_body(node, fact)
    out["functions"].append(fact)
    return fact


# ---------------------------------------------------------------- class model (no grove-map: adapters/cpp)
_PURE = re.compile(r"=\s*0\s*;?\s*$")
_CLASS_KIND = {"class_specifier": "class", "struct_specifier": "struct", "union_specifier": "union"}


def _class(node, ns, outer_cls, cls, out, by_q) -> None:
    """Record one class definition; a second definition of the same qualified name in the file is ignored."""
    q = "::".join(ns + cls)
    if q in by_q:
        return
    bases = []
    for clause in (c for c in node.named_children if c.type == "base_class_clause"):
        for b in clause.named_children:
            if b.type in ("type_identifier", "qualified_identifier", "template_type"):
                bases.append(strip_templates(_text(b)).lstrip(":"))
    rec = {"q": q, "name": cls[-1], "ns": "::".join(ns), "kind": _CLASS_KIND[node.type],
           "outer": "::".join(ns + outer_cls) if outer_cls else None,
           "template": node.parent is not None and node.parent.type == "template_declaration",
           "line": _line(node), "end": node.end_point[0] + 1, "bases": bases, "fields": [], "methods": []}
    by_q[q] = rec
    out["classes"].append(rec)


def _method_record(name: str, returns: str | None, params: list, node, pure: bool) -> dict:
    return {"name": name, "returns": returns, "params": [ty for _n, ty in params], "pure": pure,
            "line": _line(node), "end": node.end_point[0] + 1}


def _member_declaration(node, rec: dict | None) -> None:
    """A declaration inside a class body: a method declaration, or one field per declarator."""
    if rec is None:
        return
    fdecl = _function_declarator(node)
    if fdecl is not None:
        name_node = fdecl.child_by_field_name("declarator")
        name = strip_templates(_text(name_node)) if name_node is not None else ""
        if name and "operator" not in name and not name.startswith("~") and "(" not in name:
            ret = node.child_by_field_name("type")
            rec["methods"].append(_method_record(name, _text(ret) if ret is not None else None, _params(fdecl), node,
                                                 pure=bool(_PURE.search(_text(node)))))
        return
    ty = node.child_by_field_name("type")
    if ty is None or node.type != "field_declaration":
        return
    static = any(c.type == "storage_class_specifier" and _text(c) == "static" for c in node.children)
    for d in node.children_by_field_name("declarator"):
        name = _declared_name(d)
        if name:
            rec["fields"].append({"name": name, "type": _decl_type_of(node, ty, d), "static": static,
                                  "line": _line(node)})


def _scan_one(item: tuple[str, bytes]) -> tuple[str, dict]:
    path, data = item
    facts = scan_source(data)
    # what the file weighs and what it holds: block metrics and the content fingerprint of a tree read outside git
    facts["lines"] = data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
    facts["sha1"] = hashlib.sha1(data).hexdigest()
    return path, facts


def scan_tree(root: str, files: list[str], commit: str | None = None, jobs: int | None = None) -> dict[str, dict]:
    """{file: facts} for every file, parsed in `jobs` processes (default: CPU count)."""
    from .sources import read_sources

    items = list(read_sources(root, files, commit))
    jobs = jobs or os.cpu_count() or 1
    if jobs <= 1 or len(items) < 64:
        return dict(map(_scan_one, items))
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        return dict(pool.map(_scan_one, items, chunksize=32))
