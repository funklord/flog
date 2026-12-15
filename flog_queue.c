//! Flog - a queued connection, see flog_queue.h

//! @file flog_queue.c
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)

#include "flog_queue.h"
#include <string.h>


//! Ordered access to an index: release when publishing, acquire when
//! reading what the other side published. See flog_queue.h.
#if defined(__GNUC__)
#define QUEUE_LOAD(x)     __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define QUEUE_STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)
#else
#define QUEUE_LOAD(x)     (x)
#define QUEUE_STORE(x, v) ((x) = (v))
#endif


static flog_queue_index_t next_index(const flog_queue_t *q, flog_queue_index_t i)
{
	return((flog_queue_index_t)(i + 1 == q->size ? 0 : i + 1));
}


//! Copy `s` into `dst`, cut to `cap`; 1 if it was cut.
static int copy_cut(char *dst, size_t cap, const char *s)
{
	size_t n=strlen(s);
	if(n<cap) {
		memcpy(dst,s,n+1);
		return(0);
	}
	memcpy(dst,s,cap-1);
	dst[cap-1]='\0';
	return(1);
}


//! The inlet's output: runs in the producer's context, never blocks.
static int queue_put(flog_t *p, const flog_msg_t *msg)
{
	flog_queue_t *q=p->output_func_data;
	flog_queue_index_t tail=q->tail;
	flog_queue_index_t next=next_index(q,tail);
	if(next==QUEUE_LOAD(q->head)) {
		//! Full: drop and count rather than wait. A queue exists so the
		//! producer never waits on the consumer.
		QUEUE_STORE(q->dropped,(flog_queue_index_t)(q->dropped+1));
		return(0);
	}
	flog_queue_slot_t *s=&q->slots[tail];
	int cut=0;
	s->type=msg->type;
	s->msg_id=msg->msg_id;
#ifdef FLOG_CONFIG_TIMESTAMP
	s->timestamp=msg->timestamp;
#endif
#ifdef FLOG_CONFIG_SRC_INFO
	s->src_line=msg->src_line;
	s->has_src_file=msg->src_file!=NULL;
	if(msg->src_file)
		cut|=copy_cut(s->src_file,sizeof(s->src_file),msg->src_file);
	s->has_src_func=msg->src_func!=NULL;
	if(msg->src_func)
		cut|=copy_cut(s->src_func,sizeof(s->src_func),msg->src_func);
#endif
	s->has_subsystem=msg->subsystem!=NULL;
	if(msg->subsystem)
		cut|=copy_cut(s->subsystem,sizeof(s->subsystem),msg->subsystem);
	s->has_text=msg->text!=NULL;
	if(msg->text)
		cut|=copy_cut(s->text,sizeof(s->text),msg->text);
	if(cut)
		QUEUE_STORE(q->truncated,(flog_queue_index_t)(q->truncated+1));
	//! Published last, with release ordering: the consumer that sees the
	//! new tail sees the whole slot.
	QUEUE_STORE(q->tail,next);
	return(0);
}


//! set up a queue

//! @param[out] q the queue, the caller's storage
//! @param[in] slots the caller's array of `size` slots
//! @param[in] size number of slots, at least 2; the queue holds size - 1
//! @param[in] outlet the log drained entries are emitted into
//! @retval 0 success
//! @retval 1 refused: a NULL, or fewer than two slots
int flog_queue_init(flog_queue_t *q, flog_queue_slot_t *slots,
                    flog_queue_index_t size, flog_t *outlet)
{
	if(!q || !slots || !outlet || size<2)
		return(1);
	memset(q,0,sizeof(*q));
	init_flog_t(&q->inlet);
	q->inlet.accepted_msg_type=FLOG_ACCEPT_TRACE;
	q->inlet.output_func=queue_put;
	q->inlet.output_func_data=q;
	q->outlet=outlet;
	q->slots=slots;
	q->size=size;
	return(0);
}


//! deliver what is queued, in the consumer's context

//! Each queued entry is emitted into the outlet, in the order queued, and
//! continues along the outlet's connections. Then what was dropped or cut
//! since the last drain is reported there, as a warning: a log that lost
//! entries says so in the log.
//! @param[in,out] q the queue
//! @return the number of entries delivered
flog_queue_index_t flog_queue_drain(flog_queue_t *q)
{
	flog_queue_index_t n=0;
	if(!q)
		return(0);
	flog_queue_index_t head=q->head;
	for(;;) {
		flog_queue_index_t tail=QUEUE_LOAD(q->tail);
		if(head==tail)
			break;
		flog_queue_slot_t *s=&q->slots[head];
		flog_msg_t msg;
		init_flog_msg_t(&msg);
		msg.type=s->type;
		msg.msg_id=s->msg_id;
#ifdef FLOG_CONFIG_TIMESTAMP
		msg.timestamp=s->timestamp;
#endif
#ifdef FLOG_CONFIG_SRC_INFO
		msg.src_file=s->has_src_file ? s->src_file : NULL;
		msg.src_line=s->src_line;
		msg.src_func=s->has_src_func ? s->src_func : NULL;
#endif
		msg.subsystem=s->has_subsystem ? s->subsystem : NULL;
		msg.text=s->has_text ? s->text : NULL;
		flog_add_msg(q->outlet,&msg);
		head=next_index(q,head);
		//! Released only after the slot is read: the producer that sees
		//! the slot free may overwrite it.
		QUEUE_STORE(q->head,head);
		n++;
	}
	flog_queue_index_t dropped=QUEUE_LOAD(q->dropped);
	flog_queue_index_t truncated=QUEUE_LOAD(q->truncated);
	//! Differences of counters that wrap: right while fewer than the
	//! index's range are lost between two drains.
	flog_queue_index_t lost=(flog_queue_index_t)(dropped-q->dropped_reported);
	flog_queue_index_t cut=(flog_queue_index_t)(truncated-q->truncated_reported);
	q->dropped_reported=dropped;
	q->truncated_reported=truncated;
	if(lost)
		flog_printf(q->outlet,"flog/queue",FLOG_WARNING,0,
		            "%lu entries dropped: the queue of %lu was full",
		            (unsigned long)lost,(unsigned long)(q->size-1));
	if(cut)
		flog_printf(q->outlet,"flog/queue",FLOG_WARNING,0,
		            "%lu entries cut to the queue's %u-byte text and %u-byte subsystem",
		            (unsigned long)cut,(unsigned)FLOG_CONFIG_QUEUE_TEXT_MAX,
		            (unsigned)FLOG_CONFIG_QUEUE_SUBSYSTEM_MAX);
	return(n);
}
