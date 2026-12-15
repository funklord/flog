//! Flog for C++: the bridges to and from the C library

//! @file bridge.hpp
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)
//!
//! A C library logs through flog_t, a C++ program through flog::log; the
//! chain is one model, so an entry crosses either way unchanged. Kept apart
//! from flog.hpp because it needs the C library linked and the C++ core
//! does not.

#ifndef FLOG_BRIDGE_HPP
#define FLOG_BRIDGE_HPP

#include "flog.hpp"

namespace flog {

//! A C log's entries continue in a C++ log: fuzznet's, say, in the C++
//! program that links it. Sets the C log's output, replacing any it had.
void receive_from(flog_t &c_log, log &into) noexcept;

//! An output for a C++ log that passes its entries on into a C log:
//!
//!     cpp_log.set_output(flog::to_c, &c_log);
int to_c(void *c_log, const flog_msg_t &entry);

} // namespace flog

#endif //FLOG_BRIDGE_HPP
