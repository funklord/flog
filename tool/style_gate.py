#!/usr/bin/env python3
# Copied from ~/.claude/tool/style_gate.py -- the source. Keep in sync;
# fix drift the moment you notice it.
"""The indentation and whitespace gate for private projects.

One tool, merged from three that had grown apart:

  fuzzypickles/tools/tabify.py    the C/C++ fixer (brace-nesting lexer)
  beerssh/tools/tabify.py         a copy of it, drifted in the docstring only
  */tools/check-indent.sh         file enumeration plus the collapse floor
  situ/tools/lint_conventions.py  the checker: ASCII, tabs, trailing space,
                                  final newline, with a tokenize-based
                                  exemption for Python string literals
                                  (C/C++ literals are exempt here too, by a
                                  scanner written for the purpose)

The two tabify.py copies were byte-identical in code and differed only in
their docstrings, which is the cheap kind of drift. The two check-indent.sh
copies had genuinely diverged -- different discovery, different scope,
different floor -- and both were right for their own tree, which is why
those differences are configuration here rather than a winner.

A fourth capability existed in none of them: fixing Python. tabify.py's
lexer counts braces and cannot see a Python block, so apt-emerge's
conversion was done by a throwaway script. That approach is folded in.

Every fixer carries a proof rather than a promise:

  C/C++   expanding leading tabs back to `indent_width` columns must give
          the original file. Only leading whitespace is ever rewritten.
  Python  the AST must be identical before and after. ast.dump() without
          attributes is position-free but carries every string constant,
          so an identical dump means no block and no literal moved.

A fixer that cannot prove its own edit refuses to write it.

Usage:
    style_gate.py check [--root DIR] [PATH...]
    style_gate.py fix   [--root DIR] PATH...
    style_gate.py list  [--root DIR]      # what would be checked, and why
    style_gate.py docs  [--root DIR]      # hold project.md to the tree
    style_gate.py index [--root DIR] [open|settled|superseded|KEY]
                                          # its decision-bearing sections
    style_gate.py cites [--root DIR] ID   # where the document's #ID is cited
    style_gate.py logs  [--root DIR]      # modules holding no log entry

Configuration is `.style-gate.toml` at the project root; every key is
optional. See DEFAULTS below for the meaning and the shipped values.
"""
from __future__ import annotations

import ast
import io
import fnmatch
import functools
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Iterator, NoReturn

try:
	import tomllib as _tomllib
except ModuleNotFoundError:		# pragma: no cover - 3.10 and older
	_tomllib = None			# type: ignore[assignment]

#: Bound through a name of its own so the optional import has a type that
#: admits absence. Annotating the `import` itself is not possible, and
#: without this a checker decides the module is always present and calls the
#: "no tomllib" branch -- which is the branch that refuses to run with the
#: wrong file set -- unreachable.
tomllib: ModuleType | None = _tomllib

#: A loaded configuration: string keys, and values of whatever shape the
#: matching default has -- an int, a string, or a list of strings.
#:
#: `Any` rather than a union, deliberately. The values are read back in a
#: dozen places as the shape their default implies, and what makes that safe
#: is `type_problems`, which compares every loaded value against its
#: default's type at load time and refuses the file otherwise. The guarantee
#: is the check, not the annotation; a union here would only move the same
#: assertion to a dozen call sites.
Config = dict[str, Any]

DEFAULTS: Config = {
	# A MIGRATION parameter, not a style setting. It is how many columns a
	# level occupied in a space-indented file that is being converted, and it
	# is read only while converting one. Once a file is tab-indented no width
	# applies to it ever again: the tab carries the level, spaces carry
	# alignment measured from the content, and the viewer decides how wide a
	# tab looks. Checking never uses this value.
	"indent_width": 4,

	# Minimum plausible file count. Below it the gate fails loudly instead
	# of passing. A gate that has quietly stopped matching anything reads
	# exactly like a clean tree -- see the note on collapse() below.
	#
	# Prefer a fraction: `floor = 0.3` means the gated count must be at
	# least that share of every path git lists, before any filtering. A
	# fraction stays calibrated as the tree grows; a whole number was right
	# on the day it was chosen and decays silently after -- measured at
	# between 22% and 80% of the real count across fourteen projects.
	"floor": 1,

	# ASCII-only content. Off by default: three projects require it, one
	# explicitly exempts Markdown, and it is not yet a global rule.
	# In Python and in C/C++ it means ASCII *outside string literals*, which
	# is what the rule has always said -- a tick a program prints is output,
	# not prose. Every other language still gets the whole file, having no
	# lexer here, and so does a file in either of those two that will not
	# lex: see python_ascii_problems and c_ascii_problems.
	"ascii_only": False,
	"ascii_exclude_markdown": True,


	# Scope. Empty include means the whole repository.
	"include": [],
	# The two discovery paths must agree. git's --exclude-standard drops
	# tool state on its own; the plain walk used when there is no repo -- as
	# in a container CI that copies the source in without .git -- does not,
	# and would check a pytest cache README and the local editor settings.
	# They happen to conform, so the gate would pass on luck.
	"exclude": ["attic", "third_party", "vendor", "build", "target",
	            "dist", ".pytest_cache", ".claude"],

	# `Makefile` is deliberately absent from indent_names. A recipe line must
	# begin with a literal tab, so it is compliant by construction; and the
	# body of an `ifeq`/`ifdef` is indented with SPACES precisely because a
	# leading tab there would be read as a recipe. Both spellings are correct
	# and required in the same file, so the tab rule has nothing to say about
	# Makefiles. They still get the text checks.
	#
	# Files whose indentation is ours to govern.
	# `.rs` is here, but without the column heuristic -- see
	# NO_COLUMN_HEURISTIC below. It was absent because this tool has no Rust
	# parser, so the line rule cannot tell a string literal from code and
	# reported a `--help` text inside one as space-indented: 118 findings in
	# netcfgd, none real, 106 of them in a single literal.
	#
	# That reasoning was right about the heuristic and wrong to drop the
	# whole file. The note it replaced said Rust was covered anyway because
	# `rustfmt` with `hard_tabs = true` has a parser and enforces the same
	# rule -- true in netcfgd, which configures it; false in situ, whose
	# single `runtime/rust/situ_rt.rs` has no rustfmt.toml and no `cargo
	# fmt` anywhere in its build. A claim about how another tree is covered
	# had been generalised from the tree that measured it.
	#
	# So Rust gets the checks that need no parser and not the one that does.
	#
	# `.sh` since 2026-11-23 (holder): shell takes tabs wherever they cannot
	# change what the script does. A shell script with no suffix and a
	# shebang was already gated; one with the suffix was not, so two
	# scripts in one directory answered to different rules. What tabs could
	# change -- heredoc bodies and multi-line quoted strings -- is skipped
	# by shell_literal_lines, and a script that must stay short or that
	# nobody reads is named in `tab_exempt`.
	#
	# `.java` since 2026-12-23: ten trees held 73 files of it, and the brace
	# rule written for Java never saw one outside hydra, which named it.
	"indent_suffixes": [".c", ".h", ".cpp", ".hpp", ".cc", ".hh", ".py",
	                    ".situ", ".ebnf", ".lua", ".rs", ".sh", ".java"],
	"indent_names": [],

	# Files that get the text checks (trailing space, final newline, and
	# ASCII when enabled) but not necessarily the tab rule.
	"text_suffixes": [".md", ".json", ".toml", ".cfg", ".map"],

	# The design document `docs` mode holds to the tree, and the backticked
	# paths in it that are known not to be files -- globs, examples, things
	# named before they exist. Listing one is a claim that it is deliberate.
	"doc_file": "project.md",
	# Further documents held to the same checks, opt-in per tree. A README
	# makes the same claims about the tree as the design document -- targets,
	# modules, what a file holds -- and nothing read them: fuzznet's README
	# said seven modules of twenty and "25 binaries" of 74 (2026-09-04).
	# Empty by default because turning it on everywhere would light up
	# sixteen READMEs at once, which no tree should have done to it from
	# outside; the holder named README staleness the biggest problem those
	# documents have (2026-10-29), so the switch is each tree's to throw.
	"doc_extra": [],
	"doc_ignore": [],
	# Paths are checked in TABLE ROWS only, and that restriction is what
	# makes the check work. A table in a design document is a declared
	# inventory: every entry claims a file exists. Prose is not -- it names
	# `main.c` as an example, or a file without the directory it lives in,
	# and neither is wrong. Checking prose produced dozens of findings
	# across every project and none of them real; checking table rows
	# produces zero false positives across all eight.
	"doc_check_paths": True,

	# Files the tab rule does not govern though their kind is, each a claim
	# a tree makes by listing it: a script that must stay short, or one
	# nobody reads (holder, 2026-11-23, of shell). Paths from the tree's
	# root, or globs over them. They still get the text checks.
	"tab_exempt": [],

	# What this tree logs with, for `logs`: names of functions, macros or
	# methods, `*` standing for part of one ("flog_printf", "*_LOG",
	# "logger.warning"). Each tree names its own, because no one pattern fits:
	# a survey that guessed missed the helpers fuzznet and hull log through
	# (2026-12-15). Empty means the question cannot be answered here, and
	# `logs` says that rather than calling every module silent.
	"log_calls": [],
	# Modules that need no entry -- tests, tables, pure computation -- as
	# paths from the root or globs over them.
	"log_none": [],
}

SKIP_DIR_NAMES = frozenset({"__pycache__", ".git"})


# ------------------------------------------------------------- reporting

def reject(message: str, *consequence: str) -> NoReturn:
	"""Report a fault that makes this run's answer meaningless, and stop.

	Lifted out of reject_config the day discovery gained a failure of its
	own. The two are the same shape and want the same report: one line
	naming what went wrong, indented lines saying what continuing would
	have cost. Exit 2 in both, so a broken instrument is never confused
	with the 1 that a real violation returns.
	"""
	print(f"style-gate: {message}", file=sys.stderr)
	for line in consequence:
		print(f"style-gate:   {line}", file=sys.stderr)
	raise SystemExit(2)


# ---------------------------------------------------------------- config

def reject_config(path: Path, problem: str, *consequence: str) -> NoReturn:
	"""Report a config that cannot be applied as written, and stop.

	Every caller is the same failure and it is worth naming once: the file
	exists, so somebody wrote it to change what the gate looks at, and it did
	not take effect. Continuing on the defaults would then check a DIFFERENT
	file set and report that as success -- which is the one outcome a gate
	must never produce, because it is indistinguishable from a clean tree.

	So the rule is: a config that is present is read and applied exactly, or
	the run fails. There is no middle setting where it half-applies.
	"""
	reject(f"{path} {problem}", *consequence)


def type_problems(loaded: Config) -> list[str]:
	"""Keys whose value is the wrong shape, judged against the default's.

	The dangerous case is a list written as a bare string, because it is not
	an error anywhere: `indent_names = "emerge"` is valid TOML, and a set()
	of a string is a set of its CHARACTERS, so the name matches nothing and
	the gate quietly checks a smaller tree. Measured before this existed --
	one pair of quotes instead of brackets took a three-file list down to
	one, exit 0, no output but the count.

	bool is checked before int deliberately: it is a subclass of int in
	Python, so `ascii_only = 1` would otherwise pass the int test.
	"""
	problems = []
	for key in sorted(loaded):
		value = loaded[key]
		default = DEFAULTS[key]
		if key == "floor":
			# Two shapes by design: a whole number is the absolute floor,
			# a float strictly inside (0, 1) is a share of the raw
			# population. 1.0 is refused rather than read as 100%: TOML
			# writers reach for `floor = 1.0` meaning the old default, and
			# demanding every raw file be gated would fail every tree.
			ok = ((isinstance(value, int) and not isinstance(value, bool))
			      or (isinstance(value, float) and 0 < value < 1))
			if not ok:
				problems.append(f"floor: want a whole number, or a "
				                f"fraction strictly between 0 and 1, "
				                f"got {value!r}")
			continue
		if isinstance(default, bool):
			ok, want = isinstance(value, bool), "true or false"
		elif isinstance(default, int):
			ok = isinstance(value, int) and not isinstance(value, bool)
			want = "a whole number"
		elif isinstance(default, str):
			ok, want = isinstance(value, str), "a string"
		else:
			ok = (isinstance(value, list)
			      and all(isinstance(item, str) for item in value))
			want = "a list of strings"
		if not ok:
			problems.append(f"{key}: want {want}, got {value!r}")
	return problems


def load_config(root: Path) -> Config:
	cfg = dict(DEFAULTS)
	path = root / ".style-gate.toml"
	if not path.is_file():
		# A directory, and a symlink pointing at nothing, both answer False
		# here -- and both mean somebody intended there to be a config. Only
		# genuine absence may fall back to the defaults.
		if path.exists() or path.is_symlink():
			reject_config(path, "exists but is not a readable file.",
			              "a directory or a broken symlink here reads as "
			              "'no config at all', which would pass.")
		return cfg
	if tomllib is None:
		# Refuse rather than degrade. Ignoring the config means ignoring the
		# scope it widens and the floor it raises, so the gate would run with
		# defaults, check the wrong file set, and report a clean tree.
		reject_config(path, "exists but this Python has no tomllib "
		                    "(needs 3.11+).",
		              "running with defaults would check the wrong files "
		              "and pass.")
	try:
		with path.open("rb") as handle:
			loaded = tomllib.load(handle)
	except OSError as exc:
		# A traceback is a failure too, but it reads as a tool that broke
		# rather than a config that is wrong, and the difference decides who
		# goes looking.
		reject_config(path, f"cannot be read: {exc.strerror}.")
	except tomllib.TOMLDecodeError as exc:
		reject_config(path, f"is not valid TOML: {exc}.")
	unknown = set(loaded) - set(DEFAULTS)
	if unknown:
		# A misspelt key that is silently ignored is a gate that quietly
		# stops enforcing whatever the key was meant to turn on.
		reject_config(path, f"has unknown key(s): "
		                    f"{', '.join(sorted(unknown))}.")
	wrong = type_problems(loaded)
	if wrong:
		reject_config(path, "has values of the wrong type.", *wrong)
	cfg.update(loaded)
	return cfg


# ------------------------------------------------------------ discovery

def in_git_repo(root: Path) -> bool:
	"""True if git will answer for this tree; False if it is not a repo.

	There is a third case, and folding it into the second is the fault
	discover() already guards against one function below, arriving by the
	earlier door. A tree that IS a repository but whose git refuses to
	speak exits non-zero here exactly as a plain directory does -- the
	dubious-ownership guard, on a checkout owned by another user, is the
	way to meet this without anything being broken. Read as "not a
	repository" it falls through to the filesystem walk, and that walk is
	right only for a tree with no `.git` to skip: `.git` itself and every
	ignored build artifact enter the population, the excludes written
	against git's list do not cover them, and the collapse floor is then
	measured against a number with nothing to do with the tree.

	Measured in this repository, 2026-08-31: raw population 1084 instead
	of 18, three quarters of it `.git`, and `make style-source` failed
	with "found 15 files, expected at least 444 -- check include/exclude
	in .style-gate.toml". The excludes were fine. A gate that names the
	wrong suspect costs more than one that says nothing, because the hour
	goes into the file it accused.

	So a `.git` present and git unwilling stops the run, the same way an
	`ls-files` that exits non-zero does, and for the same reason: the tool
	cannot say anything true about a file set it was unable to read. A
	tree with no `.git` still walks, which is the case the fallback was
	built for and the only one it is right for.
	"""
	try:
		# --show-toplevel, not --is-inside-work-tree. The question is
		# whether THIS directory is a project git can enumerate, and
		# "am I somewhere inside a work tree" answers a different one:
		# a copy of a project placed inside another repository -- an
		# extracted archive under build/, a release staging tree --
		# gets `true`, and then `ls-files --exclude-standard` returns
		# NOTHING, because the parent's .gitignore covers the
		# directory it was put in.
		#
		# Found and fixed by ossacli 2026-09-05, who checked that their
		# project builds from what a fresh clone holds and found `make
		# style` the one target that refused. Reproduced here before it
		# was taken: `git archive HEAD | tar -x` into a directory this
		# repository ignores, and git lists 0 files while
		# --is-inside-work-tree says true. The refusal is the guard
		# below working correctly, and the reason it had to fire is
		# this line. The docstring above already says the fallback is
		# for "a tree with no `.git` to skip", which is exactly that
		# tree; the code tested something else.
		out = subprocess.run(["git", "-C", str(root), "rev-parse",
		                      "--show-toplevel"],
		                     capture_output=True, text=True, check=False)
		if out.returncode == 0:
			top = out.stdout.strip()
			try:
				same = top and Path(top).resolve() == root.resolve()
			except OSError:
				same = False
			# A directory that IS the top of a work tree, or that
			# carries its own .git, is git's to enumerate. Anything
			# else walks.
			return bool(same) or (root / ".git").exists()
		detail = out.stderr.strip().splitlines() or [
			f"git rev-parse exited {out.returncode} and said nothing."]
	except OSError as exc:
		detail = [f"git could not be run: {exc}"]
	if (root / ".git").exists():
		reject(f"{root} has a .git, and git will not read it.", *detail,
		       "the fallback from here is a filesystem walk, which is "
		       "right only for a tree that is not a repository.")
	return False


