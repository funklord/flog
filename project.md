# flog

The F logging library: a small C logger -- levels, a sublog tree, outputs
-- vendored by fuzznet, and the model that is to have an implementation
in every language we use, chained between them.

Private project since 2026-12-15 (holder); home github.com/funklord/flog.
"(holder)" marks what the holder decided; everything else is a proposal
this tree settles. Background, read by lookup: the guidelines' `logging`
skill and `working-practice.md` *Log as you write*; fuzznet's project.md
sec 209, 211, 428, 441 and 457; tolk's project.md (`~/src/tolk`) for
message IDs and translation.

## What this is

- **flog is the abstract logging model, with an implementation native to
  each language** -- C, C++, Python, PicoLisp -- **tied together in log
  chains**: one log's output is another's input, across a language
  boundary in one process and over pipes, sockets and the network
  (holder, 2026-12-15). The holder has written flog's shape in pure C++
  before and found it easier to use and understand.
- **fuzznet's sec 428 is the worst case** a chain must carry: a
  distributed estate, classic, performant and packed formats, no JSON,
  entries named from concrete properties, a flight recorder, untrusted
  output of external tools (holder: its analysis tells us the worst
  case). **hal9001's console is the small end** (*hal9001*, below).
- **Constrained targets are first-class**: whatever flog becomes fits an
  8-bit part (holder).
- **How much flog does, so that its style does not paint projects into
  a corner**: a small core and more optional parts for the simple
  situations (holder's direction; the split below is the proposal).

## What is here today

C99 with GNU extensions asked for, no allocation by default
(`FLOG_CONFIG_ALLOCATION` off, a fixed pool of `FLOG_CONFIG_MAX_LOGS`
logs), configured at build time in `config.h`.

| file | what |
|---|---|
| `flog.h`, `flog.c` | the log (`flog_t`), entries (`flog_msg_t`), levels, the accept mask, the sublog tree, emit (`flog_print`, `flog_printf`) |
| `flog_msg_id.h`, `.c` | message IDs, with optional strings; errno values below `FLOG_CONFIG_MSG_ID_FIRST` (8000) |
| `flog_string.h`, `.c` | formatting without an allocator |
| `flog_output_stdio.*`, `flog_output_file.*` | the two outputs, each a separate unit the consumer links or not |
| `test_pool.c` | the assertions (`make check`) |
| `test.c` | a demonstration program (`make test`), printed for a person |

**A log has one output and any number of connections**: `flog_t`'s
`output_func`, and `first_connection`, a list of `flog_connection_t` in
the caller's storage, along which an entry passes to receiving logs.

## The plan

### Core and optional parts

The core holds only what every log needs and no consumer would want
different.

- **Core**: an entry (level, subsystem, text, optional ID); the log
  handle, passed in by the caller; the sublog tree, prefixing subsystems
  on the way up; connect and disconnect with a type and a filter; emit.
  The core never allocates, starts threads, keeps global state, chooses
  an output, or fixes a text format.
- **Optional, each opted into**: timestamps; outputs (stdio, file,
  syslog or the journal); buffering; message IDs; the formats (packed,
  performant, classic); each connection type; a flight-recorder ring;
  capture of an external program's output (fuzznet's `log/capture.h` is
  the model); reference by name.
- **The test**: a forty-line tool uses the core with no setup, and
  fuzznet builds its estate logging entirely from optional parts.

### Levels and compiling out

