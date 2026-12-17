##Config
CC       = gcc
CXX      = g++
CFLAGS   = -W -Wall -Os
CXXFLAGS = -W -Wall -Os -std=c++17
LDFLAGS  = -W -Wall -Os
ifdef DEBUG
CFLAGS  += -g -DDEBUG
LDFLAGS += -g -DDEBUG
endif
ifdef PROFILE
CFLAGS  += -pg
LDFLAGS += -pg
endif
LIB      = libflog.a
LIBPP    = libflogpp.a
DOXYGEN  = doxygen
VALGRIND = valgrind -v --leak-check=full

##Files
HEADER = config.h flog_msg_id.h flog.h flog_string.h flog_output_stdio.h flog_output_file.h flog_queue.h
SRC = flog_msg_id.c flog.c flog_string.c flog_output_stdio.c flog_output_file.c flog_queue.c
OBJ = $(SRC:.c=.o)
#! flog for C++ (cpp/flog.hpp): the core, freestanding, and the bridges to
#! and from the C library, which need it linked.
HEADERPP = cpp/flog.hpp cpp/bridge.hpp
SRCPP = cpp/flog.cpp cpp/bridge.cpp
OBJPP = $(SRCPP:.cpp=.o)
#! flog for Qt (cpp/qt/flog_qt.hpp), built where pkg-config finds Qt 6
#! and skipped, saying so, where it does not.
QT_CFLAGS := $(shell pkg-config --cflags Qt6Core 2>/dev/null)
QT_LIBS   := $(shell pkg-config --libs Qt6Core 2>/dev/null)
HEADERQT = cpp/qt/flog_qt.hpp
SRCQT = cpp/qt/flog_qt.cpp

##Rules
.PHONY : all lib clean distclean valgrind_test check check-avr check-qt check-py check-pil check-readme check-record style style-tool style-source style-docs hooks

all: lib libpp

lib: $(LIB)

libpp: $(LIBPP)

%.o: %.c $(HEADER)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB): $(OBJ) $(HEADER)
	$(AR) r $(LIB) $(OBJ)

cpp/%.o: cpp/%.cpp $(HEADERPP) $(HEADER)
	$(CXX) $(CXXFLAGS) -I. -c $< -o $@

$(LIBPP): $(OBJPP)
	$(AR) r $(LIBPP) $(OBJPP)

test: $(LIB) $(HEADER) test.o
	$(CC) $(LDFLAGS) test.o $(LIB) -o $@

test_pool: $(LIB) $(HEADER) test_pool.o
	$(CC) $(LDFLAGS) test_pool.o $(LIB) -o $@

#! The queue's tests run a producer thread against a consumer.
test_queue: $(LIB) $(HEADER) test_queue.o
	$(CC) $(LDFLAGS) test_queue.o $(LIB) -lpthread -o $@

#! Message IDs from 1, with no errno range, so they fit in eight bits. Built
#! from the sources: the library's objects have the range.
test_small_ids: test_small_ids.c $(SRC) $(HEADER)
	$(CC) $(CFLAGS) -DFLOG_CONFIG_MSG_ID_FIRST=1 test_small_ids.c $(SRC) -o $@

#! The C library from C++: every header included, linked.
test_from_cpp: $(LIB) $(HEADER) test_from_cpp.cpp
	$(CXX) $(CXXFLAGS) -I. test_from_cpp.cpp $(LIB) -o $@

#! flog for C++, built from its sources under AddressSanitizer and
#! UndefinedBehaviorSanitizer: its lifetime guarantee is that no connection
#! is left pointing at a destroyed log, and a sanitizer is what sees one
#! used.
SANITIZE = -fsanitize=address,undefined -fno-omit-frame-pointer -g
cpp/test_cpp: $(LIB) $(HEADER) $(HEADERPP) $(SRCPP) cpp/test_cpp.cpp
	$(CXX) $(CXXFLAGS) $(SANITIZE) -I. $(SRCPP) cpp/test_cpp.cpp $(LIB) -o $@

#! flog for Qt, under the same sanitizers, headless on a QCoreApplication.
cpp/qt/test_qt: $(LIB) $(HEADER) $(HEADERPP) $(HEADERQT) $(SRCPP) $(SRCQT) cpp/qt/test_qt.cpp
	$(CXX) $(CXXFLAGS) -fPIC $(SANITIZE) $(QT_CFLAGS) -I. $(SRCPP) $(SRCQT) cpp/qt/test_qt.cpp $(LIB) $(QT_LIBS) -o $@

