//! The C library, called from C++

//! @file test_from_cpp.cpp
//!
//! Every C header is included by a C++ file, which logs through the C
//! library with the same macro calls a C program writes -- 0 and an errno
//! value as the message ID included -- and links. Without the headers' C
//! linkage guards the link fails; without the ID cast in the macros the
//! compile does, since C++ will not turn 0 into the enum on its own.

#include "flog.h"
#include "flog_string.h"
#include "flog_queue.h"
#include "flog_output_stdio.h"
#include "flog_output_file.h"
#include <cerrno>
#include <cstdio>

static int seen;

static int count(flog_t *, const flog_msg_t *)
{
	seen++;
	return(0);
}

int main()
{
	flog_t log;
	init_flog_t(&log);
	log.output_func=count;
	flog_printf(&log,"cpp",FLOG_INFO,0,"from C++ %d",1);
	flog_print(&log,"cpp",FLOG_ERROR,ENOMEM,nullptr);
	if(seen!=2) {
		std::fprintf(stderr,"test_from_cpp: %d delivered, expected 2\n",seen);
		return(1);
	}
	std::printf("test_from_cpp: the C library links and logs from C++\n");
	return(0);
}
