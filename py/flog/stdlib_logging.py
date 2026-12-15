"""flog and Python's logging module, both ways.

- capture_logging(into): logging's records become entries in a flog log,
  the logger's name the subsystem (`app.net` as `app/net`), the record's
  file, line and function the entry's.
- to_logging: an output handing a log's entries to logging, a logger per
  subsystem, so logging's configuration -- levels, handlers, filters --
  governs them as it does anything else.
- Both at once without a loop or a doubled record: a record captured from
  logging is not handed back to it, since logging's own handlers already
  have it, and an entry handed to logging is not captured back.

Levels: logging has five and flog eight. To flog: CRITICAL, ERROR, WARNING,
INFO and DEBUG as named, and anything below DEBUG is trace. To logging:
critical, error and warning as named; note, info and verbose are INFO;
debug is DEBUG; trace is TRACE, a level 5 registered here, below DEBUG, so
setLevel(DEBUG) stops above it and only setLevel(TRACE) lets it through
(the guidelines' logging skill, measured).
"""

import logging
import threading

import flog

TRACE = 5
logging.addLevelName(TRACE, "TRACE")

_state = threading.local()


def _from_logging(levelno):
	if levelno >= logging.CRITICAL:
		return flog.CRITICAL
	if levelno >= logging.ERROR:
		return flog.ERROR
	if levelno >= logging.WARNING:
		return flog.WARNING
	if levelno >= logging.INFO:
		return flog.INFO
	if levelno >= logging.DEBUG:
		return flog.DEBUG
	return flog.TRACE


def _to_logging(type):
	if type & flog.CRITICAL:
		return logging.CRITICAL
	if type & flog.ERROR:
		return logging.ERROR
	if type & flog.WARNING:
		return logging.WARNING
	if type & (flog.NOTE | flog.INFO | flog.VERBOSE):
		return logging.INFO
	if type & flog.DEBUG:
		return logging.DEBUG
	return TRACE


class capture(logging.Handler):
	"""A logging handler delivering each record into a flog log."""

	def __init__(self, into, level=logging.NOTSET):
		super().__init__(level)
		self.into = into

	def emit(self, record):
		# `emit` is logging.Handler's name for it, not ours.
		if getattr(_state, "forwarding", False):
			return
		subsystem = None if record.name == "root" else record.name.replace(".", "/")
		e = flog.entry(subsystem, _from_logging(record.levelno), 0,
		               record.getMessage(), record.created,
		               record.pathname, record.lineno, record.funcName)
		# Saved and put back, not set False: a capture nested inside another
		# capture's output must not end the outer one's guard, or the outer
		# record went back to logging a second time (review, 2026-12-15).
		was = getattr(_state, "capturing", False)
		_state.capturing = True
		try:
			self.into.deliver(e)
		finally:
			_state.capturing = was


def capture_logging(into, logger=None):
	"""Records reaching `logger` (the root by default) become entries in
	`into`. Returns the handler, for logger.removeHandler()."""
	handler = capture(into)
	(logger or logging.getLogger()).addHandler(handler)
	return handler


def to_logging(e):
	"""An output handing entries to logging: log.set_output(to_logging)."""
	if getattr(_state, "capturing", False):
		return
	logger = logging.getLogger(e.subsystem.replace("/", ".") if e.subsystem else "flog")
	level = _to_logging(e.type)
	if not logger.isEnabledFor(level):
		return
	record = logger.makeRecord(logger.name, level, e.src_file or "(unknown file)",
	                           e.src_line or 0, e.text, None, None, e.src_func)
	if e.timestamp is not None:
		# The entry's own time, milliseconds included: setting `created`
		# alone left `msecs` from the moment the record was made here
		# (review, 2026-12-15).
		record.created = e.timestamp
		record.msecs = (e.timestamp - int(e.timestamp)) * 1000.0
		record.relativeCreated = (e.timestamp - logging._startTime) * 1000.0
	was = getattr(_state, "forwarding", False)
	_state.forwarding = True
	try:
		logger.handle(record)
	finally:
		_state.forwarding = was
