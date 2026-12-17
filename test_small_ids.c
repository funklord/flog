//! Message IDs of eight bits, in a build without the errno range

//! @file test_small_ids.c
//!
//! Built by `make check` with FLOG_CONFIG_MSG_ID_FIRST=1, the library's
//! sources with it. flog's own IDs then start at 1, a program's follow them
//! below 256, and none of them is read as an errno value.

#include "flog.h"
#include "flog_string.h"
#include <stdio.h>
#include <string.h>

_Static_assert(FLOG_MSG_MARK==1, "flog's own IDs start at 1");
_Static_assert(FLOG_MSG_ID_AMOUNT<=32, "flog's own IDs leave a program most of eight bits");

static int failed;

static void expect(flog_msg_id_t msg_id, const char *want)
{
	char got[64];
	if(flog_get_str_msg_id(got,sizeof(got),msg_id)<0 || strcmp(got,want)!=0) {
		fprintf(stderr,"test_small_ids: ID %u is \"%s\", not \"%s\"\n",(unsigned)msg_id,got,want);
		failed++;
	}
}

int main(void)
{
	expect(FLOG_MSG_NONE,"");
	expect(FLOG_MSG_MARK,"(1) Mark");
	expect(FLOG_MSG_ASSERTION_FAILED,"(2) Assertion failed");
	//! A program's own: past flog's table, so shown as its number.
	expect((flog_msg_id_t)200,"(200)");
	expect((flog_msg_id_t)255,"(255)");
	if(failed)
		return(1);
	printf("test_small_ids: ok\n");
	return(0);
}
