//! Flog for C++, see flog.hpp

//! @file flog.cpp
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)

#include "flog.hpp"
#include <stdio.h>

namespace flog {

//! The depth of a walk travels down the recursion, as in the C library, so
//! a cycle ends and nothing is shared between threads.
static bool may_recurse(int depth)
{
#ifdef FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH
	return(depth + 1 < FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH);
#else
	(void)depth;
	return(true);
#endif
}


log::log(const char *name, flog_msg_type_t accept) noexcept
    : accept_(accept)
{
	name_[0] = '\0';
	if(name)
		snprintf(name_, sizeof(name_), "%s", name);
}


log::~log()
{
	while(first_out_)
		first_out_->disconnect();
	while(first_in_)
		first_in_->disconnect();
}


void log::set_output(output_function output, void *data) noexcept
{
	output_ = output;
	output_data_ = data;
	output_errors_ = 0;
}


void log::deliver(const flog_msg_t &entry) noexcept
{
	deliver_at(entry, 0);
}


void log::deliver_at(const flog_msg_t &entry, int depth) noexcept
{
	if(!(entry.type & accept_))
		return;
	//! The name is prefixed to the subsystem in a buffer living for this
	//! call, which is as long as the output and the receivers need it.
	flog_msg_t out = entry;
	char path[FLOG_CONFIG_TEXT_MAX];
	if(name_[0]) {
		//! An empty subsystem is none, as in C: "app" and not "app/".
		if(entry.subsystem && entry.subsystem[0]) {
			snprintf(path, sizeof(path), "%s/%s", name_, entry.subsystem);
			out.subsystem = path;
		} else {
			out.subsystem = name_;
		}
	}
	if(output_live() && output_(output_data_, out))
		output_errors_++;
	if(may_recurse(depth))
		for(connection *c = first_out_; c; c = c->next_out_)
			if(out.type & c->accept_)
				c->receiver_->deliver_at(out, depth + 1);
}


bool log::used(flog_msg_type_t type) const noexcept
{
	return(used_at(type, 0));
}


bool log::used_at(flog_msg_type_t type, int depth) const noexcept
{
	if(!(type & accept_))
		return(false);
	if(output_live())
		return(true);
	if(may_recurse(depth))
		for(const connection *c = first_out_; c; c = c->next_out_)
			if((type & c->accept_) && c->receiver_->used_at(type, depth + 1))
				return(true);
	return(false);
}


connection::connection(log &source, log &receiver, flog_msg_type_t accept) noexcept
{
	connect(source, receiver, accept);
}


bool connection::connect(log &source, log &receiver, flog_msg_type_t accept) noexcept
{
	if(source_ || &source == &receiver)
		return(false);
	source_ = &source;
	receiver_ = &receiver;
	accept_ = accept;
	//! At the tail of the source's list, so receivers are tried in the
	//! order connected, as in C; at the head of the receiver's, where order
	//! does not matter.
	next_out_ = nullptr;
	connection **at = &source.first_out_;
	while(*at)
		at = &(*at)->next_out_;
	*at = this;
	next_in_ = receiver.first_in_;
	receiver.first_in_ = this;
	return(true);
}


void connection::disconnect() noexcept
{
	if(!source_)
		return;
	for(connection **at = &source_->first_out_; *at; at = &(*at)->next_out_)
		if(*at == this) {
			*at = next_out_;
			break;
		}
	for(connection **at = &receiver_->first_in_; *at; at = &(*at)->next_in_)
		if(*at == this) {
			*at = next_in_;
			break;
		}
	source_ = receiver_ = nullptr;
	next_out_ = next_in_ = nullptr;
}

} // namespace flog


//! Build an entry as the C library does, and emit it.
static void fill_and_deliver(flog::log *p, flog_msg_t &msg)
{
#ifdef FLOG_CONFIG_TIMESTAMP
#ifdef FLOG_CONFIG_TIMESTAMP_USEC
	gettimeofday(&msg.timestamp, nullptr);
#else
	msg.timestamp = time(nullptr);
#endif
#endif
	p->deliver(msg);
}


#ifdef FLOG_CONFIG_SRC_INFO
int _flog_print(flog::log *p, const char *subsystem, const char *src_file,
                uint_fast16_t src_line, const char *src_func,
                flog_msg_type_t type, flog_msg_id_t msg_id, const char *text)
#else
int _flog_print(flog::log *p, const char *subsystem, flog_msg_type_t type,
                flog_msg_id_t msg_id, const char *text)
#endif
{
	if(!p || !p->used(type))
		return(0);
	flog_msg_t msg = {};
	msg.subsystem = subsystem && subsystem[0] ? subsystem : nullptr;
#ifdef FLOG_CONFIG_SRC_INFO
	msg.src_file = src_file;
	msg.src_line = src_line;
	msg.src_func = src_func;
#endif
	msg.type = type;
	msg.msg_id = msg_id;
	msg.text = text;
	fill_and_deliver(p, msg);
	return(0);
}


#ifdef FLOG_CONFIG_SRC_INFO
int _flog_printf(flog::log *p, const char *subsystem, const char *src_file,
                 uint_fast16_t src_line, const char *src_func,
                 flog_msg_type_t type, flog_msg_id_t msg_id,
                 const char *textf, ...)
#else
int _flog_printf(flog::log *p, const char *subsystem, flog_msg_type_t type,
                 flog_msg_id_t msg_id, const char *textf, ...)
#endif
{
	if(!p || !p->used(type))
		return(0);
	char text[FLOG_CONFIG_TEXT_MAX];
	va_list ap;
	va_start(ap, textf);
	vsnprintf(text, sizeof(text), textf, ap);
	va_end(ap);
	flog_msg_t msg = {};
	msg.subsystem = subsystem && subsystem[0] ? subsystem : nullptr;
#ifdef FLOG_CONFIG_SRC_INFO
	msg.src_file = src_file;
	msg.src_line = src_line;
	msg.src_func = src_func;
#endif
	msg.type = type;
	msg.msg_id = msg_id;
	msg.text = text;
	fill_and_deliver(p, msg);
	return(0);
}
