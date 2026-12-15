//! Flog - The F logging library

//! @file flog.c
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)
//!
//! Useful as the main logger of a program or embedded system.
//! Requires C99 + GNU support.

#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>

#include "flog.h"


#if defined(FLOG_CONFIG_ALLOCATION) && !defined(FLOG_HAVE_ASPRINTF)

//! @brief vasprintf() for platforms without one
//!
//! Every use of asprintf() in flog is the same shape: format a short string
//! and allocate exactly enough to hold it. C99 says vsnprintf() returns the
//! length it WOULD have written when given a null buffer and a size of zero,
//! which is that operation with no extension involved -- so the fallback
//! needs nothing the language does not already promise.
//!
//! The va_list is copied before the measuring pass, because a va_list may not
//! be reused after being passed to a vprintf-family call. Measuring with the
//! caller's own list and then formatting with it again is undefined, and it
//! happens to work on x86-64 while failing on other calling conventions,
//! which is the worst way for it to be wrong.
//!
//! @param[out] **strp receives the allocated string on success
//! @param[in] *fmt printf format string
//! @param[in] ap arguments for fmt
//! @retval -1 failure, *strp untouched
int vasprintf(char **strp, const char *fmt, va_list ap)
{
	va_list measure;
	va_copy(measure,ap);
	int len=vsnprintf(NULL,0,fmt,measure);
	va_end(measure);
	if(len<0)
		return(-1);
	char *buf=malloc((size_t)len+1);
	if(buf==NULL)
		return(-1);
	int written=vsnprintf(buf,(size_t)len+1,fmt,ap);
	if(written<0) {
		free(buf);
		return(-1);
	}
	*strp=buf;
	return(written);
}

//! @brief asprintf() for platforms without one
//! @param[out] **strp receives the allocated string on success
//! @param[in] *fmt printf format string
//! @retval -1 failure, *strp untouched
int asprintf(char **strp, const char *fmt, ...)
{
	va_list ap;
	va_start(ap,fmt);
	int rc=vasprintf(strp,fmt,ap);
	va_end(ap);
	return(rc);
}

#endif //FLOG_HAVE_ASPRINTF

#if defined(FLOG_CONFIG_ALLOCATION) && !defined(FLOG_HAVE_STRDUP)

//! @brief strdup() for platforms without one
//! @param[in] *s string to copy
//! @retval NULL allocation failed
char *strdup(const char *s)
{
	size_t len=strlen(s)+1;
	char *p=malloc(len);
	if(p==NULL)
		return(NULL);
	memcpy(p,s,len);
	return(p);
}

#endif //FLOG_HAVE_STRDUP


//! initialise a flog_msg_t to defaults

//! internal use only, or when extending flog
void init_flog_msg_t(flog_msg_t *p)
{
	memset(p,0,sizeof(flog_msg_t));
#ifdef FLOG_CONFIG_TIMESTAMP
	//p->time=0;
#endif
#ifdef FLOG_CONFIG_SRC_INFO
	//p->src_file=NULL;
	//p->src_line=0;
	//p->src_func=NULL;
#endif
	//p->subsystem=NULL;
	//p->type=FLOG_NONE;
	//p->msg_id=0;
	//p->text=NULL;
}


//! create and return a flog_msg_t type

#ifdef FLOG_CONFIG_ALLOCATION
//! Present only when FLOG_CONFIG_ALLOCATION is set. Without it the
//! caller-owned pair init_flog_msg_t()/init_flog_t() is the whole story:
//! a flog_t or flog_msg_t lives wherever the caller puts it, and there is
//! nothing to destroy.
//! internal use only, or when creating flog output function
//! @retval NULL error
flog_msg_t * create_flog_msg_t(const char *subsystem,
#ifdef FLOG_CONFIG_TIMESTAMP
                               flog_timestamp_t timestamp,
#endif
#ifdef FLOG_CONFIG_SRC_INFO
                               const char *src_file,uint_fast16_t src_line,const char *src_func,
#endif
                               flog_msg_type_t type,flog_msg_id_t msg_id,const char *text)
{
	flog_msg_t *p;
	if((p=malloc(sizeof(flog_msg_t)))!=NULL) {
		init_flog_msg_t(p);
		p->type=type;
		if(subsystem && subsystem[0]) {
			if((p->subsystem=strdup(subsystem))==NULL) {
				destroy_flog_msg_t(p);
				return(NULL);
			}
		}
#ifdef FLOG_CONFIG_TIMESTAMP
		p->timestamp=timestamp;
#endif
#ifdef FLOG_CONFIG_SRC_INFO
		if(src_file && src_file[0]) {
			if((p->src_file=strdup(src_file))==NULL) {
				destroy_flog_msg_t(p);
				return(NULL);
			}
		}
		p->src_line=src_line;
		if(src_func && src_func[0]) {
			if((p->src_func=strdup(src_func))==NULL) {
				destroy_flog_msg_t(p);
				return(NULL);
			}
		}
#endif
		p->msg_id=msg_id;
		if(text!=NULL) {
			if((p->text=strdup(text))==NULL) {
				destroy_flog_msg_t(p);
				return(NULL);
			}
		}
	}
	return(p);
}


