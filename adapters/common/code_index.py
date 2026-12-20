"""The merged code index: grove-map's class model + the source scan, and the lookups built on them.

WHAT : `CodeIndex(gm, scan)` answers, for the adapter:
         - which class a type written in the code names (`const Dock*` in namespace harbor -> harbor::Dock);
         - which function definitions exist, which are METHODS (of a grove-map class) and which are FREE;
         - what a packet / view name argument resolves to (`cargo_topics::kLotsPacket` -> "cargo.lots");
         - what a call site calls: `m_direct->moor()` -> member harbor::Dock::moor, `tides::planTides(...)` ->
           free function harbor::tides::planTides (examples from tests/fixtures/harbor).
WHY  : a direct call between blocks is only visible when the RECEIVER's type is known; grove-map already
       resolved field types and return types (`refs`), the scan knows parameters, locals and call shapes.
       Joining them answers the question without a compiler.
HOW  : name lookup goes from the innermost namespace of the caller outwards, the way C++ does, and gives up
       (returns None) when a name stays ambiguous: an unresolved call is a missed edge, a wrongly resolved one
       would be a false violation drawn in red. Known limits: `auto` locals, templates, overload sets and
       virtual dispatch are not followed (the static type is used).
"""
from __future__ import annotations

import collections
import re
from dataclasses import dataclass

from .cpp_scan import strip_templates

_WRAPPERS = re.compile(r"^(?:std::)?(?:unique_ptr|shared_ptr|weak_ptr|optional|reference_wrapper)<(.+)>$")
_NOISE = re.compile(r"\b(?:const|volatile|mutable|static|struct|class|typename|constexpr|inline)\b|[*&]")
_HOLDS_ONE = ("value", "raw_ptr", "reference", "unique_ptr", "shared_ptr")


def _is_const(type_text: str) -> bool:
    """`const Dock*` / `Dock const&` point at a read-only object (`Dock* const` does not)."""
    t = (type_text or "").strip()
    return t.startswith("const ") or bool(re.match(r"^[\w:<>, ]+\s+const\s*[*&]", t))


@dataclass
class FnDef:
    file: str
    q: str                 # qualified name as defined
    line: int
    end: int
    cls: str | None        # grove-map class id for a method, None for a free function
    internal: bool         # anonymous namespace / static: file-local helper
    fact: dict             # the scan facts of its body

    @property
    def ns(self) -> str:
        return self.fact["ns"]

    @property
    def name(self) -> str:
        return self.q.rsplit("::", 1)[-1]