def discover(root: Path, cfg: Config) -> tuple[list[Path], int, dict[str, int]]:
	"""Every file this project owns, the raw count it was filtered from, and
	how many files of each shipped suffix the tree's config leaves out.

	The raw count is the second return because the collapse floor needs a
	baseline the failure modes cannot touch. Everything between the git call
	and the kept list -- the exclude set, the include prefixes, the
	extension selection -- is exactly what a bad edit collapses, so a floor
	measured against the kept list of some earlier day goes stale as the
	tree grows and fails by passing. The raw population is upstream of all
	of it, moves with the tree, and costs nothing to return.

	git is preferred because `--cached --others --exclude-standard` gets two
	things right that a walk cannot: ignored build output and vendored
	submodule content drop out on their own, and a NEW file is listed before
	it has been committed. Scoping a pre-commit gate to tracked files only is
	backwards, and did once let a non-conformant new file through.

	The fallback exists so the tool works in a tree that is not a repo yet.
	"""
	if in_git_repo(root):
		# -z, and not for tidiness. Without it git QUOTES any path it
		# considers unusual -- core.quotePath defaults to true -- so a
		# file named caf\303\251.py arrives as the literal 12-character
		# string `"caf\303\251.py"`, `root / name` names nothing on
		# disk, and the is_file() filter below drops it without a word.
		# The file is then exempt from every rule this gate enforces
		# while the run reports a pass, and the collapse floor cannot
		# see it either because the quoted name is still counted in the
		# raw population. Measured: a tree whose only violation was in
		# such a file printed "2 file(s) pass" and exited 0, where the
		# same violation in an ASCII name exited 1.
		#
		# NUL separation rather than core.quotePath=false, which fixes
		# the same case: a filename may contain a newline, and only -z
		# survives that.
		out = subprocess.run(
			["git", "-C", str(root), "ls-files", "-z", "--cached",
			 "--others", "--exclude-standard"],
			capture_output=True, text=True, check=False)
		# A git that exits non-zero is a broken instrument, not an empty
		# tree, and downstream the two are indistinguishable: both arrive
		# as no output. The case that found this is a truncated .git/index
		# -- what a full filesystem leaves behind -- where ls-files exits
		# 128, prints nothing on stdout and puts the reason on stderr.
		# Read as an empty list it handed the collapse floor a raw
		# population of zero, which no floor can fire against, so `check`
		# printed "0 files conform" and exited 0 and `make style-source`
		# reported a pass. Stop here instead, while git's own message is
		# still in hand to print: the tool cannot say anything true about
		# a file set it was unable to read.
		if out.returncode != 0:
			detail = out.stderr.strip().splitlines() or [
				f"git ls-files exited {out.returncode} and said nothing."]
			reject(f"cannot list the files in {root}.", *detail,
			       "discovery is the whole file set, so continuing "
			       "would check nothing and pass.")
		names = [name for name in out.stdout.split("\0") if name]
		paths = [root / n for n in names]
	else:
		paths = [p for p in root.rglob("*") if p.is_file()]

	include = [str(i).strip("/") for i in cfg["include"]]
	# Excludes come in two kinds. A literal matches a path component
	# exactly, which was the only kind until an ABI-suffixed build
	# directory needed one entry per ABI: build-android-arm64-v8a today,
	# a second literal the day an x86_64 emulator build exists, and a
	# stale literal in any tree that renamed -- hydra carried plain
	# "build-android" for weeks after its directory grew the suffix,
	# hidden only because the git walk never shows ignored files. So an
	# entry containing a glob character is a pattern, matched per
	# component with fnmatch: "build-android-*" covers every ABI and
	# survives the rename that strands a literal.
	raw_exclude = [str(e).strip("/") for e in cfg["exclude"]]
	exclude = {e for e in raw_exclude if not any(c in e for c in "*?[")}
	exclude_globs = [e for e in raw_exclude if any(c in e for c in "*?[")]
	kept = []
	left_out: dict[str, int] = {}
	for path in paths:
		if not path.is_file():
			continue
		try:
			rel = path.relative_to(root)
		except ValueError:
			continue
		parts = rel.parts
		# The shipped names are directories: a tracked script CALLED `build`
		# is source, and debrepo had three nobody gated (2026-12-23). What a
		# tree adds itself may name a file.
		if any(p in SKIP_DIR_NAMES or p in exclude
		       or any(fnmatch.fnmatchcase(p, g) for g in exclude_globs)
		       for p in parts[:-1]) or (
		       parts[-1] in exclude - set(DEFAULTS["exclude"])
		       or any(fnmatch.fnmatchcase(parts[-1], g) for g in exclude_globs)):
			continue
		if include and not any(rel.as_posix() == i or rel.as_posix().startswith(i + "/")
		                       for i in include):
			continue
		if wants_text(path, cfg) or wants_indent(path, cfg):
			kept.append(path)
		elif path.suffix in SHIPPED_SUFFIXES:
			left_out[path.suffix] = left_out.get(path.suffix, 0) + 1
	return sorted(set(kept)), len(paths), left_out


# Every suffix the shipped lists gate. A tree that names indent_suffixes or
# text_suffixes REPLACES the shipped list rather than extending it, so a
# suffix added here later never reaches it: respec pinned indent_suffixes
# on 2026-10-25 to add `.l`, and `.sh`, added on 2026-11-23, stopped at
# its config without a word. No tree had a file the change missed when
# measured (2026-12-14), which is when a silent gap is cheapest to make
# loud: discover() counts, by suffix, what a shipped suffix would have
# taken and the tree's lists did not, and the pass line says so.
SHIPPED_SUFFIXES = frozenset(DEFAULTS["indent_suffixes"]) | frozenset(
	DEFAULTS["text_suffixes"])


def wants_indent(path: Path, cfg: Config) -> bool:
	if path.suffix in set(cfg["indent_suffixes"]) or path.name in set(cfg["indent_names"]):
		return True
	# A program with no suffix is still ours. Deciding scope on suffix alone
	# excluded exactly the files that matter most: `fmake` IS fmake, `emerge`
	# IS apt-emerge, and `situc` is situ's compiler entry point. The gate
	# checked their documentation, found it clean, and said so -- the precise
	# shape of vacuous pass this tool exists to refuse. A shebang is the
	# file saying it is a program; that is enough.
	return not path.suffix and has_shebang(path)


def has_shebang(path: Path) -> bool:
	try:
		with path.open("rb") as handle:
			return handle.readline(2) == b"#!"
	except OSError:
		return False


def named(rel: Path, entry: str) -> bool:
	"""Whether a config entry, a path or a glob over paths, names this file."""
	entry = entry.strip("/")
	return rel.as_posix() == entry or fnmatch.fnmatchcase(rel.as_posix(), entry)


def tab_exempt(rel: Path, cfg: Config) -> bool:
	"""A file the tree has named as outside the tab rule."""
	return any(named(rel, e) for e in cfg["tab_exempt"])


def wants_text(path: Path, cfg: Config) -> bool:
	return wants_indent(path, cfg) or path.suffix in set(cfg["text_suffixes"])


def floor_count(raw: int, cfg: Config) -> int:
	"""The smallest gated count this config calls plausible, in files.

	One place computes it because three read it back: collapse() judges
	against it, `list` prints it, and the message a collapse prints quotes
	it. That message used to print `cfg["floor"]` itself, which for a
	fraction read "expected at least 0.35" -- the right number in the
	wrong unit, and one no reader could compare against the file count
	sitting beside it.
	"""
	floor = cfg["floor"]
	if isinstance(floor, float):
		return int(floor * raw)
	return int(floor)


def collapse(count: int, raw: int, cfg: Config) -> bool:
	"""True if the file list has plausibly collapsed rather than come back clean.

	"Found nothing" cannot mean "there is nothing to check" in a tree with
	sources -- it can only mean the pathspec, the glob or the git call stopped
	matching. Reported as success that is the worst outcome available: a gate
	that has stopped looking is indistinguishable from a clean tree and stays
	that way until somebody thinks to doubt it.

	`floor` takes two shapes, and the difference is what it stays true
	against:

	- **A fraction (0 < floor < 1)**: the gated count must be at least that
	  share of the RAW population -- every path git lists before the
	  excludes, the include prefixes and the extension selection run. Those
	  filters are exactly what a bad edit collapses, so the baseline sits
	  upstream of every failure this check exists to catch, and it moves
	  with the tree: a floor of 0.3 chosen when 239 of 800 files were gated
	  is still 0.3 when the tree is twice the size. Measured across
	  fourteen projects before this existed, the absolute form had decayed
	  to between 22% and 80% of the real count -- every number right on the
	  day it was written, wrong later, and silent about it, because a floor
	  that is too low fails by passing.

	- **A whole number**: the old absolute form, kept so an un-migrated
	  config keeps its protection. It catches a collapse; what it cannot do
	  is stay calibrated as the tree grows.

	Neither shape polices a number: adding files never requires touching
	either. And neither promises to catch a single module dropping out --
	that needs a floor within one module of the real count, which fires on
	every legitimate addition. What a floor catches is a collapse. The
	advice that once claimed the finer catch claimed more than any floor
	can deliver.

	A raw population of zero is judged before either shape, because it is
	the one input both are blind to. `count < floor * 0` is `0 < 0`, which
	is False, so the fractional form passed precisely the case this
	docstring names -- the pathspec, the glob or the git call having
	stopped matching -- and was strictly weaker there than the absolute
	form it replaced. Found with a truncated .git/index, where `check`
	printed "0 files conform" and exited 0. discover() now refuses a
	failing git before this is reached, but a floor that only holds
	because some other check closed the door is not a floor.
	"""
	if raw == 0:
		return True
	return count < floor_count(raw, cfg)


# -------------------------------------------------------------- lexing

_CASE_LABEL = re.compile(r"(?:case\b|default\s*:)")
# A label on a block rather than on a switch: an access specifier in a
# class, a goto target in a function. Both are written either level with
# what follows or one out, both are here, and code-style.md rules on
# neither -- measured 2026-09-01, access specifiers 732 level and 642 one
# out, goto targets 3689 level and 48 one out. So the model learns it per
# block, the same way it learns a switch's label style, rather than
# picking the majority and reporting everyone else.
#
# Only the label moves. What follows sits at the block's level under
# either style, so this shift is never applied to it.
_BLOCK_LABEL = re.compile(
	r"(?!default\b)[A-Za-z_]\w*(?:[ \t]+(?:slots|Q_SLOTS))?[ \t]*:[ \t]*(?://.*|/\*.*)?$")

# Identifier runs that turn a following `"` into a C++ raw string literal.
RAW_PREFIXES = frozenset({"R", "LR", "uR", "UR", "u8R"})

# Identifier runs that turn a following `'` into a character literal. Any
# other run before a quote means a digit separator -- see c_ascii_problems.
CHAR_PREFIXES = frozenset({"L", "u", "U", "u8"})

# Control keywords whose parenthesised head may be followed by a single
# statement instead of a block. Their bodies are a real indent level that no
# brace records, so a brace-counting lexer places them one level too shallow
# and then reports correct code as wrong. Braceless bodies are permitted and
# sometimes preferable, so the lexer models them rather than the style being
# bent to suit the lexer.
CTRL_HEADS = frozenset({"if", "for", "while"})


def split_leading_ws(line: str, width: int) -> tuple[int, str]:
	"""(visual column of first non-ws char, remainder). Tabs expand at width."""
	col = 0
	i = 0
	for ch in line:
		if ch == " ":
			col += 1
		elif ch == "\t":
			col += width - (col % width)
		else:
			break
		i += 1
	return col, line[i:]


def leading_whitespace(line: str) -> str:
	return line[: len(line) - len(line.lstrip(" \t"))]


def is_comment_continuation(line: str) -> bool:
	"""A C block-comment body line, whose leading space aligns the asterisk."""
	return line.lstrip().startswith("*")


C_SUFFIXES = frozenset({".c", ".h", ".cpp", ".hpp", ".cc", ".hh"})


# Suffixes whose files are gated WITHOUT the column heuristic -- the
# "space-indented line; use tabs" rule, the only line check that needs to
# know where a string literal begins.
#
# The gate had this backwards, and Rust was the first language to show it.
# Python has its literal rows skipped; C and C++ stand the heuristic down
# because a depth-aware fixer knows better. A language with NEITHER got the
# strictest reading with the least knowledge, so the only way to avoid
# reporting a here-doc of usage text was to leave the language out of the
# gate altogether. Standing the heuristic down instead keeps space-before-
# tab, trailing whitespace, carriage returns, the final newline and ASCII,
# all of which are exact at every width and need no parser.
#
# This is `code-style.md`'s existing trade for the ASCII rule, where a
# language with no lexer here gets the whole-file byte check rather than
# nothing -- not a new precedent.
NO_COLUMN_HEURISTIC = frozenset({".rs"})


def wants_column_heuristic(path: Path) -> bool:
	"""False where a leading space cannot be read as indentation with confidence."""
	return not has_fixer(path) and path.suffix not in NO_COLUMN_HEURISTIC


def has_fixer(path: Path) -> bool:
	"""True where a depth-aware converter exists, making the line rule redundant."""
	return is_python(path) or path.suffix in C_SUFFIXES


def is_python(path: Path) -> bool:
	"""Python by suffix, or by shebang for a command that has no suffix."""
	if path.suffix == ".py":
		return True
	try:
		with path.open("rb") as handle:
			first = handle.readline(64)
	except OSError:
		return False
	return first.startswith(b"#!") and b"python" in first


def python_ascii_problems(text: str, where: Path) -> list[Problem] | None:
	"""Non-ASCII outside string literals, or None if it cannot be read.

	The rule this enforces has always allowed Unicode in what a program
	*prints* -- "a tick a program prints is output, not prose" -- and
	forbidden it in the text the repository writes about itself. A
	whole-file byte check cannot tell those apart, so a project with two
	status ticks in f-strings had to switch the check off for its comments
	as well, and an em dash duly reached one. tokenize makes the
	distinction for free, and only for Python; everything else keeps the
	byte check.

	Returning None rather than [] when the file will not tokenise matters:
	the caller then falls back to the *stricter* whole-file check. A file
	nobody can parse is not a file that has been cleared, and a
	non-breaking space between two tokens is exactly the kind of thing
	that both breaks tokenize and needs reporting.
	"""
	literal = {tokenize.STRING}
	for name in ("FSTRING_MIDDLE",):
		kind = getattr(tokenize, name, None)
		if kind is not None:
			literal.add(kind)
	problems = []
	try:
		for token in tokenize.generate_tokens(io.StringIO(text).readline):
			if token.type in literal:
				continue
			for offset, char in enumerate(token.string):
				if ord(char) > 127:
					row, col = token.start
					problems.append(Problem(
					    where, row, col + offset + 1,
					    f"non-ASCII {char!r} outside a string literal"))
					break
	except (tokenize.TokenError, SyntaxError, IndentationError):
		return None
	return problems


def splice_len(text: str, i: int) -> int:
	"""Length of a backslash-newline at `i`, or 0.

	Translation phase 2: a backslash at end of line removes the newline
	before anything else looks at the file, so a `//` comment carries on
	into the next line and a string literal spans it. Both shapes appear in
	real headers -- a continued comment above a macro, a long message split
	across lines -- and a scanner that stops at the newline mislabels
	everything after it.
	"""
	if text[i] != "\\":
		return 0
	j = i + 1
	if j < len(text) and text[j] == "\r":
		j += 1
	if j < len(text) and text[j] == "\n":
		return j - i + 1
	return 0