- **Eight levels: critical, error, warning, note, info, verbose, debug,
  trace. The lowest is called `trace` everywhere** (holder) --
  `FLOG_DEEP_DEBUG` and `FLOG_ACCEPT_DEEP_DEBUG` are renamed, the old
  names kept as aliases (flog's habit: `FLOG_VERBOSE = FLOG_VINFO`).
  fuzznet uses `DEEP_DEBUG` nowhere outside flog.
- **Debug and trace are off in a normal build, and trace is turned on
  only by name** (holder): "accept all" stops at debug, as
  `FLOG_ACCEPT_ALL` does today. Entries inside loops go at trace.
- **One build switch compiles every entry out**, so the cost of logging
  can be profiled (holder). flog has none today: only `flog_dprintf`
  goes, without `DEBUG`; fuzznet builds its own from 19 per-file macros
  under `FZN_FLOG_ON`. Proposed: the switch removes everything, and also
  each level above a chosen one, as hal9001's `CONFIG_LOG_LEVEL` does to
  save flash.

### Connections: like Qt's signals and slots

**Like Qt's signals and slots, blurring static and dynamic callbacks**
(holder). A log emits without knowing its receivers, and the code that
logs is the same for every connection type:

- **direct**: same thread, the entry passed by pointer, nothing copied;
- **queued**: another thread, or an interrupt handler; copied into a
  bounded lock-free ring sized at build time, drained elsewhere;
- **remote**: a pipe, socket, serial line or network, possibly another
  language; the entry written whole, and the other side's flog emits it
  into its own log, continuing the chain.

Each connection carries its own filter (levels, subsystem patterns);
reconnecting or reshuffling a chain is connecting and disconnecting.

- **Static and dynamic**: static connections are a constant table, no
  allocation, and must suffice alone on a chip; dynamic ones are the same
  struct in caller-owned storage. Emit is identical either way.
- **No code generator.** Qt's moc exists for per-signal bodies, copying
  arbitrary argument types, and connecting by name; a log has one signal
  with one argument type, so none of it is needed. In C a connection is a
  struct (function, data, type, filter, next) and emit walks the list; in
  C++ a template or function object; in Python a list of callables; in
  PicoLisp a list of functions. C's own preprocessor stays, for compiling
  out and for `__FILE__`, `__LINE__` and `__func__`.
- **Connections are by pointer, and only the program wires the chain**;
  a library logs to the handle it was given. Names are used by filters
  only. **Reference by name** is "a fundamental design change" that
  "encourages spaghetti" (holder), and exists only as **an optional
  build-time part for debugging and instrumentation, not normal design**
  (holder): compiled out by default; when built in, a name that matches
  nothing is an error and a warning listing the names that exist; a
  program behaves the same, its suite passing, with it compiled out.
- **What flog handles that Qt does not**: never block -- a full queued or
  remote connection drops and counts -- except that a critical entry
  before a reset or crash is written synchronously; cycles -- an entry's
  name lets a log drop one it has already passed on, and a leaf such as a
  chip needs no such memory; order -- direct keeps it, time and position
  restore the rest; lifetime -- the owner disconnects before freeing.

### The entry and its fields

- **A standard set of fields is better than two programs with
  incompatible formats** when they come to interchange (holder).
  **Settled 2026-12-15 (holder): fuzznet's record
  (`log/entry_record.situ`, sec 457) is the standard set** -- version,
  level, time, the entry's name (machine, user, program, pid, start,
  position), subsystem, causes (none, or cause and origin), text -- with
  the holder's instruction to check what it leaves out. Checked the same
  day against what flog carries and what was decided for it, and **the
  additions settled by the holder the same day, with the schema moved
  here**: `record/entry_record.situ` is version 2 of fuzznet's record,
  every version-1 field in its order and encoding, and six fields more,
  each behind a bit of a new `flags` byte, so one that is off costs the
  bit and nothing else:
  1. **the message ID** (`u16`), the ID and the text both possible;
  2. **an ID-only entry's arguments**, raw bytes a catalogue decodes --
     tolk's, for the entry's program and build;
  3. **the source location**: file, line, function;
  4. **the build's identity**, what an ID is decoded against;
  5. **time since boot**, with a boot counter, for a part with no clock;
  6. **a mark that the text was cut**.

  The thread was a candidate only, and is not added. A version-1 entry
  converts by setting the version to 2 and inserting a flags byte of
  zero: `record/entry_record.vectors` holds fuzznet's two version-1
  vectors converted so, and one more per new field, and `make
  check-record` decodes them through situ's generated code and checks
  the committed byte contract, `entry_record.situ.wire`. A vector with a
  reserved flag bit set is refused. fuzznet keeps version 1 until it
  takes this one; it was told.

  Not missing but to be fixed in the standard: the record's level is a
  number 1 to 8, flog's a bit 0x01 to 0x80 (bit = 1 << (number - 1));
  its text is at most 4096 bytes, flog's `FLOG_CONFIG_TEXT_MAX` 512; its
  subsystem at most 64 characters, which flog's prefixing outgrows up a
  chain; its `user` and `program` take ASCII only.
