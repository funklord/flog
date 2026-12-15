//! Flog for C++: the bridges, see bridge.hpp

//! @file bridge.cpp
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)

#include "bridge.hpp"

namespace flog {

//! How many bridge crossings deep this thread is. Each side bounds its own
//! recursion, but a crossing starts the other side's count afresh, so a
//! loop through the bridge -- a C log into a C++ one whose output leads
//! back to it -- recursed without end (review, 2026-12-15). The crossings
//! are counted here and held to the same bound. Per thread, since a chain
//! can be walked on several at once.
static thread_local int crossings = 0;

static bool may_cross()
{
#ifdef FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH
	return(crossings + 1 < FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH);
#else
	return(crossings < 64);
#endif
}

static int forward_to_cpp(flog_t *p, const flog_msg_t *entry)
{
	if(!may_cross())
		return(0);
	crossings++;
	static_cast<log *>(p->output_func_data)->deliver(*entry);
	crossings--;
	return(0);
}


void receive_from(flog_t &c_log, log &into) noexcept
{
	c_log.output_func = forward_to_cpp;
	c_log.output_func_data = &into;
}


int to_c(void *c_log, const flog_msg_t &entry)
{
	//! flog_add_msg copies the entry before it changes anything, so
	//! passing the const one through is safe.
	if(!may_cross())
		return(0);
	crossings++;
	const int e = flog_add_msg(static_cast<flog_t *>(c_log), const_cast<flog_msg_t *>(&entry));
	crossings--;
	return(e);
}

} // namespace flog
