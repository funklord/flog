//! Flog for C++: the bridges, see bridge.hpp

//! @file bridge.cpp
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)

#include "bridge.hpp"

namespace flog {

static int forward_to_cpp(flog_t *p, const flog_msg_t *entry)
{
	static_cast<log *>(p->output_func_data)->deliver(*entry);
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
	return(flog_add_msg(static_cast<flog_t *>(c_log), const_cast<flog_msg_t *>(&entry)));
}

} // namespace flog
