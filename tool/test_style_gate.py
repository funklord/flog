#!/usr/bin/env python3
# Copied from ~/.claude/tool/test_style_gate.py -- the source. Keep in sync;
# fix drift the moment you notice it.
"""Regression tests for the style gate and the commit-msg hook beside it,
each one a fault that shipped.

The gate is the most-copied tool in the workspace -- thirteen projects
carry it and every commit in fourteen runs it -- and until 2026-08-28 it
had no tests at all. Both lexer faults fuzznet reported in August reached
every copy before anything caught them, and the floor redesign shipped on
fixture runs done by hand in a scratch directory. A tool this shared
cannot keep being verified by whoever happens to be editing it.

Every test here names the incident that produced it, because a fixture
whose reason is lost gets deleted the next time it is inconvenient. Run
with `make test`, which is wired to fail the build; the suite needs
nothing beyond the standard library and the gate itself.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import style_gate as sg


def tabs(source: str, width: int = 8) -> list[int]:
	"""Leading-tab count per line after conversion, the model's answer."""
	out = sg.convert_c(source, width)
	return [len(l) - len(l.lstrip("\t")) for l in out.splitlines()]


class LexerModel(unittest.TestCase):
	"""convert_c is the model; the checker compares tab counts against it."""

	def test_plain_nesting(self) -> None:
		self.assertEqual(tabs("int f(void) {\n\tif (x) {\n\t\tg();\n\t}\n}\n"),
		                 [0, 1, 2, 1, 0])

	def test_switch_case_bodies_sit_one_deeper(self) -> None:
		src = "void f(void) {\n\tswitch (x) {\n\tcase 1:\n\t\tg();\n\t}\n}\n"
		self.assertEqual(tabs(src), [0, 1, 1, 2, 1, 0])

	def test_braceless_body_is_a_level(self) -> None:
		self.assertEqual(tabs("void f(void) {\n\tif (x)\n\t\tg();\n}\n"),
		                 [0, 1, 2, 0])

	def test_a_body_on_its_heads_line_continues_at_that_line(self) -> None:
		"""beerssh, 2026-10-09: `else e = v ? a` with `: b;` aligned under
		the `?` was reported a tab too shallow. The braceless level opened
		on the head's line stayed open across the continuation, so the
		model put it one deeper than the line the statement began on --
		which is right only at the tab width it was computed for. Inside
		parens this was already handled; outside them it was not, and
		fuzzypickles had two `.arg()` continuations pushed a tab deeper
		to get past it. `if (...)` and `do` take the same path, and the
		statement after must come back to the head's level.
		"""
		for head in ("else", "if (y)", "do"):
			src = ("void f(void) {\n"
			       "\t" + head + " e = v ? a\n"
			       "\t                : b;\n"
			       "\tg();\n"
			       "}\n")
			with self.subTest(head=head):
				self.assertEqual(tabs(src), [0, 1, 1, 1, 0])

	def test_braceless_loop_keeps_its_body_past_an_inner_block(self) -> None:
		"""qtty, 2026-08-27: a braceless loop whose body is a block
		containing another block lost the outer body at the inner closing
		brace, and every following line was reported a tab too deep.

		It cost more than false findings. Twenty-two lines across five
		trees had been indented with tabs THEN SPACES to silence it --
		the mixed indent code-style.md rule 2 forbids outright, which
		this gate accepts because it counts leading tabs and reads the
		spaces as alignment. The tool rejected correct code, the code
		was bent to satisfy the tool, and the tool went quiet.
		"""
		src = ("int f(int rows, int cols, int n) {\n"
		       "\tfor (int y = 0; y < rows; ++y)\n"
		       "\t\tfor (int x = 0; x < cols; ++x) {\n"
		       "\t\t\tfor (int i = 0; i < n; ++i) {\n"
		       "\t\t\t\tg(i);\n"
		       "\t\t\t}\n"
		       "\t\t\tif (ok) return x;\n"
		       "\t\t}\n"
		       "\treturn -1;\n"
		       "}\n")
		self.assertEqual(tabs(src), [0, 1, 2, 3, 4, 3, 3, 2, 1, 0])

	def test_a_brace_that_serves_a_braceless_body_ends_it(self) -> None:
		"""The other side of the same restore, and the reason it is the
		ENCLOSING frame's floor rather than the popped frame's: once the
		block that was the braceless body closes, that body is over.
		Restoring the popped frame's own count leaves it open and pushes
		everything after the block one level too deep -- the original
		fault with its sign flipped.

		The shape is hydra's `site_extractor.cpp`, reduced, and reaching
		it took three tries -- which is the point worth recording. Two
		braceless constructs and a plain statement after the block: same
		under both. Three: same. A nested block: same. What separates
		them is a block closing while braceless bodies are open, followed
		by a line whose indent the lexer must not inflate -- an aligned
		continuation. Under the popped-floor restore the continuation
		goes to 4 instead of 2.

		The first two versions of this test passed under BOTH restores
		and defended nothing, while the variant was measured to differ on
		real trees: 19 findings in hydra against 1, and the extra ones
		were exactly these continuations, which are legitimate alignment.
		Sabotage said the test was empty; only diffing the two lexers
		over a real file said where.
		"""
		src = ("void f(void) {\n"
		       "\tif (a)\n"
		       "\t\tfor (int i = 0; i < n; ++i)\n"
		       "\t\t\tif (b) { c = i; break; }\n"
		       "\tif (c) {\n"
		       '\t\tmsg = fmt("one "\n'
		       '\t\t          "two")\n'
		       "\t\t      .arg(c);\n"
		       "\t}\n"
		       "}\n")
		self.assertEqual(tabs(src), [0, 1, 2, 3, 1, 2, 2, 2, 1, 0])

	def test_extern_c_block_opens_no_level(self) -> None:
		"""fuzznet, 2026-08-20: a linkage block inflated the level for the
		whole header, surfacing as scattered findings on any line carrying
		alignment -- 79 residual lines across seven headers once fixed."""
		src = ('extern "C" {\n'
		       "int fzn_send(int fd, const void *buf, size_t len,\n"
		       "             int flags);\n"
		       "}\n")
		self.assertEqual(tabs(src), [0, 0, 0, 0])

	def test_extern_c_on_a_definition_still_indents(self) -> None:
		"""hydra, 2026-08-23: the first fix marked ANY brace after the
		linkage string transparent, and 47 JNI entry points -- extern "C"
		JNIEXPORT void f(...) { ... } -- were reported at the wrong depth.
		Only a brace directly after the string opens a linkage block."""
		src = ('extern "C" JNIEXPORT void JNICALL\n'
		       "Java_x(JNIEnv *e,\n"
		       "       jlong id) {\n"
		       "\tint y = 1;\n"
		       "}\n")
		self.assertEqual(tabs(src)[3:], [1, 0])

	def test_namespace_block_opens_no_level(self) -> None:
		"""qtty, 2026-08-27: code-style.md's own worked example for this
		rule conformed when saved verbatim and reported two violations when
		a namespace was wrapped round it, nothing else changed. A namespace
		is a brace and not a level, exactly as a linkage block is, and it
		hid the same way: a flush line at column 0 is left alone, so
		namespace contents -- which every gated file writes flush, measured
		94 of 94 -- looked accepted, while any line carrying alignment
		collected a phantom tab. The trees had been converted to the tool's
		answer rather than the document's."""
		src = ("namespace N {\n"
		       "int thing_do(thing_t *t, const char *name,\n"
		       "              uint8_t *out) {\n"
		       "\tif (!t) return 1;\n"
		       "\treturn write(t, name, out,\n"
		       "\t              FLAGS);\n"
		       "}\n"
		       "}\n")
		self.assertEqual(tabs(src), [0, 0, 0, 1, 1, 1, 0, 0])

	def test_namespace_variants_all_open_no_level(self) -> None:
		"""Anonymous, nested-name and inline namespaces are the same brace.
		The name sits between the keyword and the brace and is an
		identifier, so -- unlike extern "C" -- an identifier must NOT clear
		the pending state."""
		for head in ("namespace {", "namespace a::b {", "inline namespace v1 {"):
			src = (head + "\n"
			       "void f() {\n"
			       "\tg(1,\n"
			       "\t  2);\n"
			       "}\n"
			       "}\n")
			self.assertEqual(tabs(src), [0, 0, 1, 1, 0, 0], head)

	def test_namespace_without_a_block_leaves_the_next_brace_alone(self) -> None:
		"""`using namespace std;` and `namespace x = a::b;` both name a
		namespace and open nothing. If the pending state survived the
		semicolon the NEXT brace in the file would be made transparent,
		and a whole struct body would read one level too shallow -- the
		expensive direction to be wrong in."""
		for head in ("using namespace std;", "namespace x = a::b;"):
			src = (head + "\n"
			       "struct S {\n"
			       "\tvoid f() {\n"
			       "\t\tg(1,\n"
			       "\t\t  2);\n"
			       "\t}\n"
			       "};\n")
			self.assertEqual(tabs(src), [0, 0, 1, 2, 2, 1, 0], head)

	def test_define_continuation_is_alignment_not_structure(self) -> None:
		"""fuzznet, 2026-08-14: a multi-line CHECK macro was reported as
		mis-indented because the lexer rewrote a backslash-continued
		directive's lines to the structural level around it."""
		src = ("#define CHECK(cond, msg) \\\n"
		       "\tdo { \\\n"
		       "\t\tif (!(cond)) \\\n"
		       "\t\t\tfail(msg); \\\n"
		       "\t} while (0)\n"
		       "\n"
		       "int f(void) {\n"
		       "\treturn 0;\n"
		       "}\n")
		self.assertEqual(tabs(src), [0, 1, 2, 3, 1, 0, 0, 1, 0])

	def test_raw_string_contents_are_not_code(self) -> None:
		"""hydra embeds whole JavaScript programs in raw strings; walking
		into one once produced 775 findings in four files, none real."""
		src = ('const char *js = R"( { if (x) { } } )";\n'
		       "int f(void) {\n\tg();\n}\n")
		self.assertEqual(tabs(src), [0, 0, 1, 0])

	def test_conversion_is_whitespace_only(self) -> None:
		"""The reindent proof used for every spread of the lexer fix:
		content must be identical once leading whitespace is stripped."""
		src = ('extern "C" {\n'
		       "int f(int a,\n"
		       "      int b);\n"
		       "}\n")
		out = sg.convert_c(src, 8)
		for was, now in zip(src.splitlines(), out.splitlines()):
			self.assertEqual(was.lstrip(), now.lstrip())


class Floor(unittest.TestCase):
	"""The collapse floor, redesigned 2026-08-26 after decaying to between
	22% and 80% of the real count across fourteen projects."""

	def test_fraction_passes_a_healthy_tree(self) -> None:
		self.assertFalse(sg.collapse(8, 10, {"floor": 0.5}))

	def test_fraction_fires_on_a_collapse(self) -> None:
		self.assertTrue(sg.collapse(2, 10, {"floor": 0.5}))

	def test_absolute_form_still_works(self) -> None:
		self.assertTrue(sg.collapse(1, 10, {"floor": 2}))
		self.assertFalse(sg.collapse(3, 10, {"floor": 2}))

	def test_floor_of_one_point_zero_is_refused(self) -> None:
		"""1.0 reads as the old default and would demand every raw path be
		gated; the validator refuses it rather than reinterpreting it."""
		problems = sg.type_problems({"floor": 1.0})
		self.assertTrue(any("floor" in p for p in problems))

	def test_valid_shapes_are_accepted(self) -> None:
		self.assertEqual(sg.type_problems({"floor": 0.4}), [])
		self.assertEqual(sg.type_problems({"floor": 30}), [])
		self.assertTrue(sg.type_problems({"floor": True}))

	def test_raw_of_zero_fires_before_either_shape(self) -> None:
		"""raidcfgd, 2026-08-26: `count < floor * 0` is `0 < 0`, which is
		False, so the fractional floor passed total collapse -- strictly
		weaker there than the absolute form it replaced. Zero raw is judged
		first, and both shapes must refuse it."""
		self.assertTrue(sg.collapse(0, 0, {"floor": 0.4}))
		self.assertTrue(sg.collapse(0, 0, {"floor": 1}))

	def test_floor_count_computes_files_for_both_shapes(self) -> None:
		"""The collapse message used to print the raw fraction -- "expected
		at least 0.35" -- the right number in the wrong unit. floor_count
		is the one place the threshold is computed in files."""
		self.assertEqual(sg.floor_count(10, {"floor": 0.5}), 5)
		self.assertEqual(sg.floor_count(9, {"floor": 0.35}), 3)
		self.assertEqual(sg.floor_count(10, {"floor": 4}), 4)
		self.assertEqual(sg.floor_count(0, {"floor": 0.5}), 0)


class LineRules(unittest.TestCase):
	def test_trailing_whitespace_and_space_before_tab(self) -> None:
		problems = sg.check_text("int x; \n \tint y;\n", Path("t.c"))
		kinds = {p.message for p in problems}
		self.assertTrue(any("trailing" in k for k in kinds))
		self.assertTrue(any("space before tab" in k for k in kinds))

	def test_clean_text_reports_nothing(self) -> None:
		self.assertEqual(sg.check_text("int x;\n\tint y;\n", Path("t.c"),
		                               heuristic=False), [])


def gate_rc(files: dict[str, str], config: str) -> int:
	"""The gate's exit status over `files` in a scratch tree.

	A function rather than a method borrowed by assignment, which is what
	five classes did -- `run_gate = None` at class level, then
	`Cls.run_gate = EndToEnd.run_gate` below it -- and which no type
	checker can follow.
	"""
	with tempfile.TemporaryDirectory() as d:
		root = Path(d)
		(root / ".style-gate.toml").write_text(config)
		for name, text in files.items():
			path = root / name
			path.parent.mkdir(parents=True, exist_ok=True)
			path.write_text(text)
		gate = Path(__file__).resolve().parent / "style_gate.py"
		return subprocess.run(
			[sys.executable, str(gate), "check"],
			cwd=root, capture_output=True).returncode


