# flog for PicoLisp: the logging model, natively.
#
# The same model as the C library and flog for C++ and Python (holder,
# 2026-12-15): eight levels, a log that filters with its own mask,
# prefixes its name to the subsystem, runs its output and passes the entry
# on along its connections, each with a filter of its own. The calls mirror
# C's macros:
#
#    (load "pil/flog.l")
#    (setq App (flog_log "app"))
#    (flog_set_output App flog_output_stderr)
#    (flog_printf App "net" *Flog_warning 0 "link @1 down" Name)
#
# flog_printf formats with PicoLisp's own `text`, whose placeholders are
# numbered (@1 to @9), so a translator can reorder them.
#
# A log and a connection are symbols with properties. An entry is a list,
# (subsystem type msg_id text time). A library logs to the log it is given
# and connects nothing; the program wires the chain.
#
# COMPILING OUT. There is no build step, so an entry cannot vanish from the
# program as it does in C. What PicoLisp gives instead: flog_print and
# flog_printf receive their arguments unevaluated, and evaluate the level
# first. Outside *Flog_compiled, or where nothing would receive the entry,
# nothing else is evaluated -- not the text, not its arguments, not the
# subsystem -- and the call returns. What that costs is measured in
# pil/flog_test.l. (flog_disable) empties the mask.

(setq
	*Flog_critical 1
	*Flog_error 2
	*Flog_warning 4
	*Flog_note 8
	*Flog_info 16
	*Flog_verbose 32
	*Flog_debug 64
	# The lowest level: per iteration, per packet. Off unless asked for by
	# name -- *Flog_accept_all stops above it.
	*Flog_trace 128 )

(setq
	*Flog_accept_only_critical 1
	*Flog_accept_only_error 3
	*Flog_accept_error_and_warning 7
	*Flog_accept_important_notes 15
	*Flog_accept_info 31
	*Flog_accept_verbose_info 63
	*Flog_accept_debug 127
	*Flog_accept_trace 255
	# Everything but trace, as in C.
	*Flog_accept_all 127 )

# How deep a walk may go, so a cycle in the chain ends.
(setq *Flog_max_depth 16)

# The levels a call delivers at all; see COMPILING OUT above.
(setq *Flog_compiled 255)

(de flog_disable ()
	# Deliver nothing from now on: every call returns after its level.
	(setq *Flog_compiled 0) )

(de flog_level_name (Level)
	# The name of a level as a person reads it.
	(case Level
		(1 "Critical") (2 "Error") (4 "Warning") (8 "Note")
		(16 "Info") (32 "Verbose") (64 "Debug") (128 "Trace") ) )


