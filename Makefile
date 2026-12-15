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
HEADER = config.h flog_msg_id.h flog.h flog_string.h flog_output_stdio.h flog_output_file.h
SRC = flog_msg_id.c flog.c flog_string.c flog_output_stdio.c flog_output_file.c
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

#! Runs the assertions. `test` is the demonstration program and prints for a
#! person to read; this returns non-zero when something is wrong.
check: test_pool
	./test_pool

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