//! free a flog_msg_t

//! internal use only, or when creating flog output function
void destroy_flog_msg_t(flog_msg_t *p)
{
	if(p) {
		//This is the one site allowed to free these fields -- see flog_msg_t's
		//doc comment in flog.h. The cast is deliberate, not a workaround.
		free((void *)p->subsystem);
#ifdef FLOG_CONFIG_SRC_INFO
		free((void *)p->src_file);
		free((void *)p->src_func);
#endif
		free((void *)p->text);
		free(p);
		p=NULL;
	}
}


//! initialise a flog_t to defaults

//! mainly internal use, or when extending flog
#endif //FLOG_CONFIG_ALLOCATION

void init_flog_t(flog_t *p)
{
	memset(p,0,sizeof(flog_t));
	//p->name=NULL;
	p->accepted_msg_type=FLOG_ACCEPT_ALL;
	//p->output_func=NULL;
	//p->output_func_data=NULL;
	//p->output_error=0;
	p->output_stop_on_error=1;
	//p->error_log=NULL;
	//p->msg=NULL;
	//p->msg_amount=0;
	//p->msg_max=0;
	//p->first_connection=NULL;
	//p->sublog_link is all NULL: not connected
}


//! create and return a flog_t type

//! Storage for create_flog_t() when there is no allocator.
//!
//! A POOL RATHER THAN A SECOND API. create_flog_t() and destroy_flog_t()
//! keep their signatures and their meaning in both configurations, so a
//! consumer writes one program that builds either way. Gating them away and
//! offering init_flog_t() instead would have made every caller pick a style
//! from a compile-time option, which is no uniform logging at all.
//!
//! Exhaustion returns NULL, which is what malloc failure already did.
#ifndef FLOG_CONFIG_ALLOCATION
static flog_t flog_pool[FLOG_CONFIG_MAX_LOGS];
static char flog_pool_name[FLOG_CONFIG_MAX_LOGS][FLOG_CONFIG_NAME_MAX];
static uint_fast8_t flog_pool_used[FLOG_CONFIG_MAX_LOGS];
#endif //FLOG_CONFIG_ALLOCATION


//! @retval NULL error
flog_t * create_flog_t(const char *name, flog_msg_type_t accepted_msg_type)
{
	flog_t *p;
#ifdef FLOG_CONFIG_ALLOCATION
	if((p=malloc(sizeof(flog_t)))!=NULL) {
		init_flog_t(p);
		p->accepted_msg_type=accepted_msg_type;
		if(name && name[0]) {
			if((p->name=strdup(name))==NULL) {
				destroy_flog_t(p);
				return(NULL);
			}
		}
	}
	return(p);
#else
	uint_fast8_t i;
	for(i=0;i<FLOG_CONFIG_MAX_LOGS;i++) {
		if(!flog_pool_used[i]) {
			flog_pool_used[i]=1;
			p=&flog_pool[i];
			init_flog_t(p);
			p->accepted_msg_type=accepted_msg_type;
			if(name && name[0]) {
				//! Copied into the slot's own storage, not borrowed, so the
				//! name outlives the caller's exactly as strdup made it.
				snprintf(flog_pool_name[i],FLOG_CONFIG_NAME_MAX,"%s",name);
				p->name=flog_pool_name[i];
			}
			return(p);
		}
	}
	return(NULL);
#endif //FLOG_CONFIG_ALLOCATION
}


