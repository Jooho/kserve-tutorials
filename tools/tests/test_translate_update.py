"""`./tut translation update`: only the changed blocks go to the AI (backlog B23)."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from tut import generate, lint, translate, translate_update as tu
from tut.model import load_tutorials
from test_rules import GOOD_README, make_env, make_tut  # noqa: E402

# Answers every item with "KO:" + its English, and says what it was given.
FAKE = r'''
import json, sys
prompt = sys.stdin.read()
items = json.loads(prompt.split("=== items (JSON) ===\n", 1)[1])
open(sys.argv[1], "w").write(json.dumps(items))
out = [("KO+ " if "previous_translation" in i else "KO: ") + i["english"] for i in items]
if len(sys.argv) > 2 and sys.argv[2] == "short":
    out = out[:-1]
print("<<<TUT-TRANSLATION-BEGIN>>>\n" + json.dumps(out) + "\n<<<TUT-TRANSLATION-END>>>")
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script, seen = tmp_path / "fake.py", tmp_path / "seen.json"
    script.write_text(FAKE)

    def use(mode=""):
        monkeypatch.setenv("TUT_TRANSLATOR", f"cmd:{sys.executable} {script} {seen} {mode}")
        return translate.configured()
    use.seen = lambda: json.loads(seen.read_text())
    return use


def git(root, *a):
    return subprocess.run(["git", *a], cwd=root, check=True, capture_output=True, text=True).stdout


def translated(repo, tid="a", readme=GOOD_README + "\nFirst paragraph.\n\nSecond paragraph.\n"):
    """A tutorial with a reviewed Korean README, committed: (tutorial, its directory)."""
    make_env(repo)
    d = make_tut(repo, tid, readme)
    generate.sync(repo)
    t = load_tutorials(repo)[0]
    ko = (d / "README.md").read_text().replace("First paragraph.", "첫 문단.").replace("Second paragraph.", "둘째 문단.")
    lint.write_draft(t, "ko", ko, "codex")
    lint.mark_translation(t, "ko")
    generate.sync(repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return load_tutorials(repo)[0], d


# ------------------------------------------------------------------ blocks
def test_blocks_round_trip_and_keep_code_and_regions_whole():
    text = ("<!-- tut-translation source=README.md sha=abc -->\n# T\n\n<!-- tut:header -->\n\n> generated\n\n<!-- /tut -->\n\n"
            "Text one\nstill one.\n\n\n```bash run\necho a\n\necho b\n```\n\n| a | b |\n|---|---|\n\n<!-- a comment -->\n\nlast\n")
    b = tu.split_blocks(text)
    assert tu.join_blocks(b) == text
    assert [x.kind for x in b] == ["comment", "heading1", "region", "text", "code", "table", "comment", "text"]
    assert b[2].text.endswith("<!-- /tut -->") and "\n\necho b" in b[4].text
    assert tu.join_blocks(tu.split_blocks("no newline at the end")) == "no newline at the end"


def test_plan_keeps_unchanged_blocks_and_pairs_changed_ones():
    old_en = "# T\n\nOne.\n\nTwo.\n\n```bash\nls\n```\n\n<!-- tut:header -->\nv1\n<!-- /tut -->\n\nGone.\n"
    old_tr = "# 티\n\n하나.\n\n둘.\n\n```bash\nls\n```\n\n<!-- tut:header -->\nv1 ko\n<!-- /tut -->\n\n사라짐.\n"
    new_en = "# T\n\nOne.\n\nTwo, changed.\n\nBrand new.\n\n```bash\nls -l\n```\n\n<!-- tut:header -->\nv2\n<!-- /tut -->\n"
    p = tu.plan(old_en, old_tr, new_en)
    assert p.kept == 2                                         # the title and "One."
    assert [set(i) for i in p.items] == [{"english", "previous_english", "previous_translation"}, {"english"}] \
        or [i["english"] for i in p.items] == ["Two, changed.", "Brand new."]
    assert [i["english"] for i in p.items] == ["Two, changed.", "Brand new."]
    out = tu.apply(p, ["둘, 바뀜.", "새 문단."])
    assert out == ("# 티\n\n하나.\n\n둘, 바뀜.\n\n새 문단.\n\n```bash\nls -l\n```\n\n"          # code without comments: copied
                   "<!-- tut:header -->\nv2\n<!-- /tut -->\n")                                   # region: copied, sync redoes it
    assert "사라짐" not in out
    with pytest.raises(tu.UpdateError, match="returned 1 blocks for 2"):
        tu.apply(p, ["only one"])


def test_plan_refuses_a_translation_that_does_not_line_up():
    with pytest.raises(tu.UpdateError, match="do not line up|blocks and the translation"):
        tu.plan("# T\n\nOne.\n\nTwo.\n", "# 티\n\n하나 둘.\n", "# T\n\nOne.\n\nTwo!\n")
    with pytest.raises(tu.UpdateError, match="do not line up"):
        tu.plan("# T\n\nOne.\n", "하나.\n\n# 티\n", "# T\n\nOne!\n")


# ------------------------------------------------------------------ README
def test_update_translates_only_the_changed_block(tmp_path, fake):
    t, d = translated(tmp_path)
    before = (d / "README.ko.md").read_text()
    (d / "README.md").write_text((d / "README.md").read_text().replace("Second paragraph.", "Second paragraph, now longer."))
    assert lint.translation_state(load_tutorials(tmp_path)[0], "ko") == "behind"
    r = tu.update_one(load_tutorials(tmp_path)[0], "ko", fake(), tmp_path, base="HEAD")
    assert r.ok and "1 block(s) translated" in r.message, r.message
    seen = fake.seen()
    assert len(seen) == 1 and seen[0]["english"] == "Second paragraph, now longer."
    assert seen[0]["previous_english"] == "Second paragraph." and seen[0]["previous_translation"] == "둘째 문단."
    after = (d / "README.ko.md").read_text()
    assert "KO+ Second paragraph, now longer." in after and "첫 문단." in after and "둘째 문단." not in after
    strip = lambda s: [l for l in s.split("\n") if "tut-translation" not in l and "Second" not in l and "둘째" not in l]
    assert strip(after) == strip(before)                        # every other line is byte for byte the same
    assert lint.translation_state(load_tutorials(tmp_path)[0], "ko") == "draft"
    # a second change: the English of the first update is not in git, it comes from build/translations
    (d / "README.md").write_text((d / "README.md").read_text().replace("First paragraph.", "First paragraph!"))
    r = tu.update_one(load_tutorials(tmp_path)[0], "ko", fake(), tmp_path, base="HEAD")
    assert r.ok and "build/translations" in r.message, r.message
    assert [i["english"] for i in fake.seen()] == ["First paragraph!"]
    assert "KO+ Second paragraph, now longer." in (d / "README.ko.md").read_text()
    r = tu.update_one(load_tutorials(tmp_path)[0], "ko", fake(), tmp_path, base="HEAD")
    assert r.ok and "already up to date" in r.message


def test_update_rejects_a_bad_answer_and_an_unknown_source(tmp_path, fake):
    t, d = translated(tmp_path)
    ko = (d / "README.ko.md").read_text()
    (d / "README.md").write_text((d / "README.md").read_text().replace("Second paragraph.", "Second!"))
    r = tu.update_one(load_tutorials(tmp_path)[0], "ko", fake("short"), tmp_path, base="HEAD")
    assert not r.ok and "returned 0 blocks for 1" in r.message
    assert (d / "README.ko.md").read_text() == ko               # nothing written
    # the English the translation was made from cannot be found: say so, do not guess
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "English moved on")
    r = tu.update_one(load_tutorials(tmp_path)[0], "ko", fake(), tmp_path, base="HEAD")
    assert not r.ok and "cannot find the English" in r.message and "translation draft" in r.message


def test_update_a_changed_code_block_is_copied_or_sent_by_its_comments(tmp_path, fake):
    t, d = translated(tmp_path, readme=GOOD_README + "\n```bash skip\n# a comment\nls\n```\n\n```bash skip\npwd\n```\n")
    en = (d / "README.md").read_text().replace("# a comment\nls", "# another comment\nls -l").replace("pwd", "pwd -P")
    (d / "README.md").write_text(en)
    p = tu.plan(git(tmp_path, "show", "HEAD:tutorials/a/README.md"),
                lint.TRANSLATION_RE.sub("", (d / "README.ko.md").read_text(), count=1).lstrip("\n"), en)
    assert len(p.items) == 1 and "# another comment" in p.items[0]["english"]     # the one with a comment
    r = tu.update_one(load_tutorials(tmp_path)[0], "ko", fake(), tmp_path, base="HEAD")
    assert not r.ok and "code block" in r.message     # the fake changed the code ("KO+ ```..."): the check catches it


# --------------------------------------------------------------- explainer
def test_update_explainer_keeps_marker_rules_and_resets_the_review(tmp_path, fake):
    t, d = translated(tmp_path)
    e = d / "explainer"
    e.mkdir()
    en = ("<!-- tut-explainer source=README.md sha=0 by=claude reviewed=yes -->\n# T: how it works\n\n## In one picture\n\n"
          "![alt](flow.svg)\n\nOne.\n\n```bash\nkubectl get pods\n```\n\nBased on a run of a with KServe v0.18.0 on 2026-01-01.\n")
    (e / "index.md").write_text(en)
    (e / "index.ko.md").write_text(en.replace("by=claude", "by=codex").replace("# T: how it works", "# T: 동작 원리")
                                   .replace("## In one picture", "## 그림 하나로").replace("One.", "하나."))
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "explainer")
    (e / "index.md").write_text(en.replace("One.", "One, changed.").replace("v0.18.0 on 2026-01-01", "v0.20.0 on 2026-11-27"))
    r = tu.update_one(load_tutorials(tmp_path)[0], "ko", fake(), tmp_path, explainer=True, base="HEAD")
    assert r.ok and "1 block(s) translated" in r.message, r.message
    ko = (e / "index.ko.md").read_text()
    assert ko.splitlines()[0] == "<!-- tut-explainer source=README.md sha=0 by=cmd reviewed=no -->"
    assert "# T: 동작 원리" in ko and "## 그림 하나로" in ko and "KO+ One, changed." in ko
    assert ko.strip().splitlines()[-1] == "Based on a run of a with KServe v0.20.0 on 2026-11-27."   # stays English


def test_a_remembered_source_is_not_used_for_another_translation(tmp_path, fake):
    """build/ does not follow git: after the explainer pages changed some other
    way, the English saved by an earlier update must not be lined up with them."""
    t, d = translated(tmp_path)
    e = d / "explainer"
    e.mkdir()
    page = lambda *paras: "<!-- tut-explainer source=README.md sha=0 by=x reviewed=yes -->\n# T\n\n" + "\n\n".join(paras) + "\n\nBased on a run of a.\n"
    (e / "index.md").write_text(page("A.", "B.", "C."))
    (e / "index.ko.md").write_text(page("A-ko.", "B-ko.", "C-ko."))
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "explainer")
    (e / "index.md").write_text(page("A.", "B!", "C."))
    assert tu.update_one(load_tutorials(tmp_path)[0], "ko", fake(), tmp_path, explainer=True, base="HEAD").ok
    # both pages are rewritten by something else (a new draft, another branch) and committed
    (e / "index.md").write_text(page("A.", "C.", "D."))
    (e / "index.ko.md").write_text(page("A-ko.", "C-ko.", "D-ko."))
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "rewritten")
    (e / "index.md").write_text(page("A.", "C.", "D!"))
    r = tu.update_one(load_tutorials(tmp_path)[0], "ko", fake(), tmp_path, explainer=True, base="HEAD")
    assert r.ok and "old English from HEAD" in r.message, r.message      # not from build/translations
    ko = (e / "index.ko.md").read_text()
    assert "\n\nA-ko.\n\nC-ko.\n\nKO+ D!\n\n" in ko and "D-ko" not in ko and "B-ko" not in ko and "B!" not in ko
