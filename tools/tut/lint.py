"""`./tut lint`: the rules. Every rule has a stable code so docs, CI output and
reviews can refer to it. Errors fail CI; warnings are printed only.

Tutorial metadata
  T001 tutorial.yaml missing / invalid against schema/tutorial.schema.json
  T002 `id` must equal the directory name
  T003 `env` must reference an existing envs/<name>/<version>
  T004 versions.default must be listed in versions.tested
  T005 every tested version must be supported by the env profile (versions.min/max)
  T006 deprecated/archived tutorials need a `deprecation` block
  T007 stable tutorials must use a frozen env profile
  T008 env_options must be options the env declares, with allowed values
  T009 a tested version is newer than the pinned product version (project.yaml `version`)

Documents (README.md and translations)
  D001 shell code blocks need exactly one role: run | verify | cleanup | skip
  D002 generated regions are stale -> run `./tut sync`
  D003 hard-coded product version (project.yaml name + vX.Y) outside generated regions
  D004 broken relative link or image
  D005 tut:include must point inside the tutorial directory
  D006 the tut:setup region must exist and come before any other run/verify block
  D007 non-draft tutorials need at least one `verify` block and one `cleanup` block
  D008 README for a declared language is missing
  D009 malformed markup (unclosed fence / region, unknown fence tokens)
  D010 translation marker missing or translation is stale (stale = warning)
  D011 translation must have the same sequence of shell block roles as README.md
  D012 steps must be safe to run twice (no `kubectl create` without --dry-run,
       `helm install`, `>>`, `kubectl delete` without --ignore-not-found) unless
       the block is marked `once`; warning for drafts
  D013 the UI terminal's aliases (k, kc) must not appear in README blocks
  D015 README images: <a href="X" target="_blank"><img src="X" width="720" alt="..."></a>
       (fixed width, full size in a new tab), not ![..](X)
  D014 shared steps (tut:define / tut:use, PoC): one definition per name, `use`
       an existing name, no markers inside a definition, do not use your own
  D016 README.md needs a "What you will learn" list before the first `## `
       heading: what the reader will understand, not the commands (warning)
  D017 a pipe whose reader stops early (`| grep -q`, `| grep -m N`, `| head`)
       after a command that can print a lot: with pipefail the writer dies of
       SIGPIPE (exit 141) and a true check fails (CI-007; warning). Also in
       env scripts (E004) and lib scripts (L006)

Explainers (tutorials/<id>/explainer/, AI-written, never executed; tut/explain.py)
  X001 explainer/index.md missing, or its first line is not the AI marker
  X002 no run / verify / cleanup blocks in an explainer
  X003 broken relative link or image in an explainer
  X004 unsafe SVG: <script>, on*= handlers, foreignObject, external href / url()
  X005 AI explainer not reviewed yet, or README.md changed since (warning)

Revisions (tutorials/<id>/revisions/vX.Y/, docs/rfc/0002-tutorial-revisions.md)
  R001 a revision's tutorial.yaml: valid, `frozen: true`, same id, default in tested,
       directory named after the newest minor it keeps (revisions/v0.18/);
       `frozen` only in revisions
  R002 a frozen revision was modified (compare with --base)
  R003 a revision may only use frozen env and lib parts
  R004 a version removed from a tutorial's versions.tested (compare with --base)
       must be in one of its revisions (./tut revision start)
  R005 a version is tested by two variants of one tutorial (which one would run?)

Catalog (catalog/)
  G001 every tag must be listed in catalog/tags.yaml (suggests the closest one)
  G002 catalog/tags.yaml invalid (schema, unknown group)
  C001 collection invalid (schema, id = file name)
  C002 collection member is not a tutorial
  C003 collection lists a tutorial twice
  C004 collection member is archived and has no replacement (warning)
  C005 a collection (learning path) needs at least 2 members; until then the UI
       does not show it (warning)
  G003 every tutorial needs a group from catalog/groups.yaml
  O001 .github/CODEOWNERS is stale -> run `./tut sync`

Manifests
  M001 container images must be pinned (no `latest`, no missing tag)
  M002 an image listed in catalog/images.yaml must be the one listed for every
       product version the tutorial is tested with (one image per version)

Script modules (lib/<name>/v<N>)
  L001 module.yaml invalid, or a script is not executable
  L002 a tutorial calls lib/<module> without listing it in `uses`, or lists a missing module
  L003 a frozen module was modified (compare with --base)
  L004 stable tutorials must only use frozen modules
  L005 module is not used by any tutorial (warning)
  L006 = D017 in a module script (warning)

Project
  P001 project.yaml missing or invalid against schema/project.schema.json

Environment profiles
  E001 profile.yaml invalid, or setup.sh / teardown.sh / README.md missing or not executable
  E002 a frozen profile was modified (compare with --base)
  E003 profile is not used by any tutorial (warning)
  E004 = D017 in an env script (warning)
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import yaml

from . import catalog, generate, markdown, project, shared
from .model import (EXPLAINER_DIR, IMAGE_MINOR_RE, IMAGES_FILE, LANGS, MODULE_REF_RE, REPO_ROOT, REVISIONS_DIR,
                    VERSION_RE, Tutorial, image_repository, load_envs, load_images, load_modules,
                    load_revisions, load_schema, load_tutorials, minor, revision_name)

# An image reference with a registry host: host[:port]/path:tag
IMAGE_REF_RE = re.compile(
    r"(?<![\w./-])((?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?/[a-z0-9._/-]+(?::[A-Za-z0-9._-]+|@sha256:[0-9a-f]{12,}))")

TRANSLATION_RE = re.compile(
    r"<!--\s*tut-translation\s+source=(\S+)\s+sha=([0-9a-f]+)((?:\s+[a-z]+=\S+)*)\s*-->")


def hardcoded_version_re(name: str) -> re.Pattern:
    """`<product> ... v0.18.0` on one line, e.g. "KServe v0.18.0" (D003)."""
    return re.compile(re.escape(name) + r"[^\n]{0,60}?\bv\d+\.\d+(\.\d+)?\b", re.I)


NOT_IDEMPOTENT = [
    (re.compile(r"\bkubectl\s+create\s+(?!token\b)(?!.*--dry-run)"),
     "`kubectl create` fails with AlreadyExists the second time; use `kubectl apply` "
     "or `kubectl create ... --dry-run=client -o yaml | kubectl apply -f -`"),
    (re.compile(r"\bhelm\s+install\b"), "`helm install` fails the second time; use `helm upgrade --install`"),
    (re.compile(r"(?<![0-9&])>>"), "`>>` appends again on every run; write the whole file with `>`"),
    (re.compile(r"\bkubectl\s+delete\b(?!.*--ignore-not-found)"),
     "`kubectl delete` fails with NotFound the second time; add --ignore-not-found"),
]
# D017: a pipe reader that exits before reading everything (CI-007)
PIPE_SPLIT_RE = re.compile(r"(?<!\|)\|(?![|&])")
EARLY_EXIT_RE = re.compile(
    r"^(?:grep\b(?=[^|]*\s(?:-[A-Za-z]*[qm]|--quiet\b|--silent\b|--max-count\b))|head\b)")
SHORT_WRITER_RE = re.compile(r"^(?:echo|printf)\b")
EARLY_EXIT_MSG = ("the reader stops early, so with pipefail the writer can die of SIGPIPE "
                  "(exit 141) and a true check fails; use `| grep PATTERN >/dev/null`, or "
                  "`| grep PATTERN | tail -n 1` to show the line (CI-007)")


def _strip_comment(line: str) -> str:
    """The line without a trailing `# ...` comment (quote-aware)."""
    q = None
    for i, c in enumerate(line):
        if q:
            q = None if c == q else q
        elif c in "'\"":
            q = c
        elif c == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def early_exit_pipe(line: str) -> bool:
    """True when a pipe reader like `grep -q` / `grep -m1` / `head` follows a
    writer that is not a short echo/printf."""
    parts = [re.split(r";|&&|\|\||>", x)[0].strip() for x in PIPE_SPLIT_RE.split(_strip_comment(line))]
    return any(EARLY_EXIT_RE.match(parts[i]) and not SHORT_WRITER_RE.match(parts[i - 1])
               for i in range(1, len(parts)))


UI_ALIAS_RE = re.compile(r"(?:^|[|;&(]\s*|\$\(\s*)(k|kc)\s")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)|(?:src|href)=\"([^\"]+)\"")
MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)[^)]*\)")
IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)


@dataclass
class Finding:
    severity: str   # "error" | "warning"
    code: str
    path: Path
    line: int | None
    message: str

    def format(self, root: Path) -> str:
        rel = self.path.relative_to(root) if self.path.is_absolute() else self.path
        loc = f"{rel}:{self.line}" if self.line else f"{rel}"
        if os.environ.get("GITHUB_ACTIONS") == "true":
            ln = f",line={self.line}" if self.line else ""
            return f"::{self.severity} file={rel}{ln},title={self.code}::{self.message}"
        return f"{self.severity.upper():7} {self.code} {loc}: {self.message}"


def source_hash(en_text: str) -> str:
    """Hash of README.md with generated region bodies removed, so `./tut sync`
    alone never makes a translation stale."""
    stripped = markdown.replace_regions(en_text, lambda r: "")
    return hashlib.sha256(stripped.encode()).hexdigest()[:12]


def _logical_lines(code: str):
    """(1-based offset of the first physical line, text) with `\\` continuations
    joined and comment lines dropped."""
    buf, start = [], None
    for n, raw in enumerate(code.split("\n"), 1):
        if raw.lstrip().startswith("#") and not buf:
            continue
        start = start or n
        if raw.rstrip().endswith("\\"):
            buf.append(raw.rstrip()[:-1])
            continue
        buf.append(raw)
        yield start, " ".join(buf)
        buf, start = [], None
    if buf:
        yield start, " ".join(buf)


def _strip_code(text: str) -> list[tuple[int, str]]:
    """Lines outside fenced code blocks, with 1-based line numbers."""
    out, fence = [], None
    for n, line in enumerate(text.split("\n"), 1):
        m = markdown.FENCE_RE.match(line)
        if m:
            f = m.group("fence")
            if fence is None:
                fence = f
            elif f[0] == fence[0] and len(f) >= len(fence) and not m.group("info").strip():
                fence = None
            continue
        if fence is None:
            out.append((n, line))
    return out


def _region_lines(doc: markdown.Doc) -> set[int]:
    s = set()
    for r in doc.regions:
        s.update(range(r.start + 1, r.end + 2))  # 1-based, markers included
    return s


class Linter:
    def __init__(self, root: Path = REPO_ROOT, base: str | None = None):
        self.root = root
        self.base = base
        self.findings: list[Finding] = []
        self.tutorials = load_tutorials(root)
        self.envs = load_envs(root)
        self.modules = load_modules(root)
        try:
            self.images = load_images(root)
        except yaml.YAMLError:
            self.images = {}
        try:
            self.project = project.load(root)
            self.project_error = None
        except project.ProjectError as e:
            self.project, self.project_error = None, str(e)

    def err(self, code, path, msg, line=None):
        self.findings.append(Finding("error", code, path, line, msg))

    def warn(self, code, path, msg, line=None):
        self.findings.append(Finding("warning", code, path, line, msg))

    # ------------------------------------------------------------------ run
    def run(self) -> list[Finding]:
        if self.project_error:
            self.err("P001", project.path(self.root), self.project_error)
            return self.findings            # every other rule needs the project
        schema = load_schema("tutorial.schema.json")
        self.shared_defs = shared.definitions(self.tutorials)
        for t in self.tutorials:
            self.lint_meta(t, schema)
            self.lint_docs(t)
            self.lint_manifests(t)
            self.lint_pinned_images(t)
            self.lint_explainer(t)
            self.lint_revisions(t, schema)
        self.lint_catalog()
        self.lint_image_catalog()
        self.lint_envs()
        self.lint_modules()
        if self.base:
            self.lint_frozen("envs", "profile.yaml", "E002")
            self.lint_frozen("lib", "module.yaml", "L003")
            self.lint_frozen_revisions()
            self.lint_removed_versions()
        self.lint_generated()
        return self.findings

    # ------------------------------------------------------------- metadata
    def lint_meta(self, t: Tutorial, schema: dict):
        f = t.path / "tutorial.yaml"
        for e in t.errors:
            self.err("T001", f, e)
        if t.errors:
            return
        v = jsonschema.Draft202012Validator(schema)
        for e in sorted(v.iter_errors(t.meta), key=lambda e: list(e.path)):
            where = "/".join(str(p) for p in e.path) or "(root)"
            self.err("T001", f, f"{where}: {e.message}")
        if t.meta.get("id") != t.id:
            self.err("T002", f, f"id {t.meta.get('id')!r} != directory name {t.id!r}")
        env = self.envs.get(t.env_ref) if t.env_ref else None
        if t.env_ref and env is None:
            self.err("T003", f, f"env {t.env_ref!r} does not exist under envs/")
        if t.default_version and t.default_version not in t.tested_versions:
            self.err("T004", f, f"versions.default {t.default_version} is not in versions.tested")
        pin = getattr(self.project, "version", None)
        if pin and VERSION_RE.match(pin):
            for ver in t.tested_versions:
                if VERSION_RE.match(str(ver)) and minor(ver) > minor(pin):
                    self.err("T009", f, f"{ver} is newer than the pinned {self.project.name} version {pin} "
                             f"(project.yaml); CI would never run it. Move the pin first: "
                             f"./tut {self.project.id}-version {ver}")
        if env:
            for ver in t.tested_versions:
                if not env.supports(ver):
                    self.err("T005", f, f"env {env.ref} does not support {self.project.name} {ver}")
            if t.status == "stable" and not env.frozen:
                self.err("T007", f, f"stable tutorial uses env {env.ref}, which is not frozen")
        opts = t.env_options
        if opts and env is None:
            self.err("T008", f, "env_options without an env")
        elif env is not None:
            declared = env.meta.get("options") or {}
            for name, value in opts.items():
                if name not in declared:
                    self.err("T008", f, f"env {env.ref} has no option {name!r} "
                             f"(options: {', '.join(declared) or 'none'})")
                    continue
                allowed = declared[name].get("allowed", [])
                for v in (value if isinstance(value, list) else [value]):
                    if v not in allowed:
                        self.err("T008", f, f"env_options.{name}: {v!r} is not one of {allowed}")
            if opts.get("keda") is True and opts.get("mode", "standard") != "standard":
                self.err("T008", f, "env_options: keda needs mode standard")
        for ref in t.uses:
            mod = self.modules.get(ref)
            if mod is None:
                self.err("L002", f, f"uses {ref!r}, but lib/{ref} does not exist")
            elif t.status == "stable" and not mod.frozen:
                self.err("L004", f, f"stable tutorial uses module {ref}, which is not frozen")
        if t.status in ("deprecated", "archived"):
            dep = t.meta.get("deprecation") or {}
            if not dep.get("reason"):
                self.err("T006", f, f"status {t.status} requires deprecation.reason")
            if t.status == "archived" and not dep.get("last_supported_version"):
                self.err("T006", f, "status archived requires deprecation.last_supported_version")

    # ------------------------------------------------------------ documents
    def lint_docs(self, t: Tutorial):
        if t.errors:
            return
        en_path = t.readme("en")
        for lang in t.langs:
            if not t.readme(lang).exists():
                self.err("D008", t.readme(lang), f"langs lists {lang!r} but the file is missing")
        for lang in LANGS:
            p = t.readme(lang)
            if p.exists() and lang not in t.langs:
                self.warn("D008", p, f"file exists but {lang!r} is not listed in langs")
        if not en_path.exists():
            return
        en_doc = self.lint_doc(t, en_path, is_source=True)
        for lang in LANGS:
            if lang == "en" or not t.readme(lang).exists():
                continue
            tr_path = t.readme(lang)
            tr_doc = self.lint_doc(t, tr_path, is_source=False)
            self.lint_translation(en_path, en_doc, tr_path, tr_doc)

    def lint_doc(self, t: Tutorial, path: Path, is_source: bool) -> markdown.Doc:
        text = path.read_text()
        doc = markdown.parse(text)
        for line, msg in doc.errors:
            self.err("D009", path, msg, line)
        # D001 roles
        for b in doc.blocks:
            if b.is_shell and b.role is None:
                self.err("D001", path, f"```{b.lang} block has no role "
                         "(add run | verify | cleanup | skip)", b.line)
            if not b.is_shell and b.role:
                self.err("D001", path, f"role {b.role!r} on a non-shell ```{b.lang} block", b.line)
        # D012 safe to run twice, D013 no UI-only aliases
        for b in doc.blocks:
            if not b.is_shell or b.role == "skip":
                continue
            for off, line in _logical_lines(b.code):
                if early_exit_pipe(line):
                    self.warn("D017", path, EARLY_EXIT_MSG, b.line + off)
                if UI_ALIAS_RE.search(line):
                    self.err("D013", path, "`k`/`kc` are aliases of the UI terminal only; write "
                             "`kubectl` in tutorials (CI has no aliases)", b.line + off)
                if b.attrs.get("once"):
                    continue
                for rx, why in NOT_IDEMPOTENT:
                    if rx.search(line):
                        (self.warn if t.status == "draft" else self.err)(
                            "D012", path, f"not safe to run twice: {why} (or mark the block `once`)",
                            b.line + off)
        # D014 shared steps
        defs = getattr(self, "shared_defs", {})
        mine = shared.regions(doc)
        defined_here = {x.name for x in mine if x.kind == "define"}
        for x in mine:
            at = x.region.start + 1
            if not shared.NAME_RE.match(x.name) or len(x.region.args) != 1:
                self.err("D014", path, f"tut:{x.kind} needs exactly one name (a-z, 0-9, -)", at)
                continue
            if x.kind == "define":
                if "<!-- tut:" in x.region.body:
                    self.err("D014", path, f"tut:define {x.name}: no tut: markers inside a "
                             "definition (shared steps do not nest)", at)
                owners = [tid for tid, _ in defs.get(x.name, [])]
                if len(owners) > 1:
                    self.err("D014", path, f"tut:define {x.name} is defined more than once: "
                             f"{', '.join(owners)}", at)
            else:
                if x.name in defined_here:
                    self.err("D014", path, f"tut:use {x.name}: this tutorial defines it itself", at)
                elif x.name not in defs:
                    known = ", ".join(sorted(defs)) or "none yet"
                    self.err("D014", path, f"tut:use {x.name}: no tutorial defines it "
                             f"(defined: {known})", at)
        # D003 hard-coded versions
        region_lines = _region_lines(doc)
        hardcoded = hardcoded_version_re(self.project.name)
        for n, line in enumerate(text.split("\n"), 1):
            if n in region_lines or "tut-allow-version" in line:
                continue
            if hardcoded.search(line):
                self.err("D003", path, f"hard-coded {self.project.name} version; use "
                         f"${self.project.version_var} or "
                         "tutorial.yaml (or mark the line with <!-- tut-allow-version -->)", n)
        # D004 links
        for n, line in _strip_code(text):
            for m in LINK_RE.finditer(line):
                target = m.group(1) or m.group(2)
                if not target or re.match(r"^[a-z]+:", target) or target.startswith("#"):
                    continue
                p = (path.parent / target.split("#")[0]).resolve()
                if not p.exists():
                    self.err("D004", path, f"broken link: {target}", n)
        # D015 images: fixed width, open full size in a new tab
        for n, line in _strip_code(text):
            if n in region_lines:
                continue
            for m in MD_IMAGE_RE.finditer(line):
                self.err("D015", path, f"image {m.group(1)}: write <a href=\"{m.group(1)}\" "
                         f"target=\"_blank\"><img src=\"{m.group(1)}\" width=\"720\" alt=\"...\"></a> "
                         "(fixed width, full size in a new tab)", n)
            for m in IMG_TAG_RE.finditer(line):
                tag = m.group(0)
                missing = [w for w, ok in (('width="720"', 'width="720"' in tag), ("alt", " alt=" in tag),
                                           ('a link with target="_blank"', 'target="_blank"' in line)) if not ok]
                if missing:
                    self.err("D015", path, f"<img> needs {', '.join(missing)} (fixed width, full size "
                             "in a new tab)", n)
        # D005 include scope: own directory or a declared module
        allowed = [t.path.resolve()] + [self.modules[u].path.resolve()
                                        for u in t.uses if u in self.modules]
        for r in doc.regions:
            if r.kind == "include" and r.args:
                tgt = (path.parent / r.args[0]).resolve()
                if not any(tgt.is_relative_to(a) for a in allowed):
                    self.err("D005", path, f"tut:include {r.args[0]} is outside the tutorial "
                             "directory and its declared modules", r.start + 1)
        # L002 module calls must be declared
        for b in doc.blocks:
            if not b.is_shell:
                continue
            for ref in sorted(set(MODULE_REF_RE.findall(b.code))):
                if ref not in t.uses:
                    self.err("L002", path, f"calls lib/{ref} but tutorial.yaml does not list "
                             f"it in `uses`", b.line)
        if not is_source:
            return doc
        # D006 setup first
        setups = [r for r in doc.regions if r.kind == "setup"]
        exec_blocks = [b for b in doc.blocks if b.is_shell and b.role in ("run", "verify")]
        if not setups:
            self.err("D006", path, "missing <!-- tut:setup --> region")
        elif exec_blocks and exec_blocks[0].in_region != "setup":
            self.err("D006", path, "a run/verify block appears before the tut:setup region",
                     exec_blocks[0].line)
        # D016 what the tutorial teaches (docs/authoring.md section 3). A warning
        # until the tutorials written before the rule have one.
        intro = text.split("\n## ", 1)[0]
        if not re.search(r"^What you will learn\b.*\n(?:[ \t]*\n)*- ", intro, re.M):
            self.warn("D016", path, 'no "What you will learn" list before the first step: '
                      "say what the reader will understand (docs/authoring.md section 3)")
        # D007 verify + cleanup
        roles = {b.role for b in doc.blocks if b.is_shell}
        for need in ("verify", "cleanup"):
            if need not in roles:
                msg = f"no `{need}` block — CI cannot prove this tutorial works" \
                    if need == "verify" else "no `cleanup` block"
                (self.warn if t.status == "draft" else self.err)("D007", path, msg)
        return doc

    def lint_translation(self, en_path, en_doc, tr_path, tr_doc):
        m = TRANSLATION_RE.search(tr_doc.text)
        expected = source_hash(en_doc.text)
        if not m:
            self.err("D010", tr_path, "missing translation marker; run "
                     f"`./tut translation mark {tr_path.parent.name} "
                     f"{tr_path.name.split('.')[1]}` after translating")
        elif m.group(2) != expected:
            self.warn("D010", tr_path, f"translation is behind {en_path.name} "
                      f"(translated from {m.group(2)}, source is now {expected})")
        elif "reviewed=no" in (m.group(3) or ""):
            self.warn("D010", tr_path, "AI draft translation, not reviewed yet: review it, then "
                      f"`./tut translation mark {tr_path.parent.name} {tr_path.name.split('.')[1]}`")
        seq_en = [b.role for b in en_doc.blocks if b.is_shell]
        seq_tr = [b.role for b in tr_doc.blocks if b.is_shell]
        if seq_en != seq_tr:
            self.err("D011", tr_path, f"shell block roles differ from {en_path.name}: "
                     f"{seq_tr} vs {seq_en}")

    # ------------------------------------------------------------ manifests
    def lint_explainer(self, t: Tutorial):
        from . import explain
        for sev, code, path, msg in explain.check(t):
            (self.err if sev == "error" else self.warn)(code, path, msg)

    def lint_manifests(self, t: Tutorial):
        for f in sorted(t.path.rglob("*.y*ml")):
            if f.name == "tutorial.yaml" or f.suffix not in (".yaml", ".yml"):
                continue
            try:
                docs = list(yaml.safe_load_all(f.read_text()))
            except yaml.YAMLError as e:
                self.err("M001", f, f"invalid YAML: {e}")
                continue
            for img in _images(docs):
                last = img.rsplit("/", 1)[-1]
                if "@" in img:
                    continue
                if ":" not in last or last.endswith(":latest"):
                    self.err("M001", f, f"image {img!r} is not pinned to a tag or digest")

    def lint_image_catalog(self):
        """M002: catalog/images.yaml itself."""
        p = self.root / IMAGES_FILE
        if not p.exists():
            return
        try:
            data = yaml.safe_load(p.read_text()) or {}
        except yaml.YAMLError as e:
            self.err("M002", p, f"invalid YAML: {e}")
            return
        for name, entry in data.items():
            versions = (entry or {}).get("versions") if isinstance(entry, dict) else None
            by_tag = (entry or {}).get("version_tag") if isinstance(entry, dict) else None
            if by_tag is not None and versions is None:      # the product's own images: tag = product version
                if not isinstance(by_tag, list) or not by_tag:
                    self.err("M002", p, f"{name}: `version_tag:` is a list of image names")
                for img in by_tag if isinstance(by_tag, list) else []:
                    if not isinstance(img, str) or ":" in img.rsplit("/", 1)[-1] or "@" in img:
                        self.err("M002", p, f"{name}: {img!r} must be an image name without a tag "
                                            "(the tag is the product version)")
                continue
            if not isinstance(versions, dict) or not versions:
                self.err("M002", p, f"{name}: needs `versions:` (product minor -> image) or `version_tag:`")
                continue
            for k, img in versions.items():
                if not (isinstance(k, str) and IMAGE_MINOR_RE.match(k)):
                    self.err("M002", p, f"{name}: {k!r} is not a product minor like v0.20")
                elif not isinstance(img, str) or ":" not in img.rsplit("/", 1)[-1] or img.endswith(":latest"):
                    self.err("M002", p, f"{name} {k}: image {img!r} is not pinned to a tag")
            for img, src in ((entry.get("ci_source") or {}) if isinstance(entry.get("ci_source"), dict) else {}).items():
                if img not in versions.values():
                    self.err("M002", p, f"{name}: ci_source names {img!r}, which is not one of its versions' images")
                elif not isinstance(src, str) or ":" not in src.rsplit("/", 1)[-1] or src.endswith(":latest"):
                    self.err("M002", p, f"{name}: ci_source of {img} is not an image pinned to a tag")

    def lint_pinned_images(self, t: Tutorial):
        """M002: a tutorial (and each revision) uses the image listed for every
        version it tests, in its manifests and in its README."""
        if not self.images:
            return
        # an entry may name the image under another repository for another version
        repos = {image_repository(img): (name, v) for name, v in self.images.items() for img in v.values()}
        for var in [t, *load_revisions(t)]:
            if var.errors:
                continue
            files = [f for f in sorted(var.path.rglob("*"))
                     if f.is_file() and f.suffix in (".yaml", ".yml", ".md") and f.name != "tutorial.yaml"
                     and EXPLAINER_DIR not in f.relative_to(var.path).parts
                     and (var.revision or REVISIONS_DIR not in f.relative_to(var.path).parts)]
            for f in files:
                used = set(IMAGE_REF_RE.findall(f.read_text()))
                for img in sorted(used):
                    hit = repos.get(image_repository(img))
                    if not hit:
                        continue
                    name, by_minor = hit
                    tested = [str(v) for v in var.tested_versions if VERSION_RE.match(str(v))]
                    short = lambda v: "v{}.{}".format(*minor(v))
                    missing = [v for v in tested if minor(v) not in by_minor]
                    for ver in missing:
                        self.err("M002", f, f"{img} is used with {self.project.name if self.project else 'version'} "
                                 f"{ver}, but {IMAGES_FILE} has no line for {short(ver)} under {name}: add it "
                                 "(one image per version)")
                    wants = {by_minor[minor(v)] for v in tested if minor(v) in by_minor}
                    if len(wants) > 1:
                        newest = sorted(tested, key=lambda v: minor(v))[-1]
                        self.err("M002", f, f"{var.id} is tested with {', '.join(tested)}, and {IMAGES_FILE} lists "
                                 f"different {name} images for them ({', '.join(sorted(wants))}); one file cannot "
                                 f"name both. Keep the older version as a revision first: "
                                 f"./tut revision start {var.id} --to {newest}")
                    elif wants and img not in wants:
                        want = next(iter(wants))
                        self.err("M002", f, f"{img}: {IMAGES_FILE} lists {want} for "
                                 f"{', '.join(sorted({short(v) for v in tested}))} ({name}); every tutorial of "
                                 "one version uses the same image")

    # ----------------------------------------------------------------- envs
    def lint_envs(self):
        schema = load_schema("env-profile.schema.json")
        used = {t.env_ref for t in self.tutorials}
        for ref, env in self.envs.items():
            prof = env.path / "profile.yaml"
            v = jsonschema.Draft202012Validator(schema)
            for e in v.iter_errors(env.meta):
                where = "/".join(str(p) for p in e.path) or "(root)"
                self.err("E001", prof, f"{where}: {e.message}")
            if env.meta.get("id") != ref:
                self.err("E001", prof, f"id {env.meta.get('id')!r} != {ref!r}")
            for name in ("setup.sh", "teardown.sh"):
                p = env.path / name
                if not p.exists():
                    self.err("E001", p, "missing")
                elif not os.access(p, os.X_OK):
                    self.err("E001", p, "not executable (chmod +x)")
            if not (env.path / "README.md").exists():
                self.err("E001", env.path / "README.md", "missing")
            self.lint_script_pipes(sorted(env.path.rglob("*.sh")), "E004")
            if ref not in used:
                self.warn("E003", prof, "not used by any tutorial")

    def lint_catalog(self):
        import difflib
        tags_file = self.root / catalog.CATALOG / "tags.yaml"
        reg = catalog.load_tags(self.root)
        if reg:
            v = jsonschema.Draft202012Validator(load_schema("tags.schema.json"))
            for e in v.iter_errors(reg):
                self.err("G002", tags_file, f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}")
            groups = set((reg.get("groups") or {}))
            for name, tag in (reg.get("tags") or {}).items():
                if isinstance(tag, dict) and tag.get("group") not in groups:
                    self.err("G002", tags_file, f"tag {name!r}: unknown group {tag.get('group')!r}")
        known = set((reg.get("tags") or {}))
        for t in self.tutorials:
            for tag in t.meta.get("tags", []) or []:
                if tag not in known:
                    near = difflib.get_close_matches(tag, known, n=1)
                    hint = f" — did you mean {near[0]!r}?" if near else ""
                    self.err("G001", t.path / "tutorial.yaml",
                             f"tag {tag!r} is not in catalog/tags.yaml{hint} "
                             "(add it there with a group and description if it is really new)")
        groups = catalog.load_groups(self.root)
        for t in self.tutorials:
            g = t.meta.get("group")
            if not g:
                self.err("G003", t.path / "tutorial.yaml",
                         f"no `group:` — pick one of {', '.join(groups) or '(catalog/groups.yaml is empty)'}")
            elif g not in groups:
                near = difflib.get_close_matches(g, list(groups), n=1)
                hint = f" — did you mean {near[0]!r}?" if near else ""
                self.err("G003", t.path / "tutorial.yaml",
                         f"group {g!r} is not in catalog/groups.yaml{hint} (add it there if it is really new)")
        by_id = {t.id: t for t in self.tutorials}
        schema = load_schema("collection.schema.json")
        for c in catalog.load_collections(self.root):
            v = jsonschema.Draft202012Validator(schema)
            for e in v.iter_errors(c.meta):
                self.err("C001", c.path, f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}")
            if c.meta.get("id") != c.id:
                self.err("C001", c.path, f"id {c.meta.get('id')!r} != file name {c.id!r}")
            if len(c.members) < 2:
                self.warn("C005", c.path, f"a learning path needs at least 2 tutorials; with "
                          f"{len(c.members)} it is not shown in the UI yet (browse by group instead)")
            seen = set()
            for m in c.members:
                if m in seen:
                    self.err("C003", c.path, f"{m!r} is listed twice")
                seen.add(m)
                t = by_id.get(m)
                if t is None:
                    self.err("C002", c.path, f"member {m!r} is not a tutorial (tutorials/{m}/)")
                elif t.status == "archived" and not (t.meta.get("deprecation") or {}).get("replacement"):
                    self.warn("C004", c.path, f"member {m!r} is archived and has no replacement: "
                              "readers of this collection hit a dead end")

    def lint_modules(self):
        schema = load_schema("module.schema.json")
        used = {u for t in self.tutorials for u in t.uses}
        for ref, mod in self.modules.items():
            f = mod.path / "module.yaml"
            v = jsonschema.Draft202012Validator(schema)
            for e in v.iter_errors(mod.meta):
                where = "/".join(str(p) for p in e.path) or "(root)"
                self.err("L001", f, f"{where}: {e.message}")
            if mod.meta.get("id") != ref:
                self.err("L001", f, f"id {mod.meta.get('id')!r} != {ref!r}")
            for sc in mod.scripts():
                if not os.access(sc, os.X_OK):
                    self.err("L001", sc, "not executable (chmod +x)")
            self.lint_script_pipes(sorted(mod.path.rglob("*.sh")), "L006")
            if ref not in used:
                self.warn("L005", f, "not used by any tutorial")

    # ------------------------------------------------------------ revisions
    def lint_revisions(self, t: Tutorial, schema: dict):
        if t.meta.get("frozen"):
            self.err("R001", t.path / "tutorial.yaml", "`frozen` is only for revisions "
                     "(tutorials/<id>/revisions/vX.Y/); the current tutorial keeps changing")
        seen: dict[str, str] = {v: "current" for v in t.tested_versions}
        for r in load_revisions(t):
            f = r.path / "tutorial.yaml"
            for e in r.errors:
                self.err("R001", f, e)
            if r.errors:
                continue
            v = jsonschema.Draft202012Validator(schema)
            for e in sorted(v.iter_errors(r.meta), key=lambda e: list(e.path)):
                self.err("R001", f, f"{'/'.join(str(p) for p in e.path) or '(root)'}: {e.message}")
            if not r.frozen:
                self.err("R001", f, "a revision needs `frozen: true` (it is never edited)")
            if r.meta.get("id") != t.id:
                self.err("R001", f, f"id {r.meta.get('id')!r} != {t.id!r}")
            if r.default_version and r.default_version not in r.tested_versions:
                self.err("R001", f, f"versions.default {r.default_version} is not in versions.tested")
            if revision_name(r.tested_versions) != r.revision:
                self.err("R001", f, f"revisions/{r.revision}/ keeps {', '.join(r.tested_versions) or 'no version'}: "
                         f"a revision is named after the newest minor it keeps ({revision_name(r.tested_versions)})")
            env = self.envs.get(r.env_ref) if r.env_ref else None
            if r.env_ref and (env is None or not env.frozen):
                self.err("R003", f, f"env {r.env_ref} is {'missing' if env is None else 'not frozen'}; "
                         "a revision must keep running as it was")
            for ref in r.uses:
                mod = self.modules.get(ref)
                if mod is None or not mod.frozen:
                    self.err("R003", f, f"lib {ref} is {'missing' if mod is None else 'not frozen'}")
            for ver in r.tested_versions:
                if ver in seen:
                    self.err("R005", f, f"{ver} is tested by {seen[ver]} and {r.revision}; "
                             "one version, one variant")
                seen[ver] = r.revision

    def _git(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)

    def lint_frozen_revisions(self):
        """R002: a revision that exists on --base did not change."""
        d = self._git("diff", "--name-only", f"{self.base}...HEAD", "--", "tutorials/")
        if d.returncode != 0:
            self.warn("R002", self.root / "tutorials", f"cannot diff against {self.base}: {d.stderr.strip()}")
            return
        seen = set()
        for path in d.stdout.split():
            parts = Path(path).parts
            if len(parts) < 5 or parts[2] != REVISIONS_DIR:
                continue
            rev = "/".join(parts[:4])
            if rev in seen:
                continue
            seen.add(rev)
            if self._git("cat-file", "-e", f"{self.base}:{rev}/tutorial.yaml").returncode == 0:
                self.err("R002", self.root / rev, f"{rev} is a frozen revision and cannot change; "
                         "the current tutorial is where changes go")

    def lint_removed_versions(self):
        """R004: a version that leaves versions.tested goes to a revision."""
        for t in self.tutorials:
            shown = self._git("show", f"{self.base}:{t.rel}/tutorial.yaml")
            if shown.returncode != 0 or t.errors:
                continue
            try:
                old = set(((yaml.safe_load(shown.stdout) or {}).get("versions") or {}).get("tested") or [])
            except yaml.YAMLError:
                continue
            kept = {v for r in load_revisions(t) if not r.errors for v in r.tested_versions}
            for ver in sorted(old - set(t.tested_versions) - kept):
                self.err("R004", t.path / "tutorial.yaml",
                         f"{ver} was removed from versions.tested but no revision keeps it; run "
                         f"`./tut revision start {t.id} --to <new version>` before changing the tutorial")

    def lint_script_pipes(self, scripts, code):
        for sc in scripts:
            for off, line in _logical_lines(sc.read_text()):
                if early_exit_pipe(line):
                    self.warn(code, sc, EARLY_EXIT_MSG, off)

    def lint_frozen(self, top: str, meta_name: str, code: str):
        """Fail when a directory <top>/<name>/<ver> that was frozen on --base changed."""
        try:
            changed = subprocess.run(
                ["git", "diff", "--name-only", f"{self.base}...HEAD", "--", f"{top}/"],
                cwd=self.root, capture_output=True, text=True, check=True).stdout.split()
        except subprocess.CalledProcessError as e:
            self.warn(code, self.root / top, f"cannot diff against {self.base}: {e.stderr.strip()}")
            return
        seen = set()
        for path in changed:
            parts = Path(path).parts
            if len(parts) < 3:
                continue
            ref = f"{parts[1]}/{parts[2]}"
            if ref in seen:
                continue
            seen.add(ref)
            base_meta = subprocess.run(
                ["git", "show", f"{self.base}:{top}/{ref}/{meta_name}"],
                cwd=self.root, capture_output=True, text=True)
            if base_meta.returncode != 0:
                continue  # new
            if (yaml.safe_load(base_meta.stdout) or {}).get("frozen"):
                nxt = f"v{int(parts[2].lstrip('v')) + 1}" if parts[2].lstrip('v').isdigit() else "<next>"
                self.err(code, self.root / top / ref,
                         f"{top}/{ref} is frozen; create {top}/{parts[1]}/{nxt} instead "
                         "and move tutorials to it one by one")

    # ------------------------------------------------------------ generated
    def lint_generated(self):
        changed, errors = generate.sync(self.root, check=True)
        for e in errors:
            path, _, msg = e.partition(": ")
            self.err("D002", self.root / path, msg)
        for p in changed:
            if p.name == "CODEOWNERS":
                self.err("O001", p, "out of date with the owners fields; run `./tut sync`")
            else:
                self.err("D002", p, "generated regions are out of date; run `./tut sync`")


def _images(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "image" and isinstance(v, str):
                yield v
            else:
                yield from _images(v)
    elif isinstance(node, list):
        for x in node:
            yield from _images(x)


TRANSLATION_STATES = {
    "current": "up to date",
    "draft": "AI draft, not reviewed (review it, then `translation mark`)",
    "behind": "behind README.md (the English source changed since)",
    "unmarked": "file exists, never marked (run `translation mark` after translating)",
    "missing": "not translated",
}


def translation_state(t: Tutorial, lang: str) -> str:
    """current | behind | unmarked | missing (see TRANSLATION_STATES)."""
    p = t.readme(lang)
    if not p.exists():
        return "missing"
    m = TRANSLATION_RE.search(p.read_text())
    if not m:
        return "unmarked"
    if m.group(2) != source_hash(t.readme("en").read_text()):
        return "behind"
    return "draft" if "reviewed=no" in (m.group(3) or "") else "current"


def add_lang(t: Tutorial, lang: str) -> None:
    """Add `lang` to `langs` in tutorial.yaml, editing text so comments survive."""
    meta_file = t.path / "tutorial.yaml"
    text = meta_file.read_text()
    if lang not in t.langs:
        # edit the text (not a YAML round-trip) so comments and layout survive
        flow = re.search(r"^langs:[ \t]*\[([^\]]*)\]", text, re.M)
        block = re.search(r"^langs:[ \t]*\n((?:[ \t]*-[ \t]*\S+[ \t]*\n)+)", text, re.M)
        if flow:
            langs = [x.strip() for x in flow.group(1).split(",") if x.strip()] + [lang]
            text = text[:flow.start()] + f"langs: [{', '.join(langs)}]" + text[flow.end():]
        elif block:
            indent = re.match(r"[ \t]*", block.group(1)).group(0)
            text = text[:block.end()] + f"{indent}- {lang}\n" + text[block.end():]
        else:
            raise ValueError("tutorial.yaml: cannot find `langs`; add it, e.g. `langs: [en]`")
        meta_file.write_text(text)


def write_draft(t: Tutorial, lang: str, text: str, by: str) -> Path:
    """Write a checked AI translation, marked as a draft nobody reviewed yet."""
    add_lang(t, lang)
    en = t.readme("en").read_text()
    text = TRANSLATION_RE.sub("", text).lstrip("\n")
    marker = f"<!-- tut-translation source=README.md sha={source_hash(en)} by={by} reviewed=no -->"
    path = t.readme(lang)
    path.write_text(marker + "\n" + text)
    return path


def mark_translation(t: Tutorial, lang: str) -> Path:
    """Record that README.<lang>.md matches the current README.md (and make sure
    the language is in `langs`, so a translation made by hand needs nothing else)."""
    add_lang(t, lang)
    en = t.readme("en").read_text()
    tr_path = t.readme(lang)
    text = tr_path.read_text()
    marker = f"<!-- tut-translation source=README.md sha={source_hash(en)} -->"
    if TRANSLATION_RE.search(text):
        text = TRANSLATION_RE.sub(marker, text, count=1)
    else:
        text = marker + "\n" + text
    tr_path.write_text(text)
    return tr_path
