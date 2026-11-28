"""`./tut translation update <id> <lang> [--explainer]`: translate only what changed.

`./tut translation draft` writes the whole translation again: minutes per file,
and reviewed sentences come back reworded. When a translation exists, this
command keeps it and sends only the changed blocks to the AI:

1. Split the previous English, the previous translation and the new English
   into blocks (text between blank lines; a fenced code block and a generated
   `<!-- tut:... -->` region are one block each).
2. The previous English and the previous translation must have the same shape
   block by block (heading, code, region, table, text), or there is nothing to
   line the change up with: use `draft` then.
3. Diff the previous English against the new English. An unchanged block keeps
   its translation byte for byte. A changed or new block goes to the AI, with
   its previous English and previous translation when there is one. Generated
   regions, HTML comments and code without comments are copied, not translated.
4. The result passes the same checks as a full draft before it is written.

The "previous English" is the README the translation was made from. It is
looked for in build/translations/ (saved by draft and update), then on the
base branch, then in HEAD; for a README it must hash to the `sha=` of the
translation's marker.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import project, translate
from .model import REPO_ROOT, Tutorial

FENCE_RE = re.compile(r"^\s*(```|~~~)")
REGION_OPEN_RE = re.compile(r"^\s*<!--\s*tut:(?P<kind>[a-z-]+)[^>]*-->\s*$")
REGION_CLOSE_RE = re.compile(r"^\s*<!--\s*/tut\s*-->\s*$")
GENERATED = {"header", "setup", "include", "use", "catalog", "collection", "learning-path"}
EXPLAINER_LAST = "Based on a run of "
MARKER_LINE_RE = re.compile(r"^<!--\s*tut-(?:explainer|translation)\s[^>]*-->\s*$")


class UpdateError(Exception):
    pass


@dataclass
class Block:
    text: str        # the block's lines, without the blank lines after it
    sep: str         # the blank lines that follow ("" at the end of the file)

    @property
    def kind(self) -> str:
        first = self.text.split("\n", 1)[0]
        if FENCE_RE.match(first):
            return "code"
        m = REGION_OPEN_RE.match(first)
        if m and m.group("kind") != "define":
            return "region"
        if first.lstrip().startswith("<!--") and "\n" not in self.text.strip():
            return "comment"
        if first.startswith("#"):
            return "heading" + str(len(first) - len(first.lstrip("#")))
        if first.lstrip().startswith("|"):
            return "table"
        return "text"


def split_blocks(text: str) -> list[Block]:
    """Blocks of a Markdown file. Blank lines inside a fenced code block or a
    generated region do not end the block. `"".join(b.text + b.sep ...)` gives
    the text back."""
    blocks: list[Block] = []
    cur: list[str] = []
    fence = None      # the fence string we are inside
    region = False    # inside a generated region
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        inside = fence is not None or region
        if not line.strip() and not inside:
            if cur:
                j = i
                while j < len(lines) and not lines[j].strip():
                    j += 1
                sep = "\n" * (j - i + 1) if j < len(lines) else "\n"
                blocks.append(Block("\n".join(cur), sep))
                cur = []
                i = j
                continue
            i += 1
            continue
        if not inside and not cur and MARKER_LINE_RE.match(line) and i + 1 < len(lines) and lines[i + 1].strip():
            blocks.append(Block(line, "\n"))      # the marker line, apart from the title under it
            i += 1
            continue
        cur.append(line)
        if fence is not None:
            if line.strip().startswith(fence) and line.strip() == fence:
                fence = None
        elif region:
            if REGION_CLOSE_RE.match(line):
                region = False
        else:
            m = FENCE_RE.match(line)
            if m:
                fence = m.group(1)
            else:
                r = REGION_OPEN_RE.match(line)
                if r and r.group("kind") != "define" and len(cur) == 1:
                    region = True
        i += 1
    if cur:
        blocks.append(Block("\n".join(cur), ""))
    return blocks


def join_blocks(blocks: list[Block]) -> str:
    return "".join(b.text + b.sep for b in blocks)


def _has_comment(code: str) -> bool:
    return any(l.strip().startswith("#") or re.search(r"\s#\s", l) for l in code.split("\n")[1:-1])


def _copied(b: Block, explainer: bool) -> bool:
    """A block that is the same in every language."""
    if b.kind in ("region", "comment"):
        return True
    if b.kind == "code":
        return explainer or not _has_comment(b.text)
    return explainer and b.text.startswith(EXPLAINER_LAST)


@dataclass
class Plan:
    blocks: list            # Block (already final) or int (index into `items`)
    items: list[dict]       # what the AI has to translate
    kept: int               # translated blocks reused unchanged


def plan(old_en: str, old_tr: str, new_en: str, explainer: bool = False) -> Plan:
    a, t, b = split_blocks(old_en), split_blocks(old_tr), split_blocks(new_en)
    if [x.kind for x in a] != [x.kind for x in t]:
        n = next((i for i, (x, y) in enumerate(zip(a, t)) if x.kind != y.kind), min(len(a), len(t)))
        raise UpdateError(
            f"the previous English and the translation do not line up at block {n + 1} of "
            f"{len(a)}/{len(t)} ({a[n].text[:50]!r} vs {t[n].text[:50]!r}): translate the whole "
            "file once with `./tut translation draft`" if n < min(len(a), len(t)) else
            f"the previous English has {len(a)} blocks and the translation {len(t)}: translate "
            "the whole file once with `./tut translation draft`")
    out, items, kept = [], [], 0
    sm = difflib.SequenceMatcher(None, [x.text for x in a], [x.text for x in b], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                nb = b[j1 + k]
                # a generated region is taken from the English: `./tut sync` writes the
                # language's own text into it afterwards, as after a full draft
                out.append(Block(nb.text if nb.kind == "region" else t[i1 + k].text, nb.sep))
                kept += 0 if _copied(nb, explainer) else 1
            continue
        paired = tag == "replace" and i2 - i1 == j2 - j1
        for k, j in enumerate(range(j1, j2)):
            nb = b[j]
            if _copied(nb, explainer):
                out.append(Block(nb.text, nb.sep))
                continue
            item = {"english": nb.text}
            if paired and t[i1 + k].kind == nb.kind:
                item["previous_english"] = a[i1 + k].text
                item["previous_translation"] = t[i1 + k].text
            items.append(item)
            out.append((len(items) - 1, nb.sep))
    return Plan(out, items, kept)


def build_prompt(items: list[dict], lang: str, proj: "project.Project | None", explainer: bool) -> str:
    name = translate.LANG_NAMES.get(lang, lang)
    keep = proj.keep_english() if proj else list(project.COMMON_GLOSSARY)
    what = "teaching page about a tutorial" if explainer else "tutorial README"
    return f"""You update the {name} translation of a {what}. Only the blocks below changed; the