#! The standard record (record/entry_record.situ): its committed byte
#! contract must be current, and its golden vectors -- fuzznet's version 1
#! converted, and one per field version 2 adds -- must decode through the
#! code situ generates. Skipped where situc is not installed; generated
#! files go to record-check/, overwritten on each run.
SITUC     ?= situc
SITU_RT    = $(shell $(SITUC) --print-std-dir 2>/dev/null)/runtime/c
check-record:
	@if ! command -v $(SITUC) >/dev/null 2>&1; then \
		echo "check-record: $(SITUC) not installed, the record's checks skipped"; exit 0; \
	fi; \
	set -e; \
	cd record && $(SITUC) wire --check entry_record.situ && cd ..; \
	mkdir -p record-check; \
	$(SITUC) build --target c --prefix flog_entry_record --out record-check record/entry_record.situ >/dev/null; \
	$(SITUC) gen-tests --target c --prefix flog_entry_record --out record-check \
		record/entry_record.situ record/entry_record.vectors >/dev/null; \
	$(CC) -std=c99 -W -Wall -Irecord-check -I$(SITU_RT) record-check/entry_record_vectors.c \
		record-check/entry_record.c $(SITU_RT)/situ.c -o record-check/vectors; \
	./record-check/vectors | tail -1

#! flog for PicoLisp, from pil/, skipped where pil is not installed.
check-pil:
	@if command -v pil >/dev/null 2>&1; then timeout 60 pil pil/flog_test.l; \
	else echo "check-pil: pil not installed, flog for PicoLisp skipped"; fi

#! flog for Python, from py/, with the bridge to the logging module.
check-py:
	cd py && python3 -m unittest -q test_flog

#! The README's C, C++ and Python programs, built and run as printed.
check-readme:
	timeout 120 python3 test_readme.py -q

ifeq ($(QT_LIBS),)
check-qt:
	@echo "check-qt: Qt 6 not found by pkg-config, flog for Qt skipped"
else
check-qt: cpp/qt/test_qt
	QT_LOGGING_RULES= ./cpp/qt/test_qt
endif

#! The compile-out switch, built both ways from one probe. The binaries
#! check what reached an output; the objects are read for what must not be
#! in the code at all -- a removed entry's string, and with nothing compiled
#! in, the call to the emitter. A check that read nothing would pass, so the
#! second build also asserts that the strings it keeps ARE there.
test_compiled_out_none.o: test_compiled_out.c $(HEADER)
	$(CC) $(CFLAGS) -DFLOG_CONFIG_DISABLE -c $< -o $@

test_compiled_out_info.o: test_compiled_out.c $(HEADER)
	$(CC) $(CFLAGS) -DFLOG_CONFIG_COMPILED=FLOG_ACCEPT_INFO -c $< -o $@

test_compiled_out_none: test_compiled_out_none.o $(LIB)
	$(CC) $(LDFLAGS) $< $(LIB) -o $@

test_compiled_out_info: test_compiled_out_info.o $(LIB)
	$(CC) $(LDFLAGS) $< $(LIB) -o $@

#! Runs the assertions. `test` is the demonstration program and prints for a
#! person to read; this returns non-zero when something is wrong.
check: test_pool test_queue test_small_ids test_from_cpp cpp/test_cpp test_compiled_out_none test_compiled_out_info check-avr check-qt check-py check-pil check-readme check-record
	./test_pool
	./test_small_ids
	./test_from_cpp
	./cpp/test_cpp
	timeout 120 ./test_queue
	./test_compiled_out_none
	./test_compiled_out_info
	@n=$$(strings test_compiled_out_none.o | grep -c MARK_LEVEL_); \
	if [ "$$n" -ne 0 ]; then echo "check: $$n entry string(s) left with FLOG_CONFIG_DISABLE" >&2; exit 1; fi; \
	if nm test_compiled_out_none.o | grep -q '_flog_print'; then echo "check: an emit call left with FLOG_CONFIG_DISABLE" >&2; exit 1; fi; \
	got=$$(strings test_compiled_out_info.o | grep -o 'MARK_LEVEL_[A-Z]*' | sort | tr '\n' ' '); \
	want='MARK_LEVEL_CRITICAL MARK_LEVEL_ERROR MARK_LEVEL_INFO MARK_LEVEL_NOTE MARK_LEVEL_WARNING '; \
	if [ "$$got" != "$$want" ]; then echo "check: compiled to info, found: $$got" >&2; exit 1; fi; \
	echo "check: compiled-out entries are absent from the objects"

