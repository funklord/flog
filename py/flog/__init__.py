"""flog for Python: the logging model, natively.

The same model as the C library and flog for C++ (holder, 2026-12-15):
eight levels, a log that filters with its own mask, prefixes its name to
the subsystem, runs its output and passes the entry on along its
connections, each with a filter of its own. The calls mirror C's macros:

	import flog
	app = flog.log("app")
	app.set_output(lambda entry: print(entry.subsystem, entry.text))
	flog.printf(app, "net", flog.WARNING, 0, "link %s down", "eth0")

A library logs to the log it is given and connects nothing; the program
wires the chain. stdlib_logging carries entries to and from Python's own
logging module.

COMPILING OUT. Python has no build step, so an entry cannot vanish from
the program as it does in C. What there is: `compiled`, the mask of levels
a call delivers at all, tested first, so a call at a level outside it costs
one test and returns; `disable()` empties it; and an entry written under
`if __debug__:` is removed from the bytecode by `python -O`, the call and
its arguments both -- for the entries in a loop that profiling says are
worth it. What a call outside the mask costs is measured in test_flog.
"""

import sys
import time

CRITICAL = 0x01
ERROR = 0x02
WARNING = 0x04
NOTE = 0x08
INFO = 0x10
VERBOSE = 0x20
DEBUG = 0x40
#: The lowest level: per iteration, per packet. Off unless asked for by
#: name -- ACCEPT_ALL stops above it.
TRACE = 0x80

ACCEPT_ONLY_CRITICAL = CRITICAL
ACCEPT_ONLY_ERROR = CRITICAL | ERROR
ACCEPT_ERROR_AND_WARNING = CRITICAL | ERROR | WARNING
ACCEPT_IMPORTANT_NOTES = CRITICAL | ERROR | WARNING | NOTE
ACCEPT_INFO = ACCEPT_IMPORTANT_NOTES | INFO
ACCEPT_VERBOSE_INFO = ACCEPT_INFO | VERBOSE
ACCEPT_DEBUG = ACCEPT_VERBOSE_INFO | DEBUG
ACCEPT_TRACE = ACCEPT_DEBUG | TRACE
#: Everything but trace, as in C.
ACCEPT_ALL = ACCEPT_DEBUG

#: How deep a walk may go, so a cycle in the chain ends.
MAX_DEPTH = 16

#: The levels a call delivers at all; see COMPILING OUT above.
compiled = 0xFF

_level_names = {
	CRITICAL: "Critical", ERROR: "Error", WARNING: "Warning", NOTE: "Note",
	INFO: "Info", VERBOSE: "Verbose", DEBUG: "Debug", TRACE: "Trace",
}


def level_name(level):
	"""The name of a level as a person reads it."""
	return _level_names.get(level, "")


def disable():
	"""Deliver nothing from now on: every call returns at its first test."""
	global compiled
	compiled = 0


class entry:
	"""One log entry. A subsystem path grows as it passes up a chain."""

	__slots__ = ("subsystem", "type", "msg_id", "text", "timestamp",
	             "src_file", "src_line", "src_func")

	def __init__(self, subsystem, type, msg_id, text, timestamp=None,
	             src_file=None, src_line=0, src_func=None):
		self.subsystem = subsystem
		self.type = type
		self.msg_id = msg_id
		self.text = text
		self.timestamp = timestamp
		self.src_file = src_file
		self.src_line = src_line
		self.src_func = src_func

	def copy(self, subsystem):
		return entry(subsystem, self.type, self.msg_id, self.text, self.timestamp,
		             self.src_file, self.src_line, self.src_func)


class log:
	"""A node of the chain."""

	def __init__(self, name=None, accept=ACCEPT_ALL):
		self.name = name or None
		self.accept = accept
		self.output = None
		self.output_errors = 0
		#: The output stops being called after its first error, as in C, so
		#: a full disk or a closed pipe is not retried on every entry.
		self.stop_on_error = True
		self._out = []

	def set_output(self, output):
		"""output(entry) is called with each entry this log accepts."""
		self.output = output
		self.output_errors = 0

	def _output_live(self):
		return self.output is not None and not (self.stop_on_error and self.output_errors)

	def deliver(self, e):
		"""Filter, prefix, output, pass on. What the calls use, and what a
		bridge uses for an entry built elsewhere."""
		self._deliver_at(e, 0)

	def _deliver_at(self, e, depth):
		if not e.type & self.accept:
			return
		if self.name:
			e = e.copy(self.name + "/" + e.subsystem if e.subsystem else self.name)
		if self._output_live():
			try:
				self.output(e)
			except Exception:
				#: An output that fails is counted, not raised into the
				#: code that logged: logging must not break the program.
				self.output_errors += 1
		if depth + 1 < MAX_DEPTH:
			for c in self._out:
				if e.type & c.accept:
					c.receiver._deliver_at(e, depth + 1)

	def used(self, type):
		"""Whether an entry of this type would reach anything from here."""
		return self._used_at(type, 0)

	def _used_at(self, type, depth):
		if not type & self.accept:
			return False
		if self._output_live():
			return True
		if depth + 1 < MAX_DEPTH:
			for c in self._out:
				if type & c.accept and c.receiver._used_at(type, depth + 1):
					return True
		return False


class connection:
	"""What one log emits, passed on to another.

	A log holds its connections, and a connection its receiver, so a
	receiver lives while it is connected: nothing can be left pointing at a
	log that is gone. Usable as a context manager, disconnecting on exit.
	"""

	def __init__(self, source=None, receiver=None, accept=ACCEPT_TRACE):
		self.source = None
		self.receiver = None
		self.accept = accept
		if source is not None and receiver is not None:
			self.connect(source, receiver, accept)

	def connect(self, source, receiver, accept=ACCEPT_TRACE):
		"""Connect, if not already connected and not a log to itself."""
		if self.source is not None or source is receiver:
			return False
		self.source = source
		self.receiver = receiver
		self.accept = accept
		source._out.append(self)
		return True

	def disconnect(self):
		if self.source is None:
			return
		self.source._out.remove(self)
		self.source = None
		self.receiver = None

	@property
	def connected(self):
		return self.source is not None

	def __enter__(self):
		return self

	def __exit__(self, *exc):
		self.disconnect()
		return False


def _source(depth):
	frame = sys._getframe(depth)
	return frame.f_code.co_filename, frame.f_lineno, frame.f_code.co_name


def print(p, subsystem, type, msg_id, text):
	"""Log `text` at `type`, as C's flog_print. Returns nothing."""
	if not type & compiled or p is None or not p.used(type):
		return
	src_file, src_line, src_func = _source(2)
	p.deliver(entry(subsystem, type, msg_id, text, time.time(),
	                src_file, src_line, src_func))


def printf(p, subsystem, type, msg_id, fmt, *args):
	"""Log `fmt % args` at `type`, as C's flog_printf. The formatting is
	done only when the entry will be delivered."""
	if not type & compiled or p is None or not p.used(type):
		return
	src_file, src_line, src_func = _source(2)
	p.deliver(entry(subsystem, type, msg_id, fmt % args if args else fmt,
	                time.time(), src_file, src_line, src_func))