def c_ascii_problems(text: str, where: Path) -> list[Problem] | None:
	"""Non-ASCII outside C/C++ string and character literals, or None.

	The question python_ascii_problems answers, asked in the language the
	rule's own example is written in: a glyph in a button label is output,
	an em dash in a comment is prose. Nothing in the standard library lexes
	C, so this does -- and only as far as the question needs, which is where
	the literals start and stop. Braces, parens and nesting belong to
	convert_c and are deliberately not repeated here; the two scanners
	answer different questions and merging them would give the fixer a
	stake in this one.

	None means the file did not lex, and the caller then falls back to the
	stricter whole-file byte check. That is the direction that matters, and
	it is the same contract the Python side keeps: an unterminated comment,
	string or raw string means the scanner lost its place, and a file whose
	literals cannot be located is not a file whose prose has been cleared.
	"""
	problems: list[Problem] = []
	i, n = 0, len(text)
	line, col = 1, 1

	def step(count: int = 1) -> None:
		nonlocal i, line, col
		for _ in range(count):
			if i >= n:
				return
			if text[i] == "\n":
				line += 1
				col = 1
			else:
				col += 1
			i += 1

	def note(char: str) -> None:
		problems.append(Problem(where, line, col,
		                        f"non-ASCII {char!r} outside a literal"))

	while i < n:
		char = text[i]

		if text.startswith("//", i):
			while i < n and text[i] != "\n":
				spliced = splice_len(text, i)
				if spliced:
					step(spliced)
					continue
				if ord(text[i]) > 127:
					note(text[i])
				step()
			continue

		if text.startswith("/*", i):
			step(2)
			closed = False
			while i < n:
				if text.startswith("*/", i):
					step(2)
					closed = True
					break
				if ord(text[i]) > 127:
					note(text[i])
				step()
			if not closed:
				return None
			continue

		if char in "\"'":
			run = ""
			back = i - 1
			while back >= 0 and (text[back].isalnum() or text[back] == "_"):
				run = text[back] + run
				back -= 1

			# `1'000'000`. C++14's digit separator is spelled like a
			# character literal and is not one, and reading it as one
			# desynchronises the scanner for everything after it -- an odd
			# number of separators on a line swallows the rest of the file.
			# The test is exact rather than heuristic: a character literal
			# is never preceded by an identifier or a digit, because no
			# valid program writes `foo'a'`. The encoding prefixes are the
			# whole of the exception, so `L'x'` and `u8'x'` still lex.
			if char == "'" and run and run not in CHAR_PREFIXES:
				step()
				continue

			if char == '"' and run in RAW_PREFIXES:
				# R"delim( ... )delim" -- delim is at most 16 characters
				# and holds no paren, backslash or whitespace. Qt sources
				# carry whole JavaScript programs this way, quotes and all.
				opened = text.find("(", i + 1)
				delim = text[i + 1:opened] if opened >= 0 else None
				if (delim is not None and len(delim) <= 16
						and not any(c in delim for c in "()\\ \t\r\n")):
					closer = ")" + delim + '"'
					at = text.find(closer, opened + 1)
					if at < 0:
						return None
					step(at + len(closer) - i)
					continue
				# Not a raw string after all; read it as an ordinary one.

			quote = char
			step()
			closed = False
			while i < n:
				spliced = splice_len(text, i)
				if spliced:
					step(spliced)
					continue
				if text[i] == "\\":
					step(2)			# escapes whatever follows
					continue
				if text[i] == quote:
					step()
					closed = True
					break
				if text[i] == "\n":
					break			# unterminated: no valid literal
				step()
			if not closed:
				return None
			continue

		if ord(char) > 127:
			note(char)
		step()

	return problems


# The checker and the converter each ask this of the same file in turn.
@functools.lru_cache(maxsize=1)
def python_literal_lines(text: str) -> frozenset[int]:
	"""Rows inside multi-line Python string literals.

	Their leading whitespace is content, not indentation: a golden diagnostic
	text with a space gutter must survive the tab rule untouched.
	"""
	# Python 3.12 stopped emitting a multi-line f-string as one STRING token
	# and began splitting it into FSTRING_START / MIDDLE / END around its
	# expressions. Matching only STRING therefore left every multi-line
	# f-string unprotected, and the converter reindented the text inside it
	# -- in fmake's `selftest` that text is C++ source the case then
	# compiles. The AST proof refused the write; this is why it stopped
	# being needed for that file.
	FSTART = getattr(tokenize, "FSTRING_START", None)
	FEND = getattr(tokenize, "FSTRING_END", None)
	covered: set[int] = set()
	opened: list[int] = []
	try:
		for token in tokenize.generate_tokens(io.StringIO(text).readline):
			if FSTART is not None and token.type == FSTART:
				opened.append(token.start[0])
				continue
			if FEND is not None and token.type == FEND and opened:
				start = opened.pop()
				if token.end[0] > start:
					covered.update(range(start + 1, token.end[0] + 1))
				continue
			if token.type == tokenize.STRING and token.end[0] > token.start[0]:
				covered.update(range(token.start[0] + 1, token.end[0] + 1))
	except (tokenize.TokenError, SyntaxError, IndentationError):
		# A file that does not tokenise has a real error somebody else will
		# report. Do not also fail it on indentation.
		return frozenset()
	return frozenset(covered)


def picolisp_literal_lines(text: str) -> frozenset[int]:
	"""Rows inside multi-line PicoLisp transient symbols (its strings).

	As for Python: their leading whitespace is the value. In hembygd 26
	rows of 4291 tab-rule findings sit inside one -- eight of shipped
	pronunciation content in lexicon.l, the rest test fixtures -- where
	moving the text flush left would change the data (re-measured
	2026-11-12; a first count of 40, with a grammar in gen.l among them,
	came from a scanner that did not know the escape below).

	`#` comments to the end of the line and `#{ ... }#` blocks are read as
	comments, because a quotation mark in English prose would otherwise
	open a string: hembygd's first scanner, without them, reported 87
	spans nearly all one line long. A backslash escapes the next character
	inside a string and out of one -- `(length "a\\"b")` is 3 in pil -- which
	that scanner assumed it did not.
	"""
	inside: set[int] = set()
	i, n, line, in_str = 0, len(text), 1, False
	while i < n:
		c = text[i]
		if c == "\n":
			line += 1
			if in_str:
				inside.add(line)
			i += 1
			continue
		if c == "\\":
			if i + 1 < n and text[i + 1] == "\n":
				line += 1
				if in_str:
					inside.add(line)
			i += 2
			continue
		if in_str:
			if c == '"':
				in_str = False
			i += 1
			continue
		if c == "#":
			if text.startswith("#{", i):
				j = text.find("}#", i + 2)
				j = n if j < 0 else j + 2
				line += text.count("\n", i, j)
				i = j
				continue
			j = text.find("\n", i)
			i = n if j < 0 else j
			continue
		if c == '"':
			in_str = True
		i += 1
	return frozenset(inside)


SHELLS = (b"sh", b"bash", b"dash", b"ksh", b"zsh", b"busybox")


def is_shell(path: Path) -> bool:
	"""Shell by suffix, or by a shebang naming a shell for a command with none."""
	if path.suffix in (".sh", ".bash"):
		return True
	if path.suffix:
		return False
	try:
		with path.open("rb") as handle:
			first = handle.readline(80)
	except OSError:
		return False
	if not first.startswith(b"#!"):
		return False
	words = first[2:].split()
	if not words:
		return False
	name = words[0].rsplit(b"/", 1)[-1]
	if name == b"env" and len(words) > 1:
		name = words[1]
	return name in SHELLS


HEREDOC = re.compile(r"""<<(-?)[ \t]*(?:'([^'\n]*)'|"([^"\n]*)"|\\?([A-Za-z_0-9.-]+))""")


def shell_scan(text: str) -> tuple[frozenset[int], list[tuple[int, int, str]]]:
	"""Read a shell script for what is data and what is the script.

	Returns the rows whose leading whitespace is data, not indent, and the
	non-ASCII characters that stand outside any literal -- in code or in a
	comment -- which are what the ASCII rule governs (code-style.md: a
	string a program prints or feeds a test is output, not prose).

	Data, either of which a retab would change:

	- **A heredoc body and its terminator.** The body is written out byte
	  for byte -- a config, a C file, a usage text -- and under `<<WORD`
	  the terminator must stand at column one. `<<-WORD` strips leading
	  TABS, so a tab there is legal and a space is content; the body is
	  skipped either way.
	- **A line that begins inside a quoted string**, single or double,
	  opened on an earlier line: its leading spaces are in the value.

	And one that is alignment rather than data: **a row under a `(` or a
	group's `{` still open with content after it on its own line** --
	`FILES=(a b` with `       c d)` under it, `|| { bad ...` with the next
	command under `bad`, a backgrounded `(cmd` with its second command
	under the first. It is the shell form of a C argument list aligned
	under its paren, which code-style.md allows; hembygd's mutate.sh
	carried 17 such rows. A `{` or `(` ending its line opens a block,
	whose rows are indentation and checked. So is **a line after one
	ending in `&&`, `||` or `|`**, which continues the command as a
	backslash would: netcfgd, hull and beerssh align a condition's second
	half under its first.

	A scanner, not a parser: it knows quotes, backslash escapes outside
	single quotes, `#` comments at the start of a word, and heredoc
	openers. `$(...)` nested inside double quotes is not followed, and a
	quote inside one can end the string early; such a script reports a
	line it should not, which is the failure that shows itself, rather than
	skipping one it should check. And a heredoc or a quote that never ends
	was misread -- a shift the arithmetic check missed, an apostrophe the
	scanner took for code -- so its rows and characters go back to being
	checked: claiming the rest of a file as data would be a pass over
	nothing.
	"""
	inside: set[int] = set()
	loose: list[tuple[int, int, str]] = []
	lines = text.split("\n")
	pending: list[tuple[str, bool]] = []
	claimed: list[int] = []
	held: list[tuple[int, int, str]] = []	# characters in an open literal
	quoted: list[int] = []
	quote = ""
	# Openers -- `(` and a group's `{` -- still open, each with whether
	# content followed it on its own line. While one that had content is
	# open, the rows under it align with that content rather than indent:
	# `FILES=(a b` / `       c)`, `|| { bad ...` / `       c ...; }`.
	open_: list[bool] = []
	line_openers: list[int] = []	# indices into open_ opened on this line
	continued = False	# the last line ended in && || or |

	def close() -> None:
		nonlocal quoted, held
		inside.update(quoted)
		quoted = []
		held = []

	for number, line in enumerate(lines):
		row = number + 1
		if pending:
			word, strip_tabs = pending[0]
			claimed.append(row)
			held.extend((row, col + 1, ch) for col, ch in enumerate(line) if ord(ch) > 127)
			if (line.lstrip("\t") if strip_tabs else line) == word:
				pending.pop(0)
				inside.update(claimed)
				claimed = []
				held = []
			continue
		if quote:
			quoted.append(row)
		elif continued or any(open_):
			inside.add(row)
		i, n = 0, len(line)
		code_end = n
		line_openers = []
		opener_at: list[int] = []
		while i < n:
			c = line[i]
			if ord(c) > 127:
				(held if quote else loose).append((row, i + 1, c))
			if quote == "'":
				if c == "'":
					quote = ""
					close()
				i += 1
				continue
			if c == "\\":
				if i + 1 < n and ord(line[i + 1]) > 127:
					(held if quote else loose).append((row, i + 2, line[i + 1]))
				i += 2
				continue
			if quote == '"':
				if c == '"':
					quote = ""
					close()
				i += 1
				continue
			if c in "'\"":
				quote = c
				i += 1
				continue
			if c == "#" and (i == 0 or line[i - 1] in " \t;&|()"):
				loose.extend((row, j + 1, line[j]) for j in range(i + 1, n)
				             if ord(line[j]) > 127)
				code_end = i
				break
			if c == "(" or (c == "{" and (i + 1 == n or line[i + 1] in " \t")
			                 and (i == 0 or line[i - 1] in " \t;&|(")):
				open_.append(False)
				line_openers.append(len(open_) - 1)
				opener_at.append(i)
				i += 1
				continue
			if (c == ")" or (c == "}" and (i == 0 or line[i - 1] in " \t;&"))) and open_:
				open_.pop()
				if line_openers and line_openers[-1] == len(open_):
					line_openers.pop()
					opener_at.pop()
				i += 1
				continue
			if c == "<" and line.startswith("<<<", i):
				i += 3
				continue
			if c == "<" and line.startswith("<<", i):
				# `1 << n` inside $(( )) or (( )) is a shift, not a heredoc.
				before = line[:i]
				if before.count("((") > before.count("))"):
					i += 2
					continue
				m = HEREDOC.match(line, i)
				if m:
					word = m.group(2) if m.group(2) is not None else (
					       m.group(3) if m.group(3) is not None else m.group(4))
					pending.append((word, m.group(1) == "-"))
					i = m.end()
					continue
				i += 2
				continue
			i += 1
		for index, at in zip(line_openers, opener_at):
			if index < len(open_) and line[at + 1:code_end].strip():
				open_[index] = True
		tail = line[:code_end].rstrip()
		continued = not quote and not pending and tail.endswith(("&&", "||", "|"))
	loose.extend(held)
	return frozenset(inside), sorted(loose)


def shell_literal_lines(text: str) -> frozenset[int]:
	"""Rows of a shell script whose leading whitespace is data; see shell_scan."""
	return shell_scan(text)[0]


def shell_ascii_problems(text: str, where: Path) -> list["Problem"]:
	"""Non-ASCII in shell code and comments, not in its literals; see shell_scan."""
	return [Problem(where, row, col, f"non-ASCII character {ch!r} outside a literal")
	        for row, col, ch in shell_scan(text)[1]]


# --------------------------------------------------------------- checks

class Problem:
	def __init__(self, path: Path, line: int, col: int,
			message: str) -> None:
		self.path    = path
		self.line    = line
		self.col     = col
		self.message = message

	def __str__(self) -> str:
		return f"{self.path}:{self.line}:{self.col}: {self.message}"


def check_text(text: str, where: Path, indent: bool = True,
               skip: frozenset[int] = frozenset(),
               heuristic: bool = True) -> list[Problem]:
	"""The line rules, against text that need not be a file on disk.

	Split out because code a compiler *emits* is governed by nobody: it lands
	in a build directory the gate skips, and before that it lives inside the
	emitter's own string literals, which the literal exemption deliberately
	excludes. One rule, two callers -- the file checker, and a test that runs
	it over generated output.
	"""
	problems: list[Problem] = []
	previous = ""
	# split("\n") rather than splitlines(), which CONSUMES the "\r" of a
	# "\r\n" as part of the line ending -- so the carriage-return check
	# below could never fire, in any tree, for any language, from the day it
	# was written. It reads as a live check and is not one: a CRLF file
	# passes clean. Found 2026-09-01 by sabotaging each Rust check in turn
	# while adding that language, which is the only reason it surfaced --
	# nothing in this workspace has a CRLF file to have caught it honestly.
	#
	# splitlines() also breaks on form feed and the Unicode separators,
	# which would number lines differently from every other tool; split()
	# agrees with git, diff and the compiler.
	for number, line in enumerate(text.split("\n"), start=1):
		# The carriage return is reported and then removed, so the trailing-
		# whitespace rule below does not report the same character again
		# under a name that hides what it is.
		if line.endswith("\r"):
			problems.append(Problem(where, number, len(line),
			                        "carriage return"))
			line = line[:-1]

		# A backslash-continued line's leading whitespace is alignment under
		# whatever it continues, not indentation -- a Makefile variable list
		# aligned under its first entry sits at depth 0 and correctly carries
		# no tab. Without a parser the column-only rule cannot tell the two
		# apart, and this is the case that actually occurs.
		continuation = previous.rstrip().endswith("\\")
		previous = line

		if line != line.rstrip():
			problems.append(Problem(where, number, len(line.rstrip()) + 1,
			                        "trailing whitespace"))
		if "\r" in line:
			problems.append(Problem(where, number, line.index("\r") + 1,
			                        "carriage return"))

		if not indent or number in skip or continuation or is_comment_continuation(line):
			continue

		lead = leading_whitespace(line)
		# Tabs carry the indent level and spaces carry alignment within it,
		# so a space may follow a tab but never precede one.
		# A space before a tab is wrong at every width and needs no parser, so
		# it is checked even where a fixer exists. Only the column heuristic
		# below needs standing down for those, the fixer knowing the real
		# depth and a depth-0 continuation legitimately starting with spaces.
		if " " in lead and "\t" in lead[lead.index(" "):]:
			problems.append(Problem(where, number, lead.index(" ") + 1,
			                        "space before tab in indent"))
		elif heuristic and lead.startswith(" ") and line.strip():
			problems.append(Problem(where, number, 1,
			                        "space-indented line; use tabs"))
	return problems


#: What opens a block on its own line's end, with a head in parentheses or
#: with none. A macro that looks like a loop is not here: what it expands to
#: is not known.
BRACE_HEADS = frozenset({"if", "for", "while", "switch", "catch", "constexpr"})
BRACE_WORDS = frozenset({"else", "do", "try"})
LONE_BRACE = re.compile(r"^[ \t]*\{[ \t]*$", re.M)
NOT_CODE = re.compile(r'''(?<!\w)(?:u8|[uUL])?R"([^(\s]{0,16})\(.*?\)\1"|//[^\n]*|/\*.*?\*/|'''
                      r""""(?:\\.|[^"\\\n])*"|(?<!\w)'(?:\\.|[^'\\\n])*'""", re.S)