#! Constrained targets are first-class: the library, and flog for C++, are
#! compiled for an ATmega328P (2 KB of RAM) with config_avr.h, and must neither fail nor
#! need an allocator -- without FLOG_CONFIG_ALLOCATION nothing may call
#! malloc. Skipped, saying so, where avr-gcc is not installed. Objects go to
#! avr-check/, overwritten on each run.
AVR_CC  = avr-gcc
AVR_CXX = avr-g++
AVR_MCU = atmega328p
AVR_SRC = flog_msg_id.c flog.c flog_string.c flog_queue.c
check-avr:
	@if ! command -v $(AVR_CC) >/dev/null 2>&1; then \
		echo "check-avr: $(AVR_CC) not installed, skipped"; exit 0; \
	fi; \
	mkdir -p avr-check; \
	for f in $(AVR_SRC); do \
		$(AVR_CC) -mmcu=$(AVR_MCU) -Os -std=gnu99 -W -Wall -Werror \
			-DFLOG_CONFIG_FILE='"config_avr.h"' -c $$f -o avr-check/$${f%.c}.o || exit 1; \
	done; \
	if command -v $(AVR_CXX) >/dev/null 2>&1; then \
		$(AVR_CXX) -mmcu=$(AVR_MCU) -Os -std=c++17 -fno-exceptions -fno-rtti -W -Wall -Werror \
			-DFLOG_CONFIG_FILE='"config_avr.h"' -I. -c cpp/flog.cpp -o avr-check/flogpp.o || exit 1; \
		if avr-nm -u avr-check/flogpp.o | grep -qE ' (_Znw|_Zdl|_Zna|_Zda|__cxa_)'; then \
			echo "check-avr: flog for C++ needs the C++ runtime or the heap" >&2; exit 1; fi; \
	else echo "check-avr: $(AVR_CXX) not installed, flog for C++ skipped"; fi; \
	if avr-nm -u avr-check/*.o | grep -qE ' (malloc|free|realloc|calloc)$$'; then \
		echo "check-avr: an allocator is called without FLOG_CONFIG_ALLOCATION" >&2; exit 1; fi; \
	echo "check-avr: builds for $(AVR_MCU), no allocator: $$(avr-size -t avr-check/*.o | tail -1 | awk '{print $$1" bytes of flash, "$$3" of RAM"}')"

doxygen: Doxyfile $(SRC) $(HEADER)
	$(DOXYGEN)

valgrind_test: test
	$(VALGRIND) ./$<

clean:
	$(RM) $(OBJ) $(LIB) test.o test test_pool.o test_pool

distclean: clean
	$(RM) -r doxygen
	$(RM) *.log

#! The shared gate's own suite first: a checker that has stopped inspecting
#! anything passes exactly as loudly as one that works.
style: style-tool style-source style-docs

style-tool:
	python3 tool/test_style_gate.py

style-source:
	python3 tool/style_gate.py check

style-docs:
	python3 tool/style_gate.py docs

#! Ask git where the hooks live: in a linked worktree or a submodule
#! checkout .git is a file, and .git/hooks/ does not exist.
hooks:
	@if ! command -v git >/dev/null 2>&1; then \
		echo "hooks: git is not installed, so there is nowhere to install to." >&2; \
		exit 1; \
	fi; \
	dir=$$(git rev-parse --git-common-dir 2>/dev/null); \
	if [ -z "$$dir" ]; then \
		echo "hooks: not a git repository, so there is nowhere to install to." >&2; \
		exit 1; \
	fi; \
	set -e; \
	mkdir -p "$$dir/hooks"; \
	for h in tool/hooks/*; do \
		install -m 0755 "$$h" "$$dir/hooks/$$(basename $$h)"; \
		echo "hooks: $$(basename $$h) installed from tool/hooks/ into $$dir/hooks/"; \
	done