(de flog_log (Name Accept)
	# A node of the chain.
	(let L (new)
		(put L 'name Name)
		(put L 'accept (or Accept *Flog_accept_all))
		(put L 'errors 0)
		# The output stops being called after its first error, as in C,
		# so a full disk or a closed pipe is not retried on every entry.
		(put L 'stop_on_error T)
		L ) )

(de flog_set_output (L Output)
	# Output is a function of one argument, the entry, called with each
	# entry this log accepts.
	(put L 'output Output)
	(put L 'errors 0) )

(de flog_output_live (L)
	(and
		(get L 'output)
		(not (and (get L 'stop_on_error) (gt0 (get L 'errors)))) ) )

(de flog_deliver (L Entry)
	# Filter, prefix, output, pass on: what the calls use, and what a
	# bridge uses for an entry built elsewhere.
	(flog_deliver_at L Entry 0) )

(de flog_deliver_at (L Entry Depth)
	(when (gt0 (& (cadr Entry) (get L 'accept)))
		(let Out
			(if (get L 'name)
				(cons
					(if (car Entry) (pack (get L 'name) "/" (car Entry)) (get L 'name))
					(cdr Entry) )
				Entry )
			# An output that fails is counted, not raised into the code
			# that logged: logging must not break the program.
			(when (flog_output_live L)
				(when (catch '(NIL) ((get L 'output) Out) NIL)
					(put L 'errors (inc (get L 'errors))) ) )
			# `(inc Depth)` of a number returns it plus one and changes
			# nothing, so the deeper walk is given that value.
			(let Next (inc Depth)
				(when (> *Flog_max_depth Next)
					(for C (get L 'out)
						(when (gt0 (& (cadr Out) (get C 'accept)))
							(flog_deliver_at (get C 'receiver) Out Next) ) ) ) ) ) ) )

(de flog_used (L Type)
	# Whether an entry of this type would reach anything from here.
	(flog_used_at L Type 0) )

(de flog_used_at (L Type Depth)
	(and
		(gt0 (& Type (get L 'accept)))
		(or
			(flog_output_live L)
			(let Next (inc Depth)
				(and
					(> *Flog_max_depth Next)
					(find
						'((C)
							(and
								(gt0 (& Type (get C 'accept)))
								(flog_used_at (get C 'receiver) Type Next) ) )
						(get L 'out) ) ) ) ) ) )


(de flog_connection ()
	# A connection, not yet connected.
	(new) )

(de flog_connect (C Source Receiver Accept)
	# Connect C from Source to Receiver, if not already connected and not a
	# log to itself. Connections are tried in the order made, and any
	# number may lead to one receiver. NIL if refused.
	(unless (or (get C 'source) (== Source Receiver))
		(put C 'source Source)
		(put C 'receiver Receiver)
		(put C 'accept (or Accept *Flog_accept_trace))
		(put Source 'out (conc (get Source 'out) (list C)))
		C ) )

(de flog_disconnect (C)
	(when (get C 'source)
		(put (get C 'source) 'out (filter '((X) (n== X C)) (get (get C 'source) 'out)))
		(put C 'source NIL)
		(put C 'receiver NIL) )
	C )


(de flog_now ()
	# Seconds since the epoch, UTC.
	(- (+ (* 86400 (date T)) (time T)) (* 86400 (date 1970 1 1))) )

# THE CALLER'S NAMES, NOT FLOG'S. flog_print and flog_printf evaluate
# expressions written in their caller, and PicoLisp binds dynamically, so a
# name of flog's own -- the parameter, a `let`, a lambda's argument --
# shadowed the caller's variable of that name: a caller's `Type` read as the
# level, its `X` as itself (review, 2026-12-15). Evaluating "one frame up"
# did not undo the `let`. So the names here are transient symbols, quoted,
# which belong to this file and can be no caller's.

(de flog_print "Args"
	# (flog_print Log Subsystem Type MsgId Text), as C's flog_print.
	# The arguments arrive unevaluated: the log and the level are
	# evaluated first, and nothing else unless the entry will be delivered.
	(let ("L" (eval (car "Args")) "Type" (eval (caddr "Args")))
		(when (and (gt0 (& "Type" *Flog_compiled)) "L" (flog_used "L" "Type"))
			(flog_deliver "L"
				(list
					(eval (cadr "Args"))
					"Type"
					(eval (cadddr "Args"))
					(eval (car (nth "Args" 5)))
					(flog_now) ) ) ) ) )

(de flog_printf "Args"
	# (flog_printf Log Subsystem Type MsgId Fmt Arg ...), as C's
	# flog_printf, formatting with `text`: @1 to @9 are the arguments in
	# order. Nothing is formatted, nor any argument evaluated, unless the
	# entry will be delivered.
	(let ("L" (eval (car "Args")) "Type" (eval (caddr "Args")))
		(when (and (gt0 (& "Type" *Flog_compiled)) "L" (flog_used "L" "Type"))
			(flog_deliver "L"
				(list
					(eval (cadr "Args"))
					"Type"
					(eval (cadddr "Args"))
					(apply text
						(mapcar '(("X") (eval "X")) (nth "Args" 5)) )
					(flog_now) ) ) ) ) )


(de flog_output_stderr (Entry)
	# An output writing flog's classic line to stderr: `[subsystem]
	# Level: text`, no label for info and verbose, `!` for a note, as the C
	# library renders it.
	(out 2
		(prinl
			(and (car Entry) (pack "[" (car Entry) "] "))
			(case (cadr Entry)
				((16 32) NIL)
				(8 "! ")
				(T (pack (flog_level_name (cadr Entry)) ": ")) )
			(cadddr Entry) ) ) )
