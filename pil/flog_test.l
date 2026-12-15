# Tests for flog for PicoLisp. Run from flog's root: pil pil/flog_test.l
#
# The chain's semantics as the C library has them, the unevaluated
# arguments that stand in for compiling out, and a measurement of what a
# call outside the mask costs.

(load "pil/flog.l")

(setq *Fail 0 *Ran 0)
(de is (Label Want Got)
	(inc '*Ran)
	(if (= Want Got)
		(prinl "  ok   " Label)
		(inc '*Fail)
		(prinl "  FAIL " Label)
		(prinl "         wanted: " Want)
		(prinl "         got:    " Got) ) )

# An output keeping what reached it, newest first.
(de keeper ()
	(let K (new)
		(put K 'got NIL)
		(put K 'fn (list '(E) (list 'push (list 'prop (lit K) ''got) 'E)))
		K ) )
(de kept (K) (get K 'got))


(prinl "-- the chain --")
(let (K (keeper) App (flog_log "app"))
	(flog_set_output App (get K 'fn))
	(flog_printf App "net" *Flog_warning 0 "link @1 down" "eth0")
	(is "a call is delivered" 1 (length (kept K)))
	(is "the name is prefixed to the subsystem" "app/net" (car (car (kept K))))
	(is "and the text formatted" "link eth0 down" (cadddr (car (kept K))))
	(flog_print App "loop" *Flog_trace 0 "one iteration")
	(is "trace is off unless asked for by name" 1 (length (kept K))) )

(let (K (keeper) Traced (flog_log "traced" *Flog_accept_trace))
	(flog_set_output Traced (get K 'fn))
	(flog_print Traced "loop" *Flog_trace 0 "one iteration")
	(is "and on where it is" 1 (length (kept K)))
	(is "named Trace" "Trace" (flog_level_name *Flog_trace)) )

(let
	(File (keeper) Console (keeper)
		A (flog_log "a") B (flog_log "b")
		Fl (flog_log "file" *Flog_accept_trace) Co (flog_log "console") )
	(flog_set_output Fl (get File 'fn))
	(flog_set_output Co (get Console 'fn))
	(flog_connect (flog_connection) A Fl)
	(flog_connect (flog_connection) B Fl)
	(flog_connect (flog_connection) A Co *Flog_accept_only_error)
	(flog_print A "x" *Flog_info 0 "a info")
	(flog_print B "x" *Flog_info 0 "b info")
	(flog_print A "x" *Flog_error 0 "a error")
	(is "two sources feed one receiver" 3 (length (kept File)))
	(is "a connection filters on its own" 1 (length (kept Console)))
	(is "and the path grows" "console/a/x" (car (car (kept Console)))) )

(let (K (keeper) Src (flog_log "src") Dst (flog_log "dst") C (flog_connection))
	(flog_set_output Dst (get K 'fn))
	(is "connecting works" C (flog_connect C Src Dst))
	(is "a connection in use is refused" NIL (flog_connect C Dst Src))
	(is "a log to itself is refused" NIL (flog_connect (flog_connection) Src Src))
	(flog_print Src "x" *Flog_info 0 "while connected")
	(flog_disconnect C)
	(flog_print Src "x" *Flog_info 0 "after")
	(is "disconnected, nothing more arrives" 1 (length (kept K)))
	(is "and nothing is used" NIL (flog_used Src *Flog_info)) )

(let (K (keeper) A (flog_log) B (flog_log))
	(flog_set_output B (get K 'fn))
	(flog_connect (flog_connection) A B)
	(flog_connect (flog_connection) B A)
	(flog_print A "x" *Flog_info 0 "round and round")
	(is "a cycle ends within the bound"
		T (and (gt0 (length (kept K))) (>= *Flog_max_depth (length (kept K))))) )

(let App (flog_log "app")
	(flog_set_output App '((E) (quit "disk full")))
	(flog_print App "x" *Flog_info 0 "must not break the program")
	(is "an output that fails is counted, not raised" 1 (get App 'errors)) )


(prinl "-- outside the mask nothing is evaluated --")
(let (K (keeper) App (flog_log "app" *Flog_accept_trace) Evaluated 0)
	(flog_set_output App (get K 'fn))
	(setq *Flog_compiled *Flog_accept_info)
	(flog_printf App "x" *Flog_debug 0 "@1" (prog (inc 'Evaluated) "costly"))
	(is "a level outside the mask delivers nothing" NIL (kept K))
	(is "and evaluates no argument" 0 Evaluated)
	(flog_printf App "x" *Flog_info 0 "@1" (prog (inc 'Evaluated) "costly"))
	(is "inside it, delivered and evaluated once" (1 . 1) (cons (length (kept K)) Evaluated))
	(flog_disable)
	(flog_print App "x" *Flog_critical 0 "nothing")
	(is "disabled, nothing at all" 1 (length (kept K)))
	(setq *Flog_compiled 255) )

(let (App (flog_log "app") N 20000)
	(flog_set_output App '((E)))
	(setq *Flog_compiled 0)
	(let T0 (usec)
		(do N (flog_printf App "x" *Flog_debug 0 "@1" 1))
		(setq *Flog_compiled 255)
		(let (Off (- (usec) T0) T1 (usec))
			(do N (flog_printf App "x" *Flog_debug 0 "@1" 1))
			(let On (- (usec) T1)
				(prinl "  a call outside the mask: " (/ (* 1000 Off) N)
					" ns, a delivered one: " (/ (* 1000 On) N) " ns")
				(is "outside the mask costs less than delivering" T (< Off On)) ) ) ) )


(prinl *Ran " checks, " *Fail " failed")
(bye (if (=0 *Fail) 0 1))