- **A microcontroller's entries are named** (holder, 2026-12-15), by the
  host's end of the link where the device sends none: **machine** the
  device's own unique ID -- a serial number or factory ID in flash --
  padded to 16 bytes, or failing one an ID the host gives the port;
  **user** `device`; **program** the firmware's name, its build in the
  build field; **pid** 0; **start** the boot counter; **position** the
  entry's sequence since boot. That still names every entry once, which
  is what dropping an entry already seen and restoring order need.
- **The stream is a chain of logs, each appending to the same stream as
  it passes through**; it carries many origins and is split, rerouted,
  merged and reordered. **So every entry describes itself**: its origin
  travels with it, never in a stream header or a table it refers back to
  (holder).
- **An unused field is not free**: likely a pointer, eight bytes per
  entry on 64-bit, more if allocated (holder). So in memory an entry
  points to a shared origin record -- one for this process, one per
  sender passing through -- and is written whole only when it leaves the
  process; an optional field is compiled out of the entry, as
  `flog_msg_t` already does for its timestamp and source location; on the
  wire a field that is off costs a flag bit.
- **Constrained targets** (proposals):
  - an entry describes itself from the first hop where the stream can be
    reshuffled: a dedicated link from one sender, such as a chip's UART,
    may leave the origin out, and its receiving end completes it;
  - time has a kind: UTC, or since boot with a boot counter; the first
    hop may stamp arrival;
  - the subsystem may be a number on the chip, mapped back to a name on
    the host by the same build-time mapping as message IDs;
  - source location costs flash and is off by default on a chip;
  - formats are a ladder: packed (ID and raw values, the chip and its
    first hop), performant (the binary record, the host chain), classic
    (for people), each producible from the one below.
- **Limits to reconcile**: flog's `FLOG_CONFIG_TEXT_MAX` is 512,
  fuzznet's text 4096; fuzznet's subsystem is at most 64 characters, and
  flog's prefixing lengthens it on the way up a chain.

### Message IDs

- **General software uses none** until machine parsing or certification
  needs them; **embedded targets prefer them in themselves** -- hardware
  is almost always output that gets parsed and certified, and text costs
  most there (holder).
- **Finding messages in source is tolk's** (holder): flog does not read
  source and does not depend on situ. tolk's project.md, *IDs*, has the
  design; flog's side of it:
  - **the index is generated from the string, and so is a preprocessor
    symbol for it** (holder): `#define MSG_BAD_PIN_MAX 41`. tolk writes
    the symbol into the call, as trice's `insert` does; the log macro's
    ID argument takes it, or none;
  - **a message starts with no ID and gains a symbol later** (holder);
  - **dense numbers, not hashes**: an ID may be eight bits (holder); a
    library owns a range;
  - **a constrained build drops the errno range** (2026-12-17, on tolk's
    question): `FLOG_CONFIG_MSG_ID_FIRST` is the lowest ID, 8000 by
    default and 1 in `config_avr.h`, where the old fixed 8000 left no
    eight-bit ID to anybody. Rejected: errno in a field of its own, which
    costs every entry a field and changes every call that passes errno as
    the ID. An ID is decoded against its build, which says which it is;
  - **the ID names the message, not message and subsystem** (holder), as
    `FLOG_MSG_CANNOT_OPEN_FILE` already does;
  - **an ID and a string together** (holder): `flog_msg_t`'s `msg_id`
    and `text`, "instead of, or with" -- the ID says what kind of event,
    the text clarifies this occurrence. Both stay possible.

### Translation

