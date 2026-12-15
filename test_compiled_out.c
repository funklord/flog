//! Entries outside the compiled levels are gone from the program

//! @file test_compiled_out.c
//!
//! Built twice by `make check`: with FLOG_CONFIG_DISABLE, where nothing may
//! reach an output, and with FLOG_CONFIG_COMPILED=FLOG_ACCEPT_INFO, where
//! critical to info arrive and debug and trace do not. The Makefile then
//! reads the object files for what this cannot see from inside: that the
//! marker strings of the removed entries, and the call to the emitter when
//! nothing is compiled in, are absent from the code -- the switch exists to
//! profile a program against a build without its logging, so "not run" is
//! not enough.

#include "flog.h"
#include <stdio.h>

static int delivered;

static int count_output(flog_t *p, const flog_msg_t *msg)
{
	(void)p;
	(void)msg;
	delivered++;
	return(0);
}

int main(void)
{
	flog_t *log=create_flog_t("probe",FLOG_ACCEPT_TRACE);
	if(!log) {
		fprintf(stderr,"test_compiled_out: no log\n");
		return(1);
	}
	log->output_func=count_output;
	flog_print(log,"probe",FLOG_CRITICAL,0,"MARK_LEVEL_CRITICAL");
	flog_print(log,"probe",FLOG_ERROR,0,"MARK_LEVEL_ERROR");
	flog_print(log,"probe",FLOG_WARNING,0,"MARK_LEVEL_WARNING");
	flog_printf(log,"probe",FLOG_NOTE,0,"MARK_LEVEL_NOTE %d",1);
	flog_printf(log,"probe",FLOG_INFO,0,"MARK_LEVEL_INFO %d",2);
	flog_printf(log,"probe",FLOG_DEBUG,0,"MARK_LEVEL_DEBUG %d",3);
	flog_printf(log,"probe",FLOG_TRACE,0,"MARK_LEVEL_TRACE %d",4);
	//! Holds that flog.h stands alone: this file includes stdio.h and
	//! nothing else, and flog_assert calls abort(), whose header flog.h
	//! once left to its caller (review, 2026-12-15).
	flog_assert(log, delivered >= 0);
	destroy_flog_t(log);
#ifdef FLOG_CONFIG_DISABLE
	const int expected=0;
#else
	const int expected=5;
#endif
	if(delivered!=expected) {
		fprintf(stderr,"test_compiled_out: %d delivered, expected %d\n",
		        delivered,expected);
		return(1);
	}
	printf("test_compiled_out: %d delivered, as compiled\n",delivered);
	return(0);
}
