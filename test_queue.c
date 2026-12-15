//! Queued connection tests for flog

//! @file test_queue.c
//!
//! Single-threaded first: order, content, a full queue dropping and the
//! next drain saying so, text cut and counted. Then a producer thread
//! against a consumer, which is what the queue is for: every entry that
//! arrives must be whole -- its number and its text agree -- and in order,
//! and delivered plus dropped must be what was sent. A torn slot or a lost
//! publication shows up there and nowhere else.
//!
//! It terminates: the producer sends a fixed count, and the consumer stops
//! once the producer is done and the queue is empty. `make check` runs it
//! under a timeout besides.

#include "flog.h"
#include "flog_queue.h"
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures;

#define CHECK(cond)                                                    \
	do {                                                           \
		if (!(cond)) {                                         \
			fprintf(stderr, "FAIL %s:%d: %s\n",            \
			        __FILE__, __LINE__, #cond);            \
			failures++;                                    \
		}                                                      \
	} while (0)


//! What reached the outlet, in order.
static unsigned long seen;
static unsigned long next_expected;
static unsigned long out_of_order;
static unsigned long torn;
static unsigned long warnings;
static char last_text[FLOG_CONFIG_QUEUE_TEXT_MAX];
static char last_subsystem[FLOG_CONFIG_QUEUE_SUBSYSTEM_MAX];

//! Entries are "n=<number> check=<number>"; a slot torn between two writes
//! has the two disagree.
static int collect(flog_t *p, const flog_msg_t *msg)
{
	(void)p;
	if(msg->type==FLOG_WARNING) {
		warnings++;
		return(0);
	}
	seen++;
	snprintf(last_text,sizeof(last_text),"%s",msg->text ? msg->text : "");
	snprintf(last_subsystem,sizeof(last_subsystem),"%s",msg->subsystem ? msg->subsystem : "");
	unsigned long n,c;
	if(msg->text && sscanf(msg->text,"n=%lu check=%lu",&n,&c)==2) {
		if(n!=c)
			torn++;
		if(n<next_expected)
			out_of_order++;
		next_expected=n+1;
	}
	return(0);
}

static void reset(void)
{
	seen=next_expected=out_of_order=torn=warnings=0;
	last_text[0]=last_subsystem[0]='\0';
}


//! Entries arrive in order, whole, and the full queue drops and reports.
static void test_order_drop_and_report(void)
{
	flog_t out;
	init_flog_t(&out);
	out.accepted_msg_type=FLOG_ACCEPT_TRACE;
	out.output_func=collect;
	flog_queue_slot_t slots[4];
	flog_queue_t q;
	CHECK(flog_queue_init(&q,slots,4,&out)==0);
	flog_t src;
	init_flog_t(&src);
	src.accepted_msg_type=FLOG_ACCEPT_TRACE;
	flog_connection_t c={0};
	CHECK(flog_connect(&src,&c,&q.inlet,FLOG_ACCEPT_TRACE)==0);

	reset();
	for(unsigned long i=0;i<5;i++)
		flog_printf(&src,"net",FLOG_INFO,0,"n=%lu check=%lu",i,i);
	//! Nothing is delivered until the consumer drains.
	CHECK(seen==0);
	CHECK(flog_queue_drain(&q)==3);
	CHECK(seen==3);
	CHECK(out_of_order==0 && torn==0);
	CHECK(strcmp(last_subsystem,"net")==0);
	//! Four slots hold three; the other two were dropped and said so.
	CHECK(warnings==1);
	//! Said once: a second drain has nothing new to report.
	CHECK(flog_queue_drain(&q)==0);
	CHECK(warnings==1);
	flog_disconnect(&c);
}


//! Text longer than a slot is cut, and the cut counted.
static void test_long_text_is_cut_and_counted(void)
{
	flog_t out;
	init_flog_t(&out);
	out.accepted_msg_type=FLOG_ACCEPT_TRACE;
	out.output_func=collect;
	flog_queue_slot_t slots[2];
	flog_queue_t q;
	CHECK(flog_queue_init(&q,slots,2,&out)==0);
	char longer[FLOG_CONFIG_QUEUE_TEXT_MAX*2];
	memset(longer,'x',sizeof(longer)-1);
	longer[sizeof(longer)-1]='\0';
	reset();
	flog_print(&q.inlet,NULL,FLOG_INFO,0,longer);
	CHECK(flog_queue_drain(&q)==1);
	CHECK(strlen(last_text)==FLOG_CONFIG_QUEUE_TEXT_MAX-1);
	CHECK(warnings==1);
}


//! Fewer than two slots cannot tell empty from full, and are refused.
static void test_init_refuses_too_few_slots(void)
{
	flog_t out;
	init_flog_t(&out);
	flog_queue_slot_t slots[1];
	flog_queue_t q;
	CHECK(flog_queue_init(&q,slots,1,&out)!=0);
	CHECK(flog_queue_init(&q,NULL,4,&out)!=0);
}


//! A producer thread against this one.
#define SENT 200000UL
static flog_queue_t shared;
static volatile int producer_done;

static void *produce(void *arg)
{
	(void)arg;
	for(unsigned long i=0;i<SENT;i++)
		flog_printf(&shared.inlet,"load",FLOG_INFO,0,"n=%lu check=%lu",i,i);
	__atomic_store_n(&producer_done,1,__ATOMIC_RELEASE);
	return(NULL);
}

static unsigned long dropped_total(void)
{
	return((unsigned long)shared.dropped);
}

static void test_a_producer_thread_against_a_consumer(void)
{
	flog_t out;
	init_flog_t(&out);
	out.accepted_msg_type=FLOG_ACCEPT_TRACE;
	out.output_func=collect;
	static flog_queue_slot_t slots[64];
	CHECK(flog_queue_init(&shared,slots,64,&out)==0);
	reset();
	producer_done=0;
	pthread_t t;
	CHECK(pthread_create(&t,NULL,produce,NULL)==0);
	for(;;) {
		int done=__atomic_load_n(&producer_done,__ATOMIC_ACQUIRE);
		flog_queue_drain(&shared);
		if(done && shared.head==__atomic_load_n(&shared.tail,__ATOMIC_ACQUIRE))
			break;
	}
	pthread_join(t,NULL);
	flog_queue_drain(&shared);
	CHECK(torn==0);
	CHECK(out_of_order==0);
	//! Every entry is accounted for. The dropped counter wraps at the
	//! index's width, so this holds while fewer than that many are lost,
	//! which a 32-bit index on a host guarantees here.
	CHECK(seen+dropped_total()==SENT);
	printf("test_queue: %lu delivered and %lu dropped of %lu, none torn\n",
	       seen,dropped_total(),SENT);
}


//! A queued entry's source file and function are copied, not borrowed.
//!
//! The slot kept the pointers, safe only for string literals; an entry
//! built another way pointed into storage gone by the drain (review,
//! 2026-12-15). Here the strings are overwritten before the drain.
static char last_func[FLOG_CONFIG_QUEUE_SOURCE_MAX];
static int collect_source(flog_t *p, const flog_msg_t *msg)
{
	(void)p;
#ifdef FLOG_CONFIG_SRC_INFO
	snprintf(last_func,sizeof(last_func),"%s",msg->src_func ? msg->src_func : "");
#else
	(void)msg;
#endif
	return(0);
}

static void test_source_strings_are_copied(void)
{
#ifdef FLOG_CONFIG_SRC_INFO
	flog_t out;
	init_flog_t(&out);
	out.accepted_msg_type=FLOG_ACCEPT_TRACE;
	out.output_func=collect_source;
	flog_queue_slot_t slots[2];
	flog_queue_t q;
	CHECK(flog_queue_init(&q,slots,2,&out)==0);
	char file[16], func[16];
	snprintf(file,sizeof(file),"built.c");
	snprintf(func,sizeof(func),"builder");
	flog_msg_t msg;
	init_flog_msg_t(&msg);
	msg.type=FLOG_INFO;
	msg.text="built by hand";
	msg.src_file=file;
	msg.src_func=func;
	flog_add_msg(&q.inlet,&msg);
	memset(func,'Z',sizeof(func)-1);
	CHECK(flog_queue_drain(&q)==1);
	CHECK(strcmp(last_func,"builder")==0);
#endif
}


int main(void)
{
	test_order_drop_and_report();
	test_long_text_is_cut_and_counted();
	test_init_refuses_too_few_slots();
	test_source_strings_are_copied();
	test_a_producer_thread_against_a_consumer();
	if(failures) {
		fprintf(stderr,"test_queue: %d failure(s)\n",failures);
		return(1);
	}
	printf("test_queue: all passed\n");
	return(0);
}