A log entry never stores translated text: it carries the source text or
its ID and the arguments, and is translated when shown. A log call marks
without translating (Qt's `QT_TR_NOOP` shape). Logs are not translated
by default. Marking user text with `tr()` is the programs' business
(`working-practice.md`), not flog's, except that what flog renders for a
person may go through it.

### hal9001's console: the small end

hal9001's console would use the chain (holder). Its `hal9001/log.h`
today: crit, err, warn, info and dbg, filtered at build time by
`CONFIG_LOG_LEVEL`; format strings in program memory on Harvard targets
through its own `fmt.h`, not stdio; no allocation; one output,
`log_putc()`; a numeric subsystem and msgid on every call; the shell
sharing the serial line through `hal_log_around`, which takes the
half-typed line off the screen and puts it back. In flog's terms: the
console is a static direct output connection whose function does that
redraw; console commands (`log trace net`) set its filter; the UART is a
remote connection continuing the chain on the host. So the core must
take text that is not a plain `char *` -- program memory -- and needs no
stdio. hal9001 has not been told anything.

## Work order

1. ~~The tree set up as every private tree is.~~ Done 2026-12-15.
2. ~~`trace` for `DEEP_DEBUG`, the old names kept as aliases.~~ Done
   2026-12-15: `FLOG_TRACE`, `FLOG_ACCEPT_TRACE`, rendered "Trace";
   `test_pool` holds that `FLOG_ACCEPT_ALL` drops it.
3. ~~The compile-out switch: everything, and per level.~~ Done
   2026-12-15: `FLOG_CONFIG_DISABLE` and `FLOG_CONFIG_COMPILED` (a mask
   of the levels kept). The emit macros test a constant, which GCC folds
   even at `-O0`, so a removed entry leaves no call and no string --
   `make check` reads the objects to hold that. The macros return nothing
   now, since a compiled-out call cannot return a result; no consumer used
   one. `make clean` does not yet remove the two probe binaries
   (`test_compiled_out_none`, `_info`); `.gitignore` covers them.
4. ~~Direct connections in C.~~ Done 2026-12-15: `flog_connection_t`,
   the caller's storage, with `flog_connect` and `flog_disconnect`; a
   receiver takes any number of sources, which the sublog link -- stored
   in the receiver -- could not; a static chain is constant initializers,
   no call; each connection filters on its own. `flog_append_sublog`
   keeps its meaning, on a connection the sublog carries. Still open
   here: the cycle guard is a depth counter, not the entries' names.
5. Queued and remote connections; the entry's self-describing origin.
   **Queued: done 2026-12-15** (`flog_queue.h`): a queue's inlet is a log
   that producers connect to, and `flog_queue_drain` emits what was
   queued into the outlet in the consumer's context; one producer, one
   consumer, no lock, as hal9001's `ring_buffer.h`. **The index is one
   byte on 8-bit and 16-bit parts** (holder): measured with avr-gcc for an
   ATmega328P, an ordered one-byte load and store are a plain `ldd` and
   `st`, while a 16-bit ordered load calls `__atomic_load_2`. Slots copy
   the entry's strings, cut to `FLOG_CONFIG_QUEUE_TEXT_MAX` (80) and
   `_SUBSYSTEM_MAX` (32) -- small defaults chosen for a part with two
   kilobytes of RAM, not yet the holder's -- and a full queue drops; the
   next drain reports what was dropped or cut, as a warning. `test_queue`
   runs a producer thread against a consumer: every entry whole and in
   order, delivered plus dropped equal to sent, ThreadSanitizer silent.
   Remote connections and the origin: still to do.
6. ~~flog builds for an 8-bit part.~~ Done 2026-12-15: a target names
   its own configuration with `FLOG_CONFIG_FILE`, as lwIP's
   `lwipopts.h`, since `config.h` defines its options outright;
   `config_avr.h` is the AVR one (no timestamp, source location or
   outputs). `make check-avr` compiles the library for an ATmega328P
   with it -- 3888 bytes of flash and 152 of RAM -- and fails if anything
   calls an allocator; it skips, saying so, without avr-gcc. It found
   one: flog's own `asprintf` and `strdup` fallbacks were compiled
   whenever the libc lacked them, though only the allocating
   configuration calls them, so `malloc` and `free` came into a build
   without allocation.
7. The other languages, starting with C++. **C++: core done
   2026-12-15** (`cpp/flog.hpp`, `libflogpp.a`), sharing C's macro
   spelling (holder): `flog_printf(log, ...)` takes a C `flog_t*` or a C++
   `flog::log*` in one file, by overloading what the macro expands to, so
   the levels, the compile-out switch and source location are C's.
   `flog::log` and `flog::connection` are the chain as in C, and what C++
   adds is lifetime: a connection disconnects when destroyed, and a log
   destroyed while connected disconnects everything into and out of it,
   so nothing is left dangling -- `cpp/test_cpp` runs under AddressSanitizer
   for it. Freestanding: avr-g++ builds it for an ATmega328P in 1163 bytes
   with no C++ runtime and no heap (`check-avr`). The bridges
   (`cpp/bridge.hpp`) carry an entry from a C library's log into a C++
   one and back. The method that delivers an entry is `deliver`, not
   `emit`: Qt defines `emit` as an empty macro, so in a Qt program
   `log.emit(e)` reads as `log.(e)`.
   **Qt: done 2026-12-15** (`cpp/qt/flog_qt.hpp`; holder: full
   integration), without moc. Qt's messages become entries
   (`capture_messages`: category `qt.qpa.xcb` the subsystem `qt/qpa/xcb`,
   Qt's file, line and function the entry's); entries become Qt messages
   (`to_qt`, a category per subsystem, so `QT_LOGGING_RULES` governs
   them; trace under `trace.`, off unless a rule names it); both at once
   without a loop or a doubled line -- Qt prints a message logged inside a
   handler with its default output, so a message that came from Qt is not
   handed back; `QString` text in the macros for C and C++ logs; and
   `entry_model`, a bounded `QAbstractTableModel` any thread appends to,
   changing only in its own thread. `cpp/qt/test_qt` runs headless under
   the sanitizers, and watches stderr for the doubled line, which nothing
   else would see. Levels: Qt's critical is flog's error (programs use
   it for failures they survive), fatal is critical.
   **Python: done 2026-12-15** (`py/flog/`): the same model, the calls
   mirroring C's macros (`flog.printf(log, "net", flog.WARNING, 0, ...)`),
   type names snake_case as the code style asks (`flog.log`,
   `flog.connection`, a context manager). A log holds its connections and
   they their receivers, so nothing can dangle. `py/flog/stdlib_logging.py`
   bridges to Python's logging both ways, with the guards the Qt bridge
   has, trace as a level 5 below DEBUG. **Compiling out has no Python
   equivalent**: there is no build step. A module-level mask, `compiled`,
   is tested first and `disable()` empties it -- a call outside it costs
   about 170 to 310 ns against 3 to 5 microseconds delivered, measured by
   the suite (load varies it), and it formats nothing -- and an entry under
   `if __debug__:` is gone from the bytecode with `python -O`, for the
   loops profiling points at.
   **PicoLisp: done 2026-12-15** (`pil/flog.l`), in respec's and hembygd's
   manner -- `flog_` names, `*Flog_` globals, tabs, a test file run by
   `pil`. A log and a connection are symbols with properties, an entry a
   list. `flog_printf` formats with PicoLisp's `text`, whose placeholders
   are numbered (`@1`), so a translator can reorder them from the start.
   **What stands in for compiling out**: `flog_print` and `flog_printf`
   take their arguments unevaluated and evaluate the level first, so
   outside the mask, or where nothing would receive the entry, no
   argument is evaluated and nothing formatted -- about 240 ns a call
   against 3.4 microseconds delivered, measured by the test. No
   source location: PicoLisp keeps none at run time. No bridge to the C
   library yet: across processes that is the remote connection, still
   open; in a process it would be `native`, not yet asked for. `.l` is
   added to the gate's tab rule in `.style-gate.toml`, every shipped
   suffix listed with it so none is dropped.

## Reviewed, 2026-12-15

An independent review of the core, after steps 1 to 7, found eight
defects and three places where the languages disagreed; all were
reproduced and fixed with a test each that fails on the old code
(bbe702a, e0cbf17, 828a625 and the PicoLisp commit after them): a
format-string crash in `flog_assert`, its missing `<stdlib.h>`, an
unchecked message-ID table, borrowed source strings in the queue, wrong
return codes in `_flog_printf`, a loop through the C/C++ bridge, the
Python bridge doubling a record and losing its milliseconds, and
PicoLisp's calls shadowing the caller's variables. Outputs now stop after
their first error in every language, as C's always did. The queue's
indices and ordering, and the allocating build under ASan and LSan, read
and ran clean. **Still open from it**, not fixed: without allocation,
`create_flog_t`'s pool and the file output's name pool are shared and
unsynchronised, so two threads creating logs at once can be given one
slot -- logs are expected to be wired before threads start, which is not
yet written down where a caller would see it; and `localtime` is not
thread-safe.

## Open

- Whether an entry's format and fields are customisable.
- The text and subsystem limits.
- Everything above not marked "(holder)".
