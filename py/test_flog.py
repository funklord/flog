"""Tests for flog for Python, and its bridge to the logging module.

Run from py/: python3 -m unittest -v test_flog
"""

import logging
import sys
import timeit
import unittest

import flog
from flog import stdlib_logging


class capture_output:
	"""An output that keeps what reached it."""

	def __init__(self):
		self.entries = []

	def __call__(self, e):
		self.entries.append(e)

	@property
	def last(self):
		return self.entries[-1]


class chain(unittest.TestCase):
	def setUp(self):
		flog.compiled = 0xFF

	def test_a_call_is_delivered_formatted_with_the_name_prefixed(self):
		got = capture_output()
		app = flog.log("app")
		app.set_output(got)
		flog.printf(app, "net", flog.WARNING, 0, "link %s down", "eth0")
		line = sys._getframe().f_lineno - 1
		self.assertEqual(len(got.entries), 1)
		self.assertEqual(got.last.subsystem, "app/net")
		self.assertEqual(got.last.text, "link eth0 down")
		self.assertEqual(got.last.src_line, line)
		self.assertEqual(got.last.src_func, "test_a_call_is_delivered_formatted_with_the_name_prefixed")

	def test_trace_is_off_unless_asked_for_by_name(self):
		got = capture_output()
		every = flog.log("every", flog.ACCEPT_ALL)
		every.set_output(got)
		flog.print(every, "loop", flog.TRACE, 0, "one iteration")
		self.assertEqual(got.entries, [])
		traced = flog.log("traced", flog.ACCEPT_TRACE)
		traced.set_output(got)
		flog.print(traced, "loop", flog.TRACE, 0, "one iteration")
		self.assertEqual(len(got.entries), 1)
		self.assertEqual(flog.level_name(flog.TRACE), "Trace")

	def test_many_sources_one_receiver_and_a_filter_per_connection(self):
		file_got, console_got = capture_output(), capture_output()
		a, b = flog.log("a"), flog.log("b")
		file = flog.log("file", flog.ACCEPT_TRACE)
		console = flog.log("console")
		file.set_output(file_got)
		console.set_output(console_got)
		flog.connection(a, file)
		flog.connection(b, file)
		flog.connection(a, console, flog.ACCEPT_ONLY_ERROR)
		flog.print(a, "x", flog.INFO, 0, "a info")
		flog.print(b, "x", flog.INFO, 0, "b info")
		flog.print(a, "x", flog.ERROR, 0, "a error")
		self.assertEqual(len(file_got.entries), 3)
		self.assertEqual(len(console_got.entries), 1)
		self.assertEqual(console_got.last.subsystem, "console/a/x")

	def test_a_connection_as_a_context_disconnects_on_exit(self):
		got = capture_output()
		src, dst = flog.log("src"), flog.log("dst")
		dst.set_output(got)
		with flog.connection(src, dst) as c:
			self.assertTrue(c.connected)
			flog.print(src, "x", flog.INFO, 0, "while connected")
		flog.print(src, "x", flog.INFO, 0, "after")
		self.assertEqual(len(got.entries), 1)
		self.assertFalse(src.used(flog.INFO))

	def test_connect_refuses_what_would_break(self):
		a, b = flog.log("a"), flog.log("b")
		c = flog.connection()
		self.assertFalse(c.connect(a, a))
		self.assertTrue(c.connect(a, b))
		self.assertFalse(c.connect(b, a))

	def test_a_cycle_ends(self):
		got = capture_output()
		a, b = flog.log(), flog.log()
		b.set_output(got)
		flog.connection(a, b)
		flog.connection(b, a)
		flog.print(a, "x", flog.INFO, 0, "round and round")
		self.assertGreater(len(got.entries), 0)
		self.assertLessEqual(len(got.entries), flog.MAX_DEPTH)

	def test_an_output_that_raises_is_counted_not_raised(self):
		app = flog.log("app")
		calls = []

		def broken(e):
			calls.append(e)
			raise RuntimeError("disk full")
		app.set_output(broken)
		flog.print(app, "x", flog.INFO, 0, "must not break the program")
		self.assertEqual(app.output_errors, 1)
		#: And stops being called, as in C, unless asked to go on.
		flog.print(app, "x", flog.INFO, 0, "not retried")
		self.assertEqual(len(calls), 1)
		self.assertFalse(app.used(flog.INFO))
		app.set_output(broken)
		app.stop_on_error = False
		flog.print(app, "x", flog.INFO, 0, "three")
		flog.print(app, "x", flog.INFO, 0, "four")
		self.assertEqual(len(calls), 3)