def lone_brace_problems(text: str, where: Path) -> list[Problem]:
	"""An opening brace alone on the line under an `if`, `else` or loop.

	code-style.md, *Braces*. Only what is certain: a function's brace may
	stand alone, a bare block's and a table row's must, and one under an
	`#endif` may belong to either of two heads."""
	if not LONE_BRACE.search(text):
		return []
	code = NOT_CODE.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)
	problems: list[Problem] = []
	for brace in LONE_BRACE.finditer(code):
		end = len(code[:brace.start()].rstrip())
		if code[code.rfind("\n", 0, end) + 1:end].lstrip().startswith("#"):
			continue
		heads = BRACE_WORDS
		if code[end - 1:end] == ")":
			heads, depth = BRACE_HEADS, 0
			while end > 0:
				end -= 1
				depth += {")": 1, "(": -1}.get(code[end], 0)
				if depth == 0:
					break
		word = re.search(r"(?<![\w.])(\w+)\s*$", code[max(0, end - 40):end])
		if word and word.group(1) in heads:
			# C has functions named catch; a clause follows a block.
			if word.group(1) == "catch" and not code[:end].rstrip()[:-5] \
					.rstrip().endswith("}"):
				continue
			at = text.index("{", brace.start())
			problems.append(Problem(where, text.count("\n", 0, at) + 1,
			                        at - text.rfind("\n", 0, at),
			                        "opening brace alone; it goes on the line "
			                        f"of its `{word.group(1)}`"))
	return problems


def late_test_problems(text: str, rel: Path) -> list[Problem]:
	"""Tests a suite never runs, because they stand after unittest.main().

	Run as a script, unittest.main() runs what is defined so far and exits.
	This gate's own suite had 29 tests below it for a month, in every tree,
	all of them reported by nobody as not run (2026-12-23).
	"""
	main = None
	inside = False
	late = re.compile(r"class \w+|(?:async )?def test")
	for number, line in enumerate(text.splitlines(), 1):
		if re.match(r"""if __name__ == ['"]__main__['"]:""", line):
			inside = True
		elif line[:1] not in ("", " ", "\t", "#"):
			inside = False
			if main and late.match(line):
				return [Problem(Path(rel), number, 1,
				                f"never run: unittest.main() at line {main} "
				                f"ends the script first; move it to the end")]
		elif inside and "unittest.main(" in line:
			main = number
	return []


def check_file(path: Path, root: Path, cfg: Config) -> list[Problem]:
	rel      = path.relative_to(root)
	problems = []
	# AN UNREADABLE FILE IS A FINDING, NOT A CRASH AND NOT A PASS. Seven
	# tracked files in situ were mode 600 under the other account, and the
	# gate stopped at the first with a traceback, so `make style` could not
	# pass there for this account and said nothing useful about why
	# (2026-11-12). A file nobody can read has not been checked, so the run
	# fails, naming it.
	try:
		raw = path.read_bytes()
	except OSError as exc:
		return [Problem(rel, 1, 1, f"cannot read it ({exc.strerror}), so it is unchecked")]

	if cfg["ascii_only"] and not (cfg["ascii_exclude_markdown"] and path.suffix == ".md"):
		found = None
		reader = (python_ascii_problems if is_python(path)
		          else c_ascii_problems if path.suffix in C_SUFFIXES
		          else shell_ascii_problems if is_shell(path)
		          else None)
		if reader is not None and not raw.isascii():
			try:
				found = reader(raw.decode("utf-8"), rel)
			except UnicodeDecodeError:
				found = None            # not UTF-8 either; the bytes decide
		# Bytes that are all ASCII hold nothing any reader could report, and
		# the readers step through a file a character at a time: they were a
		# third of a run over a C tree, to say nothing 755 times (2026-12-16).
		if raw.isascii():
			found = []
		fell_back = found is None
		if found is None:
			try:
				raw.decode("ascii")
			except UnicodeDecodeError as exc:
				offset  = exc.start
				line_no = raw.count(b"\n", 0, offset) + 1
				col_no  = offset - (raw.rfind(b"\n", 0, offset) + 1) + 1
				found = [Problem(rel, line_no, col_no,
				                 f"non-ASCII byte 0x{raw[offset]:02x}")]
			else:
				found = []
		# ASCII findings from a SUCCESSFUL reader join the rest rather
		# than returning early. The return here cost an order of magnitude
		# once: a tree adopting the gate read 371 indentation findings
		# across 7 files, spelled its em dashes out, and read 3347 across
		# 48 -- the 7 were exactly the files that happened to be pure
		# ASCII already. A count that depends on which OTHER rule fired
		# first is not a count.
		#
		# But a finding from the BYTE FALLBACK stands alone, and situ's
		# suite pinned that contract when the first version of this fix
		# broke it: the fallback runs precisely because the file would not
		# lex, so every later check that leans on literal exemptions would
		# report through a model that refused the file. One finding from
		# an unassessable file is the honest answer; hembygd's files all
		# lexed, which is why both cases exist.
		if fell_back and found:
			problems.extend(found)
			return problems
		problems.extend(found or [])

	text = raw.decode("utf-8", errors="replace")
	if raw and not raw.endswith(b"\n"):
		problems.append(Problem(rel, raw.count(b"\n") + 1, 1,
		                        "no newline at end of file"))

	# The line rule cannot see structural depth, and a continuation line at
	# depth 0 -- a signature wrapped under its own open paren at module level
	# -- correctly carries NO tab, only alignment spaces. Flagging those is
	# wrong, and inherited from the checker this tool merges: apt-emerge alone
	# has 219 such lines. Where a fixer exists it knows the real depth, so the
	# fixpoint check below is both authoritative and depth-aware, and the
	# heuristic is redundant. Keep the heuristic only for the languages that
	# have no fixer, where something is better than nothing.
	if is_python(path):
		skip = python_literal_lines(text)
		problems.extend(late_test_problems(text, rel))
	elif path.suffix == ".l":
		skip = picolisp_literal_lines(text)
	elif is_shell(path):
		skip = shell_literal_lines(text)
	else:
		skip = frozenset()
	if path.suffix in C_SUFFIXES or path.suffix == ".java":
		problems.extend(lone_brace_problems(text, rel))
	governed = wants_indent(path, cfg) and not tab_exempt(rel, cfg)
	problems.extend(check_text(text, rel, governed, skip,
	                           heuristic=wants_column_heuristic(path)))

	# Where a fixer exists, "tabs-then-spaces" is the weaker of two possible
	# questions. The C fixer also knows what LEVEL each line belongs at, so a
	# file can satisfy the line rule and still be indented to the wrong depth
	# -- which the old tabify.py --check caught and a pure line check does
	# not. Migrating to this tool without asking the stronger question would
	# have quietly weakened two projects' gates, which is the exact failure
	# the floor above exists to prevent, arriving by a different door.
	if governed and has_fixer(path):
		dual: set[int] = set()
		short: dict[int, int] = {}
		fixed, error = fixed_text(path, text, cfg, dual, short)
		if error:
			problems.append(Problem(rel, 1, 1, error))
		else:
			# The rule, stated without reference to any tab width: the number
			# of leading TABS must equal the structural depth. How many
			# spaces follow is alignment and is nobody's business -- it is
			# measured from where the content starts, so it holds at every
			# width. That is the whole point of tabs-for-structure, and it is
			# why this check compares tab counts rather than whole lines:
			# comparing lines asks "is this what the converter would emit",
			# which needs a width to answer and so contradicts the rule it is
			# trying to enforce.
			for n, (was, now) in enumerate(zip(text.splitlines(),
			                                   fixed.splitlines()), start=1):
				if n in skip or is_comment_continuation(was):
					continue
				want = len(now) - len(now.lstrip("\t"))
				have = len(was) - len(was.lstrip("\t"))
				if n in short:
					want = short[n]
				# Two legal answers inside a brace that had content after
				# it: aligned under that content, as a paren continuation
				# is, or indented one further. `code-style.md` endorses the
				# first and does not forbid the second, and both are in
				# this workspace -- raidcfgd writes the indented form and
				# bbq-predictor the aligned one. The model emits the
				# indented one, so the aligned one is want - 1.
				#
				# This NARROWS what the gate proves on those lines, and
				# the narrowing is bounded: one alternative level, not any
				# level. A continuation two levels out is still reported.
				if have != want and not (n in dual and have == want - 1):
					problems.append(Problem(rel, n, 1,
						f"indented {have} tab(s), structure says {want}"))
	return problems


# --------------------------------------------------------------- fixers

@dataclass
class Frame:
	"""One open brace, and what the indenter has to remember about it.

	Ten fields, addressed by position until they were named. That is how
	`stack[-1][6]` came to hold `None` inside a `list[list[int]]`: the
	annotation said `int`, the comment beside it described three fields
	("one [is_switch, in_case, paren_depth] per open brace"), and nothing
	held either to the ten that were there. Two of them mean "not learned
	yet" and are genuinely optional; the type says so now.
	"""

	is_switch: bool			# opened by a `switch` head
	saw_label: bool			# a case/default label has been seen inside
	paren: int			# ( ) depth where the brace opened
	virtual: int			# braceless bodies open around it
	no_level: bool			# `extern "C"` or `namespace`: brace, not level
	has_tail: bool			# content followed the brace on its own line
	label_shift: int | None		# the switch's label style, once learned
	opened_on_label: bool		# the opening line was itself a label
	access_shift: int | None	# the class's access style, once learned
	line_no: int			# where it opened
	stmt_level: int			# the statement level in force when it opened
	outer_virtual: int		# braceless bodies open just before it
	stmt_virtual: int		# and around the statement it opened in
	inline_body: bool		# that statement began on its head's line
	is_body: bool			# the block is a statement, not part of one
	heads: list[tuple[str, int]]	# `heads` below, as it stood around it
	unlearned: bool			# a block inside a braceless body's statement,
					# whose first line has yet to say its style


# Where the scanner below has something to decide again. Words, comments and
# literals are passed in one step rather than a character at a time, which
# halves the run and changes no answer.
WORD_END = re.compile(r"\W")
ANSWER = re.compile(r"(else|while)\b")
LITERAL_STOP = re.compile(r"""[\\"']""")


