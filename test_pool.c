//! Pool and lifetime tests for flog

//! @file test_pool.c
//!
//! test.c is a demonstration program: it exercises the API the way a consumer
//! does and its value is that it has never had to change. This asserts things
//! instead, and it exists because the fixed pool that backs create_flog_t()
//! without an allocator is hand-written index bookkeeping with failure modes
//! nothing else would notice -- a slot handed out twice, a slot never
//! reclaimed, or one past the end of the array.
//!
//! It runs in both configurations. Where they genuinely differ, it asserts
//! the difference rather than skipping: a pool has a bound and a heap does
//! not, and that IS the contract.

#include "flog.h"
#include "flog_string.h"
#include <stdio.h>
#include <string.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>

static int failures;

#define CHECK(cond)                                                    \
  do {                                                           \
    if (!(cond)) {                                         \
      fprintf(stderr, "FAIL %s:%d: %s\n",             \
             __FILE__, __LINE__, #cond);       \
      failures++;                                    \
    }                                                      \
  } while (0)


//! Every slot is handed out, and one more is refused.
//!
//! Refusal is the contract create_flog_t() already had: it returned NULL when
//! malloc failed, so a caller that handles exhaustion needs no new code path.
//! With an allocator there is no bound to reach, and asserting that is the
//! point rather than a gap -- it is what makes the two configurations
//! interchangeable to everything except a target with no heap.
static void test_the_pool_hands_out_its_slots_and_then_refuses(void)
{
	flog_t *logs[FLOG_CONFIG_MAX_LOGS];
	int i;
	for(i=0;i<FLOG_CONFIG_MAX_LOGS;i++) {
		logs[i]=create_flog_t("slot",FLOG_ACCEPT_ALL);
		CHECK(logs[i]!=NULL);
	}
	flog_t *over=create_flog_t("overflow",FLOG_ACCEPT_ALL);
#ifdef FLOG_CONFIG_ALLOCATION
	//! No bound to exhaust, so the extra one succeeds.
	CHECK(over!=NULL);
	destroy_flog_t(over);
#else
	CHECK(over==NULL);
#endif
	for(i=0;i<FLOG_CONFIG_MAX_LOGS;i++)
		destroy_flog_t(logs[i]);
}


//! A destroyed log's storage becomes available again, and the whole pool
//! does. Reclaiming one slot and reclaiming all of them are different bugs:
//! an index compared with the wrong bound loses the last slot only, which a
//! single create-destroy-create would not notice.
static void test_destroying_a_log_returns_its_slot(void)
{
	flog_t *logs[FLOG_CONFIG_MAX_LOGS];
	int i;
	for(i=0;i<FLOG_CONFIG_MAX_LOGS;i++)
		logs[i]=create_flog_t("slot",FLOG_ACCEPT_ALL);

	destroy_flog_t(logs[3]);
	logs[3]=create_flog_t("reused",FLOG_ACCEPT_ALL);
	CHECK(logs[3]!=NULL);

	for(i=0;i<FLOG_CONFIG_MAX_LOGS;i++)
		destroy_flog_t(logs[i]);

	//! All of them, not just the one: a bound that is off by one leaves the
	//! last slot permanently used and only shows up on a full second round.
	for(i=0;i<FLOG_CONFIG_MAX_LOGS;i++) {
		logs[i]=create_flog_t("again",FLOG_ACCEPT_ALL);
		CHECK(logs[i]!=NULL);
	}
	for(i=0;i<FLOG_CONFIG_MAX_LOGS;i++)
		destroy_flog_t(logs[i]);
}


//! Two live logs are distinct objects with distinct names.
//!
//! The failure this guards is a pool that hands the same slot out twice, or
//! one whose name storage is shared between slots -- both of which would let
//! every test above pass while every log in a tree reported the same name.
static void test_slots_do_not_alias(void)
{
	flog_t *a=create_flog_t("alpha",FLOG_ACCEPT_ALL);
	flog_t *b=create_flog_t("bravo",FLOG_ACCEPT_ALL);
	CHECK(a!=NULL);
	CHECK(b!=NULL);
	if(a&&b) {
		CHECK(a!=b);
		CHECK(a->name!=NULL);
		CHECK(b->name!=NULL);
		if(a->name&&b->name) {
			CHECK(strcmp(a->name,"alpha")==0);
			CHECK(strcmp(b->name,"bravo")==0);
		}
	}
	destroy_flog_t(a);
	destroy_flog_t(b);
}


//! A sublog tree is built and walked without an allocator.
//!
//! The link is a connection the sublog carries, so appending cannot fail
//! for want of memory -- and a log has one parent this way, which the old
//! array silently did not enforce and this refuses.
static void test_sublogs_link_without_allocating(void)
{
	flog_t *parent=create_flog_t("parent",FLOG_ACCEPT_ALL);
	flog_t *one=create_flog_t("one",FLOG_ACCEPT_ALL);
	flog_t *two=create_flog_t("two",FLOG_ACCEPT_ALL);
	CHECK(parent&&one&&two);
	if(parent&&one&&two) {
		CHECK(flog_append_sublog(parent,one)==0);
		CHECK(flog_append_sublog(parent,two)==0);
		//! Order is preserved, as the array did.
		CHECK(parent->first_connection==&one->sublog_link);
		CHECK(parent->first_connection->receiver==one);
		CHECK(parent->first_connection->next==&two->sublog_link);
		CHECK(two->sublog_link.next==NULL);
		//! A second parent is refused rather than truncating one of the two
		//! lists that would then share next_sibling.
		flog_t *other=create_flog_t("other",FLOG_ACCEPT_ALL);
		if(other) {
			CHECK(flog_append_sublog(other,one)!=0);
			destroy_flog_t(other);
		}
	}
	destroy_flog_t(two);
	destroy_flog_t(one);
	destroy_flog_t(parent);
}


//! Counts what reaches an output, for the level tests below.
static int delivered;
static int count_output(flog_t *p, const flog_msg_t *msg)
{
	(void)p;
	(void)msg;
	delivered++;
	return(0);
}


//! The lowest level is trace, and it is off unless asked for by name.
//!
//! The holder, 2026-12-15: call the lowest level trace everywhere, keep
//! debug and trace off in a normal build, and turn trace on only by asking
//! for it. So "accept all" must stop above it -- a log set to take
//! everything still drops a trace entry -- and only FLOG_ACCEPT_TRACE
//! takes one. The old name is kept as an alias, so a consumer written
//! against it still builds and means the same.
static void test_trace_is_off_unless_asked_for_by_name(void)
{
	CHECK(FLOG_DEEP_DEBUG==FLOG_TRACE);
	CHECK(FLOG_ACCEPT_DEEP_DEBUG==FLOG_ACCEPT_TRACE);
	CHECK(!(FLOG_ACCEPT_ALL & FLOG_TRACE));
	CHECK((FLOG_ACCEPT_ALL & FLOG_DEBUG));
	CHECK((FLOG_ACCEPT_TRACE & FLOG_TRACE));

	flog_t *all=create_flog_t("all",FLOG_ACCEPT_ALL);
	flog_t *traced=create_flog_t("traced",FLOG_ACCEPT_TRACE);
	CHECK(all&&traced);
	if(all&&traced) {
		all->output_func=count_output;
		traced->output_func=count_output;
		delivered=0;
		flog_print(all,"loop",FLOG_TRACE,0,"one iteration");
		CHECK(delivered==0);
		flog_print(all,"loop",FLOG_DEBUG,0,"a decision");
		CHECK(delivered==1);
		delivered=0;
		flog_print(traced,"loop",FLOG_TRACE,0,"one iteration");
		CHECK(delivered==1);
	}
	destroy_flog_t(all);
	destroy_flog_t(traced);

	char buf[16];
	CHECK(flog_get_str_msg_type(buf,sizeof(buf),FLOG_TRACE)>=0);
	CHECK(strcmp(buf,"Trace")==0);
}


//! Two sources feed one receiver.
//!
//! The case the sublog link could not serve: it lived in the receiver, so a
//! receiver had one parent, and two libraries could not both log into one
//! program's log. With the connection as the caller's storage, each source
//! holds its own.
static void test_two_sources_feed_one_receiver(void)
{
	flog_t *lib_a=create_flog_t("a",FLOG_ACCEPT_ALL);
	flog_t *lib_b=create_flog_t("b",FLOG_ACCEPT_ALL);
	flog_t *program=create_flog_t("program",FLOG_ACCEPT_ALL);
	flog_connection_t from_a={0},from_b={0};
	CHECK(lib_a&&lib_b&&program);
	if(lib_a&&lib_b&&program) {
		program->output_func=count_output;
		CHECK(flog_connect(lib_a,&from_a,program,FLOG_ACCEPT_ALL)==0);
		CHECK(flog_connect(lib_b,&from_b,program,FLOG_ACCEPT_ALL)==0);
		delivered=0;
		flog_print(lib_a,"x",FLOG_INFO,0,"from a");
		flog_print(lib_b,"x",FLOG_INFO,0,"from b");
		CHECK(delivered==2);
		flog_disconnect(&from_a);
		flog_disconnect(&from_b);
	}
	destroy_flog_t(lib_a);
	destroy_flog_t(lib_b);
	destroy_flog_t(program);
}


//! A connection filters on its own, before the receiver's mask.
//!
//! One log, two receivers: a file taking everything and a console taking
//! errors -- the filter belongs to the connection, so the receivers need
//! not know about each other. Two receivers, because with one the entry
//! nobody wants is already dropped before delivery (flog_is_message_used
//! asks the connections first), and a missing delivery filter would pass
//! unseen: it did, until this test was given the file.
static int to_console;
static int count_console(flog_t *p, const flog_msg_t *msg)
{
	(void)p;
	(void)msg;
	to_console++;
	return(0);
}

static void test_a_connection_filters_on_its_own(void)
{
	flog_t *src=create_flog_t("src",FLOG_ACCEPT_TRACE);
	flog_t *file=create_flog_t("file",FLOG_ACCEPT_TRACE);
	flog_t *console=create_flog_t("console",FLOG_ACCEPT_TRACE);
	flog_connection_t to_file={0},to_cons={0};
	CHECK(src&&file&&console);
	if(src&&file&&console) {
		file->output_func=count_output;
		console->output_func=count_console;
		CHECK(flog_connect(src,&to_file,file,FLOG_ACCEPT_TRACE)==0);
		CHECK(flog_connect(src,&to_cons,console,FLOG_ACCEPT_ONLY_ERROR)==0);
		delivered=0;
		to_console=0;
		flog_print(src,"x",FLOG_INFO,0,"to the file only");
		flog_print(src,"x",FLOG_ERROR,0,"to both");
		CHECK(delivered==2);
		CHECK(to_console==1);
		flog_disconnect(&to_file);
		flog_disconnect(&to_cons);
	}
	destroy_flog_t(src);
	destroy_flog_t(file);
	destroy_flog_t(console);
}


//! Disconnecting one connection leaves the others, and the storage can be
//! connected again.
//!
//! Taking the middle of a singly linked list is where an unlink goes
//! wrong: the predecessor must skip it, and the tail must still be
//! reached.
static void test_disconnect_takes_one_and_keeps_the_rest(void)
{
	flog_t *src=create_flog_t("src",FLOG_ACCEPT_ALL);
	flog_t *r1=create_flog_t("r1",FLOG_ACCEPT_ALL);
	flog_t *r2=create_flog_t("r2",FLOG_ACCEPT_ALL);
	flog_t *r3=create_flog_t("r3",FLOG_ACCEPT_ALL);
	flog_connection_t c1={0},c2={0},c3={0};
	CHECK(src&&r1&&r2&&r3);
	if(src&&r1&&r2&&r3) {
		r1->output_func=count_output;
		r2->output_func=count_output;
		r3->output_func=count_output;
		CHECK(flog_connect(src,&c1,r1,FLOG_ACCEPT_ALL)==0);
		CHECK(flog_connect(src,&c2,r2,FLOG_ACCEPT_ALL)==0);
		CHECK(flog_connect(src,&c3,r3,FLOG_ACCEPT_ALL)==0);
		delivered=0;
		flog_print(src,"x",FLOG_INFO,0,"three");
		CHECK(delivered==3);
		CHECK(flog_disconnect(&c2)==0);
		CHECK(c2.source==NULL);
		CHECK(src->first_connection==&c1 && c1.next==&c3);
		delivered=0;
		flog_print(src,"x",FLOG_INFO,0,"two");
		CHECK(delivered==2);
		//! Disconnecting twice is not an error; connecting again works.
		CHECK(flog_disconnect(&c2)==0);
		CHECK(flog_connect(src,&c2,r2,FLOG_ACCEPT_ALL)==0);
		delivered=0;
		flog_print(src,"x",FLOG_INFO,0,"three again");
		CHECK(delivered==3);
		flog_disconnect(&c1);
		flog_disconnect(&c2);
		flog_disconnect(&c3);
		CHECK(src->first_connection==NULL);
	}
	destroy_flog_t(src);
	destroy_flog_t(r1);
	destroy_flog_t(r2);
	destroy_flog_t(r3);
}


//! Connecting is refused where it would corrupt a list or loop at once.
static void test_connect_refuses_what_would_break(void)
{
	flog_t *a=create_flog_t("a",FLOG_ACCEPT_ALL);
	flog_t *b=create_flog_t("b",FLOG_ACCEPT_ALL);
	flog_connection_t c={0};
	CHECK(a&&b);
	if(a&&b) {
		CHECK(flog_connect(a,&c,a,FLOG_ACCEPT_ALL)!=0);
		CHECK(flog_connect(NULL,&c,b,FLOG_ACCEPT_ALL)!=0);
		CHECK(flog_connect(a,&c,b,FLOG_ACCEPT_ALL)==0);
		//! The same storage in a second list would make `next` mean two
		//! things.
		CHECK(flog_connect(b,&c,a,FLOG_ACCEPT_ALL)!=0);
		CHECK(b->first_connection==NULL);
		flog_disconnect(&c);
	}
	destroy_flog_t(a);
	destroy_flog_t(b);
}


//! A chain wired by constant initializers works with no call at all.
//!
//! What a microcontroller does: the chain is in place before main() runs,
//! so there is nothing to fail and nothing to allocate.
static flog_t static_console;
static flog_t static_app;
static flog_connection_t static_to_console =
        { &static_console, FLOG_ACCEPT_INFO, &static_app, NULL };
static flog_t static_console = { .accepted_msg_type = FLOG_ACCEPT_ALL,
                                 .output_func = count_output };
static flog_t static_app = { .accepted_msg_type = FLOG_ACCEPT_ALL,
                             .first_connection = &static_to_console };

static void test_a_static_chain_needs_no_call(void)
{
	delivered=0;
	flog_print(&static_app,"x",FLOG_INFO,0,"passed");
	flog_print(&static_app,"x",FLOG_DEBUG,0,"filtered by the connection");
	CHECK(delivered==1);
}


//! A cycle in a chain ends instead of overflowing the stack.
//!
//! Two logs connected to each other pass an entry round and round; the
//! depth guard stops it after FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH hops.
//! The depth travels down the recursion rather than in a global since
//! 2026-12-15 (a global was a race between threads), so this is what holds
//! the guard to still working.
static void test_a_cycle_ends(void)
{
	flog_t *a=create_flog_t(NULL,FLOG_ACCEPT_ALL);
	flog_t *b=create_flog_t(NULL,FLOG_ACCEPT_ALL);
	flog_connection_t ab={0},ba={0};
	CHECK(a&&b);
	if(a&&b) {
		b->output_func=count_output;
		CHECK(flog_connect(a,&ab,b,FLOG_ACCEPT_ALL)==0);
		CHECK(flog_connect(b,&ba,a,FLOG_ACCEPT_ALL)==0);
		delivered=0;
		flog_print(a,"x",FLOG_INFO,0,"round and round");
		CHECK(delivered>0);
		CHECK(delivered<=FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH);
		flog_disconnect(&ab);
		flog_disconnect(&ba);
	}
	destroy_flog_t(a);
	destroy_flog_t(b);
}


//! A failed assertion with a `%` in its condition aborts and says so.
//!
//! flog_assert passed the condition's text to flog_printf as the format,
//! so `strcmp(f,"%s %s %s")` read three strings that were not there and
//! crashed (review, 2026-12-15). Run in a child, since it aborts: the child
//! must end by SIGABRT, not SIGSEGV, having written the condition.
static int assert_pipe=-1;
static int write_to_pipe(flog_t *p, const flog_msg_t *msg)
{
	(void)p;
	if(msg->text)
		(void)!write(assert_pipe,msg->text,strlen(msg->text));
	return(0);
}

static void test_an_assertion_with_a_percent_aborts_cleanly(void)
{
	int fds[2];
	CHECK(pipe(fds)==0);
	pid_t child=fork();
	if(child==0) {
		close(fds[0]);
		assert_pipe=fds[1];
		flog_t log;
		init_flog_t(&log);
		log.output_func=write_to_pipe;
		const char *f="%d";
		flog_assert(&log, strcmp(f,"%s %s %s")==0);
		_exit(0);
	}
	close(fds[1]);
	char got[128]={0};
	ssize_t n=read(fds[0],got,sizeof(got)-1);
	close(fds[0]);
	int status=0;
	waitpid(child,&status,0);
	CHECK(WIFSIGNALED(status) && WTERMSIG(status)==SIGABRT);
	CHECK(n>0 && strstr(got,"%s %s %s")!=NULL);
}


//! An ID past the table of names is shown as its number.
//!
//! The names were indexed unchecked, so 9000 read past the table's end.
static void test_an_unknown_message_id_is_its_number(void)
{
	char buf[32];
	CHECK(flog_get_str_msg_id(buf,sizeof(buf),(flog_msg_id_t)9000)>=0);
	CHECK(strcmp(buf,"(9000)")==0);
	//! Below the IDs is errno's range, unless a build drops it
	//! (test_small_ids.c).
	CHECK(flog_get_str_msg_id(buf,sizeof(buf),(flog_msg_id_t)2)>=0);
	CHECK(strncmp(buf,"(2) ",4)==0 && strstr(buf,"ssertion")==NULL);
	CHECK(flog_get_str_msg_id(buf,sizeof(buf),FLOG_MSG_MARK)>=0);
	CHECK(strcmp(buf,"(8000) Mark")==0);
}


//! A connection its source's list does not hold is cleared all the same,
//! so it can be connected again.
static void test_a_stale_connection_can_be_reused(void)
{
	flog_t *a=create_flog_t("a",FLOG_ACCEPT_ALL);
	flog_t *b=create_flog_t("b",FLOG_ACCEPT_ALL);
	flog_connection_t c={0};
	CHECK(a&&b);
	if(a&&b) {
		CHECK(flog_connect(a,&c,b,FLOG_ACCEPT_ALL)==0);
		//! Unlinked behind its back, as a log reset with memset would.
		a->first_connection=NULL;
		CHECK(flog_disconnect(&c)!=0);
		CHECK(c.source==NULL);
		CHECK(flog_connect(a,&c,b,FLOG_ACCEPT_ALL)==0);
		flog_disconnect(&c);
	}
	destroy_flog_t(a);
	destroy_flog_t(b);
}


int main(void)
{
	test_the_pool_hands_out_its_slots_and_then_refuses();
	test_destroying_a_log_returns_its_slot();
	test_slots_do_not_alias();
	test_sublogs_link_without_allocating();
	test_trace_is_off_unless_asked_for_by_name();
	test_two_sources_feed_one_receiver();
	test_a_connection_filters_on_its_own();
	test_disconnect_takes_one_and_keeps_the_rest();
	test_connect_refuses_what_would_break();
	test_a_static_chain_needs_no_call();
	test_a_cycle_ends();
	test_an_assertion_with_a_percent_aborts_cleanly();
	test_an_unknown_message_id_is_its_number();
	test_a_stale_connection_can_be_reused();
	if(failures) {
		fprintf(stderr,"test_pool: %d failure(s)\n",failures);
		return(1);
	}
	printf("test_pool: all passed\n");
	return(0);
}