class EndToEnd(unittest.TestCase):
	"""The gate as a subprocess, the way fourteen Makefiles run it."""

	def run_gate_err(self, files: dict[str, str], config: str) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			(root / ".style-gate.toml").write_text(config)
			for name, text in files.items():
				path = root / name
				path.parent.mkdir(parents=True, exist_ok=True)
				path.write_text(text, encoding="utf-8")
			gate = Path(__file__).resolve().parent / "style_gate.py"
			r = subprocess.run([sys.executable, str(gate), "check"],
			                   cwd=root, capture_output=True, text=True)
			return r.returncode, r.stderr

	def run_gate(self, files: dict[str, str], config: str) -> int:
		return gate_rc(files, config)

	def test_conformant_tree_passes(self) -> None:
		rc = self.run_gate({"a.c": "int f(void) {\n\treturn 0;\n}\n"},
		                   "floor = 0.1\n")
		self.assertEqual(rc, 0)

	def test_violation_fails(self) -> None:
		rc = self.run_gate({"a.c": "int f(void) {\n        return 0;\n}\n"},
		                   "floor = 0.1\n")
		self.assertNotEqual(rc, 0)

	def test_unlexable_file_reports_its_byte_finding_alone(self) -> None:
		"""situ's suite pinned this when the shadow fix overshot: a file
		the tokeniser refuses is checked as bytes, and that one finding
		must stand alone -- the later checks lean on literal exemptions
		the refused parse cannot supply. `X = (\u2014,` will not lex."""
		rc, err = self.run_gate_err(
			{"a.py": "X = (\u2014,\n"}, "floor = 0.1\nascii_only = true\n")
		self.assertNotEqual(rc, 0)
		findings = [l for l in err.splitlines() if l.startswith("a.py:")]
		self.assertEqual(len(findings), 1, findings)

	def test_lexable_python_ascii_is_checked_through_the_tokeniser(self) -> None:
		"""fuzznet, 2026-09-05: wiring this suite into `make check` and
		then sabotaging it. Neutering `python_ascii_problems` to return
		no findings silenced the gate on a VALID Python file whose em
		dash sits in a comment, and the whole suite still passed.

		Nothing here was wrong. The Python case above is deliberately
		unlexable and says so, and the C case below is deliberately
		lexable -- so C's tokeniser path was covered and Python's was
		not, which is an asymmetry rather than a mistaken fixture. The
		gap is exactly the shape the rule exists for: `code-style.md`
		records 437 em dashes and 369 section signs that had collected
		in comments across 163 files of one Qt tree, all of them in
		files that lex perfectly.

		The control that matters is the FIRST assertion: a file that
		parses, so the byte fallback cannot be what answers."""
		import ast

		src = "X = 1  # an em dash \u2014 here\n"
		ast.parse(src)  # the fallback must not be what catches this
		rc, err = self.run_gate_err(
			{"a.py": src}, "floor = 0.1\nascii_only = true\n")
		self.assertNotEqual(rc, 0)
		self.assertRegex(err, r"non-ASCII")
		self.assertIn("a.py:1:", err)

	def test_ascii_finding_does_not_shadow_indent_findings(self) -> None:
		"""hembygd, 2026-08-26: check_file returned at the ASCII block,
		so one em dash suppressed every indentation finding in the file --
		371 findings across 7 files became 3347 across 48 once the dashes
		were spelled out, and the first number was quotable as measured
		fact. Both kinds must be reported together."""
		src = ("int f(void) {\n"
		       "        return 0; /* \u2014 an em dash */\n"
		       "}\n")
		rc, err = self.run_gate_err(
			{"a.c": src}, "floor = 0.1\nascii_only = true\n")
		self.assertNotEqual(rc, 0)
		# Both kinds must appear in one run's output.
		self.assertRegex(err, r"structure says|space-indented")
		self.assertRegex(err, r"ASCII|ascii|U\+2014|0xe2")

	def test_exclude_glob_matches_per_component(self) -> None:
		"""bbq-predictor, 2026-08-28: an ABI-suffixed build directory
		needed one literal exclude per ABI, and hydra carried a stale
		unsuffixed literal for weeks. A glob entry covers every ABI and
		survives the rename that strands a literal."""
		rc = self.run_gate(
			{"a.c": "int f(void) {\n\treturn 0;\n}\n",
			 "build-android-arm64-v8a/junk.c": "int    bad;\n",
			 "build-android-x86_64/junk.c": "int    bad;\n"},
			'floor = 0.1\nexclude = ["build-android-*"]\n')
		self.assertEqual(rc, 0)

	def test_exclude_literal_still_exact(self) -> None:
		"""A literal must not become a prefix match: excluding "build"
		may not swallow build-android. Proven by a violation planted
		inside build-android that must still be REPORTED -- a conformant
		fixture here would pass either way and prove nothing."""
		rc = self.run_gate(
			{"build-android/a.c": "int f(void) {\n        return 0;\n}\n",
			 "b.c": "int g(void) {\n\treturn 0;\n}\n"},
			'floor = 0.1\nexclude = ["build"]\n')
		self.assertNotEqual(rc, 0)

	def test_exclude_collapse_fails_not_passes(self) -> None:
		"""The floor's whole purpose: an exclude that swallows the sources
		must be a red run, not a clean one."""
		files = {f"src/f{i}.c": "int f%d(void) {\n\treturn %d;\n}\n" % (i, i)
		         for i in range(8)}
		rc = self.run_gate(files, 'floor = 0.5\nexclude = ["src"]\n')
		self.assertNotEqual(rc, 0)


class PinnedListSaysWhatItLeavesOut(unittest.TestCase):
	"""A tree naming indent_suffixes replaces the shipped list, so a suffix
	added to it later stops at that tree's config. respec pinned its list
	to add `.l`, and `.sh` never reached it. The pass line names what a
	shipped suffix would have gated and the tree's lists do not."""

	def gate_out(self, config: str) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			(root / ".style-gate.toml").write_text(config)
			(root / "a.c").write_text("int f(void) {\n\treturn 0;\n}\n")
			(root / "b.sh").write_text("f() {\n    true\n}\n")
			gate = Path(__file__).resolve().parent / "style_gate.py"
			r = subprocess.run([sys.executable, str(gate), "check"],
			                   cwd=root, capture_output=True, text=True)
			return r.returncode, r.stdout

	def test_pinned_list_names_the_left_out_script(self) -> None:
		rc, out = self.gate_out('floor = 0.1\nindent_suffixes = [".c"]\n')
		self.assertEqual(rc, 0, out)
		self.assertIn("1 file(s) not checked", out)
		self.assertIn("(.sh)", out)

	def test_shipped_lists_gate_it_and_say_nothing(self) -> None:
		rc, out = self.gate_out("floor = 0.1\n")
		self.assertNotEqual(rc, 0)  # the space-indented script is read
		self.assertNotIn("not checked", out)