def convert_c(text: str, width: int,
               dual: set[int] | None = None,
               short: dict[int, int] | None = None,
               shifts: dict[int, int] | None = None) -> str:
	"""Rewrite leading whitespace in C/C++ so indent is tabs, alignment spaces.

	Structural indent = level * width columns -> level tabs; columns beyond
	that are alignment -> spaces. `level` is brace-nesting depth plus one for
	a switch's case/default body, since C labels open no brace but their
	bodies sit a level deeper. Braces inside strings, char literals, comments
	and preprocessor lines are not counted.
	"""
	lines = text.split("\n")
	out = []
	stack: list[Frame] = []
	state = "normal"		# normal | block_comment | string | char | raw
	pp_cont = False			# inside a backslash-continued directive
	pending_switch = False		# saw `switch`, awaiting its `{`
	ident = ""
	raw_end = ""			# the `)delim"` that closes an open raw string
	paren = 0			# ( ) depth, to find where a control head ends
	head_paren = None		# paren depth a control head is unwinding to
	virtual = 0			# open braceless bodies: real levels, no braces
	linkage_extern = False		# saw `extern`, watching for its linkage string
	linkage_spec = False		# saw `extern "C"`, awaiting the `{`
	namespace_spec = False		# saw `namespace`, awaiting the `{`
	await_body = False		# an `else`/`do` whose body shape is not yet known
	stmt_level = 0			# level of the line the current statement began on
	stmt_virtual = 0		# braceless bodies open around that statement
	inline_body = False		# a braceless body began on its head's line
	fresh_head = False		# a head closed this line; body not yet seen
	split_body = False		# a preprocessor branch ended before the body
	# Each `if` and `do` of this block that an `else` or a `while` may yet
	# answer, with the braceless bodies open around it: that answer stands
	# level with it, while the statement before has closed those bodies.
	heads: list[tuple[str, int]] = []
	ended = False			# a statement ended; the next word may answer

	def answer(word: str) -> int | None:
		"""The bodies around the `if` or `do` that word answers, if it does."""
		nonlocal ended
		kind = {"else": "if", "while": "do"}.get(word)
		if ended:
			ended = False
			while heads:
				head, around = heads.pop()
				if head == kind:
					return around
		return None

	def next_code(after: int) -> str:
		"""The first line past `after` that is neither blank nor comment."""
		for ahead in lines[after:]:
			ahead = ahead.strip()
			if ahead and not ahead.startswith(("//", "/*", "*")):
				return ahead
		return ""

	def case_extra(frames: list[Frame]) -> int:
		"""The level a switch's statements take below its labels.

		Not counted when the label opened a brace of its own: `case x: {`
		spends that level on the brace, and counting both put the body two
		levels below its own label, which is a shape nobody writes. It
		stayed invisible because it only ever produced UNDER-indentation,
		and that is the half the gate did not check.
		"""
		return sum(1 for i, f in enumerate(frames)
		           if f.is_switch and f.saw_label
		           and not (i + 1 < len(frames)
		                    and frames[i + 1].opened_on_label))

	def depth(frames: list[Frame]) -> int:
		"""Open braces that actually indent.

		`extern "C" { ... }` is a brace and not a level: every C++ project
		writes the declarations inside it at the same column as the ones
		outside, because the block says how to link them and not where they
		sit. Counting it put a spurious tab on any line carrying alignment
		-- a wrapped parameter list, say -- and none on lines starting at
		column 0, so it surfaced as scattered findings in headers rather
		than as a whole block being wrong.

		`namespace N { ... }` is the same brace-without-a-level and was
		missed, for eight months and in every C++ tree here. It failed the
		same way and hid for the same reason: a flush line at column 0 takes
		the `lead_cols < width * level` branch below and is left alone, so
		namespace contents written flush -- which is what all of them are --
		looked accepted, while any line carrying ALIGNMENT had columns
		enough to take the other branch and collected a phantom tab.

		The measurement that settled it: across the fifteen projects, of the
		94 places a gated C or C++ file opens a namespace, 94 write the
		contents flush and none indents them. (A first count said one tree
		indented 576 times and another once; the 576 were vendored files no
		gate reads, and the one was this scanner reading a block comment's
		` *` continuation as indentation. Both were the instrument.)

		What it cost is the reason to record it rather than just fix it.
		`code-style.md`'s own worked example for this rule conformed when
		saved verbatim and reported two violations when a namespace was
		wrapped round it -- so the document and the tool that enforces it
		disagreed, and the trees had been converted to the tool's answer.
		A rule learned from the tool rather than from the document is the
		wrong way round.
		"""
		return sum(1 for f in frames if not f.no_level)

	for line_no, line in enumerate(lines, start=1):
		line_is_label = False
		own_tabs = len(line) - len(line.lstrip("\t"))
		state_at_start = state
		lead_cols, rest = split_leading_ws(line, width)

		# An `else` or the `while` of a `do`, first on its line: its level is
		# that of what it answers. A comment before it goes with it.
		if ended and heads and state_at_start == "normal" and not pp_cont:
			comment = rest[:2] in ("//", "/*")
			first = ANSWER.match(next_code(line_no) if comment else rest)
			if first and comment:
				kind = "if" if first.group() == "else" else "do"
				virtual = next((n for k, n in reversed(heads) if k == kind), virtual)
			elif first:
				around = answer(first.group())
				virtual = virtual if around is None else around

		# An `else` or `do` at the end of the previous line leaves the shape
		# of its body unknown until this line starts. Resolve it here, before
		# the level is computed: a `{` means the brace owns the level, and
		# anything else means this line is the body and takes it.
		if state_at_start == "normal" and await_body and rest[:1] not in ("{", ""):
			virtual += 1
			await_body = False

		# A block opened inside the statement of a braceless body is written
		# two ways, and code-style.md rules on neither: its lines level with
		# the statement, as twelve trees do, or one deeper, as snurra does.
		#
		#     if (a)                          if (a)
		#             any([] {                        any([] {
		#             g();                                    g();
		#     });                                     });
		#
		# So its first line says which, as a switch's first label does, and
		# the rest of the block is held to it.
		if (state_at_start == "normal" and not pp_cont and rest[:1] not in ("", "#")
		        and stack and stack[-1].unlearned):
			stack[-1].unlearned = False
			written = own_tabs or lead_cols // width
			if written >= stack[-1].stmt_level + (0 if rest[0] == "}" else 1):
				virtual += 1
				stack[-1].virtual += 1
		# `if (a)`, `#endif`, then a statement: the body where the branch is
		# compiled and a statement of its own where it is not, so either
		# level is right (snurra's src/video.cpp).
		if state_at_start == "normal" and not pp_cont and rest:
			if rest[0] == "#":
				floor = stack[-1].virtual if stack else 0
				if virtual > floor and re.match(r"#\s*(else|elif|endif)", rest):
					split_body = True
			elif split_body and rest[:2] not in ("//", "/*"):
				split_body = False
				floor = stack[-1].virtual if stack else 0
				if paren == (stack[-1].paren if stack else 0) and (
						own_tabs == depth(stack) + case_extra(stack[:-1])
						+ sum(f.label_shift or 0 for f in stack) + floor):
					virtual = floor

		if rest == "":
			new = line			# blank: no churn
		elif state_at_start in ("string", "raw"):
			new = line			# inside a literal: content
		elif pp_cont:
			# A backslash-continued directive's later lines are aligned
			# under the directive, not indented by the structure around it:
			# a `do { ... } while (0)` macro at file scope is written with
			# tabs for readability and belongs at depth 0 by this model,
			# so rewriting them to the structural level reports every line
			# of the macro. check_text() already stands down on exactly
			# these lines for the same reason; this is the fixer agreeing.
			new = line
		elif state_at_start == "normal" and not pp_cont and rest[0] == "#":
			new = line			# preprocessor directive
		else:
			top_is_switch = bool(stack) and stack[-1].is_switch
			is_close = state_at_start == "normal" and rest[0] == "}"
			is_open = state_at_start == "normal" and rest[0] == "{"
			is_label = (state_at_start == "normal" and top_is_switch
			            and _CASE_LABEL.match(rest) is not None)
			is_access = (state_at_start == "normal" and not is_label
			             and _BLOCK_LABEL.match(rest) is not None)
			# A comment introducing the next `case` belongs to that label
			# and is written at its level, not at the level of the body it
			# happens to follow. Both are inside the same switch, so the
			# structure alone cannot say which -- but the comment is
			# attached to what comes AFTER it, which the text can say.
			if (not is_label and top_is_switch
			        and state_at_start == "normal"
			        and rest[:2] in ("//", "/*")):
				is_label = _CASE_LABEL.match(next_code(line_no)) is not None
			if is_close:
				frames = stack[:-1]
				# Closing a case's own brace lands on the label, so the
				# switch's level is still spent; closing the SWITCH gives
				# it back.
				ce = stack if (stack and stack[-1].opened_on_label) else frames
				level = depth(frames) + case_extra(ce)
			elif is_label:
				frames = stack[:-1]
				level = depth(stack) + case_extra(frames)
			else:
				frames = stack
				level = depth(stack) + case_extra(frames)
			# A braceless body is one real level per open construct. A brace
			# on its own line belongs to the construct that opened it, not to
			# the body it is about to start, so it does not take that level.
			level += virtual - (1 if is_open and virtual and not await_body else 0)

			# A switch's label style is the file's to choose and this
			# workspace uses both: measured 2026-09-01 over seventeen
			# trees, 2815 switches put the first label at the switch's own
			# level and 108 put it one deeper, and code-style.md rules on
			# neither. So the model learns the style from each switch's OWN
			# first label rather than imposing one, then holds the rest of
			# that switch to it. That keeps the check as strong inside a
			# switch as outside -- standing down there would have been the
			# cheap way out -- and it reports a switch indented two ways.
			#
			# Bounded to the two styles that exist: a first label further
			# out than one level is a misindented line, not a third
			# convention, and calibrating to it would hide everything after
			# it.
			level += sum(f.label_shift or 0 for f in frames)
			if (is_label and rest[:2] not in ("//", "/*")
			        and stack and stack[-1].label_shift is None):
				learned = max(-1, min(0, own_tabs - level))
				stack[-1].label_shift = learned
				if shifts is not None:
					shifts[stack[-1].line_no] = learned
			# `or 0` because a comment may BE the label line (it leads one)
			# before any real label has taught this switch its style. In the
			# learning pass there is nothing to add yet; the second pass has
			# it seeded from the first.
			if is_label and stack:
				level += stack[-1].label_shift or 0
			# The same for a class's access specifiers, except that only the
			# specifier moves: its members sit at the class's level under
			# either style, so this shift is never applied to them.
			if is_access and stack:
				shift = stack[-1].access_shift
				if shift is None:
					shift = max(-1, min(0, own_tabs - level))
					stack[-1].access_shift = shift
				level += shift
			level = max(level, 0)

			# A line that opens inside unclosed parens continues a statement
			# begun earlier, and its alignment is measured from where THAT
			# line's content starts -- so it takes that line's tab count, not
			# its own abstract depth. The two differ for a braceless body
			# written on the same line as its head: `if (x) f(a,` puts the
			# statement at the head's indentation while its depth is one
			# deeper, and using the depth would break the alignment at every
			# tab width except the one it was computed for.
			#
			# The same holds outside parens once such a body has begun:
			# `else e = v ? a` with `: b;` aligned under the `?` continues
			# the statement on the head's line, and the open braceless
			# level would put it a tab deeper. Reported from beerssh
			# 2026-10-09, where that shape was rewritten with braces to
			# get past the gate.
			base_paren = stack[-1].paren if stack else 0
			if paren > base_paren or inline_body:
				level = stmt_level
			else:
				stmt_level = level
				stmt_virtual = virtual

			# Inside a brace that had content after it, TWO indentations
			# are legal and this model can only emit one. Record the line
			# so check_file() accepts either, rather than picking a side
			# and reporting every file written the other way -- the
			# attempt that picked one produced 764 findings across eleven
			# trees, all of them correct code.
			#
			# Not the closing brace: that belongs to the line that opened
			# the construct and has one right answer.
			if dual is not None and not is_close and stack and stack[-1].has_tail:
				dual.add(line_no)
			if lead_cols >= width * level:
				new = "\t" * level + " " * (lead_cols - width * level) + rest
			else:
				if short is not None:
					short[line_no] = level
				new = "\t" * (lead_cols // width) + " " * (lead_cols % width) + rest
			if is_label and rest[:2] not in ("//", "/*"):
				stack[-1].saw_label = True
			line_is_label = bool(is_label and rest[:2] not in ("//", "/*"))

		out.append(new)

		counting = not (pp_cont or (state_at_start == "normal" and rest[:1] == "#"))
		i, n = 0, len(line)
		while i < n:
			c = line[i]
			if (fresh_head and state == "normal" and not c.isspace()
			        and c not in "{;" and line[i:i + 2] not in ("//", "/*")):
				inline_body = True
				fresh_head = False
			if state == "raw":
				# A raw string ends only at `)delim"`. Nothing inside it is
				# code: hydra embeds whole JavaScript programs this way, and
				# a lexer that walks in reads their braces as C++ nesting and
				# their indentation as ours. That produced 775 findings in
				# four files, none of them real.
				at = line.find(raw_end, i)
				if at < 0:
					break			# rest of the line is raw content
				i = at + len(raw_end)
				state = "normal"
				raw_end = ""
				continue
			if state == "normal":
				if c.isalnum() or c == "_":
					end = WORD_END.search(line, i)
					at = end.start() if end else n
					ident += line[i:at]
					i = at
					continue
				if counting and ident == "switch":
					pending_switch = True
				was_ident = ident
				ident = ""
				if counting and was_ident:
					around = answer(was_ident)
					if around is not None:
						virtual = around
					if was_ident in ("if", "do"):
						heads.append((was_ident, stmt_virtual if inline_body
						              else virtual))
					if await_body:
						# `else if` -- the `if` owns the body, and must clear
						# the pending state or the next identifier inside its
						# own condition is mistaken for a braceless body.
						await_body = False
						if was_ident != "if":
							# `else`/`do` followed by a statement rather than
							# a block: that statement is the body.
							virtual += 1
							inline_body = True
					if linkage_spec:
						# `extern "C" JNIEXPORT void f(...) { ... }` is a
						# linkage specifier on one declaration, and that
						# brace opens a function body, which does indent.
						# Only a `{` following the string with nothing but
						# whitespace between opens a linkage BLOCK. hydra's
						# JNI entry points are the case that found this: 47
						# lines reported in one file by the first version
						# of this rule.
						linkage_spec = False
						linkage_extern = False
					if was_ident == "extern":
						linkage_extern = True
					if was_ident == "namespace":
						namespace_spec = True
					if was_ident in CTRL_HEADS:
						head_paren = paren	# body begins when this unwinds
					elif was_ident in ("else", "do"):
						await_body = True
				if c == "/" and i + 1 < n and line[i + 1] == "/":
					break
				if c == "/" and i + 1 < n and line[i + 1] == "*":
					state = "block_comment"
					i += 2
					continue
				if ended and counting and not c.isspace() and c not in ";}":
					heads.clear()	# another statement: nothing answers now
					ended = False
				if c == '"' and was_ident in RAW_PREFIXES:
					# R"delim( ... )delim" -- delim is up to 16 chars and may
					# not contain a paren, backslash or space.
					open_paren = line.find("(", i + 1)
					if open_paren >= 0:
						delim = line[i + 1:open_paren]
						if len(delim) <= 16 and not any(
								ch in delim for ch in "()\\ \t"):
							raw_end = ")" + delim + '"'
							state = "raw"
							i = open_paren + 1
							continue
					state = "string"	# not actually a raw string
				elif c == '"':
					# `extern` then a string is a linkage specifier, and
					# the block it may open is transparent.
					if linkage_extern:
						linkage_spec = True
					state = "string"
				elif c == "'" and (not was_ident or was_ident in CHAR_PREFIXES):
					# After any other word it separates digits: 10'000.
					state = "char"
				elif counting and c == "(":
					paren += 1
				elif counting and c == ")":
					paren -= 1
					if head_paren is not None and paren <= head_paren:
						# the head is complete; whatever follows is its body
						virtual += 1
						head_paren = None
						fresh_head = True
				elif counting and c == "{":
					# The brace takes the level the braceless body would
					# have had, rather than adding a second one on top of
					# it -- but only a body that is still waiting INSIDE
					# this block. The enclosing frame's fourth field is the
					# count that was already open when the block was
					# entered, and those belong to a statement this whole
					# block is only a part of. Taking one of those is how a
					# lambda ate an enclosing loop's level:
					#
					#     for (int y = 0; y < n; ++y)
					#             for (int x = 0; x < n; ++x) {
					#                     auto g = [&] {
					#                             h();
					#                     };
					#
					# the inner `for`'s brace has already taken the outer
					# one's body, and what is left pending is the outer
					# `for`'s, which this block is inside of. The lambda's
					# brace opens an expression, not that body.
					body_floor = stack[-1].virtual if stack else 0
					outer_virtual = virtual
					outer_inline = inline_body
					# Not the body itself, but a block in its statement.
					within = not (fresh_head or await_body or inline_body
					              or line[:i].strip() == "")
					if await_body:
						pass	# an `else` or `do` has counted no body yet
					elif inline_body:
						# However many heads stand on the line, the block
						# is one deeper than the line.
						virtual = max(body_floor, min(virtual, stmt_virtual))
					elif virtual > body_floor:
						virtual -= 1
					await_body = False
					inline_body = False
					fresh_head = False
					# Remember the paren depth this block opened at. A C++
					# lambda passed as an argument -- `connect(x, [this] {`
					# -- runs its whole body at paren depth 1, so a statement
					# inside it ends at a `;` seen at THAT depth, not at zero.
					# Testing against zero leaves every braceless body opened
					# inside a lambda unclosed for the rest of the file.
					# The fourth field is the braceless-body count this block
					# opened INSIDE of -- its floor. A `;` in here closes the
					# bodies opened in here and must not reach past it: in
					#
					#     for (i = 0; i < 3; i++)
					#             if (i) {
					#                     g();
					#                     g();
					#             }
					#
					# the brace consumes the `if`'s body and the `for`'s is
					# still open around the whole block. Resetting to zero at
					# the first `;` dropped it, so the first statement was
					# right and every later one and the closing brace were
					# reported a tab too deep -- the level was lost after one
					# statement rather than never taken, which is what made it
					# look like an indentation fault in the file.
					# Does content follow this brace on the same line?
					#
					# `= {1,` opens an initialiser whose continuation may
					# legally be written TWO ways, and the lexer cannot tell
					# which the author meant: aligned under the content, as
					# an open paren's is, or indented one further. Both are
					# in this workspace and `code-style.md` endorses the
					# first without forbidding the second, so this records
					# the frame rather than deciding it -- see the dual
					# acceptance in check_file().
					#
					# Trailing comment and whitespace do not count as
					# content: `{ /* c */` and `{` are the same brace.
					tail = line[i + 1:].strip()
					if tail.startswith("//"):
						tail = ""
					if tail.startswith("/*") and tail.endswith("*/"):
						tail = ""
					stack.append(Frame(
						is_switch       = pending_switch,
						saw_label       = False,
						paren           = paren,
						virtual         = virtual,
						no_level        = linkage_spec or namespace_spec,
						has_tail        = bool(tail),
						label_shift     = (None if shifts is None
						                   else shifts.get(line_no)),
						opened_on_label = line_is_label,
						access_shift    = None,
						line_no         = line_no,
						stmt_level      = stmt_level,
						outer_virtual   = outer_virtual,
						stmt_virtual    = stmt_virtual,
						inline_body     = outer_inline,
						is_body         = not within,
						heads           = heads,
						unlearned       = (within and not tail
						                   and outer_virtual > body_floor)))
					heads = []
					ended = False
					pending_switch = False
					linkage_extern = False
					linkage_spec = False
					namespace_spec = False
				elif counting and c == "}":
					# A closing brace ends a statement exactly as `;` does,
					# so it closes the braceless bodies opened inside this
					# block and restores the enclosing frame's floor -- the
					# count still open AROUND the block. Zeroing it here
					# dropped that floor, and the fault needed a braceless
					# loop whose body is itself a block containing one:
					#
					#     for (int y = 0; y < rows; ++y)
					#             for (int x = 0; x < cols; ++x) {
					#                     for (int i = 0; i < n; ++i) {
					#                             ...
					#                     }
					#                     if (ok) return {x, y};
					#             }
					#
					# The innermost `}` lost the outer `for`'s body, so every
					# following line was reported a tab too deep. It cost
					# more than a false finding: qtty's findText had been
					# indented two tabs and four spaces to silence it, which
					# is the mixed indent code-style.md rule 2 forbids and
					# which this gate accepts, counting leading tabs and
					# reading the spaces as alignment. The tool rejected
					# correct code, the code was bent to satisfy the tool,
					# and the tool went quiet.
					# And it gives back the statement level it found. A braced
					# initialiser inside a call's parens -- `g(a == QList<int>{1,`
					# with `2}` and then `&& b);` -- starts a line of its own
					# inside the brace, which takes the brace's level as the
					# statement's; without this the continuation after the
					# `}` kept it and was reported a tab too shallow.
					# Reported from raidcfgd 2026-11-02.
					closed = stack.pop() if stack else None
					if closed:
						stmt_level = closed.stmt_level
					virtual = stack[-1].virtual if stack else 0
					await_body = False
					inline_body = False
					# Inside parentheses it ends no statement: a second block
					# among a call's arguments, and the body of a loop over
					# `{1, 2}`, are where they were before it.
					heads = closed.heads if closed else []
					ended = closed is not None and closed.is_body
					if closed:
						stmt_virtual = closed.stmt_virtual
						if closed.paren > (stack[-1].paren if stack else 0):
							virtual = closed.outer_virtual
							inline_body = closed.inline_body
					fresh_head = False
					linkage_extern = False
					linkage_spec = False
					namespace_spec = False
				elif counting and c == ";" and paren == (stack[-1].paren if stack else 0):
					# End of a statement closes every braceless body that was
					# waiting on it -- `if (a) if (b) x;` opened two -- but
					# only those opened inside the current block. Anything
					# still open around the block is this frame's floor.
					ended = True
					pending_switch = False
					virtual = stack[-1].virtual if stack else 0
					await_body = False
					inline_body = False
					fresh_head = False
					# `extern "C" int f(void);` declares rather than opens.
					linkage_extern = False
					linkage_spec = False
					# `using namespace std;` and `namespace a = b::c;` both
					# name a namespace and open no block. Without this the
					# flag stays armed and the NEXT brace in the file -- a
					# struct, a function -- is made transparent, which is the
					# expensive direction to be wrong in: a whole body then
					# reads one level too shallow.
					namespace_spec = False
				i += 1
			elif state == "block_comment":
				at = line.find("*/", i)
				if at < 0:
					break			# rest of the line is comment
				state = "normal"
				i = at + 2
			else:
				if c == "\\":
					i += 2
					continue
				if (state == "string" and c == '"') or (state == "char" and c == "'"):
					state = "normal"
					i += 1
					continue
				end = LITERAL_STOP.search(line, i + 1)
				i = end.start() if end else n

		# An identifier ending the line is never resolved by the scanner
		# above, which only closes one when it meets a non-identifier
		# character. `else` and `do` on a line of their own are exactly that
		# shape, and so is a `switch` whose `(` is on the next line.
		if state == "normal" and counting:
			if ident:
				around = answer(ident)
				if around is not None:
					virtual = around
				if ident in ("if", "do"):
					heads.append((ident, stmt_virtual if inline_body else virtual))
			if ident == "switch":
				pending_switch = True
			elif ident in CTRL_HEADS:
				head_paren = paren
			elif ident in ("else", "do"):
				await_body = True
		ident = ""
		if fresh_head and inline_body:
			# `if (a) for (...)` and the body on the next line: a body, not a
			# continuation, and one deeper than the line however many heads
			# stand on it (hembygd's piece_art.cpp).
			virtual = stmt_virtual + 1
			inline_body = False
		fresh_head = False		# the body, if any, is on a later line
		if state in ("string", "char") and not line.endswith("\\"):
			state = "normal"
		if pp_cont or (state_at_start == "normal" and rest[:1] == "#"):
			pp_cont = line.endswith("\\")
		else:
			pp_cont = False

	return "\n".join(out)


def convert_python(text: str, width: int) -> str:
	"""Rewrite leading whitespace in Python, structurally rather than by division.

	A line's depth comes from tokenize's INDENT/DEDENT stack, not from its
	column. That distinction is the whole job: a continuation line aligned
	under an open paren sits at a column that is not a multiple of `width`,
	and dividing its leading whitespace would turn alignment into indentation
	and destroy it. Rows inside multi-line strings are content and are never
	touched; a comment-only line has no structural meaning, so its own column
	decides.
	"""
	# One definition of "this row is literal content", shared with the
	# checker. It used to be computed twice, and when f-strings stopped
	# being a single token only one copy learned -- so the checker knew a row
	# was untouchable while the converter rewrote it.
	protected = python_literal_lines(text)

	row_depth: dict[int, int] = {}
	# Rows that BEGIN a logical line, which are the only ones this can hold
	# to a depth. Python fixes a statement's indentation -- every statement
	# in a block shares one column or the file does not parse -- so a
	# statement's tab count is answerable. A continuation's is not: nested
	# literals, hanging indents of one to four tabs and alignment under a
	# bracket are all in use here, in the thousands, and none of them is
	# wrong. See project.md for the measurement and for why the obvious
	# check on continuations cannot be written.
	stmt_rows: set[int] = set()
	depth = 0
	fresh = True
	for tok in tokenize.generate_tokens(io.StringIO(text).readline):
		if tok.type == tokenize.INDENT:
			depth += 1
		elif tok.type == tokenize.DEDENT:
			depth -= 1
		elif tok.type == tokenize.NEWLINE:
			fresh = True
		elif tok.type in (tokenize.NL, tokenize.COMMENT, tokenize.ENDMARKER):
			continue
		else:
			if fresh:
				stmt_rows.add(tok.start[0])
				fresh = False
			row_depth.setdefault(tok.start[0], depth)
			if tok.start[0] not in protected:
				for r in range(tok.start[0], tok.end[0] + 1):
					row_depth.setdefault(r, depth)

	out = []
	for row, line in enumerate(text.splitlines(keepends=True), 1):
		# Measured in COLUMNS, so a line already indented with tabs is
		# measured too. This stripped spaces only, which gave every
		# tab-indented line a column count of zero and passed it straight
		# through -- so the converter re-expressed a space-indented file
		# and inspected nothing in a converted one. Every Python file here
		# is converted, so the structural half was inert wherever it ran:
		# a block at five tabs where two belong came back unchanged and
		# compared equal to itself. A sabotaged file was caught only when
		# it stopped PARSING, which is the syntax check, not this one.
		col, body = split_leading_ws(line, width)
		if row in protected or not body.strip() or col == 0:
			out.append(line)
			continue
		if row in row_depth and row in stmt_rows:
			d = row_depth[row]
			pad = " " * max(0, col - width * d)
		elif row in row_depth:
			out.append(line)		# a continuation: see stmt_rows above
			continue
		elif line[:1] == "\t":
			# A comment-only row, already in tabs. It has no structural
			# depth -- tokenize skips it -- so its own column decides, and
			# deciding means leaving it where its author put it. Dividing
			# the column by the width instead is what the branch below
			# does, which is right for a file still in spaces and wrong
			# here: a comment inside a continuation sits at whatever
			# column the continuation aligned to, and division reads that
			# alignment as levels.
			out.append(line)
			continue
		else:
			d, pad = col // width, " " * (col % width)
		out.append("\t" * d + pad + body)
	return "".join(out)


def expand(text: str, width: int) -> str:
	"""Leading tabs back to spaces, for content comparison."""
	out = []
	for line in text.split("\n"):
		cols, rest = split_leading_ws(line, width)
		out.append(" " * cols + rest if rest != "" else line)
	return "\n".join(out)


def fixed_text(path: Path, src: str, cfg: Config,
               dual: set[int] | None = None,
               short: dict[int, int] | None = None) -> tuple[str, str | None]:
	"""What the fixer would produce, with its proof checked. -> (text, error).

	`dual`, when given, collects the lines where two indentations are
	legal and this model emits only one. See convert_c().
	"""
	width = int(cfg["indent_width"])
	if is_python(path):
		try:
			dst = convert_python(src, width)
		except (tokenize.TokenError, SyntaxError, IndentationError) as exc:
			return src, f"does not tokenise ({exc.__class__.__name__})"
		try:
			# Parsed whatever happens, since a file that does not parse is a
			# finding. The proof is only owed where something was rewritten:
			# over a conforming tree it was half the run, spent comparing
			# each file with itself.
			tree = ast.parse(src)
			if dst != src and ast.dump(tree) != ast.dump(ast.parse(dst)):
				return src, "AST would change (tool bug)"
		except SyntaxError as exc:
			return src, f"does not parse ({exc})"
		return dst, None
	if path.suffix in C_SUFFIXES:
		# Two passes, because a switch's label style belongs to the whole
		# switch and the first pass cannot know it until the first label --
		# which is too late for the comment block that so often sits
		# between `switch (x) {` and that label. 157 lines in one qtty file
		# were reported for exactly that. The first pass learns each
		# switch's style, keyed by the line its brace opened on; the second
		# applies it from the switch's first line. The lexer is the same
		# both times, so the styles are learned by the model that will use
		# them rather than by a cheaper scanner that would disagree.
		#
		# A style of 0 is what the first pass assumed, so when that is all it
		# learned -- no switch, or none written one out -- its answer is the
		# second's already, and most files are done in one.
		learned: dict[int, int] = {}
		dst = convert_c(src, width, dual, short, learned)
		if any(learned.values()):
			if dual is not None:
				dual.clear()
			if short is not None:
				short.clear()
			dst = convert_c(src, width, dual, short, learned)
		if dst != src and expand(dst, width) != expand(src, width):
			return src, "conversion would change content (tool bug)"
		return dst, None
	return src, None


def fix_file(path: Path, cfg: Config, write: bool) -> tuple[bool, str | None]:
	"""-> (changed, error). Refuses to write an edit it cannot prove."""
	try:
		src = path.read_text(encoding="utf-8", errors="surrogateescape")
	except OSError as exc:
		return False, f"cannot read it ({exc.strerror})"
	if not has_fixer(path):
		return False, "no fixer for this file type; check only"

	dst, error = fixed_text(path, src, cfg)
	if error:
		return False, f"{error} -- not written"

	if dst == src:
		return False, None
	if write:
		path.write_text(dst, encoding="utf-8", errors="surrogateescape")
	return True, None


# ------------------------------------------------------------ doc gate

# A backticked token worth testing as a path: no globs, no placeholders, no
# URLs, no shell. **A directory separator, and nothing else.**
#
# The second half of that rule -- "or a bare filename carrying a suffix we
# recognise" -- was described here and never implemented, with the suffix
# tuple sitting unreferenced below it for as long as this file has been
# copied into sixteen trees. Measured before removing it, over six
# project.md files: 1193 tokens carry a separator and are checked today;
# 782 more are bare names with a known suffix, and 694 of those do not
# exist relative to the tree root, because they live in subdirectories --
# `sync.py` is `tool/sync.py`, `harmonization.md` is
# `guidelines/harmonization.md`. The pattern also reads a bare `.rs` as a
# filename. So the unimplemented half would have been 694 false reports,
# and the code was right where the comment was wrong.
_DOC_TOKEN = re.compile(r"`([A-Za-z0-9._/-]+)`")


def outside_fences(text: str) -> Iterator[tuple[int, str]]:
	"""(number, line) for every line not inside a CLOSED fenced block.

	Both document checks read prose, and neither could tell prose from a
	fenced example until this existed: a shell comment starts at column 0
	exactly as a heading does, and an illustrated markdown table has rows
	starting with `|` exactly as a real one does. A `# build the thing`
	appearing twice in one block was reported as a repeated heading, and a
	fenced table naming `tool/nope.py` as a missing file -- the second only
	when the illustrated path's parent directory exists, which is why it
	hid.

	**Only a CLOSED fence hides anything, and the first version of this
	got that wrong in the direction that matters.** It toggled on every
	marker, so a lone one swallowed the rest of the file. fuzznet's
	project.md carries a single `~~~~` at line 6474 as a horizontal rule,
	with no partner anywhere: the heading count fell from 1086 to 99, and
	993 headings and every path across the remaining 22,765 lines left the
	gate without a word. That is the fault this whole function exists to
	remove, reintroduced by the function -- and it was caught by comparing
	the two gates across sixteen trees before spreading either, not by
	review.

	So pairing is required, and an unmatched marker is ordinary text. The
	worst case is then a genuinely unterminated fence whose contents get
	read as prose, which is the behaviour before any of this and cannot
	hide anything. A closing run must be the same character and no shorter
	than the opening one, and must hold nothing else -- an info string is
	allowed only on the opener, which is what lets ```sh open and ``` close.
	"""
	lines = text.splitlines()
	inside: set[int] = set()
	opened_at = 0
	opened_ch = ""
	opened_len = 0
	for number, line in enumerate(lines, start=1):
		stripped = line.lstrip()
		char = stripped[:1] if stripped[:1] in ("`", "~") else ""
		run = len(stripped) - len(stripped.lstrip(char)) if char else 0
		if not opened_at:
			if char and run >= 3:
				opened_at, opened_ch, opened_len = number, char, run
		elif (char == opened_ch and run >= opened_len
		      and not stripped.strip(opened_ch)):
			inside.update(range(opened_at, number + 1))
			opened_at = 0
	for number, line in enumerate(lines, start=1):
		if number not in inside:
			yield number, line


def heading_number(line: str) -> str:
	"""The section number a heading opens with, or "" if it opens with none.

	`## 130. Title` gives "130", `### 26.223 Title` gives "26.223", and
	`## 15d. Title` gives "15d" -- a letter suffix is how these documents
	insert a section between two that are already numbered, so it is part
	of the identifier rather than noise. A heading with no leading number
	gives "", which is what keeps this silent in the documents that do not
	number their sections at all.
	"""
	body = line.lstrip("#").strip()
	token = body.split(" ", 1)[0].rstrip(".")
	if not token or not token[0].isdigit():
		return ""
	return token if all(c.isdigit() or c == "." or c.islower()
	                    for c in token) else ""


def doc_tracked(root: Path) -> tuple[set[str], set[str]] | None:
	"""What the index holds, and which of its entries are gitlinks.

	The path half of `docs` mode asks whether a backticked path in a table
	names a file that is there, and until 2026-11-18 it asked the
	FILESYSTEM. A backticked BUILD PRODUCT then passes whenever the tree
	happens to be built -- nearly always -- and fails only when somebody
	runs a target that cleans first, so the verdict was a property of the
	build state rather than of the document.

	Reported by ossacli with two instances from one file in one day: a
	size table named the integration example's built binary, every `make
	style` of a ten-hour session passed it, and `make coverage`, which
	begins with `make clean`, refused it. Four hours later a second table
	named the fuzz driver's built name and only the previous run's
	leftovers made that one fail too. Between the two occasions a session
	could have committed either claim and a reviewer pulled it with the
	gate green at both ends.

	The index answers the same question and cannot drift with the build: a
	tracked file is tracked whether or not anything is compiled, and a
	build product is never tracked. It also catches the inverse the
	filesystem cannot see at all -- a path that is there only because
	somebody left an artifact behind.

	`--recurse-submodules` rather than an exemption for submodule paths. A
	vendored tree's files are tracked in ITS index, so the question is
	answerable, and exempting them would stop checking the kind of path a
	consumer is most likely to get wrong. Measured across the 23 private
	trees holding a `project.md` before the change: exactly one backticked
	table path was present-and-untracked, `fuzznet/notes/note.h` in
	fuzzypickles, inside a gitlink at mode 160000 -- so the submodule case
	was the whole of the population, and an exemption would have been a
	rule written to skip its only instance.

	The gitlink set comes back beside the names because an UNPOPULATED
	submodule cannot be asked: `--recurse-submodules` lists nothing under
	it and a true path would read as missing. Returning the prefixes lets
	the caller exempt those and nothing else.

	`None` where git cannot be asked at all, which is a tree that is not a
	repository -- a `git archive` export, which is how at least one of
	these projects builds in CI. The caller then falls back to the
	filesystem AND says so in the verdict, because a fallback that prints
	the same sentence as the strict check is a check nobody can tell has
	stopped running.
	"""
	if not in_git_repo(root):
		return None
	listed = []
	for args in (["--cached", "--recurse-submodules"], ["--stage"]):
		out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"]
		                     + args, capture_output=True, text=True,
		                     check=False)
		# Same reasoning as discover(): a git that exits non-zero is a
		# broken instrument and not an empty index, and read as an empty
		# set it would clear every path the document names.
		if out.returncode != 0:
			detail = out.stderr.strip().splitlines() or [
				f"git ls-files exited {out.returncode} and said nothing."]
			reject(f"cannot list the tracked files in {root}.", *detail,
			       "the path half of this mode would then pass every "
			       "path it was given.")
		listed.append([n for n in out.stdout.split("\0") if n])
	# `--stage` prints "mode object stage\tname"; a gitlink is 160000.
	gitlinks = {n.split("\t", 1)[1] for n in listed[1]
	            if n.startswith("160000 ") and "\t" in n}
	return set(listed[0]), gitlinks


