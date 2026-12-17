# flog

A logger that a library can take from its caller and a microcontroller
can afford. The same model is implemented natively in C, C++, Qt, Python
and PicoLisp, so a program logs the same way in each of them, and one log
can feed another across a language boundary. Every entry can be compiled
out with one switch. The C library needs no allocator and fits an 8-bit
part.

## The model, in five lines

- **Eight levels**: critical, error, warning, note, info, verbose, debug,
  trace. "Accept all" stops at debug; trace is turned on only by name.
- **A log is a handle the caller owns.** A library logs to the log it is
  given and is silent with none. Only the program decides where entries go.
- **Every entry names a subsystem** (`"store"`, `"net/link"`). Each log an
  entry passes through adds its own name in front, so `store` logged into
  a log named `app` arrives as `app/store`.
- **Logs connect to logs**, each connection with its own filter, so a
  library's log continues in the program's log, and the program's log in a
  console or a file.
- **The text stays at the call site**: whole sentences, with the values
  filled in by the format.

## C

Add `flog.c`, `flog_msg_id.c` and `flog_string.c` to your build. For
stderr or stdout output, add `flog_output_stdio.c` too; for a file,
`flog_output_file.c`. fuzznet vendors flog as a submodule at its root.

```c
#include "flog.h"

/* A library: logs to the handle it is given. */
int store_open(flog_t *log, const char *path)
{
	flog_printf(log, "store", FLOG_WARNING, 0, "cannot open %s, starting empty", path);
	return 0;
}
```

```c
#include "flog.h"
#include "flog_output_stdio.h"

int store_open(flog_t *log, const char *path);   /* the library above */

int main(void)
{
	flog_t *app = create_flog_t("app", FLOG_ACCEPT_ALL);
	flog_t *console = create_flog_output_stderr(NULL, FLOG_ACCEPT_INFO);
	flog_connection_t to_console;
	flog_connect(app, &to_console, console, FLOG_ACCEPT_ALL);

	flog_print(app, "ui", FLOG_INFO, 0, "starting");
	store_open(app, "/var/lib/app/store");

	flog_disconnect(&to_console);
	destroy_flog_t(console);
	destroy_flog_t(app);
	return 0;
}
```

```
[2026-12-16 00:21:28.445978 main.c:13|main() app/ui] starting
[2026-12-16 00:21:28.446065 lib.c:6|store_open() app/store] Warning: cannot open /var/lib/app/store, starting empty
```

- **`flog_print(log, subsystem, level, msg_id, text)`** and
  **`flog_printf(..., format, ...)`**. The compiler checks the format
  against its arguments. Pass `0` as `msg_id` unless the program uses
  message IDs (below).
- **The connection is your storage**, so wiring a chain never allocates.
  Disconnect before freeing either end. A chain can also be a static
  table built at compile time, which a microcontroller wants; `flog.h`
  shows how, above `flog_connection_t`.
- **Without an allocator** (the default), `create_flog_t` takes from a
  fixed pool of `FLOG_CONFIG_MAX_LOGS` logs and returns NULL when the
  pool is empty. Text longer than `FLOG_CONFIG_TEXT_MAX` is truncated.
- **Configure it from your own tree** rather than editing flog's
  `config.h`: name your file with `-DFLOG_CONFIG_FILE='"my_flog.h"'`,
  include flog's defaults and change what you need:

  ```c
  #include "config.h"
  #undef FLOG_CONFIG_SRC_INFO      /* no file, line and function */
  #undef FLOG_CONFIG_TIMESTAMP
  ```

  which turns the lines above into `[app/ui] starting`. `config_avr.h`
  is the configuration for an 8-bit part, and `make check-avr` builds it.

### Compiling entries out

- `-DFLOG_CONFIG_DISABLE` removes every entry, with its arguments and its
  strings, so you can measure what logging costs against a build without
  it. The library still links, and `flog_assert` still aborts.
- `-DFLOG_CONFIG_COMPILED=FLOG_ACCEPT_INFO` keeps only the levels named.
  A microcontroller leaves debug and trace out of flash this way.
- `flog_dprint` and `flog_dprintf` exist only in a build with `DEBUG`
  defined.

## C++

`cpp/flog.hpp` is flog written natively in C++, and needs only
`cpp/flog.cpp`. It uses no heap, no exceptions, no RTTI and no standard
library, so it builds for a microcontroller too. The macros are C's:

```cpp
#include "cpp/flog.hpp"
#include <cstdio>

int main()
{
	flog::log app("app");
	app.set_output([](void *, const flog_msg_t &e) {
		std::fprintf(stderr, "[%s] %s\n", e.subsystem ? e.subsystem : "", e.text);
		return 0;
	}, nullptr);

	flog::log net("net");
	flog::connection up(net, app);      // net's entries continue in app
	flog_printf(&net, "link", FLOG_WARNING, 0, "link %s down", "eth0");
}
```