class compiling_out(unittest.TestCase):
	def tearDown(self):
		flog.compiled = 0xFF

	def test_a_level_outside_the_mask_delivers_nothing_and_formats_nothing(self):
		got = capture_output()
		app = flog.log("app", flog.ACCEPT_TRACE)
		app.set_output(got)
		formatted = []

		class costly:
			def __str__(self):
				formatted.append(1)
				return "costly"
		flog.compiled = flog.ACCEPT_INFO
		flog.printf(app, "x", flog.DEBUG, 0, "%s", costly())
		self.assertEqual(got.entries, [])
		self.assertEqual(formatted, [])
		flog.printf(app, "x", flog.INFO, 0, "%s", costly())
		self.assertEqual(len(got.entries), 1)
		self.assertEqual(formatted, [1])

	def test_disable_delivers_nothing(self):
		got = capture_output()
		app = flog.log("app", flog.ACCEPT_TRACE)
		app.set_output(got)
		flog.disable()
		flog.print(app, "x", flog.CRITICAL, 0, "nothing")
		self.assertEqual(got.entries, [])

	def test_what_a_call_outside_the_mask_costs(self):
		"""A measurement more than a test: printed for project.md."""
		app = flog.log("app")
		app.set_output(capture_output())
		flog.compiled = 0
		n = 200000
		off = min(timeit.repeat(lambda: flog.printf(app, "x", flog.DEBUG, 0, "%d", 1),
		                        number=n, repeat=3)) / n
		nothing = min(timeit.repeat(lambda: None, number=n, repeat=3)) / n
		flog.compiled = 0xFF
		on = min(timeit.repeat(lambda: flog.printf(app, "x", flog.DEBUG, 0, "%d", 1),
		                       number=n // 10, repeat=3)) / (n // 10)
		print(f"\n  a call outside the mask: {off * 1e9:.0f} ns "
		      f"(an empty call: {nothing * 1e9:.0f} ns, a delivered one: {on * 1e9:.0f} ns)",
		      file=sys.stderr)
		self.assertLess(off, on)


class stdlib_bridge(unittest.TestCase):
	def setUp(self):
		flog.compiled = 0xFF
		self.logger = logging.getLogger("flogtest")
		self.logger.setLevel(stdlib_logging.TRACE)
		self.logger.propagate = False
		self.records = []
		test = self

		class keep(logging.Handler):
			def emit(self, record):
				test.records.append(record)
		self.keeper = keep()
		self.logger.addHandler(self.keeper)
		self.handlers = []

	def tearDown(self):
		for h in self.handlers:
			self.logger.removeHandler(h)
		self.logger.removeHandler(self.keeper)
		for name in ("flogtest.net", "flogtest.app"):
			logging.getLogger(name).setLevel(logging.NOTSET)

	def test_records_become_entries(self):
		got = capture_output()
		into = flog.log("app", flog.ACCEPT_TRACE)
		into.set_output(got)
		self.handlers.append(stdlib_logging.capture_logging(into, self.logger))
		logging.getLogger("flogtest.net").warning("disk %d full", 3)
		self.assertEqual(len(got.entries), 1)
		self.assertEqual(got.last.type, flog.WARNING)
		self.assertEqual(got.last.subsystem, "app/flogtest/net")
		self.assertEqual(got.last.text, "disk 3 full")
		logging.getLogger("flogtest.net").log(stdlib_logging.TRACE, "iteration")
		self.assertEqual(got.last.type, flog.TRACE)

	def test_entries_become_records(self):
		gui = flog.log("flogtest", flog.ACCEPT_TRACE)
		gui.set_output(stdlib_logging.to_logging)
		flog.printf(gui, "net", flog.ERROR, 0, "link %s down", "eth0")
		line = sys._getframe().f_lineno - 1
		self.assertEqual(len(self.records), 1)
		r = self.records[-1]
		self.assertEqual(r.name, "flogtest.net")
		self.assertEqual(r.levelno, logging.ERROR)
		self.assertEqual(r.getMessage(), "link eth0 down")
		self.assertEqual(r.lineno, line)
		flog.print(gui, "net", flog.NOTE, 0, "reclaimed")
		self.assertEqual(self.records[-1].levelno, logging.INFO)

	def test_trace_reaches_logging_only_below_debug(self):
		gui = flog.log("flogtest", flog.ACCEPT_TRACE)
		gui.set_output(stdlib_logging.to_logging)
		logging.getLogger("flogtest.net").setLevel(logging.DEBUG)
		flog.print(gui, "net", flog.TRACE, 0, "one iteration")
		self.assertEqual(self.records, [])
		flog.print(gui, "net", flog.DEBUG, 0, "a decision")
		self.assertEqual(len(self.records), 1)
		logging.getLogger("flogtest.net").setLevel(stdlib_logging.TRACE)
		flog.print(gui, "net", flog.TRACE, 0, "one iteration")
		self.assertEqual(self.records[-1].levelno, stdlib_logging.TRACE)

	def test_both_directions_neither_loop_nor_double(self):
		got = capture_output()
		#: Unnamed, so an entry's subsystem is the logger it goes to and
		#: stays where this test watches; named, it would go to app.* and
		#: logging's last resort would print it instead.
		program = flog.log(None, flog.ACCEPT_TRACE)
		mirror = flog.log(None, flog.ACCEPT_TRACE)
		mirror.set_output(stdlib_logging.to_logging)
		program.set_output(got)
		flog.connection(program, mirror)
		self.handlers.append(stdlib_logging.capture_logging(program, self.logger))
		logging.getLogger("flogtest").warning("once")
		#: Captured once; logging's own handler had it once, and the mirror
		#: did not hand it back for a second.
		self.assertEqual(len(got.entries), 1)
		self.assertEqual(len(self.records), 1)
		#: An entry that did not come from logging still goes to it, and is
		#: not captured back.
		flog.print(program, "flogtest", flog.WARNING, 0, "from flog")
		self.assertEqual(len(got.entries), 2)
		self.assertEqual(len(self.records), 2)
		self.assertEqual(self.records[-1].getMessage(), "from flog")

	def test_a_record_keeps_its_own_milliseconds(self):
		gui = flog.log("flogtest", flog.ACCEPT_TRACE)
		gui.set_output(stdlib_logging.to_logging)
		gui.deliver(flog.entry("net", flog.ERROR, 0, "at a quarter", 1700000000.25))
		self.assertAlmostEqual(self.records[-1].msecs, 250.0, places=3)

	def test_a_nested_capture_does_not_double_a_record(self):
		"""An output in the capturing chain that logs through logging
		itself, before the connection to logging runs: its own capture
		ended the outer guard, and the outer record went back to logging a
		second time (review, 2026-12-15)."""
		program = flog.log(None, flog.ACCEPT_TRACE)
		side = flog.log(None, flog.ACCEPT_TRACE)
		mirror = flog.log(None, flog.ACCEPT_TRACE)
		side.set_output(lambda e: logging.getLogger("flogtest").info("side note")
		                if e.text == "once" else None)
		mirror.set_output(stdlib_logging.to_logging)
		flog.connection(program, side)
		flog.connection(program, mirror)
		self.handlers.append(stdlib_logging.capture_logging(program, self.logger))
		logging.getLogger("flogtest").warning("once")
		self.assertEqual([r.getMessage() for r in self.records].count("once"), 1)


if __name__ == "__main__":
	unittest.main()
