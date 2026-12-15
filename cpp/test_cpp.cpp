//! Flog for C++: tests

//! @file test_cpp.cpp
//!
//! The chain's semantics as the C library has them, the shared macro
//! spelling on both kinds of log in one file, the bridges, and what C++
//! adds: connections that disconnect when destroyed, from either end.
//! `make check` runs it under AddressSanitizer, which is what sees a
//! dangling pointer used -- the failure the lifetime tests exist to rule
//! out.

#include "flog.hpp"
#include "bridge.hpp"
#include <cstdio>
#include <cstring>

static int failures;

#define CHECK(cond)                                                    \
	do {                                                           \
		if (!(cond)) {                                         \
			std::fprintf(stderr, "FAIL %s:%d: %s\n",       \
			             __FILE__, __LINE__, #cond);       \
			failures++;                                    \
		}                                                      \
	} while (0)


//! What reached an output.
struct capture {
	int count = 0;
	char subsystem[FLOG_CONFIG_TEXT_MAX] = "";
	char text[FLOG_CONFIG_TEXT_MAX] = "";
};

static int capture_output(void *data, const flog_msg_t &entry)
{
	capture *c = static_cast<capture *>(data);
	c->count++;
	std::snprintf(c->subsystem, sizeof(c->subsystem), "%s",
	              entry.subsystem ? entry.subsystem : "");
	std::snprintf(c->text, sizeof(c->text), "%s", entry.text ? entry.text : "");
	return(0);
}

static int capture_c_output(flog_t *p, const flog_msg_t *entry)
{
	return(capture_output(p->output_func_data, *entry));
}


//! C's macro, on a C++ log: delivered, formatted, the name prefixed.
static void test_the_c_macro_logs_into_a_cpp_log()
{
	capture got;
	flog::log app("app");
	app.set_output(capture_output, &got);
	flog_printf(&app, "net", FLOG_WARNING, 0, "link %s down", "eth0");
	CHECK(got.count == 1);
	CHECK(std::strcmp(got.subsystem, "app/net") == 0);
	CHECK(std::strcmp(got.text, "link eth0 down") == 0);
	//! A level the log does not accept goes nowhere.
	flog_print(&app, "net", FLOG_TRACE, 0, "one iteration");
	CHECK(got.count == 1);
}


//! One file, both kinds of log, one spelling.
static void test_one_spelling_for_c_and_cpp_logs()
{
	capture cpp_got, c_got;
	flog::log cpp_log("cpp");
	cpp_log.set_output(capture_output, &cpp_got);
	flog_t c_log;
	init_flog_t(&c_log);
	c_log.output_func = capture_c_output;
	c_log.output_func_data = &c_got;
	flog_print(&cpp_log, "x", FLOG_INFO, 0, "to C++");
	flog_print(&c_log, "x", FLOG_INFO, 0, "to C");
	CHECK(cpp_got.count == 1 && std::strcmp(cpp_got.text, "to C++") == 0);
	CHECK(c_got.count == 1 && std::strcmp(c_got.text, "to C") == 0);
}


//! Many sources into one receiver, each connection with its own filter,
//! and the order of a list kept.
static void test_connections_filter_and_join()
{
	capture file_got, console_got;
	flog::log a("a"), b("b"), file("file", FLOG_ACCEPT_TRACE), console("console");
	file.set_output(capture_output, &file_got);
	console.set_output(capture_output, &console_got);
	flog::connection a_file(a, file), b_file(b, file);
	flog::connection a_console(a, console, FLOG_ACCEPT_ONLY_ERROR);
	flog_print(&a, "x", FLOG_INFO, 0, "a info");
	flog_print(&b, "x", FLOG_INFO, 0, "b info");
	flog_print(&a, "x", FLOG_ERROR, 0, "a error");
	CHECK(file_got.count == 3);
	CHECK(console_got.count == 1);
	CHECK(std::strcmp(console_got.subsystem, "console/a/x") == 0);
}


//! A connection gone out of scope is disconnected.
static void test_a_connection_disconnects_when_destroyed()
{
	capture got;
	flog::log src("src"), dst("dst");
	dst.set_output(capture_output, &got);
	{
		flog::connection c(src, dst);
		CHECK(c.connected());
		flog_print(&src, "x", FLOG_INFO, 0, "while connected");
	}
	flog_print(&src, "x", FLOG_INFO, 0, "after");
	CHECK(got.count == 1);
	CHECK(!src.used(FLOG_INFO));
}


//! A log destroyed while connected, as receiver and as source: the
//! connections left behind are disconnected, so emitting afterwards
//! reaches nothing and touches no freed memory.
static void test_a_destroyed_log_leaves_no_dangling_connection()
{
	flog::log src("src");
	flog::connection to_receiver;
	flog::connection from_source;
	{
		flog::log receiver("receiver");
		CHECK(to_receiver.connect(src, receiver));
		flog::log downstream("downstream");
		CHECK(from_source.connect(receiver, downstream));
		CHECK(src.used(FLOG_INFO) == false);  // nothing has an output yet
	}
	CHECK(!to_receiver.connected());
	CHECK(!from_source.connected());
	flog_print(&src, "x", FLOG_INFO, 0, "nobody there");
	//! And the storage connects again.
	capture got;
	flog::log again("again");
	again.set_output(capture_output, &got);
	CHECK(to_receiver.connect(src, again));
	flog_print(&src, "x", FLOG_INFO, 0, "somebody there");
	CHECK(got.count == 1);
}


//! Refused: a log to itself, and a connection already in use.
static void test_connect_refuses_what_would_break()
{
	flog::log a("a"), b("b");
	flog::connection c;
	CHECK(!c.connect(a, a));
	CHECK(c.connect(a, b));
	CHECK(!c.connect(b, a));
}


//! A cycle ends within the recursion bound.
static void test_a_cycle_ends()
{
	capture got;
	flog::log a, b;
	b.set_output(capture_output, &got);
	flog::connection ab(a, b), ba(b, a);
	flog_print(&a, "x", FLOG_INFO, 0, "round and round");
	CHECK(got.count > 0);
	CHECK(got.count <= FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH);
}


//! A C library's log continues in the C++ program's, and back.
static void test_the_bridges_carry_an_entry_both_ways()
{
	capture cpp_got, c_got;
	flog::log program("program");
	program.set_output(capture_output, &cpp_got);
	flog_t library;
	init_flog_t(&library);
	library.name = const_cast<char *>("fuzznet");
	flog::receive_from(library, program);
	flog_printf(&library, "link", FLOG_NOTE, 0, "%d links", 3);
	CHECK(cpp_got.count == 1);
	CHECK(std::strcmp(cpp_got.subsystem, "program/fuzznet/link") == 0);
	CHECK(std::strcmp(cpp_got.text, "3 links") == 0);

	flog_t c_sink;
	init_flog_t(&c_sink);
	c_sink.output_func = capture_c_output;
	c_sink.output_func_data = &c_got;
	flog::log cpp_source("gui");
	cpp_source.set_output(flog::to_c, &c_sink);
	flog_print(&cpp_source, "view", FLOG_INFO, 0, "to the C side");
	CHECK(c_got.count == 1);
	CHECK(std::strcmp(c_got.subsystem, "gui/view") == 0);
}


//! A loop through the bridge ends. Each side bounds its own recursion, but
//! a crossing started the other side's count afresh, so a C log feeding a
//! C++ log whose output led back recursed until the stack ran out (review,
//! 2026-12-15).
static void test_a_loop_through_the_bridge_ends()
{
	capture got;
	flog_t c_log;
	init_flog_t(&c_log);
	flog::log cpp_log("cpp");
	flog::log watcher(nullptr, FLOG_ACCEPT_TRACE);
	watcher.set_output(capture_output, &got);
	flog::connection watch(cpp_log, watcher);
	flog::receive_from(c_log, cpp_log);
	cpp_log.set_output(flog::to_c, &c_log);
	flog_print(&c_log, "x", FLOG_INFO, 0, "round the bridge");
	CHECK(got.count > 0);
	CHECK(got.count <= FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH);
}


//! An empty subsystem is none, as in C: the log's name alone.
static void test_an_empty_subsystem_is_none()
{
	capture got;
	flog::log app("app");
	app.set_output(capture_output, &got);
	flog_print(&app, "", FLOG_INFO, 0, "x");
	CHECK(std::strcmp(got.subsystem, "app") == 0);
}


//! An output stops after its first error, as C's does by default.
static int failing_calls;
static int failing_output(void *, const flog_msg_t &)
{
	failing_calls++;
	return(1);
}

static void test_an_output_stops_after_its_first_error()
{
	flog::log app("app");
	app.set_output(failing_output, nullptr);
	failing_calls = 0;
	flog_print(&app, "x", FLOG_INFO, 0, "one");
	flog_print(&app, "x", FLOG_INFO, 0, "two");
	CHECK(failing_calls == 1);
	CHECK(app.output_errors() == 1);
	CHECK(!app.used(FLOG_INFO));
	//! Asked to go on, it does.
	app.set_output(failing_output, nullptr);
	app.set_stop_on_error(false);
	flog_print(&app, "x", FLOG_INFO, 0, "three");
	flog_print(&app, "x", FLOG_INFO, 0, "four");
	CHECK(failing_calls == 3);
}


int main()
{
	test_the_c_macro_logs_into_a_cpp_log();
	test_one_spelling_for_c_and_cpp_logs();
	test_connections_filter_and_join();
	test_a_connection_disconnects_when_destroyed();
	test_a_destroyed_log_leaves_no_dangling_connection();
	test_connect_refuses_what_would_break();
	test_a_cycle_ends();
	test_the_bridges_carry_an_entry_both_ways();
	test_a_loop_through_the_bridge_ends();
	test_an_empty_subsystem_is_none();
	test_an_output_stops_after_its_first_error();
	if(failures) {
		std::fprintf(stderr, "test_cpp: %d failure(s)\n", failures);
		return(1);
	}
	std::printf("test_cpp: all passed\n");
	return(0);
}