class GitDiscovery(unittest.TestCase):
	"""discover()'s git path, against a real repository and a broken one.

	raidcfgd, 2026-08-26: a truncated .git/index -- what a full filesystem
	leaves behind, and that machine has had one -- made ls-files exit 128
	with empty stdout. Read as an empty list it handed the collapse floor
	a raw population of zero, which no floor could fire against, so the
	gate printed "0 files conform" and exited 0 and make propagated the
	pass. Both directions are held here: the healthy repository must still
	answer 0, or the refusal proves nothing about the instrument.
	"""

	def make_repo(self, root: Path) -> None:
		env = dict(os.environ,
		           GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")

		def run(*args: str) -> None:
			subprocess.run(["git", "-C", str(root)] + list(args),
			               env=env, capture_output=True, check=True)
		run("init", "-q")
		(root / ".style-gate.toml").write_text("floor = 0.1\n")
		(root / "a.c").write_text("int f(void) {\n\treturn 0;\n}\n")
		run("add", ".")
		run("-c", "user.name=t", "-c", "user.email=t@t.invalid",
		    "commit", "-q", "-m", "t")

	def run_gate(self, root: Path) -> subprocess.CompletedProcess[str]:
		gate = Path(__file__).resolve().parent / "style_gate.py"
		return subprocess.run([sys.executable, str(gate), "check"],
		                      cwd=root, capture_output=True, text=True)

	def test_healthy_repository_still_passes(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			self.make_repo(root)
			out = self.run_gate(root)
			self.assertEqual(out.returncode, 0, out.stderr)

	def test_truncated_index_is_a_broken_instrument_not_a_pass(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			self.make_repo(root)
			(root / ".git" / "index").write_bytes(b"")
			out = self.run_gate(root)
			# 2, not 0 and not 1: a broken instrument is neither a clean
			# tree nor a style violation.
			self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
			self.assertIn("cannot list the files", out.stderr)
			# git's own message must survive into the report; turning it
			# into a count is what threw it away.
			self.assertIn("index file smaller than expected", out.stderr)

	# 2026-08-31, this repository. A session running as a different uid from
	# the tree's owner tripped git's dubious-ownership guard. rev-parse
	# exited 128, in_git_repo read that as "not a repository", and discover()
	# fell through to the filesystem walk -- which counts `.git` itself. Raw
	# population 1084 instead of 18, and the gate failed with "found 15
	# files, expected at least 444 -- check include/exclude in
	# .style-gate.toml". The excludes were fine; an hour was available to
	# spend on them.
	#
	# The fixture makes .git/HEAD unreadable instead of reproducing the
	# ownership case, which would need a second uid. Both leave a `.git` in
	# place and both make rev-parse exit 128 with "not a git repository",
	# which is the whole of what the caller can see.
	@unittest.skipIf(os.geteuid() == 0, "root ignores the mode bits")
	def test_unreadable_repository_is_not_a_tree_without_one(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			self.make_repo(root)
			(root / ".git" / "HEAD").chmod(0o000)
			try:
				out = self.run_gate(root)
			finally:
				(root / ".git" / "HEAD").chmod(0o644)
		# 2, like the truncated index above: a broken instrument is neither
		# a clean tree nor a style violation. A 0 here is the whole fault.
		self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
		self.assertIn("will not read it", out.stderr)

	# The control, and the reason the check is `.git` rather than the exit
	# code: a tree that is genuinely not a repository exits 128 from
	# rev-parse too, with the same message, and it must still walk. That is
	# the case the fallback was built for and refusing it would break every
	# tree that has not been initialised yet.
	def test_a_tree_with_no_git_still_walks(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			(root / ".style-gate.toml").write_text("floor = 0.1\n")
			(root / "a.c").write_text("int f(void) {\n\treturn 0;\n}\n")
			out = self.run_gate(root)
		self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


class BracedInitialiser(unittest.TestCase):
	"""Two indentations are legal under a brace, and the gate accepted one.

	bbq-predictor 2026-08-27, hembygd the same day in C++: an aligned
	continuation inside `= {` was rejected while the identical thing inside
	`(` was accepted. Both projects reshaped the source rather than the
	tool -- bbq-predictor rewrote a test to `QStringList() << ...` purely
	to pass -- which is the deform-the-source-to-satisfy-the-checker shape.

	The first attempt made the brace transparent so the aligned form was
	the expected one. It passed every fixture and produced 764 findings
	across eleven trees, because the OTHER form is equally legal and
	equally present: raidcfgd indents its brace continuations by a tab.
	Nothing structural distinguishes them; the choice is the author's.

	So the gate accepts both, and this class pins both plus the cases the
	change must not touch.
	"""

	def gate(self, body: str) -> int:
		return gate_rc({"a.c": body}, "floor = 0.1\n")

	def test_an_aligned_brace_continuation_is_accepted(self) -> None:
		self.assertEqual(self.gate(
			"void f(void)\n{\n\tconst int a[] = {1,\n\t                 2};\n}\n"), 0)

	def test_a_designated_initialiser_aligns_the_same_way(self) -> None:
		self.assertEqual(self.gate(
			"void f(void)\n{\n\tstruct s v = {.x = 1,\n\t              .y = 2};\n}\n"), 0)

	# raidcfgd's form. The first attempt broke exactly this, in 764 places.
	def test_a_tab_indented_brace_continuation_is_still_accepted(self) -> None:
		self.assertEqual(self.gate(
			"void f(void)\n{\n\tconst int a[] = {1,\n\t\t2};\n}\n"), 0)

	# raidcfgd 2026-11-02: an initialiser as a call argument. The line after
	# its `}` continues the call, and was reported a tab too shallow because
	# the brace's inner line had taken over the statement's level.
	def test_a_continuation_after_an_initialiser_argument_is_accepted(self) -> None:
		self.assertEqual(self.gate(
			"void f(void)\n{\n\tint n = g(a\n\t          == h{1,\n"
			"\t               2}\n\t        && b);\n}\n"), 0)

	# And the level given back is the statement's, not any level: the same
	# continuation a tab deeper is still wrong.
	def test_a_continuation_after_an_initialiser_still_holds_its_level(self) -> None:
		self.assertNotEqual(self.gate(
			"void f(void)\n{\n\tint n = g(a\n\t          == h{1,\n"
			"\t               2}\n\t\t\t&& b);\n}\n"), 0)

	# The control the first attempt chose, and it was the wrong one: it is
	# drawn from the construct being IMITATED rather than the one being
	# changed, so it could not catch a regression in brace handling. Kept
	# because it must still hold, not because it discriminates.
	def test_a_paren_continuation_is_unaffected(self) -> None:
		self.assertEqual(self.gate(
			"void f(void)\n{\n\tg(1,\n\t  2);\n}\n"), 0)

	# The one that stops this being a general loosening. Accepting "either
	# of two levels" must not become "any level": a continuation one level
	# deeper than the indented form is still wrong and still reported.
	def test_a_continuation_deeper_than_either_form_is_still_reported(self) -> None:
		self.assertNotEqual(self.gate(
			"void f(void)\n{\n\tconst int a[] = {1,\n\t\t\t2};\n}\n"), 0)

	# A brace with nothing after it opens an ordinary block and is not
	# dual: its body has one right answer, and marking every brace would
	# switch a level of depth checking off inside every function.
	#
	# The fixture has to be built so that the WRONG version would differ,
	# which is the lesson the first attempt paid for. Dual acceptance is
	# "have == want - 1", so a body three tabs deep never exercises it --
	# an earlier version of this test used one and passed against a gate
	# that marked every brace, proving nothing. This body is one tab plus
	# alignment: shallow by exactly one, and carrying columns enough to be
	# reported at all rather than falling into the flush-line branch.
	def test_a_brace_with_no_content_after_it_is_not_dual(self) -> None:
		src = ("void f(void)\n{\n\tconst int a[] = {\n"
		       "\t                 1,\n\t};\n}\n")
		self.assertNotEqual(self.gate(src), 0)

	# The construct that produced the original report, rather than one
	# built from its description -- reduced in hembygd from
	# src/qt/gamewidget.cpp's facing_tile() and playscript.cpp's V2i,
	# both of which were rewritten as two scalars to get past the old
	# gate. `V2i` is a real type there, so this is the shape a C++ author
	# writes rather than the shape a fault description implies.
	#
	# **It carries its own control and that is why it is kept whole.**
	# The bare `{ }` scope block underneath is the other half of the
	# brace-handling fault -- the one that LOSES a level -- which neither
	# tree has ever managed to reproduce. It passed the old gate and
	# passes this one, in the same file and the same invocation as the
	# initialiser that did not. So one run says both things: the aligned
	# continuation is accepted now, and a bare block was not disturbed
	# getting there. The synthetic test above pins the second property
	# from the other direction, by sabotage; this pins it by construction.
	def test_the_construct_that_produced_the_report(self) -> None:
		self.assertEqual(self.gate(
			"void f(void)\n"
			"{\n"
			"\tV2i v = { a + b,\n"
			"\t          c + d };\n"
			"\t{\n"
			"\t\tint x = 1;\n"
			"\t\t(void)x;\n"
			"\t}\n"
			"}\n"), 0)


class LambdaInBracelessBody(unittest.TestCase):
	"""A lambda took a level belonging to a loop it was nested inside.

	qtty 2026-08-27, immediately after the closing-brace fix. Correctly
	tabbed code was rejected, and the discriminating control is that the
	same lambda inside a BRACED loop conformed -- so the trigger was the
	braceless level, not the lambda.

	`{` consumed a pending braceless body on the reasoning that the brace
	takes the level that body would have had. That is right for a brace
	that IS the body and wrong for one opening an expression inside it: by
	the time the lambda opens, the inner block has already taken the level,
	and what is left pending belongs to the statement the whole block is
	part of.

	The first attempt conditioned the decrement on `await_body`, which
	fixed this and broke aligned continuations -- 179 findings across
	twelve trees, because it also moved the case where the lambda IS the
	braceless body's statement, which every tree writes the other way. The
	frame's own floor separates the two: consume a body opened inside this
	block, never one inherited from around it.
	"""

	def gate(self, src: str) -> int:
		return gate_rc({"a.cpp": src}, "floor = 0.1\n")

	def test_the_fault_correct_code_is_accepted(self) -> None:
		src = ("void f(int n)\n{\n"
		       "\tfor (int y = 0; y < n; ++y)\n"
		       "\t\tfor (int x = 0; x < n; ++x) {\n"
		       "\t\t\tauto g = [&] {\n"
		       "\t\t\t\th();\n"
		       "\t\t\t};\n"
		       "\t\t\tk();\n"
		       "\t\t}\n}\n")
		self.assertEqual(self.gate(src), 0)

	def test_the_shape_the_bug_demanded_is_now_rejected(self) -> None:
		"""qtty's real construct, as the bug deformed it.

		Reduced from src/graphics/graphics.cpp, which is where this was
		found. The lambda's body sits a level below its own statement and
		the closing `};` a level below that -- dedented past the lines
		either side of it, which is the fault's fingerprint and not
		something anyone writes on purpose.

		It has to be the real shape. An invented one written in pure tabs
		is accepted whatever the lexer thinks, because a line inside an
		unterminated statement is left where it stands; only the spaces
		here make the gate re-level it and so make this a test at all.
		"""
		src = ("void f(int n)\n{\n"
		       "\tfor (int cy = 0; cy < n; ++cy)\n"
		       "\t\tfor (int cx = 0; cx < n; ++cx) {\n"
		       "\t\t\tconst int X = cx;\n"
		       "\t\t\tauto sample = [&](double fy) -> int {\n"
		       "\t\t\t    int sx = 1;\n"
		       "\t\t\t    return sx;\n"
		       "\t\t    };\n"
		       "\t\t\tconst int top = sample(0.25);\n"
		       "\t\t}\n}\n")
		self.assertNotEqual(self.gate(src), 0)

	def test_the_braced_control_still_conforms(self) -> None:
		"""qtty's control: the identical lambda under a BRACED loop.

		It conformed before the fix and must still, or the fix has moved
		something other than the braceless case.
		"""
		src = ("void f(int n)\n{\n"
		       "\tfor (int y = 0; y < n; ++y) {\n"
		       "\t\tauto g = [&] {\n"
		       "\t\t\th();\n"
		       "\t\t};\n"
		       "\t\tk();\n"
		       "\t}\n}\n")
		self.assertEqual(self.gate(src), 0)

	def test_a_lambda_that_is_the_braceless_body_is_unmoved(self) -> None:
		"""The case the first attempt broke, in the shape twelve trees write.

		The lambda's call IS the braceless `if`'s body, so its brace does
		take that level, and the outer close sits at the `if`'s own depth.
		This is what produced 179 findings when it moved; it must not.
		"""
		src = ("void f(void)\n{\n"
		       "\tif (!e())\n"
		       "\t\tsingle(13000, [&] {\n"
		       "\t\t  const int v = 1;\n"
		       "\t\t  use(v);\n"
		       "\t});\n}\n")
		self.assertEqual(self.gate(src), 0)

	DEEPER = ("void f(void)\n{\n\tif (a)\n\t\treturn any([](int b) {\n"
	          "\t\t\tif (b)\n\t\t\t\tg();\n\t\t\treturn b;\n"
	          "\t\t}, [] {\n\t\t\th();\n\t\t});\n\tk();\n}\n")

	def test_a_block_in_a_braceless_body_may_stand_one_deeper(self) -> None:
		"""snurra 2026-12-30: 26 such lines, held to a level too few. A
		second block among the arguments is in the same body."""
		self.assertEqual(self.gate(self.DEEPER), 0)

	def test_such_a_block_is_held_to_what_its_first_line_said(self) -> None:
		for was, bent in (("\t\t\treturn b;", "\t\treturn b;"),
		                  ("\t\t});", "\t});"),
		                  ("\tk();", "\t\tk();")):
			self.assertEqual(self.DEEPER.count(was + "\n"), 1)
			self.assertNotEqual(self.gate(self.DEEPER.replace(was + "\n", bent + "\n")), 0, was)

	def test_a_list_in_a_loops_head_keeps_the_loops_around_it(self) -> None:
		"""Its `}` ends no statement. The outer loop's level went with it,
		and four trees had bent correct lines to tabs and spaces for it."""
		src = ("void f(void)\n{\n\tfor (int a : b)\n"
		       "\t\tfor (int c : {1, 2})\n"
		       "%sg(a, c);\n\tk();\n}\n")
		self.assertEqual(self.gate(src % "\t\t\t"), 0)
		self.assertNotEqual(self.gate(src % "\t\t    "), 0)

	def test_heads_on_one_line_make_one_level(self) -> None:
		"""The body on the next line was read as a continuation of them."""
		for head in ("if (a) for (;;)", "if (a) for (int c : {1, 2})", "else while (b)"):
			for around, tabs in (("", "\t"), ("\tfor (;;)\n", "\t\t")):
				bare = f"void f(void)\n{{\n{around}{tabs}{head}\n%sg();\n\tk();\n}}\n"
				block = (f"void f(void)\n{{\n{around}{tabs}{head} {{\n"
				         f"%sg();\n{tabs}}}\n\tk();\n}}\n")
				for src in (bare, block):
					self.assertEqual(self.gate(src % (tabs + "\t")), 0, src)
					self.assertNotEqual(self.gate(src % (tabs + "\t\t")), 0, src)

	def test_an_else_stands_with_its_if_and_a_while_with_its_do(self) -> None:
		"""The statement before had closed the bodies around the `if`, so
		under a braceless loop an `else` was held to a level too few."""
		for name, body, wrong in (
			("block", "\tfor (;;)\n\t\tif (a) {\n\t\t\tg();\n\t\t} else {\n"
			 "\t\t\th();\n\t\t\tj();\n\t\t}\n", ("\t\t\tj", "\t\tj")),
			("bare", "\tfor (;;)\n\t\tif (a)\n\t\t\tg();\n\t\t// b\n\t\telse\n"
			 "\t\t\th();\n", ("\t\telse", "\telse")),
			("own line", "\tfor (;;)\n\t\tif (a) {\n\t\t\tg();\n\t\t}\n\t\telse {\n"
			 "\t\t\th();\n\t\t}\n", ("\t\telse", "\telse")),
			("two ifs", "\tif (a)\n\t\tif (b)\n\t\t\tg();\n\t\telse\n\t\t\th();\n"
			 "\telse\n\t\tj();\n", ("\telse\n\t\tj", "\t\telse\n\t\tj")),
			("else if", "\tfor (;;)\n\t\tif (a) {\n\t\t\tg();\n\t\t} else if (b)\n"
			 "\t\t\th();\n\t\telse\n\t\t\tj();\n", ("\t\t\tj", "\t\tj")),
			("do", "\tif (a)\n\t\tdo {\n\t\t\tg();\n\t\t} while (b);\n\telse\n"
			 "\t\th();\n", ("\t\t} while", "\t} while")),
			("bare do", "\tif (a)\n\t\tdo\n\t\t\tg();\n\t\twhile (b);\n",
			 ("\t\twhile", "\twhile")),
			("a loop, no do", "\tif (a)\n\t\tg();\n\twhile (b)\n\t\th();\n",
			 ("\twhile", "\t\twhile")),
		):
			src = "void f(void)\n{\n" + body + "\tk();\n}\n"
			with self.subTest(name):
				self.assertEqual(self.gate(src), 0)
				self.assertEqual(src.count(wrong[0]), 1)
				self.assertNotEqual(self.gate(src.replace(*wrong)), 0)
				self.assertNotEqual(self.gate(src.replace("\tk();", "\t\tk();")), 0)

	def test_a_body_after_the_branch_that_held_its_head(self) -> None:
		"""snurra's video.cpp: a statement of its own where the branch is out."""
		src = ("void f(void)\n{\n#ifdef A\n\tif (a)\n#endif\n"
		       "%sg();\n\tk();\n}\n")
		self.assertEqual(self.gate(src % "\t"), 0)
		self.assertEqual(self.gate(src % "\t\t"), 0)
		self.assertNotEqual(self.gate(src % "\t\t\t"), 0)

	def test_a_brace_that_is_the_braceless_body_still_takes_its_level(self) -> None:
		"""The rule the fix must not undo, from the shipped fix's own case."""
		src = ("void f(int n)\n{\n"
		       "\tfor (int i = 0; i < n; i++)\n"
		       "\t\tif (i) {\n"
		       "\t\t\tg();\n"
		       "\t\t\tg();\n"
		       "\t\t}\n}\n")
		self.assertEqual(self.gate(src), 0)

	def test_an_aligned_continuation_under_a_braceless_body(self) -> None:
		"""What the await_body attempt broke: a continued argument."""
		src = ("void f(void)\n{\n\tif (a)\n"
		       "\t\tg(\"x\"\n\t\t  \"y\");\n}\n")
		self.assertEqual(self.gate(src), 0)

	def test_a_lambda_argument_with_no_braceless_level_anywhere(self) -> None:
		"""No pending body at all: the decrement was never in play."""
		src = ("void f(void)\n{\n\tsingle(1, [&] {\n"
		       "\t\tg();\n\t});\n}\n")
		self.assertEqual(self.gate(src), 0)


class UnderIndentation(unittest.TestCase):
	"""The gate never reported a line with too FEW tabs.

	Found 2026-08-27, closed 2026-09-01. The converter re-expresses excess
	tabs as alignment and never ADDS indentation, so a line short of the
	structural depth came back unchanged and compared equal to itself. A
	file with no tabs at all reported that it conformed.

	Closing it needed the switch model fixed first, because the blindness
	was hiding three faults in it: a braced `case` counted its brace AND
	its label level, this workspace's majority label style was the one the
	model did not implement, and a comment introducing a label was held to
	the body's level. Naively reporting short lines gave 6332 findings
	across seventeen trees; with the model corrected, 396.
	"""

	def gate(self, src: str, cfg: str = "floor = 0.1\n") -> int:
		return gate_rc({"a.cpp": src}, cfg)

	# --- the blindness itself, which is what this closes -------------
	def test_a_short_line_is_reported(self) -> None:
		self.assertNotEqual(self.gate(
			"void f(void)\n{\n\tif (a) {\n\tg();\n\t}\n}\n"), 0)

	def test_a_file_with_no_tabs_at_all_is_reported(self) -> None:
		"""It reported that it conformed. Nothing else in the suite asks."""
		self.assertNotEqual(self.gate(
			"void f(void)\n{\nif (a) {\ng();\n}\n}\n"), 0)

	def test_a_whole_block_short_by_one_is_reported(self) -> None:
		self.assertNotEqual(self.gate(
			"void f(void)\n{\n\tif (a) {\n\t\tif (b) {\n"
			"\t\tg();\n\t\t}\n\t}\n}\n"), 0)

	def test_correct_code_stays_clean(self) -> None:
		self.assertEqual(self.gate(
			"void f(void)\n{\n\tif (a) {\n\t\tg();\n\t}\n}\n"), 0)

	# --- the switch model the blindness was hiding -------------------
	def test_a_braced_case_body_is_one_level_below_its_label(self) -> None:
		"""Not two. The brace and `case_extra` were both counted.

		Invisible before, because counting twice can only ask for MORE
		indentation than the file has.
		"""
		self.assertEqual(self.gate(
			"void f(int a)\n{\n\tswitch (a) {\n\t\tcase 1: {\n"
			"\t\t\tg();\n\t\t}\n\t}\n}\n"), 0)

	def test_labels_at_the_switch_level_conform(self) -> None:
		"""2815 switches in this workspace, against 108 the other way."""
		self.assertEqual(self.gate(
			"void f(int a)\n{\n\tswitch (a) {\n\tcase 1:\n"
			"\t\tg();\n\t\tbreak;\n\t}\n}\n"), 0)

	def test_labels_one_deeper_conform_too(self) -> None:
		"""Both styles are legal; the model learns, it does not rule."""
		self.assertEqual(self.gate(
			"void f(int a)\n{\n\tswitch (a) {\n\t\tcase 1:\n"
			"\t\t\tg();\n\t\t\tbreak;\n\t}\n}\n"), 0)

	def test_a_switch_indented_two_ways_is_reported(self) -> None:
		"""Learning a style is not standing down: the switch must keep it."""
		self.assertNotEqual(self.gate(
			"void f(int a)\n{\n\tswitch (a) {\n\tcase 1:\n\t\tg();\n"
			"\t\tbreak;\n\t\tcase 2:\n\t\tg();\n\t\tbreak;\n"
			"\t}\n}\n"), 0)

	def test_a_comment_introducing_a_label_sits_with_the_label(self) -> None:
		"""157 lines in one qtty file were reported for this alone."""
		self.assertEqual(self.gate(
			"int f(int m)\n{\n\tswitch (m) {\n"
			"\t// why the next one is what it is\n"
			"\tcase 1:\n\t\treturn 1;\n\t}\n}\n"), 0)

	def test_a_comment_before_the_first_label_does_not_crash(self) -> None:
		"""It did. The learning pass had nothing to add yet and added None.

		The sweep that should have caught it counted findings by grepping,
		and a traceback prints none -- so two trees reported zero and read
		as clean. The liveness check is a file count, not an empty result.
		"""
		self.assertEqual(self.gate(
			"int f(int m)\n{\n\tswitch (m) {\n\t// a leading comment\n"
			"\tcase 1:\n\t\treturn 1;\n\t}\n}\n"), 0)

	# --- labels on a block rather than a switch ----------------------
	def test_access_specifiers_conform_either_way(self) -> None:
		"""732 level with the members, 642 one out."""
		self.assertEqual(self.gate(
			"class X {\npublic:\n\tX();\nprivate:\n\tint m_a;\n};\n"), 0)
		self.assertEqual(self.gate(
			"class Y {\n\tpublic:\n\tY();\n};\n"), 0)
		# Qt's, in either spelling: no_keywords leaves only the second.
		for label in ("public slots", "private Q_SLOTS", "Q_SIGNALS"):
			self.assertEqual(self.gate(
				f"class Z {{\n{label}:\n\tvoid f();\n}};\n"), 0)

	def test_goto_labels_conform_either_way(self) -> None:
		"""3689 level with the statement, 48 one out."""
		self.assertEqual(self.gate(
			"int f(void)\n{\n\tint r = 0;\n\tgoto out;\nout:\n"
			"\treturn r;\n}\n"), 0)
		self.assertEqual(self.gate(
			"int g(void)\n{\n\tint r = 0;\n\tgoto out;\n\tout:\n"
			"\treturn r;\n}\n"), 0)

	def test_a_member_short_of_the_class_level_is_still_reported(self) -> None:
		"""The label may move. What follows it may not."""
		self.assertNotEqual(self.gate(
			"class X {\npublic:\n\tX();\nvoid f();\n};\n"), 0)


class PythonStructuralDepth(unittest.TestCase):
	"""Tab-indented Python got no structural check at all.

	`convert_python` measured a line's indent with `line.lstrip(" ")`,
	which counts spaces and ignores tabs. Every tab-indented line therefore
	had a column count of zero and was passed through untouched -- so the
	converter re-expressed a file still written in spaces and inspected
	nothing in a converted one. Every Python file in this workspace is
	converted, so the structural half was inert wherever it ran.

	What made it look alive is that a sabotaged file WAS caught: an
	inconsistent indent stops the file parsing, and the syntax check
	reports that. A block moved uniformly stays valid Python and passed --
	26 real lines of tool/sync.py, moved a tab, reported nothing.

	The check is held to STATEMENT rows. Python fixes a statement's
	indentation and a continuation's is free, which is not a limitation
	worked around but the language: see the limit pinned at the bottom.
	"""

	def gate(self, src: str) -> int:
		return gate_rc({"a.py": src}, "floor = 0.1\nindent_width = 4\n")

	def test_a_block_over_indented_as_a_whole_is_reported(self) -> None:
		"""Valid Python, and the case the sabotage control was built on."""
		self.assertNotEqual(self.gate(
			"def f(a):\n\tif a:\n\t\t\tx = 1\n\t\t\treturn x\n"
			"\treturn 0\n"), 0)

	def test_a_statement_under_indented_is_reported(self) -> None:
		self.assertNotEqual(self.gate("def f(a):\n\tif a:\n\treturn 1\n"), 0)

	def test_correct_code_stays_clean(self) -> None:
		self.assertEqual(self.gate(
			"def f(a):\n\tif a:\n\t\treturn 1\n\treturn 0\n"), 0)

	def test_space_before_tab_is_still_caught(self) -> None:
		self.assertNotEqual(self.gate(
			"def f(a, b):\n\treturn g(a,\n \t       b)\n"), 0)

	# --- continuations, which this must NOT hold to a depth -----------
	def test_an_aligned_continuation_conforms(self) -> None:
		self.assertEqual(self.gate(
			"def f(a, b):\n\treturn g(a,\n\t         b)\n"), 0)

	def test_a_hanging_indent_conforms(self) -> None:
		"""20998 continuation rows in this workspace are hung one tab."""
		self.assertEqual(self.gate(
			"def f(a, b):\n\treturn g(a,\n\t\tb)\n"), 0)

	def test_a_deeper_hanging_indent_conforms(self) -> None:
		"""2847 are hung two, 424 three, 64 four. None of them is wrong."""
		self.assertEqual(self.gate(
			"def f(a, b):\n\treturn g(a,\n\t\t\tb)\n"), 0)

	def test_a_nested_literal_conforms(self) -> None:
		"""Nesting varies the tab count WITHIN one logical line, which is
		why per-logical-line consistency cannot be the rule either."""
		self.assertEqual(self.gate(
			'X = {\n\t"k": {\n\t\t"a": 1,\n\t},\n}\n'), 0)

	def test_a_comment_inside_a_continuation_is_left_alone(self) -> None:
		"""It has no structural depth, so its own column decides -- and
		deciding means leaving it, not dividing its column by the width.
		Dividing reported 43 lines across four trees, all of them right."""
		self.assertEqual(self.gate(
			"def f(s):\n\treturn [e for e in s\n\t        if e\n"
			"\t        # why this one is excluded\n\t        and e.ok]\n"), 0)

	def test_alignment_carried_in_tabs_is_NOT_caught(self) -> None:
		"""The limit, pinned, because the entry that asked for this
		expected it to be the whole job.

		A continuation whose alignment was converted to tabs -- what
		`unexpand --first-only` does -- renders correctly at the width it
		was made at and moves at every other. It cannot be told apart from
		a hanging indent by structure, because the shapes are the same
		ones: measured over 288 files, +1/+2/+3/+4 tabs occur thousands of
		times each, with and without trailing spaces, all legitimate. If
		this ever starts failing, something has found a discriminator and
		the entry in project.md should be re-read before it is celebrated.
		"""
		self.assertEqual(self.gate(
			"def f(a, b):\n\treturn g(a,\n\t\t\t     b)\n"), 0)


class JavaIsGated(unittest.TestCase):
	"""Until 2026-12-23 no Java was read unless a tree named the suffix, and
	one did: the brace rule for Java had nothing to look at."""

	GOOD = ("class A {\n\t/**\n\t * Doc.\n\t */\n\tint a = f(1,\n\t          2);\n"
	        "\tvoid g() {\n\t\tif (a) {\n\t\t\th();\n\t\t}\n\t}\n}\n")

	def test_tabs_and_braces_are_judged_and_good_java_passes(self) -> None:
		config = "floor = 0\n"
		self.assertEqual(gate_rc({"A.java": self.GOOD}, config), 0)
		spaces = self.GOOD.replace("\tvoid", "    void")
		self.assertNotEqual(gate_rc({"A.java": spaces}, config), 0)
		brace = self.GOOD.replace("if (a) {", "if (a)\n\t\t{")
		self.assertNotEqual(gate_rc({"A.java": brace}, config), 0)


class ShellIsGated(unittest.TestCase):
	"""`.sh` was in no suffix list while a suffixless shell script was.

	Signalled from raidcfgd 2026-10-01: `tool/hooks/commit-msg` was gated
	and `tool/inject.sh` beside it was not. Settled by the holder
	2026-11-23 -- tabs wherever they cannot change what the script does,
	and not for a script that must stay short or that nobody reads.
	"""

	def gate(self, src: str, name: str = "a.sh", config: str = "") -> int:
		return gate_rc({name: src}, "floor = 0.1\n" + config)

	def test_tab_indented_shell_passes(self) -> None:
		self.assertEqual(self.gate("#!/bin/sh\nif true; then\n\techo a\nfi\n"), 0)

	def test_space_indented_shell_is_caught(self) -> None:
		self.assertNotEqual(self.gate("#!/bin/sh\nif true; then\n    echo a\nfi\n"), 0)

	def test_heredoc_body_is_data(self) -> None:
		"""A config written out byte for byte keeps its spaces."""
		self.assertEqual(self.gate(
			"#!/bin/sh\ncat > f <<EOF\n  key = value\n    nested\nEOF\necho done\n"), 0)

	def test_quoted_heredoc_and_dash_heredoc_are_data(self) -> None:
		self.assertEqual(self.gate(
			"#!/bin/sh\ncat <<'X'\n  a $b\nX\nif true; then\n\tcat <<-Y\n\t  c\n\tY\nfi\n"), 0)

	def test_code_after_a_heredoc_is_checked_again(self) -> None:
		self.assertNotEqual(self.gate(
			"#!/bin/sh\ncat <<EOF\n  data\nEOF\nif true; then\n    echo a\nfi\n"), 0)

	def test_multi_line_string_is_data(self) -> None:
		self.assertEqual(self.gate(
			"#!/bin/sh\nusage=\"usage: x\n    -h  help\n    -v  verbose\"\necho \"$usage\"\n"), 0)

	def test_a_shift_is_not_a_heredoc(self) -> None:
		"""Read as one, it would claim the rest of the file as data."""
		self.assertNotEqual(self.gate(
			"#!/bin/sh\nx=$(( 1 << n ))\nif true; then\n    echo a\nfi\n"), 0)

	def test_an_unterminated_heredoc_claims_nothing(self) -> None:
		self.assertNotEqual(self.gate(
			"#!/bin/sh\ncat <<EOF\nif true; then\n    echo a\nfi\n"), 0)

	def test_an_apostrophe_in_a_comment_opens_nothing(self) -> None:
		self.assertNotEqual(self.gate(
			"#!/bin/sh\n# don't\nif true; then\n    echo a\nfi\n"), 0)

	def test_tab_exempt_names_a_script(self) -> None:
		src = "#!/bin/sh\nif true; then\n    echo a\nfi\n"
		self.assertEqual(self.gate(src, "tool/tiny.sh",
		                           'tab_exempt = ["tool/tiny.sh"]\n'), 0)
		self.assertEqual(self.gate(src, "tool/tiny.sh",
		                           'tab_exempt = ["tool/*.sh"]\n'), 0)

	def test_tab_exempt_keeps_the_text_checks(self) -> None:
		self.assertNotEqual(self.gate("#!/bin/sh\necho a   \n", "t.sh",
		                              'tab_exempt = ["t.sh"]\n'), 0)

	def test_an_array_aligned_under_its_paren_is_alignment(self) -> None:
		"""hembygd's mutate.sh: a file list aligned under `FILES=(`."""
		self.assertEqual(self.gate(
			"#!/bin/bash\nFILES=(a.cpp b.cpp\n       c.cpp)\necho ok\n"), 0)

	def test_code_after_an_array_is_checked_again(self) -> None:
		self.assertNotEqual(self.gate(
			"#!/bin/bash\nFILES=(a\n       b)\nif true; then\n    echo a\nfi\n"), 0)

	def test_a_line_after_an_operator_is_continuation(self) -> None:
		"""netcfgd, hull, beerssh: `if a &&` with `   b; then` aligned under it."""
		self.assertEqual(self.gate(
			"#!/bin/sh\nif true &&\n   true; then\n\techo a\nfi\n"
			"ls |\n    wc -l\n"), 0)

	def test_an_operator_in_a_comment_continues_nothing(self) -> None:
		self.assertNotEqual(self.gate(
			"#!/bin/sh\nif true; then # a &&\n    echo a\nfi\n"), 0)

	def test_a_group_with_content_aligns_its_rows(self) -> None:
		"""fuzzypickles' e2e `|| { bad ...` and hull's `(cmd` / ` cmd) &`."""
		self.assertEqual(self.gate(
			"#!/bin/sh\ntrue || { echo a\n       echo b; }\n"
			"(sleep 1\n echo c) &\n"), 0)

	def test_a_block_opened_at_line_end_is_indentation(self) -> None:
		self.assertNotEqual(self.gate(
			"#!/bin/sh\nf() {\n    echo a\n}\n"), 0)
		self.assertNotEqual(self.gate(
			"#!/bin/sh\n(\n    echo a\n)\n"), 0)

	def test_braces_in_expansions_open_nothing(self) -> None:
		self.assertNotEqual(self.gate(
			"#!/bin/sh\necho ${x} {a,b}\nif true; then\n    echo a\nfi\n"), 0)

	def ascii_gate(self, src: str) -> int:
		return self.gate(src, config="ascii_only = true\n")

	def test_unicode_in_a_string_is_output(self) -> None:
		"""fuzzypickles' e2e: `--text "Grattis \u00c5sa!"` is test data."""
		self.assertEqual(self.ascii_gate(
			'#!/bin/sh\nsend --text "Grattis \u00c5sa!" \'\u00b0\'\n'), 0)

	def test_unicode_in_a_heredoc_is_output(self) -> None:
		self.assertEqual(self.ascii_gate(
			"#!/bin/sh\npython3 - <<'EOF'\nprint('S 180\u00b0')\nEOF\n"), 0)

	def test_unicode_in_a_comment_is_prose(self) -> None:
		self.assertNotEqual(self.ascii_gate("#!/bin/sh\n# an em dash \u2014 here\necho a\n"), 0)

	def test_unicode_in_code_is_caught(self) -> None:
		self.assertNotEqual(self.ascii_gate("#!/bin/sh\necho \u00e5\n"), 0)

	def test_unicode_after_an_unterminated_quote_is_caught(self) -> None:
		self.assertNotEqual(self.ascii_gate("#!/bin/sh\necho \"open\n# \u2014\n"), 0)

	def test_suffixless_shell_gets_the_same_scanner(self) -> None:
		self.assertEqual(self.gate("#!/usr/bin/env bash\ncat <<E\n  x\nE\n", "run"), 0)


class RustIsGated(unittest.TestCase):
	"""Rust was in no suffix list, so nothing looked at it.

	Raised by situ 2026-08-27, closed 2026-09-01. `.rs` was left out
	because the tool has no Rust parser: the column rule cannot tell a
	string literal from code and reported a `--help` text inside one as
	space-indented -- 118 findings in netcfgd when the entry was written,
	120 today, 106 of them in a single literal.

	That was right about the column rule and wrong to drop the file. The
	note it replaced said Rust was covered anyway by `rustfmt` with
	`hard_tabs = true`, which is true in netcfgd and false in situ -- one
	`runtime/rust/situ_rt.rs`, no rustfmt.toml, no `cargo fmt` in its
	build. A claim about coverage had been generalised from the tree that
	measured it.

	So Rust gets every check that is exact without a parser and not the one
	that needs one. It adopted with no backlog: zero findings on netcfgd's
	145 files and situ's one, and the inspected count rose 260 -> 405.
	"""

	def gate(self, src: str, name: str = "a.rs") -> int:
		return gate_rc({name: src}, "floor = 0.1\nascii_only = true\n")

	def test_clean_rust_passes(self) -> None:
		self.assertEqual(self.gate("fn main() {\n\tlet x = 1;\n}\n"), 0)

	def test_rust_is_inspected_at_all(self) -> None:
		"""The whole finding: it was in no list, so nothing read it."""
		self.assertNotEqual(self.gate("fn main() {\n\tlet x = 1;   \n}\n"), 0)

	def test_space_before_tab_is_caught(self) -> None:
		self.assertNotEqual(self.gate("fn main() {\n \tlet x = 1;\n}\n"), 0)

	def test_missing_final_newline_is_caught(self) -> None:
		self.assertNotEqual(self.gate("fn main() {\n\tlet x = 1;\n}"), 0)

	def test_non_ascii_is_caught(self) -> None:
		self.assertNotEqual(self.gate(
			"fn main() {\n\t// an em dash \u2014 here\n}\n"), 0)

	def test_the_column_rule_is_stood_down(self) -> None:
		"""The deliberate miss, pinned.

		A space-indented Rust line is NOT reported, because the rule that
		would report it cannot tell this from the inside of a string
		literal -- which is where 106 of netcfgd's 120 findings were. If
		this starts failing, someone has taught the tool to lex Rust and
		should say so here.
		"""
		self.assertEqual(self.gate("fn main() {\n    let x = 1;\n}\n"), 0)

	def test_usage_text_in_a_literal_is_not_a_finding(self) -> None:
		self.assertEqual(self.gate(
			'fn main() {\n\tlet h = "usage:\\n    -v  verbose\\n";\n}\n'), 0)


class RetabColumnArithmetic(unittest.TestCase):
	"""`split_leading_ws` had no test, and it is the retab's arithmetic.

	Reported by beerssh 2026-09-05 after wiring this suite into their gate
	and breaking the tool on purpose to prove the wiring speaks. It is
	called only from the conversion and column paths and never from
	`check_text`, so the converter's tab-stop sum can be wrong with the
	whole suite green -- and `harmonization.md` says that arithmetic is
	the thing which must be proved independently of the tool that
	performed the retab.

	Their first attempt was an invalid control and the reason is the
	finding. Changing `col += width - (col % width)` to `col += width`
	left all 106 tests green, because the two differ only where a tab
	follows something that leaves the column off a tab stop -- and in
	LEADING whitespace that is a space-before-tab, which an earlier rule
	already rejects. So no fixture reaching `check_text` can separate
	them; only calling the function can. Probed directly, the broken form
	returns 11 where the correct one returns 8.

	The cases below are the ones where the two forms disagree, and they
	are asserted against the definition of a tab stop -- a tab advances to
	the next multiple of the width -- rather than against what this
	implementation happens to return.
	"""

	def test_a_tab_advances_to_the_next_stop_not_by_a_whole_width(self) -> None:
		for line, width, want in (
			("  \tx", 8, 8),		# 2 spaces then a tab: 8, not 10
			("   \tx", 8, 8),		# beerssh's case: 8, not 11
			("\t \tx", 8, 16),		# tab, space, tab: 16, not 17
			("  \tx", 4, 4),		# the width is read, not assumed
			("\tx", 8, 8),		# already on a stop: one width
			("       \tx", 8, 8),	# 7 spaces then a tab: still 8
		):
			col, rest = sg.split_leading_ws(line, width)
			self.assertEqual(col, want,
			                 "%r at width %d" % (line, width))
			self.assertEqual(rest, "x")

	def test_the_remainder_is_the_line_after_the_indent(self) -> None:
		"""The other half of the pair it returns, which nothing else
		asserts either."""
		col, rest = sg.split_leading_ws("\t\treturn 0\n", 8)
		self.assertEqual((col, rest), (16, "return 0\n"))


class ColumnHeuristicIsReached(unittest.TestCase):
	"""The whole tab rule for every language with no fixer, untested.

	`check_text`'s column branch fires only where `wants_column_heuristic`
	is true, which is neither C nor Python (they have a depth-aware fixer
	that decides first) nor `.rs` (deliberately stood down, pinned in
	`RustIsGated`). What is left is `.situ`, `.ebnf` and `.lua` -- and for
	those that one condition IS the tab rule, with nothing else behind it.

	Reported by respec 2026-09-05 and reproduced here: blinding the branch
	left all 103 tests green AND let a space-indented `.lua` through the
	gate reporting "2 file(s) pass". The suite's indentation fixtures are
	C, Python and Rust, so every one of them is decided somewhere else.

	How they found it is the part worth keeping. They deleted their own
	control as redundant -- every rule it planted looked covered -- and the
	sabotage verdict for "accept a space-indented line" went from caught to
	NOT CAUGHT on that deletion alone. Reading the two test lists against
	each other would not have shown it: both contain space-indent cases and
	they are not the same rule.

	`.lua` rather than `.situ` because nothing else in this suite touches
	it, so the verdict cannot be accounted for by anything but this branch.
	"""

	def gate(self, src: str, name: str) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			(root / ".style-gate.toml").write_text("floor = 0.1\n")
			(root / name).write_text(src)
			gate = Path(__file__).resolve().parent / "style_gate.py"
			r = subprocess.run([sys.executable, str(gate), "check"], cwd=root,
			                   capture_output=True, text=True)
			return r.returncode, r.stdout + r.stderr

	def test_a_space_indented_line_is_refused_where_there_is_no_fixer(self) -> None:
		rc, out = self.gate("function f()\n    return 0\nend\n", "a.lua")
		self.assertNotEqual(rc, 0, out)
		self.assertIn("space-indented line; use tabs", out)

	def test_the_same_file_tab_indented_passes(self) -> None:
		"""The other half of the pair, and it is not decoration: a gate
		that refused every `.lua` would satisfy the case above and be
		useless. Only the pair says the rule reads the indent."""
		rc, out = self.gate("function f()\n\treturn 0\nend\n", "a.lua")
		self.assertEqual(rc, 0, out)


@unittest.skipIf(os.geteuid() == 0, "root reads a mode-000 file")
class UnreadableFileIsAFinding(unittest.TestCase):
	"""situ 2026-11-12: seven tracked files under the other account were
	mode 600, and the gate died with a traceback on the first. It must fail
	naming the file, and a readable tree beside it must still pass."""

	def gate(self, mode: int | None) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			(root / ".style-gate.toml").write_text("floor = 0.1\n")
			(root / "a.c").write_text("int a;\n")
			b = root / "b.c"
			b.write_text("int b;\n")
			if mode is not None:
				b.chmod(mode)
			try:
				gate = Path(__file__).resolve().parent / "style_gate.py"
				r = subprocess.run([sys.executable, str(gate), "check"], cwd=root,
				                   capture_output=True, text=True)
			finally:
				b.chmod(0o644)
			return r.returncode, r.stdout + r.stderr

	def test_an_unreadable_file_fails_by_name(self) -> None:
		rc, out = self.gate(0)
		self.assertNotEqual(rc, 0, out)
		self.assertIn("b.c", out)
		self.assertIn("cannot read it", out)
		self.assertNotIn("Traceback", out)

	def test_the_same_tree_readable_passes(self) -> None:
		rc, out = self.gate(None)
		self.assertEqual(rc, 0, out)


class PicoLispStringsAreContent(unittest.TestCase):
	"""Leading whitespace inside a PicoLisp string is the value, not indent.

	hembygd 2026-11-09: of its tab-rule findings, some fall inside
	multi-line transient symbols -- a grammar compared byte for byte,
	shipped lexicon text -- where moving the text would change the data.
	Each case pairs the skip with the finding it must not hide.
	"""

	CONFIG = 'floor = 0.1\nindent_suffixes = [".l"]\n'

	def test_rows_inside_a_string_are_skipped(self) -> None:
		text = '(de f ()\n\t(prinl "one\n  two\n\tthree") )\n'
		self.assertEqual(sg.picolisp_literal_lines(text), frozenset({3, 4}))

	def test_an_escaped_quote_does_not_close_the_string(self) -> None:
		"""`(length "a\\"b")` is 3 in pil. A reader without escapes
		closed this string early and took the code below for string
		content: hembygd's brain/gen.l, ten lines."""
		text = '(prinl "a\\"b\n  c")\n(x)\n  (y)\n'
		self.assertEqual(sg.picolisp_literal_lines(text), frozenset({2}))

	def test_a_quote_in_a_comment_opens_nothing(self) -> None:
		text = '# a "quoted\nphrase\n#{ "block\n  }# (y)\n  (z)\n'
		self.assertEqual(sg.picolisp_literal_lines(text), frozenset())

	def test_the_gate_passes_a_string_and_refuses_code(self) -> None:
		string = '(de f ()\n\t(prinl "one\n  two") )\n'
		self.assertEqual(gate_rc({"a.l": string}, self.CONFIG), 0)
		code = '(de f ()\n  (prinl "one") )\n'
		self.assertNotEqual(gate_rc({"a.l": code}, self.CONFIG), 0)


class DocsModeReportsWhatItRead(unittest.TestCase):
	"""`docs` passed on a document it had never opened, and named it.

	`check_docs` returned an empty problem list when doc_file was absent,
	and main() reads empty as success -- so the mode printed "project.md
	says nothing twice and names no missing file" about a project.md that
	did not exist. Not a bare "no findings": a positive sentence about a
	named artifact, which is the reassuring costume rather than the quiet
	one.

	Signalled from fuzzypickles 2026-09-01, reproduced against a directory
	holding only a .style-gate.toml, and swept here: all seventeen trees
	have their doc_file present, so it was latent everywhere and lying
	nowhere.

	The second half is the population. `check` prints its file count and
	refuses a collapsed list; `docs` printed a verdict with no count at
	all, so if doc_paths() ever stopped matching, the mode would inspect
	nothing and print the same sentence unchanged.
	"""

	def docs(self, files: dict[str, str]) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			for name, text in files.items():
				(root / name).parent.mkdir(parents=True, exist_ok=True)
				(root / name).write_text(text, encoding="utf-8")
			gate = Path(__file__).resolve().parent / "style_gate.py"
			r = subprocess.run([sys.executable, str(gate), "docs"], cwd=root,
			                   capture_output=True, text=True, timeout=120)
			return r.returncode, r.stdout + r.stderr

	def test_a_missing_document_is_refused(self) -> None:
		"""The whole finding: this used to pass, and name the file."""
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n"})
		self.assertNotEqual(rc, 0, out)
		self.assertIn("no such file", out)

	def test_a_missing_document_is_not_called_clean(self) -> None:
		"""The words matter here more than the exit code, because the
		sentence is what a reader takes away."""
		_, out = self.docs({".style-gate.toml": "floor = 0.1\n"})
		self.assertNotIn("says nothing twice", out)

	def test_a_present_document_still_passes(self) -> None:
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": "# One\n\nsome prose\n"})
		self.assertEqual(rc, 0, out)
		self.assertIn("says nothing twice", out)

	def test_the_verdict_carries_a_population(self) -> None:
		"""A verdict with no count cannot tell a clean document from one
		nothing looked at -- which is the argument `check` already makes
		one mode over, with its file count and its floor."""
		_, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                    "project.md": "# One\n## Two\n### Three\n"})
		self.assertIn("3 heading(s)", out)

	def test_the_population_moves_with_the_document(self) -> None:
		"""Pinning the half that would otherwise rot silently: if the count
		were a constant, or the extractor stopped matching, this is the
		test that notices."""
		_, few = self.docs({".style-gate.toml": "floor = 0.1\n",
		                    "project.md": "# One\n"})
		_, many = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": "# One\n## Two\n### Three\n#### Four\n"})
		self.assertIn("1 heading(s)", few)
		self.assertIn("4 heading(s)", many)

	def test_the_verdict_carries_the_document_SIZE(self) -> None:
		"""Measured 2026-10-09: thirteen of twenty-one private trees have a
		`project.md` larger than a context window, so the figure a reader
		needs is how long the thing is, not only how much of it was
		inspected."""
		_, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                    "project.md": "# One\n## Two\n"})
		self.assertIn("2 line(s)", out)
		# "token" rather than "tokens": the estimate reads `token(s)` below
		# a thousand and `k tokens` above it, and this test is about the
		# figure being present rather than about which form it took.
		self.assertIn("token", out)

	def test_the_document_size_moves_with_the_document(self) -> None:
		"""The control. A constant, or a figure read from the wrong file,
		passes the test above and fails this one -- which is the only way
		to tell a measurement from a sentence that looks like one."""
		_, small = self.docs({".style-gate.toml": "floor = 0.1\n",
		                      "project.md": "# One\n"})
		_, big = self.docs({".style-gate.toml": "floor = 0.1\n",
		                    "project.md": "# One\n" + "filler prose\n" * 400})
		self.assertIn("1 line(s)", small)
		self.assertIn("401 line(s)", big)
		# and the estimate crosses into thousands rather than staying put.
		# Asserted as the crossing rather than as an exact count: pinning
		# the arithmetic would make this test fail the next time the
		# estimate is divided differently, which is a change to how it is
		# reported and not to whether it is measured.
		self.assertNotIn("k tokens", small)
		self.assertIn("k tokens", big)

	def test_a_final_line_without_a_newline_still_counts(self) -> None:
		"""`count("\\n")` alone loses the last line of a document that does
		not end in one, which is how a figure goes quietly wrong by one."""
		_, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                    "project.md": "# One\n## Two"})
		self.assertIn("2 line(s)", out)

	def test_a_FAILING_document_still_reports_its_size(self) -> None:
		"""The mode returns on the first problem, so before this the trees
		with something wrong in them were the only ones that never saw
		their own figure -- and those are the ones worth measuring.
		Measured 2026-10-09: tde was the one red tree of twenty-one."""
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": "# One\n# One\n"})
		self.assertNotEqual(rc, 0, out)
		self.assertIn("heading repeats", out)
		self.assertIn("2 line(s)", out)

	def test_a_MISSING_document_reports_no_size_and_does_not_crash(self) -> None:
		"""The other side of the same line: there is nothing to measure, so
		it says nothing rather than reporting zero, which would read as a
		document that exists and is empty."""
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n"})
		self.assertNotEqual(rc, 0, out)
		self.assertIn("no such file", out)
		self.assertNotIn("line(s)", out)
		self.assertNotIn("token", out)

	def test_a_repeated_section_NUMBER_is_reported(self) -> None:
		"""A number is an identifier, and the repeat check above cannot
		see one: two sections carrying 130 with different titles are
		different headings. Two sessions appending to one document pick
		the next number by reading the file, and between the read and
		the write the other has taken it -- which happened three times in
		one afternoon 2026-09-06 while writing into another tree, and had
		already happened twice unnoticed."""
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": "# T\n\n## 1. One\n\n## 1. Other\n"})
		self.assertNotEqual(rc, 0, out)
		self.assertIn("section 1 repeats", out)

	def test_a_number_restarting_under_a_new_parent_is_not_a_repeat(self) -> None:
		"""The case that decides the rule's shape, and the reason it is
		keyed by parent rather than by number alone: several of these
		documents write a bare `### 1.` under each `##`, and fuzznet has
		three such. Flagging those would be a gate switched off by
		instalments in the trees that number most."""
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": "# T\n\n## 1. A\n\n### 1. x\n"
		                                   "\n## 2. B\n\n### 1. y\n"})
		self.assertEqual(rc, 0, out)

	def test_an_unnumbered_document_is_untouched(self) -> None:
		"""Three of the sixteen number no sections at all, so the check
		has to be silent rather than merely correct there."""
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": "# T\n\n## One\n\n## Two\n"})
		self.assertEqual(rc, 0, out)

	def test_a_repeated_heading_is_still_reported(self) -> None:
		"""The rule the mode exists for, unmoved by the fix."""
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": "# One\n\n# One\n"})
		self.assertNotEqual(rc, 0, out)
		self.assertIn("heading repeats", out)

	# The missing-file rule had no test at all until 2026-09-05, found by
	# respec bringing the gate under a sabotage harness and reported here:
	# blinding the report left this suite green. Their measurement did not
	# transfer unaltered -- of the seven blinding mutations tried at the
	# source, five were already caught -- but this one and the interior
	# carriage return below were real, and are theirs.

	# doc_extra, 2026-11-05: a README makes the same claims about the tree
	# as project.md and nothing read them. Each case pairs what it must
	# catch with what it must leave alone, since an option nobody turns on
	# passes every test that does not turn it on.
	README_GONE = ("# R\n\n| file | note |\n|---|---|\n"
	               "| `sub/gone.md` | not there |\n")

	def test_a_further_document_is_held_to_the_tree(self) -> None:
		rc, out = self.docs({
			".style-gate.toml": 'floor = 0.1\ndoc_extra = ["README.md"]\n',
			"sub/present.md": "here\n",
			"project.md": "# One\n",
			"README.md": self.README_GONE,
		})
		self.assertNotEqual(rc, 0, out)
		self.assertIn("README.md:5:1: names a missing file: sub/gone.md", out)
		self.assertIn("in project.md", out)
		self.assertIn(", README.md", out)

	def test_a_further_document_is_not_read_unless_named(self) -> None:
		rc, out = self.docs({
			".style-gate.toml": "floor = 0.1\n",
			"sub/present.md": "here\n",
			"project.md": "# One\n",
			"README.md": self.README_GONE,
		})
		self.assertEqual(rc, 0, out)
		self.assertNotIn("README.md", out)

	def test_a_clean_further_document_reports_what_was_read(self) -> None:
		rc, out = self.docs({
			".style-gate.toml": 'floor = 0.1\ndoc_extra = ["README.md"]\n',
			"sub/present.md": "here\n",
			"project.md": "# One\n",
			"README.md": self.README_GONE.replace("gone", "present"),
		})
		self.assertEqual(rc, 0, out)
		self.assertIn("README.md (1 heading(s), 1 path(s))", out)

	def test_a_missing_further_document_is_refused(self) -> None:
		rc, out = self.docs({
			".style-gate.toml": 'floor = 0.1\ndoc_extra = ["README.md"]\n',
			"project.md": "# One\n",
		})
		self.assertNotEqual(rc, 0, out)
		self.assertIn("README.md:1:1: no such file", out)

	def test_a_document_naming_a_missing_file_is_refused(self) -> None:
		"""Reaching this rule takes three things at once, and a fixture
		missing any of them passes while proving nothing: the path must
		sit in a TABLE ROW, it must contain a slash, and its directory
		must exist -- a token whose parent does not is read as a layout.
		The first fixture written here satisfied none of them and went
		green; the path count in the verdict is what said so, which is
		the argument for printing a population rather than a verdict."""
		rc, out = self.docs({
			".style-gate.toml": "floor = 0.1\n",
			"sub/present.md": "here\n",
			"project.md": "# One\n\n| file | note |\n|---|---|\n"
			              "| `sub/gone.md` | not there |\n",
		})
		self.assertNotEqual(rc, 0, out)
		# The finding NAMES the token, which is the proof it reached the
		# extractor. The path count cannot serve here: it is printed with
		# the verdict, and a run that finds something prints findings
		# instead -- so the count is the tell for the passing case below
		# and the named token is the tell for this one.
		self.assertIn("names a missing file: sub/gone.md", out)

	def test_a_path_under_a_missing_directory_is_read_as_a_layout(self) -> None:
		"""The guard's other half, pinned so it is a decision rather than
		a surprise. The count proves the token was extracted and then
		deliberately not reported, which is what separates this from a
		fixture the extractor simply never saw."""
		rc, out = self.docs({
			".style-gate.toml": "floor = 0.1\n",
			"project.md": "# One\n\n| file | note |\n|---|---|\n"
			              "| `nowhere/thing.md` | a sketch |\n",
		})
		self.assertIn("1 path(s)", out)
		self.assertEqual(rc, 0, out)