def doc_paths(text: str) -> list[tuple[int, str]]:
	"""Backticked paths in table rows: the document's declared inventory.

	Table rows only, and deliberately: a path in a table is a CLAIM about
	the tree, while a path in prose is as often an example, a glob, a
	layout being described, or a file that does not exist yet. Measured
	across seventeen documents 2026-09-01: 128 backticked paths sit in
	table rows and 1625 sit in prose, of which only 617 name a file that
	is there. Widening this to prose would mean judging about a thousand
	tokens that are not meant to be files, which is the flood the caller's
	own "describing a layout rather than pointing at a file" guard exists
	to avoid.

	So a document whose tables hold no paths has a path half that
	inspects NOTHING, and that is a documentation style rather than a
	fault. Three of the seventeen are in that state on 2026-09-03 --
	beerssh, openmlx4 and hembygd -- and none of them could have been
	known to be, because until the count was printed beside the verdict a
	gate checking 233 headings and 0 paths said exactly what a gate
	checking both would say. Found by fuzzypickles on the first run after
	the count landed, in their own tree, which is the case for printing a
	population rather than a verdict.

	"Whose tables hold no paths" is the condition, and it is NOT "has no
	table" -- which is how this said it, and the difference cost a wrong
	claim. All three have tables: beerssh 149 rows, openmlx4 25,
	hembygd 23. What they lack is a table that inventories paths; theirs
	are field/value and option tables, and beerssh's two slash-bearing
	tokens are `-h/--help` and `-v/--version`, refused by the guard
	below for the leading dash. A reader who takes the old wording
	literally greps for a table, finds 149, and concludes this function
	is broken. One did, and wrote it into a commit message."""
	found = []
	for number, line in outside_fences(text):
		if not line.lstrip().startswith("|"):
			continue
		for token in _DOC_TOKEN.findall(line):
			if token.startswith(("http", "-", "/", ".")) or token.endswith("/"):
				continue
			if "/" in token:
				found.append((number, token))
	return found


def doc_size(counts: dict[str, int]) -> str:
	"""The document's length, for the counts line in `docs` mode.

	Characters over four rather than bytes over four: a tokenizer reads
	characters, and the text is already decoded here. It is an estimate
	good enough for "is this bigger than a context window" and for
	nothing finer, so it is written with a tilde and never compared
	against a limit.
	"""
	if "doc_lines" not in counts:
		return ""
	tokens = counts.get("doc_chars", 0) // 4
	size = (f"~{tokens // 1000}k tokens" if tokens >= 1000
	        else f"~{tokens} token(s)")
	return f", {counts['doc_lines']} line(s), {size}"