rest of the translation stays as it is, so your blocks must fit into it.

Each item has `english` (the new text). Some also have `previous_english` and
`previous_translation`: then change the previous translation only where the
English changed, and keep its other words, its terms and its style. Without
them, translate the block.

A program checks your output; if any rule is broken everything is discarded.
1. Translate prose, headings, list and table text, link text and image alt text.
2. In a fenced code block translate ONLY comment text (after `#`); keep every
   command, flag, path, YAML key and value, and the fence lines exactly.
3. Keep HTML tags and comments, `inline code`, and link and image targets (the
   part in parentheses) exactly. Keep the number of heading `#` and table columns.
4. Keep these names in English: {", ".join(keep)}.
5. Names shown on a screen (Grafana panels, dashboard sections) stay as the
   screen shows them.
6. One output string per item, in order; do not merge, split or drop items.
Use a natural technical {name} style for engineers.
{translate.LANG_STYLE.get(lang, "")}

Output exactly three parts and nothing else:
{translate.BEGIN}
<a JSON array of {len(items)} strings>
{translate.END}

=== items (JSON) ===
{json.dumps(items, ensure_ascii=False, indent=1)}"""


def apply(p: Plan, answers: list[str]) -> str:
    if not isinstance(answers, list) or len(answers) != len(p.items) or \
            not all(isinstance(x, str) and x.strip() for x in answers):
        raise UpdateError(f"the AI returned {len(answers) if isinstance(answers, list) else 'no'} "
                          f"blocks for {len(p.items)}")
    out = []
    for x in p.blocks:
        if isinstance(x, Block):
            out.append(x)
        else:
            n, sep = x
            out.append(Block(answers[n].strip("\n"), sep))
    return join_blocks(out)


# ------------------------------------------------------------- the files
def _git_show(root: Path, ref: str, rel: str) -> str | None:
    r = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=root, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def source_cache(root: Path, t: Tutorial, lang: str, explainer: bool) -> Path:
    """Where draft and update keep the English a translation was made from."""
    kind = "explainer" if explainer else "README"
    return root / "build" / "translations" / "source" / f"{t.id}.{lang}.{kind}.md"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def remember_source(root: Path, t: Tutorial, lang: str, explainer: bool, english: str) -> None:
    """Keep the English next to the hash of the translation made from it: the
    pair is only used again while the translation file is still that one
    (build/ does not follow a branch switch, a pull or an edit by hand)."""
    tr_path = t.explainer(lang) if explainer else t.readme(lang)
    p = source_cache(root, t, lang, explainer)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(english)
    p.with_suffix(".for").write_text(_digest(tr_path.read_text()) if tr_path.exists() else "")


def _remembered(root: Path, t: Tutorial, lang: str, explainer: bool, current_translation: str) -> str | None:
    p = source_cache(root, t, lang, explainer)
    mark = p.with_suffix(".for")
    if p.exists() and mark.exists() and mark.read_text().strip() == _digest(current_translation):
        return p.read_text()
    return None


def previous_english(root: Path, t: Tutorial, lang: str, explainer: bool, base: str,
                     marker_sha: str | None) -> tuple[str, str]:
    """(text, where it came from) of the English the translation was made from."""
    from . import lint
    en_path = t.explainer("en") if explainer else t.readme("en")
    tr_path = t.explainer(lang) if explainer else t.readme(lang)
    en_rel, tr_rel = (p.relative_to(root).as_posix() for p in (en_path, tr_path))
    cached = _remembered(root, t, lang, explainer, tr_path.read_text())
    cands = [(cached, "build/translations (the last draft or update)")] if cached is not None else []
    for ref in (base, "HEAD"):
        # A git ref carries the English only if its translation is the one we have.
        en, tr = _git_show(root, ref, en_rel), _git_show(root, ref, tr_rel)
        if en is not None and (explainer is False or tr == tr_path.read_text()):
            cands.append((en, ref))
    for text, where in cands:
        if explainer or marker_sha is None or lint.source_hash(text) == marker_sha:
            return text, where
    raise UpdateError(
        f"cannot find the English that {tr_rel} was translated from "
        f"(marker sha={marker_sha}; looked in build/translations, {base} and HEAD). Pass --base "
        "<ref> of the commit where both matched, or translate the whole file with "
        "`./tut translation draft`")


EXPLAINER_MARKER_RE = re.compile(r"^<!--\s*tut-explainer\s[^>]*-->\s*$")


def _check_explainer(src: str, out: str) -> list[str]:
    fences = lambda t: re.findall(r"```.*?```", t, re.S)
    targets = lambda t: re.findall(r"\]\(([^)]+)\)", t)
    heads = lambda t: [l.split()[0] for l in t.splitlines() if l.startswith("#")]
    probs = []
    if fences(out) != fences(src):
        probs.append("code blocks changed")
    if targets(out) != targets(src):
        probs.append("image or link targets changed")
    if heads(out) != heads(src):
        probs.append("heading structure changed")
    if out.strip().splitlines()[-1] != src.strip().splitlines()[-1]:
        probs.append("last line changed")
    return probs


@dataclass
class UpdateResult:
    ok: bool
    message: str
    path: Path | None = None


def update_one(t: Tutorial, lang: str, tr: "translate.Translator", root: Path | None = None,
               explainer: bool = False, base: str = "origin/main") -> UpdateResult:
    from . import generate, lint
    root = root or REPO_ROOT
    en_path = t.explainer("en") if explainer else t.readme("en")
    tr_path = t.explainer(lang) if explainer else t.readme(lang)
    if not en_path.exists() or not tr_path.exists():
        return UpdateResult(False, f"{tr_path.relative_to(root)} does not exist yet: start with "
                                   f"`./tut translation draft {t.id} {lang}`")
    new_en, old_tr = en_path.read_text(), tr_path.read_text()
    marker_sha = None
    if not explainer:
        m = lint.TRANSLATION_RE.search(old_tr)
        marker_sha = m.group(2) if m else None
        old_tr = lint.TRANSLATION_RE.sub("", old_tr, count=1).lstrip("\n")
        if marker_sha and lint.source_hash(new_en) == marker_sha:
            return UpdateResult(True, "already up to date with README.md", tr_path)
    try:
        old_en, where = previous_english(root, t, lang, explainer, base, marker_sha)
        if old_en == new_en:
            return UpdateResult(True, f"nothing changed since {where}", tr_path)
        p = plan(old_en, old_tr, new_en, explainer)
        answers: list[str] = []
        if p.items:
            raw = translate.extract(translate.run(tr, build_prompt(p.items, lang, project.load(root), explainer)))
            try:
                answers = json.loads(raw)
            except json.JSONDecodeError as e:
                raise UpdateError(f"the AI did not return a JSON array ({e})") from None
        text = apply(p, answers)
    except (UpdateError, translate.TranslationError, subprocess.TimeoutExpired) as e:
        return UpdateResult(False, str(e))
    problems = _check_explainer(new_en, text) if explainer else translate.check(new_en, text)
    if problems:
        rej = root / "build" / "translations" / f"{t.id}.{lang}{'.explainer' if explainer else ''}.rejected.md"
        rej.parent.mkdir(parents=True, exist_ok=True)
        rej.write_text(text)
        return UpdateResult(False, "rejected, nothing written: " + "; ".join(problems), rej)
    if explainer:
        lines = text.split("\n")
        if EXPLAINER_MARKER_RE.match(lines[0]):
            # a changed text: a person has not read it yet
            lines[0] = f"<!-- tut-explainer source=README.md sha=0 by={tr.name} reviewed=no -->"
        tr_path.write_text("\n".join(lines))
        path = tr_path
    else:
        path = lint.write_draft(t, lang, text, tr.name)
        generate.sync(root)
    remember_source(root, t, lang, explainer, new_en)
    return UpdateResult(True, f"wrote {path.relative_to(root)}: {len(p.items)} block(s) translated, "
                              f"{p.kept} kept (old English from {where}); AI draft, not reviewed", path)
