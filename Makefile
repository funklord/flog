##Config
CC       = gcc
CFLAGS   = -W -Wall -Os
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
DOXYGEN  = doxygen
VALGRIND = valgrind -v --leak-check=full

##Files
HEADER = config.h flog_msg_id.h flog.h flog_string.h flog_output_stdio.h flog_output_file.h flog_queue.h
SRC = flog_msg_id.c flog.c flog_string.c flog_output_stdio.c flog_output_file.c flog_queue.c
OBJ = $(SRC:.c=.o)

##Rules
.PHONY : all lib clean distclean valgrind_test check style style-tool style-source style-docs hooks

all: lib

lib: $(LIB)

%.o: %.c $(HEADER)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB): $(OBJ) $(HEADER)
	$(AR) r $(LIB) $(OBJ)

test: $(LIB) $(HEADER) test.o
	$(CC) $(LDFLAGS) test.o $(LIB) -o $@

test_pool: $(LIB) $(HEADER) test_pool.o
	$(CC) $(LDFLAGS) test_pool.o $(LIB) -o $@

#! The queue's tests run a producer thread against a consumer.
test_queue: $(LIB) $(HEADER) test_queue.o
	$(CC) $(LDFLAGS) test_queue.o $(LIB) -lpthread -o $@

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
check: test_pool test_queue test_compiled_out_none test_compiled_out_info
	./test_pool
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
