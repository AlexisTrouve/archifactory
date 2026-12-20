"""The viewer's build step, without a browser: code read at `source.commit`, reasons when it cannot be.

WHAT : a bundle embeds only the code lines the viewer can show, read from a git checkout AT the model's commit;
       every way the text can be unreadable (no checkout given, not a git repo, unknown commit, file absent at
       the commit) becomes a stated reason; the standalone page carries no network reference.
WHY  : the code level must show the code the model was extracted from — or say why not, never draw nothing;
       and the viewer must run with no network at all.
HOW  : a throw-away git repository (hooks disabled: the machine's global hooks are not this test's subject)
       stands in for the bakery checkout; the model's `source.commit` is pointed at its HEAD.
"""
from __future__ import annotations

import copy
import re
import subprocess

from archifactory.viewer.bundle import build_bundle, read_code, standalone_html, wanted_ranges


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=", "-c", "user.name=t",
                           "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def test_code_absent_without_a_checkout_says_why(bakery):
    code = read_code(bakery, None)
    assert code["status"] == "absent" and "--source-root" in code["reason"]


def test_not_a_git_repository_says_why(bakery, tmp_path):
    code = read_code(bakery, tmp_path)
    assert code["status"] == "absent" and "pas un dépôt git" in code["reason"]


def test_code_is_read_at_the_commit(bakery, tmp_path):
    repo = tmp_path / "bakery"
    oven = repo / "src" / "modules" / "Oven" / "OvenModule.cpp"
    oven.parent.mkdir(parents=True)
    oven.write_text("".join(f"// line {i}\n" for i in range(1, 121)), encoding="utf-8")
    git(tmp_path, "init", "-q", str(repo))
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "fixture")
    head = git(repo, "rev-parse", "HEAD")
    model = copy.deepcopy(bakery)
    model["extracted"]["source"]["commit"] = head
    # a later edit must NOT leak in: the text is read at the commit, not in the working tree
    oven.write_text("changed after the commit\n", encoding="utf-8")

    code = read_code(model, repo)
    assert code["status"] == "ok" and code["commit"] == head
    runs = code["files"]["src/modules/Oven/OvenModule.cpp"]
    lines = {start + i: text for start, chunk in runs for i, text in enumerate(chunk)}
    assert lines[75] == "// line 75"          # the « Bake » anchor line of the chain
    assert "src/modules/Shop/ShopModule.cpp" in code["missing"]

    wrong = copy.deepcopy(model)
    wrong["extracted"]["source"]["commit"] = "0" * 40
    absent = read_code(wrong, repo)
    assert absent["status"] == "absent" and "0" * 40 in absent["reason"]


def test_wanted_ranges_are_merged_and_sorted():
    model = {"extracted": {"units": [
        {"kind": "member", "origin": {"file": "a.cpp", "line": 10, "endLine": 20}},
        {"kind": "member", "origin": {"file": "a.cpp", "line": 15, "endLine": 30}},
        {"kind": "function", "origin": {"file": "a.cpp", "line": 31, "endLine": 32}},
        {"kind": "member", "origin": {"file": "a.cpp", "line": 50}},
        {"kind": "class", "origin": {"file": "b.cpp", "line": 1}},
    ], "ports": []}, "chains": []}
    assert wanted_ranges(model) == {"a.cpp": [(10, 32), (50, 50)]}


def test_standalone_page_has_no_network_reference(bakery):
    html = standalone_html(build_bundle(bakery, None, name="bakery.archifactory.json"))
    assert "<script src=" not in html
    assert not re.search(r"""(src|href)\s*=\s*["'](https?:)?//""", html)
    assert "@import" not in html and "url(http" not in html
    # the embedded JSON cannot close its own script element
    payload = html.split('<script id="af-bundle" type="application/json">', 1)[1].split("</script>", 1)[0]
    assert "<" not in payload