class CodeIndex:
    def __init__(self, gm: dict, scan: dict[str, dict] | None):
        self.classes = {c["id"]: c for c in gm["classes"]}
        self.by_short = collections.defaultdict(list)
        for cid in self.classes:
            self.by_short[cid.rsplit("::", 1)[-1]].append(cid)
        self.fields = {cid: {f["name"]: f["type"] for f in c["fields"]} for cid, c in self.classes.items()}
        self.methods = collections.defaultdict(dict)   # class -> method name -> return type record
        for cid, c in self.classes.items():
            for m in c["methods"]:
                self.methods[cid].setdefault(m["name"], m.get("returnType"))
        self.bases = {cid: [b["id"] for b in c.get("bases", ()) if b.get("id") in self.classes] for cid, c in self.classes.items()}

        self.functions: list[FnDef] = []
        self.free = collections.defaultdict(list)       # qualified free function -> its definitions
        self.free_short = collections.defaultdict(set)  # short name -> qualified names
        self.local = collections.defaultdict(set)        # (file, short name) -> qualified names of file-local helpers
        self.constants = {}
        self.const_short = collections.defaultdict(set)
        self.const_file = {}
        namespaces = set()
        for file, facts in sorted((scan or {}).items()):
            for q, value, line in facts["constants"]:
                self.constants.setdefault(q, value)
                self.const_file.setdefault(q, (file, line))
                self.const_short[q.rsplit("::", 1)[-1]].add(q)
            for f in facts["functions"]:
                if f["ns"]:
                    parts = f["ns"].split("::")
                    namespaces.update("::".join(parts[:i]) for i in range(1, len(parts) + 1))
        for file, facts in sorted((scan or {}).items()):
            for f in facts["functions"]:
                d = self._definition(file, f, namespaces)
                if d is not None:
                    self.functions.append(d)
                    if d.cls is None and not d.internal:
                        self.free[d.q].append(d)
                        self.free_short[d.name].add(d.q)
                    elif d.cls is None:
                        self.local[(file, d.name)].add(d.q)

    # ---------- definitions ----------
    def _definition(self, file: str, f: dict, namespaces: set[str]) -> FnDef | None:
        """A method when its scope is a grove-map class, free when its scope is a namespace, else dropped."""
        q = f["q"]
        scope = q.rsplit("::", 1)[0] if "::" in q else ""
        cls = scope if scope in self.classes else (f["inClass"] if f["inClass"] in self.classes else None)
        if cls is None and scope and scope not in namespaces:
            cls = self.resolve_class(scope, f["ns"])
            if cls is None:
                return None   # a method of a class grove-map does not model (local, template): no unit to tie to
        return FnDef(file, q, f["line"], f["end"], cls, bool(f["internal"]) and cls is None, f)

    # ---------- names ----------
    def resolve_class(self, name: str, ns: str) -> str | None:
        """Class a (possibly partly qualified) name denotes from namespace `ns`, or None when ambiguous."""
        name = name.strip(":")
        if name in self.classes:
            return name
        short = name.rsplit("::", 1)[-1]
        cands = [c for c in self.by_short.get(short, ()) if c == name or c.endswith("::" + name)]
        return self._closest(cands, name, ns)

    @staticmethod
    def _closest(cands: list[str], name: str, ns: str) -> str | None:
        if len(cands) <= 1:
            return cands[0] if cands else None
        parts = ns.split("::") if ns else []
        for i in range(len(parts), -1, -1):     # innermost enclosing namespace first, like C++ lookup
            exact = "::".join(parts[:i] + [name])
            if exact in cands:
                return exact
        return None

    def resolve_type(self, text: str | None, ns: str) -> str | None:
        if not text:
            return None
        t = re.sub(r"\s+", " ", _NOISE.sub(" ", text)).strip().replace(" ", "")
        m = _WRAPPERS.match(t)
        if m:
            t = m.group(1)
        if "<" in t or t in ("auto", "") or not re.match(r"^[A-Za-z_][\w:]*$", t):
            return None
        return self.resolve_class(t, ns)

    def type_record(self, rec: dict | None, ns: str) -> str | None:
        """grove-map field / return type record -> class id (refs when one class is held, else the text)."""
        if not rec or rec.get("holding") not in _HOLDS_ONE:
            return None
        refs = [r for r in rec.get("refs", ()) if r in self.classes]
        return refs[0] if len(refs) == 1 else self.resolve_type(rec.get("text"), ns)

    def _lineage(self, cid: str):
        """The class then its bases, breadth first (where a member is looked up)."""
        seen, queue = set(), [cid]
        while queue:
            c = queue.pop(0)
            if c in seen:
                continue
            seen.add(c)
            yield c
            queue.extend(self.bases.get(c, ()))

    def method_owner(self, cid: str, name: str) -> str | None:
        """Class (cid or a base) that declares method `name`."""
        for c in self._lineage(cid):
            if name in self.methods.get(c, {}):
                return c
        return None

    @staticmethod
    def _ns_of(cid: str) -> str:
        return cid.rsplit("::", 1)[0] if "::" in cid else ""

    def constant(self, arg: list, ns: str) -> str | None:
        """Packet / view name argument -> its string value (literal, or a constant found by lookup)."""
        if arg[0] == "str":
            return arg[1]
        if arg[0] != "sym":
            return None
        name = arg[1]
        cands = [q for q in self.const_short.get(name.rsplit("::", 1)[-1], ()) if q == name or q.endswith("::" + name)]
        q = self._closest(sorted(cands), name, ns)
        if q is None and cands and len({self.constants[c] for c in cands}) == 1:
            q = sorted(cands)[0]          # several declarations of the same value: the name is not ambiguous
        return self.constants.get(q) if q else None

    # ---------- calls ----------
    # A receiver is resolved to (class, hops): `hops` are the (class, writable) pairs reached through a POINTER
    # or REFERENCE on the way (`m_direct->` reaches (harbor::Dock, True); a view handle gives a const pointer,
    # writable False). Owning by value is not a hop: `r.body.bx()` calls an object the caller holds itself,
    # whatever block that class was attached to. convert.py decides which hops make a direct call.
    def _hold(self, rec: dict | None, ns: str) -> tuple[str | None, tuple]:
        t = self.type_record(rec, ns)
        if t and rec.get("holding") in ("raw_ptr", "reference"):
            return t, ((t, not _is_const(rec.get("text", ""))),)
        return t, ()

    def type_of(self, recv: list, fn: FnDef, env: dict[str, str]) -> tuple[str | None, tuple[str, ...]]:
        k = recv[0]
        if k == "this":
            return fn.cls, ()
        if k == "id":
            if recv[1] in env:
                text = env[recv[1]]
                cls = self.resolve_type(text, fn.ns)
                return cls, (((cls, not _is_const(text)),) if cls and ("*" in text or "&" in text) else ())
            if not fn.cls:
                return None, ()
            return self._field(fn.cls, recv[1], ())
        if k == "field":
            base, hops = self.type_of(recv[1], fn, env)
            return self._field(base, recv[2], hops) if base else (None, ())
        if k == "call":
            base, hops = self.type_of(recv[1], fn, env)
            return self._returned(base, recv[2], hops) if base else (None, ())
        if k == "fcall" and fn.cls and "::" not in recv[1]:
            return self._returned(fn.cls, recv[1], ())
        return None, ()

    def _field(self, cid: str, name: str, hops: tuple) -> tuple[str | None, tuple[str, ...]]:
        for c in self._lineage(cid):
            if name in self.fields.get(c, {}):
                t, hop = self._hold(self.fields[c][name], self._ns_of(c))
                return t, hops + hop
        return None, ()

    def _returned(self, cid: str, name: str, hops: tuple) -> tuple[str | None, tuple[str, ...]]:
        owner = self.method_owner(cid, name)
        if not owner:
            return None, ()
        t, hop = self._hold(self.methods[owner][name], self._ns_of(owner))
        return t, hops + hop

    def env_of(self, fn: FnDef) -> dict[str, str]:
        env = {name: ty for name, ty in fn.fact["params"]}
        env.update({name: ty for name, ty in fn.fact["locals"]})
        return env

    def callee(self, call: list, fn: FnDef, env: dict[str, str]) -> tuple[str, str, tuple[str, ...]] | None:
        """("member", "<class>::<method>", hops) or ("function", "<qualified free function>", ()), or None.

        A static call `Cls::m()` hops onto Cls by definition (it names the other block's code directly)."""
        kind = call[1]
        if kind == "member":
            t, hops = self.type_of(call[2], fn, env)
            owner = self.method_owner(t, call[3]) if t else None
            return ("member", f"{owner}::{call[3]}", hops) if owner else None
        name = call[2]
        if kind == "qual":
            scope, short = name.rsplit("::", 1)
            cls = self.resolve_class(scope, fn.ns)
            if cls is not None:
                owner = self.method_owner(cls, short)
                return ("member", f"{owner}::{short}", ((cls, True),)) if owner else None
            return self._free(name, fn.ns, fn.file)
        if fn.cls is not None:
            owner = self.method_owner(fn.cls, name)
            if owner:
                return ("member", f"{owner}::{name}", ())
        return self._free(name, fn.ns, fn.file)

    def _free(self, name: str, ns: str, file: str | None = None) -> tuple[str, str, tuple] | None:
        # a file-local helper of the calling file (anonymous namespace, static) that the written name can denote
        # hides every public namesake: the call stays in the file — resolving it to a function of another block
        # would draw a dependency that is not. `f()` matches any local `f`; `a::f()` only a local `...a::f`.
        if file is not None and any(q == name or q.endswith("::" + name) or "::" not in name
                                    for q in self.local.get((file, name.rsplit("::", 1)[-1]), ())):
            return None
        cands = sorted(q for q in self.free_short.get(name.rsplit("::", 1)[-1], ()) if q == name or q.endswith("::" + name))
        q = self._closest(cands, name, ns)
        return ("function", q, ()) if q else None