//! free a flog_t
void destroy_flog_t(flog_t *p)
{
	if(!p)
		return;
#ifdef FLOG_CONFIG_ALLOCATION
	free(p->name);
#ifdef FLOG_CONFIG_MSG_BUFFER
	if(p->msg) {
		uint_fast16_t i;
		for(i=0;i<p->msg_amount;i++)
			destroy_flog_msg_t(p->msg[i]);
		free(p->msg);
	}
#endif //FLOG_CONFIG_MSG_BUFFER
	//! Note that sublogs are not freed, and there is no longer an array to
	//! free either -- the list lives in the sublogs themselves.
	free(p);
#else
	//! Return the slot. Nothing is freed because nothing was allocated, and
	//! the call means the same thing to a caller either way: this log is
	//! finished with. Sublogs are not touched, as above.
	uint_fast8_t i;
	for(i=0;i<FLOG_CONFIG_MAX_LOGS;i++) {
		if(p==&flog_pool[i]) {
			flog_pool_used[i]=0;
			return;
		}
	}
#endif //FLOG_CONFIG_ALLOCATION
}


//! HOW DEEP A WALK HAS RECURSED TRAVELS DOWN THE RECURSION as `depth`, so
//! a cycle in the chain ends rather than overflowing the stack. It was a
//! global counter, `stack_depth`, which two threads logging at once both
//! moved -- ThreadSanitizer found it on the queue's first producer thread,
//! 2026-12-15 -- and a miscount stops entries being passed on, silently.
//! On the stack it is nobody else's: threads, interrupt handlers and every
//! target alike, and the core keeps no global state.
#ifdef FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH
#define FLOG_MAY_RECURSE(depth) ((depth)+1 < FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH)
#else
#define FLOG_MAY_RECURSE(depth) 1
#endif


//! add a flog_msg_t to flog_t and do all required logic (used by flog_print[f] functions)

//! internal use only, or when extending flog
//! @param[in,out] *p target log
//! @param[in] *msg message to add
//! @retval 0 success
static int add_msg_at(flog_t *p,flog_msg_t *msg,int depth)
{
	//compare if accepted message type
	if(!(msg->type & p->accepted_msg_type))
		return(0);

	//copy the input msg into a flog_msg_t struct
	flog_msg_t outmsg;
	outmsg=*msg;

	//append name to subsystem
	//! The log's name is prefixed to the message's subsystem, so a message
	//! passing up a sublog tree accumulates the path it came by.
	//!
	//! Without allocation this composes into a fixed buffer that lives for
	//! the length of this call, which is all the borrowed string needs: the
	//! output function is called below and is done with it before returning.
	//! With allocation it was asprintf, and the failure branch carried
	//! "We don't care if we can't allocate memory" -- meaning a log under
	//! memory pressure silently dropped its own name from the record. A
	//! fixed buffer cannot fail, so that case stops existing rather than
	//! being tolerated.
#ifdef FLOG_CONFIG_ALLOCATION
	char *appended_subsystem=NULL;
#define FLOG_SUBSYSTEM_RELEASE() free(appended_subsystem)
#else
	char appended_subsystem[FLOG_CONFIG_TEXT_MAX];
	appended_subsystem[0]='\0';
#define FLOG_SUBSYSTEM_RELEASE() (void)(0)
#endif
	if(p->name) {
		if(outmsg.subsystem) {
#ifdef FLOG_CONFIG_ALLOCATION
			if(asprintf(&appended_subsystem,"%s/%s",p->name,outmsg.subsystem)!=-1) {
				outmsg.subsystem = appended_subsystem;
			}
#else
			snprintf(appended_subsystem,sizeof(appended_subsystem),"%s/%s",p->name,outmsg.subsystem);
			outmsg.subsystem = appended_subsystem;
#endif
		} else {
			outmsg.subsystem=p->name;
		}
	}

	//! @todo add message to buffer
	/*
	if(p->msg_amount<p->msg_max) {
	    flog_msg_t **new_msg;
	    if((new_msg=realloc(p->msg,(p->msg_amount+1)*sizeof(flog_msg_t *)))!=NULL) {
	        p->msg=new_msg;
	        p->msg[p->msg_amount]=msg;
	        p->msg_amount++;
	    }
	}*/

	//! @todo invent a suitable error output strategy
	int e=0;

	//run output function
	if(p->output_func) {
		if(p->output_stop_on_error ? !p->output_error : 1) {
			if((e=p->output_func(p,&outmsg)))
				p->output_error=e;
		}
	}

	//pass the message on along this log's connections
	if(FLOG_MAY_RECURSE(depth))
		for(flog_connection_t *c=p->first_connection;c;c=c->next)
			if(outmsg.type & c->accept)
				e+=add_msg_at(c->receiver,&outmsg,depth+1);

	//if we allocated a string, free it
	FLOG_SUBSYSTEM_RELEASE();
#undef FLOG_SUBSYSTEM_RELEASE

	return(e);
}


