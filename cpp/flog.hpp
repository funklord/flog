//! Flog for C++

//! @file flog.hpp
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)
//!
//! flog's model written natively in C++ (holder, 2026-12-15: easier to use
//! and understand than the C library from C++), sharing C's levels, entry
//! type and macro spelling. A C++ program writes what a C program writes:
//!
//!     flog::log app("app");
//!     flog_printf(&app, "net", FLOG_WARNING, 0, "link %s down", name);
//!
//! and the same macro takes a C library's flog_t* in the same file, because
//! _flog_print and _flog_printf are overloaded for flog::log*. So the
//! compile-out switch (FLOG_CONFIG_COMPILED, FLOG_CONFIG_DISABLE), the
//! levels and the source location work as they do in C.
//!
//! FREESTANDING: no heap, no exceptions, no RTTI, no standard library beyond
//! what flog.h includes -- a C++ build for a microcontroller must take it.
//!
//! WHAT C++ ADDS IS LIFETIME. In C the owner must disconnect before freeing
//! either end, or a connection points at a log that is gone. Here a
//! connection disconnects itself when destroyed, and a log destroyed while
//! connected disconnects every connection into it and out of it, so no
//! dangling pointer can remain.
//!
//! The chain is C's: a log filters with its own mask, prefixes its name to
//! the subsystem, runs its output, and passes the entry on along its
//! connections, each with a filter of its own. Not thread-safe for wiring:
//! connect and disconnect while nothing emits on the logs concerned.

#ifndef FLOG_HPP
#define FLOG_HPP

#include "../flog.h"

namespace flog {

class connection;

//! An output: called with each entry a log accepts. Returns 0, or an error
//! the log counts.
using output_function = int (*)(void *data, const flog_msg_t &entry);


//! A log: a node of the chain.
class log {
public:
	explicit log(const char *name = nullptr,
	             flog_msg_type_t accept = FLOG_ACCEPT_ALL) noexcept;
	~log();
	log(const log &) = delete;
	log &operator=(const log &) = delete;

	const char *name() const noexcept { return(name_[0] ? name_ : nullptr); }
	flog_msg_type_t accept() const noexcept { return(accept_); }
	void set_accept(flog_msg_type_t accept) noexcept { accept_ = accept; }
	void set_output(output_function output, void *data) noexcept;
	//! How many times the output returned an error.
	unsigned output_errors() const noexcept { return(output_errors_); }
	//! Whether the output stops being called after its first error -- the
	//! default, as in C (output_stop_on_error), so a full disk or a closed
	//! pipe is not retried on every entry. set_output() starts it afresh.
	void set_stop_on_error(bool stop) noexcept { stop_on_error_ = stop; }

	//! Deliver an entry: filter, prefix, output, pass on. What the macros
	//! call, and what a bridge or an extension calls with an entry built
	//! elsewhere. Not called emit: Qt defines `emit` as an empty macro, so
	//! in a Qt program log.emit(entry) would read as log.(entry).
	void deliver(const flog_msg_t &entry) noexcept;
	//! Whether an entry of this type would reach anything from here.
	bool used(flog_msg_type_t type) const noexcept;

private:
	friend class connection;
	void deliver_at(const flog_msg_t &entry, int depth) noexcept;
	bool used_at(flog_msg_type_t type, int depth) const noexcept;

	char name_[FLOG_CONFIG_NAME_MAX];
	flog_msg_type_t accept_;
	output_function output_ = nullptr;
	void *output_data_ = nullptr;
	unsigned output_errors_ = 0;
	bool stop_on_error_ = true;
	bool output_live() const noexcept { return(output_ && !(stop_on_error_ && output_errors_)); }
	connection *first_out_ = nullptr;   //!< what this log passes entries to
	connection *first_in_ = nullptr;    //!< what passes entries to this log
};


//! A connection: what one log emits, passed on to another.
class connection {
public:
	connection() noexcept = default;
	connection(log &source, log &receiver,
	           flog_msg_type_t accept = FLOG_ACCEPT_TRACE) noexcept;
	~connection() { disconnect(); }
	connection(const connection &) = delete;
	connection &operator=(const connection &) = delete;

	//! Connect, if not already connected and not a log to itself.
	bool connect(log &source, log &receiver,
	             flog_msg_type_t accept = FLOG_ACCEPT_TRACE) noexcept;
	void disconnect() noexcept;
	bool connected() const noexcept { return(source_ != nullptr); }

private:
	friend class log;
	log *source_ = nullptr;
	log *receiver_ = nullptr;
	flog_msg_type_t accept_ = FLOG_NONE;
	connection *next_out_ = nullptr;    //!< the source's next outgoing
	connection *next_in_ = nullptr;     //!< the receiver's next incoming
};

} // namespace flog


//! The macros' targets for a C++ log: flog_print and flog_printf expand to
//! these when given a flog::log*. Use the macros, not these.
#ifdef FLOG_CONFIG_SRC_INFO
int _flog_print(flog::log *p, const char *subsystem, const char *src_file,
                uint_fast16_t src_line, const char *src_func,
                flog_msg_type_t type, flog_msg_id_t msg_id, const char *text);
int _flog_printf(flog::log *p, const char *subsystem, const char *src_file,
                 uint_fast16_t src_line, const char *src_func,
                 flog_msg_type_t type, flog_msg_id_t msg_id,
                 const char *textf, ...) __attribute__((format(printf, 8, 9)));
#else
int _flog_print(flog::log *p, const char *subsystem, flog_msg_type_t type,
                flog_msg_id_t msg_id, const char *text);
int _flog_printf(flog::log *p, const char *subsystem, flog_msg_type_t type,
                 flog_msg_id_t msg_id, const char *textf, ...)
                 __attribute__((format(printf, 5, 6)));
#endif

#endif //FLOG_HPP