def check_docs(root: Path, cfg: Config,
               counts: dict[str, int] | None = None,
               name: str | None = None) -> list[Problem]:
	"""Hold the design document to the tree it describes.

	A map with a module missing from it is worse than no map: a reader looking
	for where something happens concludes there is nowhere, and writes a
	second copy. The same goes for a heading that appears twice -- whichever
	one you find, the other is the one with the answer.
	"""
	name = cfg["doc_file"] if name is None else name
	doc = root / name
	problems: list[Problem] = []
	counts = {} if counts is None else counts
	rel = Path(name)
	if not doc.is_file():
		# An absent document was zero problems, and zero problems is how
		# main() spells success -- so this mode passed on a file it had
		# never opened, and then printed a sentence NAMING that file. The
		# words it chose for the ambiguity were the reassuring ones:
		# "project.md says nothing twice and names no missing file", about
		# a project.md that is not there.
		#
		# `doc_file` is a configured name with a default, so a missing one
		# is a broken configuration rather than a clean tree -- the same
		# reading `check_submodule_pins` gives "not initialised, cannot
		# check". Signalled from fuzzypickles 2026-09-01, reproduced
		# against a directory holding only a .style-gate.toml.
		problems.append(Problem(rel, 1, 1,
			"no such file: the document this mode checks is missing, "
			"which is a broken doc_file or doc_extra rather than a clean "
			"tree"))
		return problems
	text = doc.read_text(encoding="utf-8", errors="replace")
	# The document's own size, taken from the same read the checks below
	# use, so the figure cannot drift from what was actually inspected.
	#
	# REPORTED, NEVER CAPPED, and the reason is not timidity. Measured
	# 2026-10-09 across twenty-one private trees: thirteen have a
	# `project.md` larger than a 200,000-token context window, fuzznet at
	# four times one, and six grew by 14,000 to 28,000 lines in thirty
	# days -- so a document these guidelines call authoritative over the
	# code cannot be read by the session it adjudicates for. One
	# threshold over trees of that spread would go red first for the
	# oldest and busiest, which is this workspace's
	# one-threshold-two-populations finding, and a gate carrying a long
	# ignore list has been switched off by instalments. A number somebody
	# reads is what was missing; `CLAUDE.md` already asks that nothing
	# grow without anybody noticing.
	counts["doc_lines"] = text.count("\n") + (
		1 if text and not text.endswith("\n") else 0)
	counts["doc_chars"] = len(text)

	seen: dict[str, int] = {}
	# A NUMBER is an identifier, and two sections may carry the same one
	# while their headings differ -- so the repeat check above cannot see
	# it. Two sessions appending to one document pick the next number by
	# reading the file, and between the read and the write the other has
	# already taken it. Measured 2026-09-06 across seven numbered
	# documents: fuzznet carried two `## 130.` written the same day, and
	# situ two `### 26.223`.
	#
	# Keyed by level AND parent, because a bare `### 1.` restarting under
	# each `##` is how several of these documents are written and is not a
	# collision. Only a number repeated among siblings is one. That is the
	# whole of the rule: it needs no list of which trees number their
	# sections, and stays silent in the three that do not.
	numbers: dict[tuple[int, str, str], int] = {}
	parents: dict[int, str] = {}
	for number, line in outside_fences(text):
		if HEADING_RE.match(line):	# not `#12 ...`, a wrapped citation
			if line in seen:
				problems.append(Problem(rel, number, 1,
					f"heading repeats line {seen[line]}: {line.strip()}"))
			else:
				seen[line] = number
			level = len(line) - len(line.lstrip("#"))
			parents[level] = line.strip()
			for deeper in [k for k in parents if k > level]:
				del parents[deeper]
			label = heading_number(line)
			if label:
				key = (level, parents.get(level - 1, ""), label)
				if key in numbers:
					problems.append(Problem(rel, number, 1,
						f"section {label} repeats line {numbers[key]}: "
						f"{line.strip()}"))
				else:
					numbers[key] = number

	counts["headings"] = len(seen)
	sections = doc_sections(text)
	problems += decision_problems(sections, rel)
	counts["decisions"] = sum(1 for s in sections if s.decides)
	problems += citation_problems(root, name, text, sections, counts)
	if not cfg["doc_check_paths"]:
		return problems

	ignore = set(cfg["doc_ignore"])
	tokens = list(doc_paths(text))
	counts["paths"] = len(tokens)
	index = doc_tracked(root)
	# Carried to the verdict so that the weaker reading announces itself.
	counts["doc_paths_indexed"] = int(index is not None)
	for number, token in tokens:
		if token in ignore:
			continue
		target = root / token
		if index is None:
			if target.exists():
				continue
		else:
			tracked, gitlinks = index
			# A directory reference is a legitimate inventory entry and is
			# never in `ls-files`, so the filesystem keeps that half.
			if token in tracked or target.is_dir():
				continue
			# An unpopulated submodule has no index to ask, so a path
			# under one cannot be judged either way. Exempt exactly
			# those prefixes rather than every path with a slash in it.
			if any(token.startswith(f"{link}/")
			       and not (root / link / ".git").exists()
			       for link in gitlinks):
				continue
		# Only complain when the directory it names is real. A path under a
		# directory that does not exist is describing a layout rather than
		# pointing at a file, and flagging those buries the real findings.
		parent = target.parent
		if parent != root and not parent.is_dir():
			continue
		# **Two findings, not one sentence for both.** A path that is absent
		# and a path that is present but untracked are different mistakes --
		# a typo or a move against a build product written into an
		# inventory -- and calling the second one missing sends the reader
		# to look for a file that is sitting right there. Reported by
		# ossacli 2026-11-18, whose first act on seeing it was to check
		# whether the file existed; their two instances were both of the
		# second kind, which is the kind this check was added for.
		note = ("names a missing file" if not target.exists()
		        else "names a file git does not track")
		problems.append(Problem(rel, number, 1, f"{note}: {token}"))
	return problems


# ------------------------------------------------- decisions and anchors
#
# A `project.md` larger than a context window cannot be authoritative,
# because nobody can read it. Signalled from raidcfgd 2026-11-17: a /go
# run read a section saying a question was open, parked the whole area,
# and the holder had settled it three days earlier in a section further
# down the same file. The same session renamed a heading and broke a
# source comment citing it by name. Both are things a tool can see, and
# nothing was looking.
#
# So three opt-in shapes, each silent in a document that does not use it:
#
#   ### Nothing can send either write verb {#write-exec-route}
#
#   Status:  settled 2026-11-10
#   Decides: write-exec-route
#
# `{#id}` is pandoc's and kramdown's heading-id syntax, chosen over a
# bracketed `[W7]` because `x[N2]` is ordinary code and a citation gate
# must not read array subscripts. A citation is the document's name, a
# `#` and the id -- a URL fragment, which nothing else in a source tree
# spells. (Not written out here: this file is spread into every tree,
# and a literal one in it would be a citation in each.) GitHub's own
# heading slugs resolve too, so a link that works in a browser passes.
#
# A section is DECISION-BEARING when its header block carries `Decides:`,
# and only those are checked -- absent is not drift, mismatched is.

HEADING_RE = re.compile(r"#{1,6}(?:\s|$)")
ANCHOR_RE = re.compile(r"\s*\{#([A-Za-z0-9_-]+)\}\s*$")
HEADER_RE = re.compile(r"^(Status|Decides):\s*(.*?)\s*$")
STATUS_WORDS = ("open", "settled", "superseded")
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


@dataclass
class Section:
	line: int
	level: int
	title: str
	anchor: str          # the explicit {#id}, or ""
	slug: str            # GitHub's slug of the title
	status: str = ""     # first word of Status:, or ""
	date: str = ""
	decides: str = ""
	header_at: int = 0   # line of the Decides: field
	part: bool = False   # a later header block of the section before it
	lead: str = ""       # the first sentence of the section's prose


def github_slug(title: str) -> str:
	"""The anchor GitHub gives a heading: lowercased, punctuation dropped,
	spaces to hyphens. Backticks and asterisks are punctuation, so the
	slug of `` `make` targets `` is `make-targets`."""
	slug = re.sub(r"[^\w\- ]", "", title.strip().lower())
	return slug.replace(" ", "-")


def first_sentence(paragraph: str) -> str:
	text = " ".join(paragraph.split())
	match = re.search(r"(?<=[.!?])\**\s", text)
	lead = text[:match.start()].rstrip() if match else text
	return lead if len(lead) <= 200 else lead[:197] + "..."


def doc_sections(text: str) -> list[Section]:
	"""Every heading with its anchors, its header block and its lead.

	The header block is the run of `Status:` and `Decides:` lines that
	follows the heading, blank lines allowed before it. The lead is the
	first sentence of the first paragraph after that -- extracted, never
	written separately, which is what lets an index of them be trusted:
	a summary somebody wrote apart from the section is a second set of
	claims that can be wrong where no gate looks.
	"""
	sections: list[Section] = []
	slugs: dict[str, int] = {}
	lines = dict(outside_fences(text))
	numbers = sorted(lines)
	for pos, number in enumerate(numbers):
		line = lines[number]
		if not line.startswith("#"):
			continue
		level = len(line) - len(line.lstrip("#"))
		if level > 6 or line[level:level + 1] not in (" ", ""):
			continue
		title = line[level:].strip()
		anchor = ""
		match = ANCHOR_RE.search(title)
		if match:
			anchor = match.group(1)
			title = title[:match.start()].rstrip()
		base = github_slug(title)
		seen = slugs.get(base, 0)
		slugs[base] = seen + 1
		section = Section(number, level, title, anchor,
		                  base if not seen else f"{base}-{seen}")
		paragraph: list[str] = []
		in_header = True
		for later in numbers[pos + 1:]:
			body = lines[later]
			if body.startswith("#") and body.lstrip("#")[:1] in (" ", ""):
				break
			field = HEADER_RE.match(body) if in_header else None
			if field:
				key, value = field.groups()
				if key == "Status":
					section.status = (value.split() or [""])[0].lower()
					date = DATE_RE.search(value)
					section.date = date.group(1) if date else ""
				else:
					section.decides = value
					section.header_at = later
				continue
			if not body.strip():
				if paragraph:
					break
				continue
			in_header = False
			paragraph.append(body.strip().lstrip("-* ").strip())
		section.lead = first_sentence(" ".join(paragraph))
		sections.append(section)
		rows = []
		for later in numbers[pos + 1:]:
			if HEADING_RE.match(lines[later]):
				break
			if later != section.header_at:
				rows.append((later, lines[later]))
		blocks = later_blocks(section, rows)
		if blocks and not section.decides:
			# The section's own, met late or wrapped: it keeps its anchors.
			first = blocks.pop(0)
			section.status, section.date = first.status, first.date
			section.decides, section.header_at = first.decides, first.header_at
		sections += blocks
	return sections


def decided_keys(section: Section) -> list[str]:
	"""The keys a section decides: one, or several with commas between."""
	return [k for k in re.split(r"\s*,\s*", section.decides) if k]


def later_blocks(section: Section, rows: list[tuple[int, str]]) -> list[Section]:
	"""Header blocks further down a section, each as an entry of its own.

	Until 2026-12-23 only the block right under a heading was read, and 22
	in five trees -- after a paragraph, under a bold line, below a Status:
	wrapped onto two lines -- were dropped with nothing said, so that an
	open question beside a settled one passed. A block opens a paragraph and
	holds a `Decides:`, or it is prose.
	"""
	found: list[Section] = []
	paragraph: list[tuple[int, str]] = []
	for number, body in [*rows, (0, "")]:
		if body.strip():
			paragraph.append((number, body))
			continue
		block, paragraph = paragraph, []
		if not block or not HEADER_RE.match(block[0][1]):
			continue
		part = Section(block[0][0], section.level, section.title, "", "", part=True)
		status = ""
		in_status = False
		for at, row in block:
			field = HEADER_RE.match(row)
			if field and field.group(1) == "Decides":
				part.decides, part.header_at = field.group(2), at
				in_status = False
			elif field:
				status, in_status = field.group(2), True
			elif in_status:
				status += " " + row.strip()
		if part.decides:
			part.status = (status.split() or [""])[0].lower().rstrip(",;")
			date = DATE_RE.search(status)
			part.date = date.group(1) if date else ""
			found.append(part)
	return found


def decision_problems(sections: list[Section], rel: Path) -> list[Problem]:
	"""Refuse a document that contradicts itself about a decision.

	The raidcfgd case exactly: one section says a question is open and
	another says it is settled, or two say settled with nothing marking
	either superseded. A reader finds whichever one comes first.
	"""
	problems: list[Problem] = []
	anchors: dict[str, int] = {}
	by_key: dict[str, list[Section]] = {}
	for s in sections:
		if s.anchor:
			if s.anchor in anchors:
				problems.append(Problem(rel, s.line, 1,
					f"anchor #{s.anchor} repeats line {anchors[s.anchor]}"))
			else:
				anchors[s.anchor] = s.line
		if not s.decides:
			continue
		if s.status not in STATUS_WORDS:
			problems.append(Problem(rel, s.header_at, 1,
				f"Decides: {s.decides} needs a Status: of "
				f"{', '.join(STATUS_WORDS)}"
				+ (f", not {s.status!r}" if s.status else "")))
			continue
		if s.status == "settled" and not s.date:
			problems.append(Problem(rel, s.header_at, 1,
				f"Decides: {s.decides} is settled with no date; "
				f"write `Status: settled YYYY-MM-DD`"))
		for key in decided_keys(s):
			by_key.setdefault(key, []).append(s)
	for key, group in by_key.items():
		live = [s for s in group if s.status != "superseded"]
		settled = [s for s in live if s.status == "settled"]
		opened = [s for s in live if s.status == "open"]
		if len(settled) > 1:
			for s in settled[1:]:
				problems.append(Problem(rel, s.line, 1,
					f"`{key}` is settled here and at line "
					f"{settled[0].line}; mark one superseded"))
		if settled and opened:
			for s in opened:
				problems.append(Problem(rel, s.line, 1,
					f"`{key}` is open here and settled at line "
					f"{settled[0].line}; close this one or supersede "
					f"that"))
	return problems


CITE_RE = r"[A-Za-z0-9_./-]*{doc}#([A-Za-z0-9_-]+)"


def doc_citations(root: Path, name: str) -> list[tuple[str, int, str]] | None:
	"""(file, line, id) for every `<doc>#id` in the tracked text files.

	Asked of `git grep`, which reads the index's list and skips binaries,
	so a build product or a vendored submodule's contents are never read.
	None when there is no git to ask: the caller says so rather than
	reporting zero citations it never looked for.
	"""
	pattern = CITE_RE.format(doc=re.escape(name))
	try:
		r = subprocess.run(["git", "-C", str(root), "grep", "-I", "-n",
		                    "-o", "-E", pattern, "--", "."],
		                   capture_output=True, text=True, timeout=120)
	except (OSError, subprocess.TimeoutExpired):
		return None
	if r.returncode not in (0, 1):
		return None
	found: list[tuple[str, int, str]] = []
	for row in r.stdout.splitlines():
		parts = row.split(":", 2)
		if len(parts) != 3 or not parts[1].isdigit():
			continue
		path, number, hit = parts
		# The path before the name must be the document itself: from the
		# tree root, or from the citing file's own directory.
		prefix = hit.split("#", 1)[0]
		cited = prefix[:-len(name)]
		where = (root / cited / name, root / Path(path).parent / prefix)
		if prefix != name and not any(p.resolve() == (root / name).resolve()
		                              for p in where):
			continue
		found.append((path, int(number), hit.split("#", 1)[1]))
	return found


def citation_problems(root: Path, name: str, text: str,
                      sections: list[Section],
                      counts: dict[str, int]) -> list[Problem]:
	"""A citation naming an anchor the document no longer has.

	The second raidcfgd failure: a heading renamed, and `daemon/write.h`
	still citing it by name. Nothing could catch that while citations
	were prose; a fragment can be resolved.
	"""
	known = {s.anchor for s in sections if s.anchor}
	known |= {s.slug for s in sections if s.slug}
	problems: list[Problem] = []
	rel = Path(name)
	# Links inside the document to its own sections.
	for number, line in outside_fences(text):
		for anchor in re.findall(r"\]\(#([A-Za-z0-9_-]+)\)", line):
			if anchor not in known:
				problems.append(Problem(rel, number, 1,
					f"links to #{anchor}, which no heading here carries"))
	cites = doc_citations(root, name)
	if cites is None:
		return problems
	counts["citations"] = len(cites)
	for path, number, anchor in cites:
		if anchor not in known:
			problems.append(Problem(Path(path), number, 1,
				f"cites {name}#{anchor}, which no heading there carries"))
	return problems