prints `[app/net/link] link eth0 down`.

What C++ adds is lifetime. A connection disconnects itself when it is
destroyed, and a log destroyed while connected disconnects everything
attached to it, so nothing is left pointing at a log that is gone.

**A C library's log in a C++ program**: `cpp/bridge.hpp`, which needs the
C library linked as well.
- `flog::receive_from(c_log, cpp_log)` continues the C log's entries in
  the C++ log.
- `cpp_log.set_output(flog::to_c, &c_log)` goes the other way.

## Qt

`cpp/qt/flog_qt.hpp` joins flog and Qt's logging in both directions. Link
`cpp/qt/flog_qt.cpp`, `cpp/flog.cpp` and the C library. It needs no moc.

```cpp
#include "cpp/qt/flog_qt.hpp"

flog::log app("app");
app.set_output(flog::qt::to_qt, nullptr);   // entries go to Qt's logging
flog::qt::capture_messages(app);            // qDebug() .. qFatal() become entries

flog_print(&app, "ui", FLOG_WARNING, 0, tr("Saved %1").arg(name));
```

- **To Qt:** an entry under `app/ui` goes to the Qt logging category
  `app.ui`, so `QT_LOGGING_RULES` filters flog's entries the way it
  filters Qt's. Trace goes under `trace.app.ui` and stays off unless a
  rule names it.
- **From Qt:** a Qt message in category `qt.qpa.xcb` arrives with the
  subsystem `qt/qpa/xcb`.
- **No loops:** an entry handed to Qt is not captured back.
- **QString** is accepted by the macros, so `tr()` text can be logged
  directly.
- **`flog::qt::entry_model`** is a table model for a log view. Any thread
  may append to it.

## Python

Put `py/` on the path. The calls mirror C's:

```python
import sys
import flog

app = flog.log("app")
app.set_output(lambda e: sys.stderr.write("[%s] %s\n" % (e.subsystem, e.text)))
flog.printf(app, "net", flog.WARNING, 0, "link %s down", "eth0")
```

- **Text is formatted only if the entry will be delivered.**
- **`flog.stdlib_logging` connects flog to Python's own `logging`:**
  - `log.set_output(to_logging)` hands entries to `logging`, with one
    logger per subsystem.
  - `capture_logging(log)` turns `logging`'s records into entries.
  - Trace is `logging` level 5, below DEBUG.
- **Compiling out:**
  - `flog.disable()` empties the level mask, after which each call costs
    one test.
  - An entry written under `if __debug__:` disappears from the bytecode
    under `python -O`.

## PicoLisp

```picolisp
(load "pil/flog.l")
(setq App (flog_log "app"))
(flog_set_output App flog_output_stderr)
(flog_printf App "net" *Flog_warning 0 "link @1 down" Name)
```

prints `[app/net] Warning: link eth0 down`.

- **Placeholders are numbered** (`@1` to `@9`), so a translator can
  reorder them.
- **Nothing is evaluated unless the entry will be delivered:** not the
  text, its arguments or the subsystem. `(flog_disable)` turns every call
  off.

## Message IDs

Leave `msg_id` at `0` unless the program needs IDs. A message ID keeps a
search, an alert or a certification document working when the wording
changes, but it moves the text away from the call site. Machine-parsed
output, certified output and embedded targets want IDs.

- **Values below 8000 are `errno` values:**
  `flog_print(log, NULL, FLOG_ERROR, ENOMEM, NULL)` logs
  "Cannot allocate memory".
- **flog's own IDs** are in `flog_msg_id.h`.
- **A program's own IDs** come from tolk (`~/src/tolk`). `tolk ids`
  numbers each `flog_print`/`flog_printf` call and writes the header that
  defines them. Give it `--first 9000`: an ID below 8000 is read as an
  `errno` value, and flog's own follow from 8000.
- **For IDs of eight bits**, as a small part wants, set
  `FLOG_CONFIG_MSG_ID_FIRST` to `1`. There is then no `errno` range: flog's
  own IDs start at 1, and a program's may start at `FLOG_MSG_ID_AMOUNT`
  (`--first 32` leaves room). `config_avr.h` does this.

## Translation

**A log entry carries its source text and arguments, never translated
text.** It is translated when it is shown. In Qt, text a user may read
goes through `tr()`, log entries included. Everywhere else `tr()` comes
from tolk, whose README says how to mark text today.

## Developing flog

    make            # libflog.a and libflogpp.a
    make check      # every suite: C, C++ and Qt under sanitizers, AVR, Python, PicoLisp, the record
    make style      # the shared style gate

`make` is the way for now: fmake builds the demonstration program from
this tree, not the two libraries.

`project.md` holds the design, the plan, and what is still open.

## Copyright

Copyright (C) 2008 Nabeel Sowan <nabeel@vibes.se>