int flog_add_msg(flog_t *p,flog_msg_t *msg)
{
	return(add_msg_at(p,msg,0));
}


#ifdef FLOG_CONFIG_MSG_BUFFER
//! clear all messages stored in log
void flog_clear_msg_buffer(flog_t *p)
{
	if(p && p->msg) {
		uint_fast16_t i;
		for(i=0;i<p->msg_amount;i++)
			destroy_flog_msg_t(p->msg[i]);
		free(p->msg);
		p->msg=NULL;
		p->msg_amount=0;
	}
}
#endif //FLOG_CONFIG_MSG_BUFFER


//! connect a log to a receiver

//! Entries `source` emits pass along `c` to `receiver`, filtered by
//! `accept` and then by the receiver's own mask. `c` is the caller's
//! storage and must stay alive while connected; connections are tried in
//! the order made. Any number may lead to one receiver.
//! @param[in,out] source the log that emits
//! @param[in,out] c the connection, not yet connected
//! @param[in] receiver the log that receives
//! @param[in] accept what this connection passes (FLOG_ACCEPT_TRACE for all)
//! @retval 0 success
//! @retval 1 refused: a NULL, a log connected to itself, or `c` already
//!         connected -- one connection in two lists would make `next` mean
//!         two things and cut one of them short
int flog_connect(flog_t *source,flog_connection_t *c,flog_t *receiver,flog_msg_type_t accept)
{
	if(!source || !c || !receiver)
		return(1);
	if(source==receiver) {
		flog_print(source->error_log,NULL,FLOG_ERROR,0,"cannot connect a log to itself (causes circular dependency)");
		return(1);
	}
	if(c->source)
		return(1);
	c->receiver=receiver;
	c->accept=accept;
	c->source=source;
	c->next=NULL;
	//! Appended at the tail, so receivers get entries in the order they
	//! were connected, which is what the sublog array did.
	if(!source->first_connection) {
		source->first_connection=c;
	} else {
		flog_connection_t *last=source->first_connection;
		while(last->next)
			last=last->next;
		last->next=c;
	}
	return(0);
}


//! take a connection out of its source's list

//! The connection's storage is the caller's again, and may be connected
//! anew. Disconnecting one that is not connected is not an error.
//! @param[in,out] c the connection
//! @retval 0 disconnected, or was not connected
//! @retval 1 refused: NULL, or not in the list its source names
int flog_disconnect(flog_connection_t *c)
{
	if(!c)
		return(1);
	if(!c->source)
		return(0);
	flog_connection_t **at=&c->source->first_connection;
	while(*at && *at!=c)
		at=&(*at)->next;
	//! Not in the list its source names: the connection is cleared all the
	//! same, so its storage can be connected again -- left set, every
	//! flog_connect() refused it for ever (review, 2026-12-15).
	int found = *at != NULL;
	if(found)
		*at=c->next;
	c->source=NULL;
	c->next=NULL;
	return(found ? 0 : 1);
}


//! add a sublog to a log

//! Hangs `sublog` under `p`: what `p` emits passes to `sublog`, filtered by
//! the sublog's own mask. It is flog_connect() with the connection the
//! sublog carries, so a log has one parent this way; flog_connect() with a
//! connection of the caller's own gives it any number.
//! @param[in,out] *p target log
//! @param[in] *sublog log to add
//! @retval 0 success
//! @retval 1 refused: a NULL, the log itself, or a sublog that already has
//!         a parent
int flog_append_sublog(flog_t *p,flog_t *sublog)
{
	if(!p || !sublog)
		return(1);
	if(p==sublog) {
		flog_print(p->error_log,NULL,FLOG_ERROR,0,"cannot append log to itself (causes circular dependency)");
		return(1);
	}
	return(flog_connect(p,&sublog->sublog_link,sublog,FLOG_ACCEPT_TRACE));
}


//! Is the message used in any way if put in this log?

//! This function can be used to decide whether or not to drop a message immediately
//! @param[in] *p the log receiving the message
//! @param[in] type the type from message
//! @retval 0 Message is never used
//! @retval 1 Message is used
static int is_used_at(flog_t *p,flog_msg_type_t type,int depth)
{
	if(type & p->accepted_msg_type) {
		if(p->msg_amount<p->msg_max)
			return(1);
		if(p->output_func) {
			if(p->output_stop_on_error ? !p->output_error : 1)
				return(1);
		}
		if(FLOG_MAY_RECURSE(depth))
			for(flog_connection_t *c=p->first_connection;c;c=c->next)
				if((type & c->accept) && is_used_at(c->receiver,type,depth+1))
					return(1);
	}
	return(0);
}