def index_lines(sections: list[Section], which: str) -> list[str]:
	"""The decision-bearing sections, one line each, for `index`.

	Generated on demand rather than committed: a committed index is a
	second file every session appending a decision must regenerate, two
	sessions doing it at once conflict on it, and the only thing a gate
	could check is that it equals what this function prints -- which is
	this function, run again.
	"""
	rows = []
	for s in sections:
		if not s.decides:
			continue
		if which in ("open", "settled", "superseded"):
			if s.status != which:
				continue
		elif which and which not in decided_keys(s):
			continue
		anchor = "-" if s.part else f"#{s.anchor or s.slug}"
		rows.append(f"{s.line}\t{s.status or '?'}\t{s.date or '-'}\t"
		            f"{s.decides}\t{anchor}\t{s.title}"
		            + (f"\n\t{s.lead}" if s.lead else ""))
	return rows


def summaryless_docs(root: Path, files: list[Path],
                     counts: dict[str, int]) -> list[Problem]:
	"""Find Rust doc comments that open with a bare `///` and so have no summary.

	Rust's convention, and rustdoc's rendering, take the first line of a doc
	comment as the summary: it is what the module index shows beside the item
	and what a reader sees first. A comment that opens with an empty `///`
	has none, so the rendered page for the item begins with a heading --
	`# Errors`, usually, because that is the section a public function is
	obliged to carry.

	`missing_docs` cannot see this. The comment is present; it just says
	nothing before its first section, which is how one sat on a public
	function in netcfgd until its 0223 went looking. The rule is netcfgd's,
	from its 2775190, taken into the source 2026-09-15 because a copy
	carrying a rule the source lacks is a copy `sync` erases.

	**This is worth a gate where the run-together case is not.** That one --
	two doc comments with no item between them -- has no exact textual
	signature, and the lint that would catch it,
	`clippy::missing_docs_in_private_items`, reported 447 items in the tree
	that measured it. This one is a single unambiguous pattern: a `///` line
	whose predecessor is not a doc comment, and which carries nothing after
	the slashes. `////` and longer are separators, not doc comments, and are
	left alone.

	The population is the gate's own, not a walk: `files` is what discover()
	kept, so the tree's excludes and git's ignore rules apply, and a vendored
	submodule is a gitlink rather than a directory of `.rs` files. The copy
	this came from walked `rglob` and named its build and vendor directories
	by hand.
	"""
	problems: list[Problem] = []
	scanned = 0
	for path in files:
		if path.suffix != ".rs":
			continue
		try:
			lines = path.read_text(encoding="utf-8").splitlines()
		except (OSError, UnicodeDecodeError):
			continue
		scanned += 1
		rel = path.relative_to(root)
		for index, line in enumerate(lines):
			if line.strip() != "///":
				continue
			# A doc comment *opens* here only if the line above is not one.
			previous = lines[index - 1].strip() if index else ""
			if previous.startswith("///"):
				continue
			problems.append(Problem(rel, index + 1, 1,
			                        "doc comment has no summary line"))
	counts["rust"] = scanned
	return problems


# ------------------------------------------------------------ log entries

#: Gated kinds that are not modules: declarations, and what is not a program.
NOT_MODULES = frozenset({".h", ".hh", ".hpp", ".situ", ".ebnf"})

# A comment or a literal, whichever starts first, so that a `//` inside a
# string opens nothing. Comments are blanked and literals emptied: a call
# named in either is not a call.
C_INERT = re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|"""
                     r"""(?<!\w)'(?:\\.|[^'\\\n])*'""", re.S)
PY_INERT = re.compile(r"""\"{3}.*?\"{3}|'{3}.*?'{3}|#[^\n]*|"""
                      r""""(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""", re.S)
C_DEFINE = re.compile(r"^[ \t]*#[ \t]*define\b(?:[^\n]*\\\n)*[^\n]*", re.M)
PY_DEF = re.compile(r"\bdef[ \t]+\w+")


def log_call_patterns(name: str) -> dict[str, re.Pattern[str]]:
	"""How a call of `name` is written, by how a language writes calls."""
	body = re.escape(name).replace(r"\*", r"\w*")
	return {"c": re.compile(rf"(?<!\w){body}\s*\("),
	        "shell": re.compile(rf"(?<![\w./-]){body}[ \t]+(?![=)])\S"),
	        "lisp": re.compile(rf"\({body}(?![\w-])")}


def log_scan(path: Path) -> tuple[str, str, int] | None:
	"""A module's calling convention, its text with what is not code
	blanked, and its length; None when it cannot be read."""
	try:
		text = path.read_text(encoding="utf-8", errors="replace")
	except OSError:
		return None
	lines = len(text.splitlines())
	if is_python(path):
		return "c", PY_DEF.sub("def", PY_INERT.sub('""', text)), lines
	if path.suffix == ".l":
		return "lisp", re.sub(r"(?m)#.*$", "", text), lines
	if is_shell(path):
		return "shell", re.sub(r"(?m)(?:^|(?<=\s))#.*$", "", text), lines
	# The literals go first: a macro's definition is not an entry, but the
	# `#define` inside a string is not a definition either.
	return "c", C_DEFINE.sub("", C_INERT.sub('""', text)), lines


@dataclass
class LogReport:
	"""What `logs` found, and over how much."""
	silent: list[tuple[int, Path]]
	modules: int
	unread: list[Path]
	dead_calls: list[str]
	dead_none: list[str]


def log_report(root: Path, files: list[Path], cfg: Config) -> LogReport:
	"""Find the modules in which none of the tree's log calls appears.

	Asked for by the holder, 2026-12-16. fuzznet logged every store and
	decision while that was fresh, and the five modules that grew most
	afterwards, 39,000 lines, hold no entry: its own gate checks the entries
	that exist, and nothing can see code with none. A report and not a
	violation, because whether a module decides anything worth an entry is
	the tree's judgement, which it records in `log_none`.
	"""
	calls = {name: log_call_patterns(name) for name in cfg["log_calls"]}
	live: set[str] = set()
	used: set[str] = set()
	report = LogReport([], 0, [], [], [])
	for path in files:
		if path.suffix in NOT_MODULES or not wants_indent(path, cfg):
			continue
		rel = path.relative_to(root)
		exempt = {e for e in cfg["log_none"] if named(rel, e)}
		used |= exempt
		if exempt:
			continue
		scan = log_scan(path)
		if scan is None:
			report.unread.append(rel)
			continue
		style, code, lines = scan
		if not code.strip():
			continue
		report.modules += 1
		found = {n for n, rx in calls.items() if rx[style].search(code)}
		live |= found
		if not found:
			report.silent.append((lines, rel))
	report.silent.sort(key=lambda row: (-row[0], row[1]))
	# A name that matches nothing is a rename the config missed, and reads
	# exactly like a tree that stopped logging.
	report.dead_calls = [n for n in calls if n not in live]
	report.dead_none = [e for e in cfg["log_none"] if e not in used]
	return report


def show_logs(root: Path, files: list[Path], cfg: Config) -> int:
	"""`logs`: the silent modules, longest first. Exit 0 whatever it finds."""
	if not cfg["log_calls"]:
		print("style-gate: log_calls in .style-gate.toml names nothing, so "
		      "which modules log cannot be said here")
		return 0
	report = log_report(root, files, cfg)
	for lines, rel in report.silent:
		print(f"{lines}\t{rel}")
	for name in report.dead_calls:
		print(f"style-gate: log_calls: {name} is called in no module")
	for entry in report.dead_none:
		print(f"style-gate: log_none: {entry} names no module")
	for rel in report.unread:
		print(f"style-gate: {rel} could not be read")
	total = sum(lines for lines, _ in report.silent)
	print(f"style-gate: {len(report.silent)} of {report.modules} module(s) "
	      f"hold no log entry, {total} line(s); a report, not a violation")
	return 0


# ----------------------------------------------------------------- main

def lookup(mode: str, root: Path, cfg: Config, words: list[str]) -> int:
	"""`index [open|settled|superseded|KEY]` and `cites ID`: the named
	lookups, so that a session asks the document a question with a tool
	whose detector has been seen to work rather than with a grep it wrote
	a moment ago. Exit 1 when nothing matched, so a script can tell an
	empty answer from a failed one -- and the empty answer says how many
	sections were looked at.
	"""
	name = cfg["doc_file"]
	doc = root / name
	if not doc.is_file():
		print(f"style-gate: no {name} here to ask", file=sys.stderr)
		return 2
	sections = doc_sections(doc.read_text(encoding="utf-8",
	                                      errors="replace"))
	decisions = sum(1 for s in sections if s.decides)
	if mode == "index":
		rows = index_lines(sections, words[0] if words else "")
		for row in rows:
			print(row)
		print(f"\n{len(rows)} of {decisions} decision-bearing section(s) "
		      f"in {name} ({sum(not s.part for s in sections)} heading(s))", file=sys.stderr)
		return 0 if rows else 1
	if len(words) != 1:
		print("usage: style_gate.py cites ID", file=sys.stderr)
		return 2
	anchor = words[0].lstrip("#")
	cites = doc_citations(root, name)
	if cites is None:
		print("style-gate: no git here to ask for citations",
		      file=sys.stderr)
		return 2
	hits = [c for c in cites if c[2] == anchor]
	for path, number, _ in hits:
		print(f"{path}:{number}")
	target = [s for s in sections if anchor in (s.anchor, s.slug)]
	where = (f"line {target[0].line}" if target
	         else "which no heading carries")
	print(f"\n{len(hits)} of {len(cites)} citation(s) of {name} name "
	      f"#{anchor}, {where}", file=sys.stderr)
	return 0 if hits else 1


def resolve(argv: list[str]) -> tuple[str, Path, list[Path]]:
	mode = argv[0] if argv else "check"
	if mode not in ("check", "fix", "list", "docs", "index", "cites", "logs"):
		print(__doc__, file=sys.stderr)
		raise SystemExit(2)
	rest = argv[1:]
	root = Path.cwd()
	paths = []
	i = 0
	while i < len(rest):
		if rest[i] == "--root":
			root = Path(rest[i + 1]).resolve()
			i += 2
			continue
		if rest[i] in ("-h", "--help"):
			print(__doc__)
			raise SystemExit(0)
		# `index` and `cites` take a word rather than paths; it is carried
		# as a Path and read back with `.name` by main().
		paths.append(Path(rest[i]) if mode in ("index", "cites")
		             else Path(rest[i]).resolve())
		i += 1
	return mode, root, paths


def main(argv: list[str]) -> int:
	mode, root, explicit = resolve(argv)
	cfg = load_config(root)
	if mode in ("index", "cites"):
		return lookup(mode, root, cfg, [str(p) for p in explicit])
	left_out: dict[str, int] = {}
	if explicit:
		files, raw = explicit, 0
	else:
		files, raw, left_out = discover(root, cfg)

	if mode == "logs":
		return show_logs(root, files, cfg)

	if mode == "docs":
		counts: dict[str, int] = {}
		problems = check_docs(root, cfg, counts)
		# Each further document gets its own counts, so the summary below
		# can say what was read in each rather than one sum nobody can
		# check against either file.
		extra: list[tuple[str, dict[str, int]]] = []
		for name in cfg["doc_extra"]:
			extra.append((name, {}))
			problems += check_docs(root, cfg, extra[-1][1], name)
		problems += summaryless_docs(root, files, counts)
		for problem in problems:
			print(problem, file=sys.stderr)
		if problems:
			# The size goes on the FAILURE line too, and that is the whole
			# point rather than a nicety: this mode returns here, so a tree
			# with an inconsistency never reached the report below and never
			# saw its own figure. The documents most worth measuring are the
			# ones with something wrong in them -- measured 2026-10-09, tde
			# was the one red tree of twenty-one and the only one the new
			# figure could not reach.
			size = doc_size(counts).lstrip(", ")
			where = f"{cfg['doc_file']}" + (f" ({size})" if size else "")
			where += "".join(f", {name}" for name, _ in extra)
			print(f"\n{len(problems)} documentation inconsistency(ies) "
			      f"in {where}", file=sys.stderr)
			return 1
		# The population, for the same reason `check` prints its file count
		# and refuses a collapsed list: a verdict with no count cannot tell
		# a clean document from a document nothing looked at. This mode was
		# the only one in the run without one -- the idea was already in
		# this file, one mode over, and this is where it was left out.
		#
		# It also covers the quieter half: if doc_paths() stopped matching,
		# the path check would inspect nothing and the old sentence would
		# not have changed by a word. Now the number moves.
		# Which instrument answered, because the fallback is weaker and
		# a sentence that cannot tell them apart is how a check stops
		# running unnoticed: the index cannot drift with the build state
		# and the filesystem can.
		by = (" by the index" if counts.get("doc_paths_indexed")
		      else " by the filesystem, no git here")
		scanned = (f" ({counts.get('headings', 0)} heading(s)"
		           + (f", {counts['paths']} path(s){by}" if "paths" in counts
		              else ", paths not checked")
		           + f", {counts.get('decisions', 0)} decision(s)"
		           + (f", {counts['citations']} citation(s)"
		              if "citations" in counts
		              else ", citations not checked, no git here")
		           + doc_size(counts) + ")")
		for name, c in extra:
			scanned += (f", {name} ({c.get('headings', 0)} heading(s)"
			            + (f", {c['paths']} path(s))" if "paths" in c
			               else ", paths not checked)"))
		print(f"style-gate: {cfg['doc_file']}{scanned} says nothing twice and names no "
		      f"missing file; {counts['rust']} rust file(s) have a summary "
		      f"line on every doc comment")
		return 0

	if mode == "list":
		for f in files:
			kind = "indent+text" if wants_indent(f, cfg) else "text"
			print(f"{f.relative_to(root)}\t{kind}")
		floor = cfg["floor"]
		if isinstance(floor, float):
			print(f"\n{len(files)} file(s) of {raw} raw; floor is "
			      f"{floor:g} of raw = {floor_count(raw, cfg)}", file=sys.stderr)
		else:
			print(f"\n{len(files)} file(s); floor is {floor}", file=sys.stderr)
		return 0

	if not explicit and collapse(len(files), raw, cfg):
		if raw == 0:
			print("style-gate: discovery found no files at all --",
			      file=sys.stderr)
			print("style-gate:   this is not an empty tree; it is a "
			      "population nothing can be measured against.",
			      file=sys.stderr)
			print("style-gate:   check that --root names the project, and "
			      "run `list`.", file=sys.stderr)
			return 2
		print(f"style-gate: found {len(files)} files, expected at least "
		      f"{floor_count(raw, cfg)} --", file=sys.stderr)
		print("style-gate:   this reads as a clean tree but is a collapsed "
		      "file list.", file=sys.stderr)
		print("style-gate:   check include/exclude in .style-gate.toml, or "
		      "run `list`.", file=sys.stderr)
		return 2

	if mode == "fix":
		rc = 0
		for path in files:
			if not wants_indent(path, cfg):
				continue
			changed, error = fix_file(path, cfg, write=True)
			if error and "no fixer" not in error:
				print(f"style-gate: {path}: {error}", file=sys.stderr)
				rc = 2
			elif changed:
				print(f"fixed {path.relative_to(root)}")
		return rc

	problems = []
	for path in files:
		problems.extend(check_file(path, root, cfg))
	for problem in problems:
		print(problem, file=sys.stderr)
	if problems:
		print(f"\n{len(problems)} convention violation(s) in {len(files)} file(s)",
		      file=sys.stderr)
		return 1
	# "conform" asserted more than was checked, and this repository's own
	# rules say to report what was actually verified. That line used to end
	# "except under-indentation, which is not checked", because the
	# converter never ADDS indentation and a line short of its depth came
	# back unchanged -- a file with no tabs at all passed while printing
	# that it conformed. Closed 2026-09-01: the converter now records the
	# level it declined to write, and the comparison reads that. The
	# caveat goes with the gap rather than outliving it, which is the only
	# reason to touch this line at all.
	# Naming the files that are only PARTLY checked, because a pass line
	# that does not is the thing this one was rewritten to stop being. The
	# column rule needs to know where a string literal starts; for a
	# language this tool cannot lex it is stood down, and those files get
	# every check that is exact without a parser and not that one.
	partial = sum(1 for f in files
	              if wants_indent(f, cfg) and not wants_column_heuristic(f)
	              and not has_fixer(f))
	note = (f" ({partial} without the column rule, which needs a parser "
	        f"this tool does not have)" if partial else "")
	if left_out:
		note += (f"; {sum(left_out.values())} file(s) not checked, their "
		         f"suffix ({' '.join(sorted(left_out))}) shipped but left "
		         f"out of this tree's indent_suffixes and text_suffixes")
	if cfg["log_calls"] and not explicit:
		# One clause where every run sees it: a report that has to be asked
		# for is one nobody asks for.
		logs = log_report(root, files, cfg)
		note += (f"; {len(logs.silent)} of {logs.modules} module(s) hold no "
		         f"log entry (`logs` lists them)")
	print(f"style-gate: {len(files)} file(s) pass: whitespace and "
	      f"indentation{note}")
	return 0


if __name__ == "__main__":
	raise SystemExit(main(sys.argv[1:]))