class CarriageReturnIsActuallyChecked(unittest.TestCase):
	"""The carriage-return rule could never fire, in any language.

	`check_text` iterated `text.splitlines()`, which consumes the "\r" of a
	"\r\n" as part of the line ending, so `if "\r" in line` was testing a
	string the carriage return had already been removed from. A CRLF file
	passed clean and the check read as live for as long as it has existed.

	Found 2026-09-01 while adding Rust, by sabotaging each check in turn to
	watch it fail -- and this one did not. Nothing in this workspace has a
	CRLF file, so no tree could have caught it by being wrong.
	"""

	def gate(self, data: bytes, name: str = "a.c") -> int:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			(root / ".style-gate.toml").write_text("floor = 0.1\n")
			(root / name).write_bytes(data)
			gate = Path(__file__).resolve().parent / "style_gate.py"
			return subprocess.run([sys.executable, str(gate), "check"],
			                      cwd=root, capture_output=True).returncode

	def test_crlf_in_c_is_reported(self) -> None:
		self.assertNotEqual(self.gate(b"int main(void) {\r\n\treturn 0;\n}\n"), 0)

	def test_crlf_in_python_is_reported(self) -> None:
		self.assertNotEqual(self.gate(b"def f():\r\n\treturn 1\n", "a.py"), 0)

	def test_crlf_in_rust_is_reported(self) -> None:
		self.assertNotEqual(self.gate(b"fn main() {\r\n\tlet x = 1;\n}\n", "a.rs"), 0)

	def test_an_interior_carriage_return_is_reported(self) -> None:
		"""The two carriage-return rules are not one rule twice. The
		line-ending check REMOVES the byte it reports, so that trailing
		whitespace cannot report the same character under a name that
		hides what it is -- which leaves a return in the MIDDLE of a line
		visible only to the second rule. Blinding that second rule left
		the suite green until this was written."""
		self.assertNotEqual(
			self.gate(b"int main(void) {\n\treturn\r0;\n}\n"), 0)

	def test_unix_line_endings_pass(self) -> None:
		self.assertEqual(self.gate(b"int main(void) {\n\treturn 0;\n}\n"), 0)

	def test_a_crlf_line_is_not_also_called_trailing_whitespace(self) -> None:
		"""One fault, one name. The carriage return is consumed before the
		trailing-whitespace rule sees the line, or every CRLF line would be
		reported twice, once under a name that hides what it is."""
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			(root / ".style-gate.toml").write_text("floor = 0.1\n")
			(root / "a.c").write_bytes(b"int main(void) {\r\n\treturn 0;\n}\n")
			gate = Path(__file__).resolve().parent / "style_gate.py"
			r = subprocess.run([sys.executable, str(gate), "check"], cwd=root,
			                   capture_output=True, text=True)
		self.assertIn("carriage return", r.stderr)
		self.assertNotIn("trailing whitespace", r.stderr)

