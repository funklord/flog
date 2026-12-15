//! Flog for Qt: tests

//! @file test_qt.cpp
//!
//! Headless, on a QCoreApplication. Qt's messages captured into flog with
//! their levels, categories and source; flog's entries handed to Qt under
//! the right category and level, trace off until a rule names it; both
//! directions at once without a loop; QString text in the macros; and the
//! model, appended to from its own thread and from another.

#include "flog_qt.hpp"
#include <QCoreApplication>
#include <QLoggingCategory>
#include <cstdio>
#include <cstring>
#include <thread>
#include <unistd.h>

static int failures;

#define CHECK(cond)                                                    \
	do {                                                           \
		if (!(cond)) {                                         \
			std::fprintf(stderr, "FAIL %s:%d: %s\n",       \
			             __FILE__, __LINE__, #cond);       \
			failures++;                                    \
		}                                                      \
	} while (0)


struct capture {
	int count = 0;
	flog_msg_type_t type = FLOG_NONE;
	QByteArray subsystem;
	QByteArray text;
	int line = 0;
};

static int capture_output(void *data, const flog_msg_t &entry)
{
	capture *c = static_cast<capture *>(data);
	c->count++;
	c->type = entry.type;
	c->subsystem = entry.subsystem ? QByteArray(entry.subsystem) : QByteArray();
	c->text = entry.text ? QByteArray(entry.text) : QByteArray();
#ifdef FLOG_CONFIG_SRC_INFO
	c->line = static_cast<int>(entry.src_line);
#endif
	return(0);
}


//! What reached Qt's handler: installed below flog's, as "the previous
//! one", so it stands for Qt's default output.
struct qt_seen {
	int count = 0;
	QtMsgType type = QtDebugMsg;
	QByteArray category;
	QString text;
};
static qt_seen seen_by_qt;

static void qt_recorder(QtMsgType type, const QMessageLogContext &context, const QString &message)
{
	seen_by_qt.count++;
	seen_by_qt.type = type;
	seen_by_qt.category = context.category ? QByteArray(context.category) : QByteArray();
	seen_by_qt.text = message;
}

Q_LOGGING_CATEGORY(link_category, "fuzznet.link")


static void test_qt_messages_become_entries()
{
	capture got;
	flog::log program("app", FLOG_ACCEPT_TRACE);
	program.set_output(capture_output, &got);
	seen_by_qt = qt_seen();
	flog::qt::capture_messages(program, true);

	qWarning("disk %d full", 3);
	const int line = __LINE__ - 1;
	CHECK(got.count == 1);
	CHECK(got.type == FLOG_WARNING);
	CHECK(got.text == "disk 3 full");
	//! The default category is the program's own: no subsystem but the log's.
	CHECK(got.subsystem == "app");
#ifdef FLOG_CONFIG_SRC_INFO
	CHECK(got.line == line);
#else
	(void)line;
#endif
	//! Kept: the previous handler still saw it.
	CHECK(seen_by_qt.count == 1);

	qCDebug(link_category) << "3 links";
	CHECK(got.count == 2);
	CHECK(got.type == FLOG_DEBUG);
	CHECK(got.subsystem == "app/fuzznet/link");
	CHECK(got.text == "3 links");

	qCritical("could not save");
	CHECK(got.type == FLOG_ERROR);

	//! Replacing: the previous handler sees nothing more.
	flog::qt::capture_messages(program, false);
	seen_by_qt = qt_seen();
	qInfo("only flog");
	CHECK(got.type == FLOG_INFO);
	CHECK(seen_by_qt.count == 0);
	flog::qt::release_messages();
}


static void test_entries_become_qt_messages()
{
	flog::log gui("gui", FLOG_ACCEPT_TRACE);
	gui.set_output(flog::qt::to_qt, nullptr);
	seen_by_qt = qt_seen();
	flog_printf(&gui, "net", FLOG_WARNING, 0, "link %s down", "eth0");
	CHECK(seen_by_qt.count == 1);
	CHECK(seen_by_qt.type == QtWarningMsg);
	CHECK(seen_by_qt.category == "gui.net");
	CHECK(seen_by_qt.text == QStringLiteral("link eth0 down"));
	flog_print(&gui, "net", FLOG_ERROR, 0, "failed");
	CHECK(seen_by_qt.type == QtCriticalMsg);
	flog_print(&gui, "net", FLOG_NOTE, 0, "reclaimed");
	CHECK(seen_by_qt.type == QtInfoMsg);

	//! Trace: its own root, and off until a rule names it -- a rule
	//! switching on gui.*.debug does not reach it.
	QLoggingCategory::setFilterRules(QStringLiteral("gui.*.debug=true"));
	seen_by_qt = qt_seen();
	flog_print(&gui, "net", FLOG_TRACE, 0, "one iteration");
	CHECK(seen_by_qt.count == 0);
	flog_print(&gui, "net", FLOG_DEBUG, 0, "a decision");
	CHECK(seen_by_qt.count == 1);
	CHECK(seen_by_qt.category == "gui.net");
	QLoggingCategory::setFilterRules(QStringLiteral("trace.gui.*.debug=true"));
	seen_by_qt = qt_seen();
	flog_print(&gui, "net", FLOG_TRACE, 0, "one iteration");
	CHECK(seen_by_qt.count == 1);
	CHECK(seen_by_qt.category == "trace.gui.net");
	QLoggingCategory::setFilterRules(QString());

	CHECK(flog::qt::category_name(nullptr, FLOG_INFO) == "flog");
}


//! Both directions on one log: a Qt message goes into flog, flog hands it
//! to Qt, and it is not captured again.
static void test_both_directions_do_not_loop()
{
	capture got;
	flog::log program("app", FLOG_ACCEPT_TRACE);
	flog::log mirror(nullptr, FLOG_ACCEPT_TRACE);
	mirror.set_output(flog::qt::to_qt, nullptr);
	program.set_output(capture_output, &got);
	flog::connection c(program, mirror);
	flog::qt::capture_messages(program, true);
	seen_by_qt = qt_seen();
	//! Qt prints a message logged inside a handler with its default output,
	//! on stderr, so the doubling this test exists for would show there and
	//! nowhere else: stderr goes to a file for the call, and must stay empty.
	std::fflush(stderr);
	FILE *caught = std::tmpfile();
	const int saved = dup(2);
	dup2(fileno(caught), 2);
	qWarning("once");
	std::fflush(stderr);
	dup2(saved, 2);
	close(saved);
	std::fseek(caught, 0, SEEK_END);
	const long printed = std::ftell(caught);
	std::fclose(caught);
	CHECK(printed == 0);
	//! Captured once, and reaching Qt's output once, through the previous
	//! handler: the mirror does not hand a message that came from Qt back to
	//! Qt, which would print it a second time by its default output.
	CHECK(got.count == 1);
	CHECK(seen_by_qt.count == 1);
	//! An entry that did not come from Qt still goes to Qt through the mirror.
	flog_print(&program, "x", FLOG_WARNING, 0, "from flog");
	CHECK(got.count == 2);
	CHECK(seen_by_qt.count == 2);
	flog::qt::release_messages();
}


//! QString text in the macros, C++ log and C log alike.
static void test_qstring_text_in_the_macros()
{
	capture got;
	flog::log ui("ui");
	ui.set_output(capture_output, &got);
	flog_print(&ui, "save", FLOG_INFO, 0, QStringLiteral("Sparat å %1").arg(3));
	CHECK(got.count == 1);
	CHECK(got.text == QStringLiteral("Sparat å 3").toUtf8());
}


//! The model: appended to in its thread and from another, bounded.
static void test_the_model_takes_entries_from_any_thread()
{
	flog::qt::entry_model model(3);
	flog::log view("view", FLOG_ACCEPT_TRACE);
	view.set_output(flog::qt::entry_model::output, &model);
	flog_print(&view, "x", FLOG_WARNING, 0, "here");
	CHECK(model.rowCount() == 1);
	CHECK(model.data(model.index(0, flog::qt::entry_model::text_column)).toString() == QStringLiteral("here"));
	CHECK(model.data(model.index(0, flog::qt::entry_model::subsystem_column)).toString() == QStringLiteral("view/x"));
	CHECK(model.level_at(0) == FLOG_WARNING);

	std::thread other([&view]() {
		for(int i = 0; i < 4; i++)
			flog_printf(&view, "worker", FLOG_INFO, 0, "from a thread %d", i);
	});
	other.join();
	//! Queued to the model's thread: nothing changed until its loop runs.
	CHECK(model.rowCount() == 1);
	QCoreApplication::processEvents();
	//! Capacity three: the oldest went.
	CHECK(model.rowCount() == 3);
	CHECK(model.data(model.index(2, flog::qt::entry_model::text_column)).toString() == QStringLiteral("from a thread 3"));
	CHECK(model.headerData(flog::qt::entry_model::level_column, Qt::Horizontal).toString() == QStringLiteral("Level"));
}


int main(int argc, char **argv)
{
	QCoreApplication app(argc, argv);
	qInstallMessageHandler(qt_recorder);
	test_qt_messages_become_entries();
	test_entries_become_qt_messages();
	test_both_directions_do_not_loop();
	test_qstring_text_in_the_macros();
	test_the_model_takes_entries_from_any_thread();
	qInstallMessageHandler(nullptr);
	if(failures) {
		std::fprintf(stderr, "test_qt: %d failure(s)\n", failures);
		return(1);
	}
	std::printf("test_qt: all passed\n");
	return(0);
}