int flog_is_message_used(flog_t *p,flog_msg_type_t type)
{
	return(is_used_at(p,type,0));
}


//! do not call directly, use the flog_print() macro instead

//! emit an flog message
//! @param[in,out] *p log to emit message to
//! @param[in] *subsystem which part of the program is outputing this message
//! @param[in] *src_file source code file (flog_print() macro uses __FILE__ to fill this in)
//! @param[in] src_line source code line (flog_print() macro uses __LINE__ to fill this in)
//! @param[in] *src_func source code function (flog_print() macro uses __FUNCTION__ to fill this in)
//! @param[in] type use one of the FLOG_* defines
//! @param[in] msg_id optionally use errno or one of the FLOG_MSG_* defines
//! @param[in] *text message text
//! @retval 0 success
//! @retval 1 error while adding message to log
//! @retval 2 error unable to get time
//! @retval 3 did not add null message (flog is configured not to allow null messages)
//! @see flog_print()
int _flog_print(flog_t *p,const char *subsystem,
#ifdef FLOG_CONFIG_SRC_INFO
                const char *src_file,uint_fast16_t src_line,const char *src_func,
#endif
                flog_msg_type_t type,flog_msg_id_t msg_id,const char *text)
{
	if(!p)
		return(1);
	//Only add message if it will be used
	if(!flog_is_message_used(p,type))
		return(0);

	//Convert the input into a flog_msg_t struct
	flog_msg_t msg;
	init_flog_msg_t(&msg);
	msg.msg_id = msg_id;
	if(text && text[0])
		msg.text = text;
#ifndef FLOG_CONFIG_ALLOW_NULL_MESSAGES
	if(!msg.msg_id && !msg.text)
		return(3);
#endif //FLOG_CONFIG_ALLOW_NULL_MESSAGES
	if(subsystem && subsystem[0])
		msg.subsystem = subsystem;
#ifdef FLOG_CONFIG_TIMESTAMP
#ifdef FLOG_CONFIG_TIMESTAMP_USEC
	if(gettimeofday(&msg.timestamp,NULL))
		return(2);
#else //FLOG_CONFIG_TIMESTAMP_USEC
	msg.timestamp = time(NULL);
#endif //FLOG_CONFIG_TIMESTAMP_USEC
#endif //FLOG_CONFIG_TIMESTAMP
#ifdef FLOG_CONFIG_SRC_INFO
	if(src_file && src_file[0])
		msg.src_file = src_file;
	msg.src_line = src_line;
	if(src_func && src_func[0])
		msg.src_func = src_func;
#endif //FLOG_CONFIG_SRC_INFO
	msg.type = type;

	//Add message to log
	if(flog_add_msg(p,&msg)) {
		return(1);
	}
	return(0);
}


//! do not call directly, use the flog_printf() macro instead