class CommitMsgHook(unittest.TestCase):
	"""The commit-msg hook as git runs it, via sh, on synthetic messages.

	raidcfgd, 2026-08-26: the hook read line 1 of the file as the subject,
	but git's subject is the first line left after cleanup strips comments
	and leading blank lines -- so a commit.template opening with either
	switched every column check off, silently and for every commit made
	under it. A 96-column subject was accepted.
	"""

	# The hook sits in two places, and this suite now runs in both. At the
	# source it is `tool/commit-msg`, beside the gate; in every project it
	# is synced to `tool/hooks/commit-msg`, because that is where a tree
	# installs from. Resolved rather than assumed: pointing at one spelling
	# made all seven cases below fail in a copy, which is how this was
	# found -- the suite was run from a tree shaped like a synced project
	# before it was spread to sixteen of them.
	#
	# Falling back to the source spelling rather than skipping is
	# deliberate. A suite that quietly skips when it cannot find the thing
	# it tests reports the same silence as one that found nothing wrong,
	# and the whole reason this file travels is to refuse that.
	HOOK = next((c for c in (Path(__file__).resolve().parent / "commit-msg",
	                         Path(__file__).resolve().parent / "hooks" / "commit-msg")
	             if c.is_file()), Path(__file__).resolve().parent / "commit-msg")

	def run_hook(self, message: str) -> subprocess.CompletedProcess[str]:
		with tempfile.NamedTemporaryFile("w", suffix=".txt",
		                                 delete=False) as handle:
			handle.write(message)
			name = handle.name
		try:
			return subprocess.run(["sh", str(self.HOOK), name],
			                      capture_output=True, text=True)
		finally:
			os.unlink(name)

	def test_leading_blank_lines_do_not_hide_the_subject(self) -> None:
		"""Proven at the boundary rather than by acceptance alone: the
		real subject at exactly 75 columns passes and at 76 is refused,
		which only a hook reading the right line can do -- the old one
		measured the blank on line 1 and accepted both."""
		subject = "core: " + "x" * 69		# exactly 75 columns
		ok = self.run_hook("\n\n" + subject + "\n\nsome body prose.\n")
		self.assertEqual(ok.returncode, 0, ok.stderr)
		refused = self.run_hook("\n\n" + subject + "y\n\nsome body prose.\n")
		self.assertEqual(refused.returncode, 1, refused.stderr)
		self.assertIn("subject is 76 columns", refused.stderr)

	def test_leading_comment_does_not_switch_the_hook_off(self) -> None:
		"""The `#` on line 1 used to be a quiet exit 0 -- the whole
		incident. A comment above a valid message must be skipped, not
		obeyed."""
		out = self.run_hook("# a template comment\ncore: fix the check\n"
		                    "\nsome body prose.\n")
		self.assertEqual(out.returncode, 0, out.stderr)
		refused = self.run_hook("# a template comment\ncore: " + "x" * 70
		                        + "\n\nsome body prose.\n")
		self.assertEqual(refused.returncode, 1, refused.stderr)
		self.assertIn("subject is 76 columns", refused.stderr)

	def test_wrapped_subject_still_refused(self) -> None:
		"""fuzznet's finding must survive the fix: a subject wrapped onto
		a second line before the blank is still joined and refused."""
		out = self.run_hook("core: fix the\nlength check\n\nsome body.\n")
		self.assertEqual(out.returncode, 1, out.stderr)
		self.assertIn("wrapped", out.stderr)

	def test_subject_running_into_body_still_refused(self) -> None:
		"""No blank line after the subject reads as a wrapped subject,
		because to git it is one."""
		out = self.run_hook("core: fix the check\nthe body follows.\n")
		self.assertEqual(out.returncode, 1, out.stderr)
		self.assertIn("wrapped", out.stderr)

	# Since 2026-12-13 the vendor check gates on the shape of attribution,
	# not the word, and tool/test_commit_msg.py holds the cases. These two
	# stay as the control pair the gate's own suite carries: names pass, a
	# credit does not.

	def test_names_containing_the_vendor_word_pass(self) -> None:
		for name in (".claude/settings.json", "CLAUDE.md",
		             "claude-guidelines", "/tmp/claude-1001",
		             "claude -r", "/home/claude"):
			out = self.run_hook("core: a change\n\nit names %s here.\n"
			                    % name)
			self.assertEqual(out.returncode, 0,
			                 "%s was refused: %s" % (name, out.stderr))

	def test_a_credit_to_the_vendor_is_refused(self) -> None:
		"""The control: every case above passes against a hook that
		checks nothing."""
		out = self.run_hook("core: a change\n\nclaude wrote this bit.\n")
		self.assertEqual(out.returncode, 1, out.stderr)
		self.assertIn("credits a generator", out.stderr)

	def test_a_persons_trailer_is_accepted(self) -> None:
		"""The boundary the vendor cases cannot show, reported by beerssh
		2026-09-05 after their own control confused them for a minute.

		Every attribution case here names the vendor, so together they
		establish that a VENDOR trailer is refused and say nothing about
		trailers as such -- and a reader who takes one as "sign-offs are
		refused" is wrong in the direction that matters, because
		`CLAUDE.md` says a person's trailer is theirs to write and the
		hook never claimed otherwise. Without this case the controls
		cannot fail the way the thing they control for fails."""
		for trailer in ("Co-Authored-By: Jane Roe <jane@example.invalid>",
		                "Signed-off-by: Jane Roe <jane@example.invalid>"):
			out = self.run_hook("core: a change\n\nbody.\n\n%s\n" % trailer)
			self.assertEqual(out.returncode, 0,
			                 "%s was refused: %s" % (trailer, out.stderr))

	def test_a_spared_name_does_not_carry_a_sign_off_past_the_check(self) -> None:
		"""The case that would show the fourth exemption had opened a
		bypass: one message holding both the newly spared path and a
		vendor sign-off. beerssh's, and stronger than testing either
		alone, which is all this suite did before."""
		out = self.run_hook("core: a change\n\nit names /tmp/claude-1001 "
		                    "here.\n\nCo-Authored-By: Claude "
		                    "<noreply@example.invalid>\n")
		self.assertEqual(out.returncode, 1, out.stderr)

	def test_an_attribution_trailer_is_still_refused(self) -> None:
		"""And it is refused for a reason no scrub can reach: the
		attribution check reads the raw message rather than the scrubbed
		prose, so adding a name above cannot let a sign-off through."""
		out = self.run_hook("core: a change\n\nbody.\n\n"
		                    "Co-Authored-By: Claude <noreply@example.invalid>\n")
		self.assertEqual(out.returncode, 1, out.stderr)


class NonAsciiFilenameIsChecked(unittest.TestCase):
	"""A quoted path from `git ls-files` used to leave a file unchecked.

	core.quotePath defaults to true, so git renders an unusual path as a
	quoted C string: caf\303\251.py comes back as the literal 12-character
	`"caf\303\251.py"`, root / name names nothing, and discover()'s
	is_file() filter drops it silently. The file was then exempt from every
	rule while the run reported a pass -- and the collapse floor could not
	catch it either, because the quoted name is still counted in raw.

	Both directions are held. The violation must be FOUND in the non-ASCII
	name, or the fix proves nothing; and the control puts the identical
	violation in an ASCII name, so a run that fails for some unrelated
	reason cannot be read as this test passing.
	"""

	def gate(self, root: Path, mode: str = "check") -> tuple[int, str]:
		gate = Path(__file__).resolve().parent / "style_gate.py"
		r = subprocess.run([sys.executable, str(gate), mode], cwd=root,
		                   capture_output=True, text=True, timeout=120)
		return r.returncode, r.stdout + r.stderr

	def repo(self, root: Path, bad: str, good: str) -> None:
		env = dict(os.environ,
		           GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")

		def run(*a: str) -> None:
			subprocess.run(["git", "-C", str(root)] + list(a),
			               env=env, capture_output=True, check=True)
		run("init", "-q")
		(root / ".style-gate.toml").write_text("floor = 0.1\n")
		(root / bad).write_text("x = 1   \n", encoding="utf-8")
		(root / good).write_text("y = 2\n", encoding="utf-8")
		run("add", "-A")

	def test_a_violation_in_a_non_ascii_name_is_found(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			self.repo(root, "caf\u00e9.py", "plain.py")
			rc, out = self.gate(root)
			self.assertEqual(rc, 1, f"the violation was not found:\n{out}")
			self.assertIn("trailing whitespace", out)

	def test_the_file_is_in_the_set_at_all(self) -> None:
		"""The count, because exit 1 alone could come from the other file."""
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			self.repo(root, "caf\u00e9.py", "plain.py")
			_, out = self.gate(root, "list")
			self.assertIn("caf\u00e9.py", out, f"not enumerated:\n{out}")

	def test_control_the_same_violation_in_an_ascii_name(self) -> None:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			self.repo(root, "plain.py", "caf\u00e9.py")
			rc, out = self.gate(root)
			self.assertEqual(rc, 1, f"the control did not fire:\n{out}")


class FencedBlocksAreNotProse(unittest.TestCase):
	"""`docs` read fenced examples as claims about the tree.

	A shell comment starts at column 0 exactly as a heading does, and an
	illustrated markdown table has rows starting with `|` exactly as a
	real one does, so both document checks reported findings against text
	whose whole purpose was to be an example. Neither is a fault in the
	tree, and false findings are how a gate acquires an ignore list and
	stops being read.

	The path case hid behind the "parent does not exist" guard: it fires
	only when the illustrated path's parent directory is real, which is
	the likely case for a realistic example and the reason it was not
	noticed earlier. The fixture therefore creates that directory.
	"""

	def docs(self, files: dict[str, str]) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			for name, text in files.items():
				(root / name).parent.mkdir(parents=True, exist_ok=True)
				(root / name).write_text(text, encoding="utf-8")
			gate = Path(__file__).resolve().parent / "style_gate.py"
			r = subprocess.run([sys.executable, str(gate), "docs"], cwd=root,
			                   capture_output=True, text=True, timeout=120)
			return r.returncode, r.stdout + r.stderr

	FENCED_COMMENTS = ("# Title\n\n```sh\n# build the thing\nmake all\n"
	                   "# build the thing\nmake test\n```\n")

	def test_a_repeated_comment_in_a_fence_is_not_a_repeated_heading(self) -> None:
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": self.FENCED_COMMENTS})
		self.assertEqual(rc, 0, f"fenced comment read as a heading:\n{out}")
		self.assertNotIn("heading repeats", out)

	def test_a_real_repeated_heading_is_still_caught(self) -> None:
		"""The control: the check must still be able to fire."""
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": "# Title\n\n# Title\n"})
		self.assertEqual(rc, 1, f"the check cannot fire at all:\n{out}")
		self.assertIn("heading repeats", out)

	def test_a_path_in_a_fenced_table_is_not_an_inventory_entry(self) -> None:
		doc = ("# Title\n\n```markdown\n| file | note |\n|---|---|\n"
		       "| `tool/nope.py` | an illustration |\n```\n")
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": doc,
		                     "tool/real.py": "x = 1\n"})
		self.assertEqual(rc, 0, f"fenced example demanded on disk:\n{out}")
		# "names a missing file", not "missing file": the SUCCESS line
		# reads "names no missing file", so the loose pattern matches a
		# pass. Caught by this test failing against a correct gate.
		self.assertNotIn("names a missing file", out)

	def test_a_lone_marker_does_not_swallow_the_rest_of_the_file(self) -> None:
		"""fuzznet's `~~~~` is a horizontal rule, and the first fix ate 993
		headings behind it. An unmatched marker must be ordinary text."""
		doc = ("# Title\n\n~~~~\n\n## After the rule\n\n"
		       "| file | note |\n|---|---|\n| `tool/nope.py` | real |\n")
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": doc,
		                     "tool/real.py": "x = 1\n"})
		self.assertEqual(rc, 1, f"everything after the rule was skipped:\n{out}")
		self.assertIn("names a missing file", out)

	def test_headings_after_a_lone_marker_are_still_counted(self) -> None:
		"""The count, because the path half alone could hide a smaller loss."""
		doc = "# One\n\n~~~~\n\n## Two\n\n### Three\n"
		_, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                    "project.md": doc})
		self.assertIn("3 heading(s)", out, f"headings lost behind a rule:\n{out}")

	def test_a_real_missing_inventory_entry_is_still_caught(self) -> None:
		"""The control, and it must fail through the path half."""
		doc = "# Title\n\n| file | note |\n|---|---|\n| `tool/nope.py` | real |\n"
		rc, out = self.docs({".style-gate.toml": "floor = 0.1\n",
		                     "project.md": doc,
		                     "tool/real.py": "x = 1\n"})
		self.assertEqual(rc, 1, f"the path check cannot fire:\n{out}")
		self.assertIn("names a missing file", out)


class ReportsItsScope(unittest.TestCase):
	"""The success line must not claim more or less than the gate checks.

	It used to end "except under-indentation, which is not checked", and
	that was honest: the converter never ADDS indentation, so a line short
	of its depth came back unchanged and a file with no tabs at all passed
	while the gate printed that its files "conform". Rule 1 says report
	what was actually verified.

	Closed 2026-09-01. The caveat goes with the gap -- a limit that has
	been lifted and is still advertised misleads in the other direction,
	and a reader who believes it will not trust a finding the gate makes.
	"""

	def test_the_fixer_still_never_adds_indentation(self) -> None:
		"""Unchanged, and deliberate: `fix` must not reindent a tree.

		Its proof is that expanding leading tabs reproduces the original
		file, which adding a level would break by design. So the gap was
		never closed by making the converter write the missing tabs -- it
		records the level it declined to write, and the check reads that.
		"""
		src = "void f(void) {\n\tif (a) {\n\tg();\n\t}\n}\n"
		self.assertEqual(tabs(src), [0, 1, 1, 1, 0])

	def test_over_indentation_is_caught(self) -> None:
		src = "void f(void) {\n\tif (a) {\n\t\t\t\tg();\n\t}\n}\n"
		self.assertNotEqual(tabs(src)[2], 4)

	def test_the_success_line_claims_both_directions_now(self) -> None:
		"""Asserted on the gate's OUTPUT, not on its source.

		The first version grepped the source for `files conform"` and
		failed whether or not the message had been fixed, because two
		comments quote the old wording while recording an incident. A
		probe matching the wrong thing -- and it was only caught because
		the sabotage that was supposed to prove it discriminates showed
		the same failure the healthy tree already had. Establish the
		control passes BEFORE breaking it.
		"""
		gate = Path(__file__).resolve().parent / "style_gate.py"
		with tempfile.TemporaryDirectory() as tmp:
			root = Path(tmp)
			(root / "a.c").write_text("int main(void) {\n\treturn 0;\n}\n",
			                          encoding="utf-8")
			env = {**os.environ, "GIT_AUTHOR_NAME": "t",
			       "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
			       "GIT_COMMITTER_EMAIL": "t@t"}
			for args in (["init", "-q"], ["add", "a.c"],
			             ["commit", "-q", "-m", "f"]):
				subprocess.run(["git", "-C", str(root), *args], check=True,
				               capture_output=True, env=env)
			r = subprocess.run([sys.executable, str(gate), "check"],
			                   cwd=root, capture_output=True, text=True,
			                   timeout=120)
		self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
		self.assertNotIn("conform", r.stdout)
		self.assertNotIn("not checked", r.stdout)
		self.assertIn("whitespace and indentation", r.stdout)