//! emit a formatted flog message (calls _flog_print())
//! @param[in,out] *p log to emit message to
//! @param[in] *subsystem which part of the program is outputing this message
//! @param[in] *src_file source code file (flog_printf() macro uses __FILE__ to fill this in)
//! @param[in] src_line source code line (flog_printf() macro uses __LINE__ to fill this in)
//! @param[in] *src_func source code function (flog_printf() macro uses __FUNCTION__ to fill this in)
//! @param[in] type use one of the FLOG_* defines
//! @param[in] msg_id optionally use errno or one of the FLOG_MSG_* defines
//! @param[in] *textf formatted message text
//! @retval 0 success
//! @retval 1 error while adding message to log
//! @retval 2 error unable to get time
//! @retval 3 did not add null message (flog is configured not to allow null messages)
//! @see flog_printf()
int _flog_printf(flog_t *p,const char *subsystem,
#ifdef FLOG_CONFIG_SRC_INFO
                 const char *src_file,uint_fast16_t src_line,const char *src_func,
#endif
                 flog_msg_type_t type,flog_msg_id_t msg_id,const char *textf, ...)
{
	if(!p)
		return(1);
	//Only add message if it will be used
	if(!flog_is_message_used(p,type))
		return(0);

	//Parse format string
#ifdef FLOG_CONFIG_ALLOCATION
	char *text;
	va_list ap;
	va_start(ap,textf);
	int formatted=vasprintf(&text,textf,ap);
	va_end(ap);
	if(formatted==-1)
		return(1);
#define FLOG_TEXT_RELEASE() free(text)
#else
	//! Fixed buffer, truncating: see FLOG_CONFIG_TEXT_MAX. vsnprintf always
	//! terminates within the size it is given, so a truncated message is
	//! still a valid string and still gets logged -- losing the tail of one
	//! line is a far better failure than losing the line.
	char text[FLOG_CONFIG_TEXT_MAX];
	va_list ap;
	va_start(ap,textf);
	vsnprintf(text,sizeof(text),textf,ap);
	va_end(ap);
#define FLOG_TEXT_RELEASE() (void)(0)
#endif //FLOG_CONFIG_ALLOCATION

	//Convert the input into a flog_msg_t struct
	flog_msg_t msg;
	init_flog_msg_t(&msg);
	msg.msg_id = msg_id;
	int has_text;
#ifdef FLOG_CONFIG_ALLOCATION
	has_text = text && text[0];
#else
	//! An array rather than a pointer here, so testing it against NULL is
	//! both meaningless and a warning. Only its emptiness is a real question.
	has_text = text[0] != 0;
#endif
	if(has_text)
		msg.text = text;
#ifndef FLOG_CONFIG_ALLOW_NULL_MESSAGES
	if(!msg.msg_id && !msg.text) {
		FLOG_TEXT_RELEASE();
		return(3);
	}
#endif //FLOG_CONFIG_ALLOW_NULL_MESSAGES
	if(subsystem && subsystem[0])
		msg.subsystem = subsystem;
#ifdef FLOG_CONFIG_TIMESTAMP
#ifdef FLOG_CONFIG_TIMESTAMP_USEC
	if(gettimeofday(&msg.timestamp,NULL)) {
		FLOG_TEXT_RELEASE();
		return(2);
	}
#else //FLOG_CONFIG_TIMESTAMP_USEC
	msg.timestamp = time(NULL);
#endif //FLOG_CONFIG_TIMESTAMP_USEC
#endif //FLOG_CONFIG_TIMESTAMP
#ifdef FLOG_CONFIG_SRC_INFO
	if(src_file && src_file[0])
		msg.src_file = src_file;
	msg.src_line = src_line;
	if(src_func && src_func[0])
		msg.src_func = src_func;
#endif //FLOG_CONFIG_SRC_INFO
	msg.type = type;

	//Add message to log
	if(flog_add_msg(p,&msg)) {
		FLOG_TEXT_RELEASE();
		return(1);
	}
	FLOG_TEXT_RELEASE();
	return(0);
}
#undef FLOG_TEXT_RELEASE


#ifdef DEBUG
//! Test various flog features
void flog_test(flog_t *p)
{
	flog_printf(p,__func__,FLOG_NONE,0,"This is a test message with FLOG_NONE (0x%02x) as type - This message should NEVER be visible",FLOG_NONE);
	flog_printf(p,__func__,FLOG_CRIT,0,"This is a test message with FLOG_CRIT (0x%02x) as type",FLOG_CRIT);
	flog_printf(p,__func__,FLOG_ERR,0,"This is a test message with FLOG_ERR (0x%02x) as type",FLOG_ERR);
	flog_printf(p,__func__,FLOG_WARN,0,"This is a test message with FLOG_WARN (0x%02x) as type",FLOG_WARN);
	flog_printf(p,__func__,FLOG_NOTE,0,"This is a test message with FLOG_NOTE (0x%02x) as type",FLOG_NOTE);
	flog_printf(p,__func__,FLOG_INFO,0,"This is a test message with FLOG_INFO (0x%02x) as type",FLOG_INFO);
	flog_printf(p,__func__,FLOG_VINFO,0,"This is a test message with FLOG_VINFO (0x%02x) as type",FLOG_VINFO);
	flog_printf(p,__func__,FLOG_DEBUG,0,"This is a test message with FLOG_DEBUG (0x%02x) as type",FLOG_DEBUG);
	flog_printf(p,__func__,FLOG_TRACE,0,"This is a test message with FLOG_TRACE (0x%02x) as type - This message should only be visible when trace is asked for by name",FLOG_TRACE);
	flog_dprintf(p,__func__,FLOG_CRITICAL,0,"This is a test message using flog_dprintf() macro with FLOG_CRITICAL (0x%02x) as type",FLOG_CRITICAL);
}
#endif