class RustDocCommentsHaveASummary(unittest.TestCase):
	"""A doc comment opening with a bare `///` has no summary line.

	rustdoc takes the first line of a doc comment as the item's summary,
	and `missing_docs` cannot see that it is empty: the comment is present,
	it just says nothing before its first heading. netcfgd found one on a
	public function, wrote the check into its copy of the gate (their
	2775190, 2026-09-13), and the copy then sat one unrestricted `sync`
	away from losing it. Taken into the source 2026-09-15.

	The pattern is exact -- a `///` line carrying nothing after the
	slashes, whose predecessor is not a doc comment -- and the fixtures
	below are its two neighbours as much as itself: a bare `///` INSIDE a
	doc comment is a paragraph break and must not fire, and `////` is a
	separator and not a doc comment at all.
	"""

	CONFIG = "floor = 0.1\n"
	DOC = "# One\n\nsome prose\n"

	def docs(self, files: dict[str, str]) -> tuple[int, str]:
		files = {".style-gate.toml": self.CONFIG, "project.md": self.DOC,
		         **files}
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			for name, text in files.items():
				(root / name).parent.mkdir(parents=True, exist_ok=True)
				(root / name).write_text(text, encoding="utf-8")
			gate = Path(__file__).resolve().parent / "style_gate.py"
			r = subprocess.run([sys.executable, str(gate), "docs"], cwd=root,
			                   capture_output=True, text=True, timeout=120)
			return r.returncode, r.stdout + r.stderr

	def test_a_bare_opening_line_is_reported_by_file_and_line(self) -> None:
		"""The finding itself, and where it is."""
		rc, out = self.docs({"src/lib.rs":
		                     "///\n/// # Errors\n///\n/// Never.\n"
		                     "pub fn f() {}\n"})
		self.assertNotEqual(rc, 0, out)
		self.assertIn("src/lib.rs:1:1: doc comment has no summary line", out)

	def test_a_summary_line_passes(self) -> None:
		rc, out = self.docs({"src/lib.rs":
		                     "/// Does the thing.\n///\n/// # Errors\n"
		                     "///\n/// Never.\npub fn f() {}\n"})
		self.assertEqual(rc, 0, out)

	def test_a_paragraph_break_inside_a_doc_comment_is_not_an_opening(self) -> None:
		"""The same bare `///`, one line down, is the blank line between
		the summary and the body -- the shape every documented function
		with an `# Errors` section has. A check that fired on it would
		report every good comment in the tree."""
		rc, out = self.docs({"src/lib.rs":
		                     "/// Summary.\n///\n/// Body.\nfn f() {}\n"})
		self.assertEqual(rc, 0, out)
		self.assertNotIn("no summary line", out)

	def test_four_slashes_are_a_separator_not_a_doc_comment(self) -> None:
		rc, out = self.docs({"src/lib.rs": "////\nfn f() {}\n"})
		self.assertEqual(rc, 0, out)

	def test_only_the_line_that_opens_is_named(self) -> None:
		"""One finding per comment, not one per blank `///` in it."""
		_, out = self.docs({"src/lib.rs":
		                    "///\n///\n/// late summary\nfn f() {}\n"})
		self.assertEqual(out.count("no summary line"), 1, out)

	def test_the_population_is_the_gates_own(self) -> None:
		"""The copy this came from walked rglob and named `target` by
		hand. Here a `.rs` under an excluded directory is not looked at
		because discover() never kept it -- so the count says 1, not 2,
		and the bad file in target/ is not a finding."""
		rc, out = self.docs({"src/lib.rs": "/// ok\nfn f() {}\n",
		                     "target/gen.rs": "///\nfn g() {}\n"})
		self.assertEqual(rc, 0, out)
		self.assertIn("1 rust file(s)", out)

	def test_the_verdict_counts_rust_files_and_says_zero_when_there_are_none(self) -> None:
		"""A verdict with no count cannot tell a clean tree from one
		nothing looked at; and a tree with no Rust says so rather than
		staying silent about a check that ran over nothing."""
		_, none = self.docs({})
		self.assertIn("0 rust file(s)", none)
		_, two = self.docs({"a.rs": "/// a\nfn a() {}\n",
		                    "b/c.rs": "/// c\nfn c() {}\n"})
		self.assertIn("2 rust file(s)", two)


class DocsPathsAreAskedOfTheIndex(unittest.TestCase):
	"""A backticked build product passed whenever the tree was built.

	`check_docs` resolved a table path with `(root / token).exists()`, so
	the verdict was a property of the build state rather than of the
	document. Reported by ossacli 2026-11-17 with two instances from one
	file in one day: a size table naming a built binary passed every `make
	style` of a ten-hour session and was refused only by `make coverage`,
	which cleans first.

	Every docs test above runs in a plain temporary directory, which is
	not a repository, so all of them exercise the FILESYSTEM fallback and
	none of them could have caught this. That is why this class makes a
	real repository: a fixture that cannot reach the index proves nothing
	about the rule that reads it.
	"""

	ENV = dict(os.environ,
	           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@invalid",
	           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@invalid")

	def git(self, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
		r = subprocess.run(["git", "-C", str(root), *args], env=self.ENV,
		                   capture_output=True, text=True, timeout=120)
		self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
		return r

	def table(self, *tokens: str) -> str:
		rows = "".join(f"| `{t}` | a claim |\n" for t in tokens)
		return "# One\n\n| file | note |\n|---|---|\n" + rows

	def write(self, root: Path, name: str, text: str = "x\n") -> None:
		(root / name).parent.mkdir(parents=True, exist_ok=True)
		(root / name).write_text(text, encoding="utf-8")

	def run_docs(self, root: Path) -> tuple[int, str]:
		gate = Path(__file__).resolve().parent / "style_gate.py"
		r = subprocess.run([sys.executable, str(gate), "docs"], cwd=root,
		                   capture_output=True, text=True, timeout=120)
		return r.returncode, r.stdout + r.stderr

	def repo(self, tracked: dict[str, str],
	         loose: dict[str, str] | None = None) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			self.git(root, "init", "-q")
			for name, text in tracked.items():
				self.write(root, name, text)
				self.git(root, "add", "--", name)
			self.git(root, "commit", "-qm", "fixture")
			for name, text in (loose or {}).items():
				self.write(root, name, text)
			return self.run_docs(root)

	def test_a_built_artifact_is_refused_although_it_is_on_disk(self) -> None:
		"""The finding itself. The old rule passed this fixture, and the
		exit code is the whole difference -- the file IS there."""
		rc, out = self.repo(
			{".style-gate.toml": "floor = 0.1\n",
			 "project.md": self.table("build/thing")},
			{"build/thing": "a compiled artifact\n"})
		self.assertNotEqual(rc, 0, out)
		# The wording is its own assertion: ossacli met this finding on two
		# present-and-untracked paths and went looking for the file first,
		# because the message said missing. A build product is not missing.
		self.assertIn("names a file git does not track: build/thing", out)
		self.assertNotIn("missing file", out)

	def test_a_path_in_prose_is_not_an_inventory_entry(self) -> None:
		"""The deliberate half of the extractor, pinned where it can be
		read as behaviour rather than as a docstring. `doc_paths` takes
		table rows only, because a path in prose is as often an example, a
		glob or a layout being described -- measured at 1625 in prose
		against 128 in tables across seventeen documents. Suggested by
		ossacli 2026-11-18, whose first control put the path in a sentence
		and was correctly ignored, which cost them a probe to work out."""
		rc, out = self.repo(
			{".style-gate.toml": "floor = 0.1\n",
			 "project.md": "# One\n\nthe artifact lands at `build/thing`, "
			               "which is not an inventory entry.\n"},
			{"build/thing": "a compiled artifact\n"})
		self.assertEqual(rc, 0, out)
		# 0, not absent: the count is what says the extractor ran and
		# declined this token rather than never having been reached.
		self.assertIn("0 path(s)", out)

	def test_a_tracked_file_still_passes(self) -> None:
		"""The other side of it, so the rule is not "refuse everything":
		a count of 1 is what says the token was read rather than lost by
		the extractor."""
		rc, out = self.repo({".style-gate.toml": "floor = 0.1\n",
		                     "sub/present.md": "here\n",
		                     "project.md": self.table("sub/present.md")})
		self.assertEqual(rc, 0, out)
		self.assertIn("1 path(s)", out)

	def test_a_directory_reference_is_not_a_missing_file(self) -> None:
		"""A directory is never in `ls-files`, so the filesystem keeps
		this half. Without the exemption every inventory naming a
		directory would turn red at once."""
		rc, out = self.repo({".style-gate.toml": "floor = 0.1\n",
		                     "doc/decision/0001-a.md": "here\n",
		                     "project.md": self.table("doc/decision")})
		self.assertEqual(rc, 0, out)
		self.assertIn("1 path(s)", out)

	def test_the_verdict_names_the_instrument(self) -> None:
		"""A fallback that prints the strict check's sentence is a check
		nobody can tell has stopped running, so the two are told apart in
		the words and not only in the code."""
		_, indexed = self.repo({".style-gate.toml": "floor = 0.1\n",
		                        "project.md": "# One\n"})
		self.assertIn("by the index", indexed)
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			self.write(root, ".style-gate.toml", "floor = 0.1\n")
			self.write(root, "project.md", "# One\n")
			_, walked = self.run_docs(root)
		self.assertIn("by the filesystem, no git here", walked)

	def submodule_tree(self, populated: bool) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root, origin = Path(d) / "main", Path(d) / "origin"
			origin.mkdir()
			self.git(origin, "init", "-q")
			self.write(origin, "notes/note.h", "/* a header */\n")
			self.git(origin, "add", "--", "notes/note.h")
			self.git(origin, "commit", "-qm", "origin")
			root.mkdir()
			self.git(root, "init", "-q")
			self.write(root, ".style-gate.toml", "floor = 0.1\n")
			self.write(root, "project.md", self.table("vendored/notes/note.h"))
			self.git(root, "add", "--", ".style-gate.toml", "project.md")
			self.git(root, "-c", "protocol.file.allow=always",
			         "submodule", "--quiet", "add", str(origin), "vendored")
			self.git(root, "commit", "-qm", "vendor it")
			if not populated:
				self.git(root, "submodule", "--quiet", "deinit", "-f",
			         "vendored")
			return self.run_docs(root)

	def test_a_path_inside_a_vendored_submodule_is_checked_and_passes(self) -> None:
		"""`--recurse-submodules`, rather than exempting anything with a
		slash under a gitlink. Measured across the private trees before
		the change: the ONE present-and-untracked table path in the whole
		workspace was a header inside a vendored submodule, so an
		exemption would have been a rule written to skip its only
		instance."""
		rc, out = self.submodule_tree(populated=True)
		self.assertEqual(rc, 0, out)
		self.assertIn("1 path(s)", out)

	def test_a_path_inside_an_absent_submodule_is_not_judged(self) -> None:
		"""The exemption that is genuinely needed: a submodule nobody has
		checked out has no index to ask, and reporting its contents
		missing would be a verdict about the clone rather than about the
		document. The same fixture, one `deinit` apart."""
		rc, out = self.submodule_tree(populated=False)
		self.assertEqual(rc, 0, out)
		self.assertIn("1 path(s)", out)


DOC = "project.md"
# Concatenated: a literal citation in this file would be one in every tree
# the suite is spread into.
CITE = DOC + "#"


class DecisionsAndCitations(unittest.TestCase):
	"""A `project.md` that contradicts itself, and a citation that dangles.

	Signalled from raidcfgd 2026-11-17. A /go run read a section saying a
	question was open and parked the area; the holder had settled it three
	days earlier, further down the same file. The same session renamed a
	heading and left `daemon/write.h` citing the old name. Both are shapes
	a tool can see, and these are the controls that it does.
	"""

	ENV = DocsPathsAreAskedOfTheIndex.ENV

	def gate(self, root: Path, *args: str) -> tuple[int, str]:
		gate = Path(__file__).resolve().parent / "style_gate.py"
		r = subprocess.run([sys.executable, str(gate), *args], cwd=root,
		                   capture_output=True, text=True, timeout=120)
		return r.returncode, r.stdout + r.stderr

	def tree(self, files: dict[str, str], *args: str,
	         git: bool = True) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as d:
			root = Path(d)
			for name, text in files.items():
				(root / name).parent.mkdir(parents=True, exist_ok=True)
				(root / name).write_text(text, encoding="utf-8")
			if git:
				for cmd in (["init", "-q"], ["add", "-A"]):
					subprocess.run(["git", "-C", str(root), *cmd],
					               env=self.ENV, capture_output=True,
					               timeout=120, check=True)
			return self.gate(root, *(args or ("docs",)))

	def decision(self, title: str, status: str, key: str,
	             anchor: str = "") -> str:
		tag = f" {{#{anchor}}}" if anchor else ""
		return (f"## {title}{tag}\n\nStatus:  {status}\nDecides: {key}\n\n"
		        f"The answer to {title}. More prose.\n\n")

	def test_open_beside_settled_is_refused(self) -> None:
		"""The raidcfgd case itself."""
		doc = (self.decision("The open question", "open", "exec-route")
		       + self.decision("Settled", "settled 2026-11-10", "exec-route"))
		rc, out = self.tree({DOC: doc})
		self.assertEqual(rc, 1, out)
		self.assertIn("`exec-route` is open here and settled", out)

	def test_two_settled_are_refused(self) -> None:
		doc = (self.decision("First", "settled 2026-11-01", "k")
		       + self.decision("Second", "settled 2026-11-10", "k"))
		rc, out = self.tree({DOC: doc})
		self.assertEqual(rc, 1, out)
		self.assertIn("mark one superseded", out)

	def test_superseded_resolves_it(self) -> None:
		"""The control on the two above: the way out they name works."""
		doc = (self.decision("First", "superseded by #second", "k")
		       + self.decision("Second", "settled 2026-11-10", "k"))
		rc, out = self.tree({DOC: doc})
		self.assertEqual(rc, 0, out)
		self.assertIn("2 decision(s)", out)

	def test_settled_needs_a_date_and_status_a_known_word(self) -> None:
		rc, out = self.tree({DOC: self.decision("A", "settled", "k")
		                     + self.decision("B", "decided", "j")})
		self.assertEqual(rc, 1, out)
		self.assertIn("settled with no date", out)
		self.assertIn("not 'decided'", out)

	def test_a_block_that_is_not_right_under_its_heading_counts(self) -> None:
		"""22 real ones were dropped in silence until 2026-12-23."""
		late = {
			"after prose": "Prose first.\n\nStatus:  open\nDecides: k\n",
			"wrapped": "Status:  open, until somebody\n         has measured it\nDecides: k\n",
			"bold": "**The point** {#the-point}\n\nStatus:  open\nDecides: k\n",
		}
		settled = self.decision("Settled", "settled 2026-11-10", "k")
		for name, body in late.items():
			with self.subTest(name):
				rc, out = self.tree({DOC: f"## A\n\n{body}\nMore.\n\n{settled}"})
				self.assertEqual(rc, 1, out)
				self.assertIn("`k` is open here and settled", out)

	def test_two_blocks_in_one_section_are_two_decisions(self) -> None:
		doc = ("## A\n\nStatus:  settled 2026-11-10\nDecides: j\n\nProse.\n\n"
		       "Status:  settled 2026-11-11\nDecides: k\n\nMore.\n\n")
		rc, out = self.tree({DOC: doc})
		self.assertEqual(rc, 0, out)
		self.assertIn("2 decision(s)", out)
		rc, out = self.tree({DOC: doc + self.decision("B", "open", "k")})
		self.assertEqual(rc, 1, out)

	def test_prose_that_opens_with_the_word_is_no_block(self) -> None:
		rc, out = self.tree({DOC: "## A\n\nProse.\n\nStatus: it runs, mostly.\n\n"
		                          "```\nStatus:  open\nDecides: k\n```\n"})
		self.assertEqual(rc, 0, out)
		self.assertIn("0 decision(s)", out)

	def test_each_key_of_a_list_is_a_key(self) -> None:
		doc = (self.decision("A", "open", "finger, held-buttons")
		       + self.decision("B", "settled 2026-11-10", "held-buttons"))
		rc, out = self.tree({DOC: doc})
		self.assertEqual(rc, 1, out)
		self.assertIn("`held-buttons` is open here", out)
		rc, out = self.tree({DOC: doc}, "index", "held-buttons")
		self.assertIn("2 of 2", out)

	def test_a_wrapped_citation_is_no_heading(self) -> None:
		doc = "# T\n\n## 1. A\n\nsee\n#12 and\n\nsee\n#12 again\n\n## 1. B\n\nx\n"
		rc, out = self.tree({DOC: doc})
		self.assertEqual(rc, 1, out)
		self.assertIn("section 1 repeats", out)
		self.assertNotIn("section 12", out)

	def test_a_script_called_build_is_gated(self) -> None:
		bad = "#!/bin/sh\nif true; then\n    echo x\nfi\n"
		files = {".style-gate.toml": "floor = 0\n", "package/x/build": bad,
		         "build/y": bad, "a.c": "int a;\n"}
		rc, out = self.tree(files, "check")
		self.assertEqual(rc, 1, out)
		self.assertIn("package/x/build", out)
		self.assertNotIn("build/y", out)

	def test_a_digit_separator_opens_no_literal(self) -> None:
		rows = "int t[][1] = {\n\t{ 1'000 },\n\t{ 2'000 },\n};\nchar c = u8'x';\nint f(void)\n{\n\treturn 1;\n}\n"
		rc, out = self.tree({".style-gate.toml": "floor = 0\n", "a.cpp": rows}, "check")
		self.assertEqual(rc, 0, out)

	def test_a_document_without_the_shapes_is_untouched(self) -> None:
		"""Opt-in: fmake carries a top-level `Status:` line with no
		`Decides:`, and nothing in any tree used these shapes when they
		arrived (measured 2026-11-20, 23 trees)."""
		rc, out = self.tree({DOC: "# fmake\n\nStatus: phases 1-6 done\n"})
		self.assertEqual(rc, 0, out)
		self.assertIn("0 decision(s)", out)

	def test_a_dangling_citation_is_refused(self) -> None:
		"""The renamed heading: the source still cites the old anchor."""
		rc, out = self.tree({
			DOC: "# Doc\n\n## Write path {#write-path}\n\nprose\n",
			"src/write.h": f"/* see {CITE}old-name */\n"})
		self.assertEqual(rc, 1, out)
		self.assertIn("src/write.h:1:1: cites", out)
		self.assertIn("old-name", out)

	def test_a_resolving_citation_passes_and_is_counted(self) -> None:
		"""Explicit anchors and GitHub's own slugs both resolve, and a
		path from the root or from the citing file's directory both
		name the document."""
		rc, out = self.tree({
			DOC: "# Doc\n\n## Write path {#write-path}\n\n"
			     "## The `make` targets\n\nprose\n",
			"src/a.h": f"/* {CITE}write-path */\n",
			"src/b.h": f"/* ../{CITE}the-make-targets */\n",
			"c.py": f"# {CITE}write-path\n"})
		self.assertEqual(rc, 0, out)
		self.assertIn("3 citation(s)", out)

	def test_another_documents_fragment_is_not_ours(self) -> None:
		rc, out = self.tree({DOC: "# Doc\n",
		                     "a.md": "see doc/other-" + CITE + "x and "
		                             "sub/" + CITE + "y\n"})
		self.assertEqual(rc, 0, out)
		self.assertIn("0 citation(s)", out)

	def test_an_internal_link_must_resolve(self) -> None:
		rc, out = self.tree({DOC: "# Doc\n\n## Real\n\nsee [x](#real) "
		                          "and [y](#gone)\n"})
		self.assertEqual(rc, 1, out)
		self.assertIn("links to #gone", out)
		self.assertNotIn("#real,", out)

	def test_a_repeated_anchor_is_refused(self) -> None:
		rc, out = self.tree({DOC: "# A {#x}\n\n# B {#x}\n"})
		self.assertEqual(rc, 1, out)
		self.assertIn("anchor #x repeats line 1", out)

	def test_without_git_citations_say_so(self) -> None:
		rc, out = self.tree({DOC: "# Doc\n"}, git=False)
		self.assertEqual(rc, 0, out)
		self.assertIn("citations not checked, no git here", out)

	def test_index_lists_decisions_with_their_lead(self) -> None:
		doc = (self.decision("Exec route", "settled 2026-11-10", "exec",
		                     anchor="exec")
		       + self.decision("Pin format", "open", "pins")
		       + "## Narrative\n\nnothing decided\n")
		rc, out = self.tree({DOC: doc}, "index")
		self.assertEqual(rc, 0, out)
		self.assertIn("settled\t2026-11-10\texec\t#exec\tExec route", out)
		self.assertIn("The answer to Exec route.", out)
		self.assertIn("2 of 2 decision-bearing", out)
		self.assertNotIn("Narrative", out.split("\n\n")[0])
		rc, out = self.tree({DOC: doc}, "index", "open")
		self.assertIn("pins", out)
		self.assertNotIn("\texec\t", out)
		rc, out = self.tree({DOC: doc}, "index", "nosuchkey")
		self.assertEqual(rc, 1, out)
		self.assertIn("0 of 2", out)

	def test_cites_finds_the_citing_lines(self) -> None:
		files = {DOC: "# Doc\n\n## W {#w}\n",
		         "a.c": f"x\n/* {CITE}w */\n", "b.c": f"/* {CITE}v */\n"}
		rc, out = self.tree(files, "cites", "w")
		self.assertEqual(rc, 0, out)
		self.assertIn("a.c:2", out)
		self.assertNotIn("b.c", out)
		self.assertIn("1 of 2 citation(s)", out)


class LogEntries(unittest.TestCase):
	"""`logs` reports the modules holding no log entry (holder, 2026-12-16):
	fuzznet's five newest modules held none in 39,000 lines, and a check over
	the entries that exist could not see it."""

	def run_gate(self, files: dict[str, str], *args: str) -> tuple[int, str]:
		with tempfile.TemporaryDirectory() as tmp:
			for name, text in files.items():
				path = Path(tmp) / name
				path.parent.mkdir(parents=True, exist_ok=True)
				path.write_text(text, encoding="utf-8")
			r = subprocess.run([sys.executable, sg.__file__, *args,
			                    "--root", tmp], capture_output=True,
			                   text=True, timeout=60)
			return r.returncode, r.stdout + r.stderr

	def silent(self, files: dict[str, str], config: str) -> list[str]:
		rc, out = self.run_gate({".style-gate.toml": config, **files}, "logs")
		self.assertEqual(rc, 0, out)
		return [l.split("\t")[1] for l in out.splitlines() if "\t" in l]

	def test_each_language_and_longest_first(self) -> None:
		files = {
			"a.c": 'void f(void) { STORE_LOG(l, "s", W, "x"); }\n',
			"b.c": "int g;\n",
			"c.c": "int g;\nint h;\nint i;\n",
			"d.py": 'self.log.warning("x")\n',
			"e.py": "x = 1\n",
			"f.sh": 'say "x"\n',
			"g.sh": "echo x\n",
			"tool": "#!/usr/bin/env python3\nlog.warning('x')\n",
			"h.h": "int declared;\n",
		}
		self.assertEqual(
			self.silent(files, 'log_calls = ["*_LOG", "log.warning", "say"]\n'),
			["c.c", "b.c", "e.py", "g.sh"])

	def test_a_name_that_is_not_a_call_is_not_an_entry(self) -> None:
		files = {
			"comment.c": "/* LOG(x) */\n// LOG(y)\nint a;\n",
			"string.c": 'const char *s = "LOG(x)";\n',
			"define.c": "#define LOG(x) \\\n\tLOG(y)\nint a;\n",
			"longer.c": "void f(void) { CATALOG(1); }\n",
			"url.c": 'char *u = "http://x"; void f(void) { LOG(1); }\n',
			"doc.py": '"""LOG(x)"""\n# LOG(y)\ndef LOG(z):\n\tpass\n',
			"def.sh": "# LOG x\nLOG() {\n\t:\n}\n",
		}
		self.assertEqual(
			sorted(self.silent(files, 'log_calls = ["LOG"]\n')),
			["comment.c", "def.sh", "define.c", "doc.py", "longer.c",
			 "string.c"])

	def test_exempt_modules_are_left_out_and_stale_names_are_said(self) -> None:
		files = {".style-gate.toml": 'log_calls = ["LOG", "OLD_LOG"]\n'
		                             'log_none = ["test/*", "gone.c"]\n',
		         "a.c": "void f(void) { LOG(1); }\n",
		         "test/t.c": "int a;\n"}
		rc, out = self.run_gate(files, "logs")
		self.assertEqual(rc, 0, out)
		self.assertIn("0 of 1 module(s)", out)
		self.assertIn("OLD_LOG is called in no module", out)
		self.assertIn("gone.c names no module", out)
		self.assertNotIn("test/*", out)

	def test_a_tree_that_names_no_calls_is_told_so(self) -> None:
		rc, out = self.run_gate({"a.c": "int a;\n"}, "logs")
		self.assertEqual(rc, 0, out)
		self.assertIn("cannot be said", out)
		self.assertNotIn("a.c", out)

	def test_check_carries_the_count_and_still_passes(self) -> None:
		files = {"a.c": "int a;\n"}
		rc, out = self.run_gate(files, "check")
		self.assertNotIn("log entry", out)
		files[".style-gate.toml"] = 'log_calls = ["LOG"]\n'
		rc, out = self.run_gate(files, "check")
		self.assertEqual(rc, 0, out)
		self.assertIn("1 of 1 module(s) hold no log entry", out)


class LoneBrace(unittest.TestCase):
	"""The holder, 2026-12-17: "dislike lonesome { on a line". Some 80,400
	control braces in the trees were on their head's line and about 20 not,
	with nothing written down."""

	def lines(self, source: str) -> list[int]:
		return [p.line for p in sg.lone_brace_problems(source, Path("x.cpp"))]

	def test_under_each_head(self) -> None:
		for head in ("if (a)", "if constexpr (a)", "for (;;)", "while (f(a))",
		             "switch (a)", "else", "} else", "do", "try",
		             "} catch (...)", "if (a &&\n\t    (b || c))",
		             "if (a) // why", "if (a) /* ) */"):
			with self.subTest(head=head):
				source = f"void f() {{\n\t{head}\n\t{{\n\t}}\n}}\n"
				self.assertEqual(self.lines(source), [3 + head.count("\n")])

	def test_what_may_stand_alone(self) -> None:
		for source in ("int f(void)\n{\n}\n", "struct a\n{\n};\n",
		               "void f() {\n\tg();\n\t{\n\t}\n}\n",
		               "int a[][1] = {\n\t{\n\t1 },\n};\n",
		               "case 1:\n\t{\n\t}\n",
		               "static void catch(int s)\n{\n}\n",
		               "\tdo_if(a)\n\t{\n\t}\n",
		               "\tx.if_(a)\n\t{\n\t}\n",
		               "\twhile (a);\n\t{\n\t}\n",
		               "#if A\n\tif (a)\n#else\n\tif (b)\n#endif\n\t{\n\t}\n",
		               "if (a) {\n}\n",
		               "/*\nif (a)\n{\n*/\n",
		               "auto s = R\"(\nif (a)\n{\n)\";\n"):
			with self.subTest(source=source):
				self.assertEqual(self.lines(source), [])

	def test_the_gate_asks(self) -> None:
		with tempfile.TemporaryDirectory() as held:
			path = Path(held) / "x.c"
			path.write_text("int f(int a)\n{\n\tif (a)\n\t{\n\t\ta = 0;\n\t}\n"
			                "\treturn a;\n}\n")
			found = sg.check_file(path, Path(held), dict(sg.DEFAULTS))
			self.assertEqual([(p.line, p.col) for p in found], [(4, 2)])


class GateCarriesNoCitation(unittest.TestCase):
	"""The gate and this suite travel into every tree, so a literal
	citation in either would be a citation of that tree's document --
	the first draft's usage text had one and turned this tree red."""

	def test_no_literal_citation_in_the_spread_files(self) -> None:
		here = Path(__file__).resolve().parent
		for name in ("style_gate.py", "test_style_gate.py"):
			text = (here / name).read_text(encoding="utf-8")
			self.assertNotRegex(text, r"project\.md#[A-Za-z0-9_-]",
			                    name)


class LateTests(unittest.TestCase):
	"""Tests below unittest.main() are never run, and nothing said so."""

	MAIN = 'if __name__ == "__main__":\n\tunittest.main()\n'

	def found(self, text: str) -> list[int]:
		return [p.line for p in sg.late_test_problems(text, Path("x.py"))]

	def test_a_class_below_main_is_refused(self) -> None:
		self.assertEqual(self.found(f"x = 1\n\n{self.MAIN}\n\nclass A(B):\n\tpass\n"), [7])

	def test_main_at_the_end_passes(self) -> None:
		self.assertEqual(self.found(f"class A(B):\n\tpass\n\n\n{self.MAIN}"), [])

	def test_another_main_passes(self) -> None:
		self.assertEqual(self.found('if __name__ == "__main__":\n\tmain()\n\nclass A:\n\tpass\n'), [])


class OncePerMachine(unittest.TestCase):
	"""run_once(), with the suite itself stood in for."""

	DRIVER = ("import sys, types, unittest\n"
	          "import test_style_gate as t\n"
	          "def main(**k):\n"
	          "\tprint('RAN')\n"
	          "\tok = not WRONG\n"
	          "\treturn types.SimpleNamespace(result=types.SimpleNamespace("
	          "testsRun=1, wasSuccessful=lambda: ok))\n"
	          "unittest.main = main\n"
	          "t.run_once()\n")

	def setUp(self) -> None:
		held = tempfile.TemporaryDirectory()
		self.addCleanup(held.cleanup)
		self.base = Path(held.name)
		here = Path(__file__).resolve().parent
		gate = (here / "style_gate.py").read_text(encoding="utf-8")
		if "# Copied from ~/.claude/" not in gate[:200]:
			first, rest = gate.split("\n", 1)
			gate = f"{first}\n# Copied from ~/.claude/tool/style_gate.py\n{rest}"
		(self.base / "style_gate.py").write_text(gate, encoding="utf-8")
		(self.base / "test_style_gate.py").write_bytes(Path(__file__).read_bytes())

	def ran(self, *args: str, wrong: bool = False, **env: str) -> bool:
		driver = self.base / "driver.py"
		driver.write_text(self.DRIVER.replace("WRONG", str(wrong)), encoding="utf-8")
		r = subprocess.run([sys.executable, str(driver), *args], capture_output=True, text=True,
		                   timeout=60, env={"PATH": os.environ["PATH"], "HOME": str(self.base),
		                                    "XDG_CACHE_HOME": str(self.base / "cache"), **env})
		self.assertEqual(r.returncode, int(wrong), r.stderr)
		return "RAN" in r.stdout

	def test_the_same_bytes_run_once(self) -> None:
		self.assertTrue(self.ran())
		self.assertFalse(self.ran())
		self.assertTrue(self.ran("LexerModel"))
		self.assertTrue(self.ran(STYLE_GATE_SUITE="always"))

	def test_a_changed_gate_runs_again(self) -> None:
		self.assertTrue(self.ran())
		with (self.base / "style_gate.py").open("a", encoding="utf-8") as f:
			f.write("# changed\n")
		self.assertTrue(self.ran())

	def test_a_failure_is_not_remembered(self) -> None:
		self.assertTrue(self.ran(wrong=True))
		self.assertTrue(self.ran())

	def test_the_source_always_runs(self) -> None:
		gate = self.base / "style_gate.py"
		lines = gate.read_text(encoding="utf-8").split("\n")
		gate.write_text("\n".join(l for l in lines if not l.startswith("# Copied from")), encoding="utf-8")
		self.assertTrue(self.ran())
		self.assertTrue(self.ran())


def pass_key() -> str:
	"""What a pass of this suite depends on, as one word."""
	here = Path(__file__).resolve().parent
	git = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout
	shell = os.path.realpath("/bin/sh")
	parts = [sys.version.encode(), git.encode(), shell.encode()]
	for name in ("style_gate.py", "test_style_gate.py", "commit-msg", "hooks/commit-msg"):
		path = here / name
		parts.append(path.read_bytes() if path.is_file() else b"")
	return hashlib.sha256(b"\0".join(hashlib.sha256(p).digest() for p in parts)).hexdigest()


def run_once() -> None:
	"""The suite, once on each machine for the same bytes.

	33 trees carry this file and run it in every check, over the same tool:
	12 seconds of processor each, 100 on the clock at the load that made
	(2026-12-23). The source's own tree, a CI container and a named test
	always run it; so does STYLE_GATE_SUITE=always.
	"""
	gate = Path(sg.__file__).read_text(encoding="utf-8")
	copied = "# Copied from ~/.claude/" in gate[:200]
	home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
	seen = home / "style-gate-suite"
	key = ""
	if copied and len(sys.argv) == 1 and os.environ.get("STYLE_GATE_SUITE") != "always":
		key = pass_key()
		try:
			if key in seen.read_text(encoding="utf-8").split():
				print(f"style-gate suite: passed on this machine already, for this "
				      f"very gate ({seen}); STYLE_GATE_SUITE=always runs it")
				return
		except (OSError, UnicodeDecodeError):
			pass
	done = unittest.main(verbosity=1, exit=False)
	if not done.result.wasSuccessful() or not done.result.testsRun:
		raise SystemExit(1)
	if key and pass_key() == key:
		try:
			home.mkdir(parents=True, exist_ok=True)
			with seen.open("a", encoding="utf-8") as f:
				f.write(key + "\n")
		except OSError:
			pass


if __name__ == "__main__":
	run_once()
