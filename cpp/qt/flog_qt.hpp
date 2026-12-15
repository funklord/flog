//! Flog for Qt

//! @file flog_qt.hpp
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)
//!
//! Full Qt integration of flog for C++ (holder, 2026-12-15), both ways:
//!
//! - **Qt's messages become entries.** capture_messages() installs a
//!   message handler, so every qDebug() to qFatal() -- the program's and
//!   Qt's own -- reaches a flog log, a category `qt.qpa.xcb` becoming the
//!   subsystem `qt/qpa/xcb`, Qt's file, line and function the entry's.
//! - **Entries become Qt messages.** to_qt is an output handing entries to
//!   Qt's logging through a category per subsystem, `app/net` as
//!   `app.net`, so QT_LOGGING_RULES and QLoggingCategory::setFilterRules
//!   govern flog's entries as they do Qt's. Trace goes under the root
//!   `trace.` -- `trace.app.net` -- off unless a rule names it, because a
//!   filter rule overrides a category's default and `app.*.debug=true` must
//!   not switch trace on (the guidelines' `logging` skill, measured).
//! - **Both at once without a loop**: an entry handed to Qt by to_qt is not
//!   captured back into flog.
//! - **QString in the macros**: `flog_print(&log, "ui", FLOG_INFO, 0,
//!   tr("Saved %1").arg(name))`, for a C flog_t* or a C++ flog::log*.
//! - **A model for a log view**, entry_model, which any thread may append
//!   to and which changes only in its own thread.
//!
//! No moc: this builds with a plain compiler and Qt's headers. Unlike
//! flog.hpp it is not freestanding -- Qt is not -- and allocates.
//!
//! Severities: Qt has four, flog eight. Qt to flog: debug, info, warning
//! as named; critical is an error, since Qt programs use qCritical for
//! failures they survive; fatal is critical. Flog to Qt: critical and
//! error are critical, warning is warning, note, info and verbose are
//! info, debug is debug, and trace is debug in a trace. category.

#ifndef FLOG_QT_HPP
#define FLOG_QT_HPP

#include "../flog.hpp"
#include <QAbstractTableModel>
#include <QDateTime>
#include <QString>
#include <QList>

namespace flog::qt {

//! Qt's messages become entries in `into`, from now until
//! release_messages(). With `keep_previous`, the handler installed before
//! -- by default Qt's own, which prints -- still sees every message.
void capture_messages(flog::log &into, bool keep_previous = true);
//! Put back the handler capture_messages() found.
void release_messages();

//! An output handing a log's entries to Qt's logging:
//!
//!     log.set_output(flog::qt::to_qt, nullptr);
int to_qt(void *unused, const flog_msg_t &entry);

//! The Qt logging category an entry goes to, as to_qt names it: the
//! subsystem with dots for slashes, under `trace.` for trace, and `flog`
//! for an entry with no subsystem.
QByteArray category_name(const char *subsystem, flog_msg_type_t type);


//! A model of the last entries a log saw, for a view: columns time, level,
//! subsystem and text, the newest last.
//!
//! Connect it as a log's output with entry_model::output. An entry arriving
//! on another thread is copied there and appended in the model's own thread,
//! so a view never sees the model change under it. It holds at most
//! `capacity` rows, dropping the oldest.
class entry_model : public QAbstractTableModel {
public:
	enum column { time_column, level_column, subsystem_column, text_column, column_count };

	explicit entry_model(int capacity = 10000, QObject *parent = nullptr);

	//! The output to set on a log: log.set_output(entry_model::output, &model).
	static int output(void *model, const flog_msg_t &entry);

	int rowCount(const QModelIndex &parent = QModelIndex()) const override;
	int columnCount(const QModelIndex &parent = QModelIndex()) const override;
	QVariant data(const QModelIndex &index, int role = Qt::DisplayRole) const override;
	QVariant headerData(int section, Qt::Orientation orientation,
	                    int role = Qt::DisplayRole) const override;

	//! The level of a row, for a view that colours or filters by it.
	flog_msg_type_t level_at(int row) const;

private:
	struct row {
		QDateTime time;
		flog_msg_type_t level;
		QString subsystem;
		QString text;
	};
	void append(row r);

	int capacity_;
	QList<row> rows_;
};


//! The name of a level as a person reads it, translated.
QString level_name(flog_msg_type_t type);

} // namespace flog::qt


//! QString text in the macros, for C++ logs and C logs alike: converted
//! to UTF-8 for the length of the call.
#ifdef FLOG_CONFIG_SRC_INFO
int _flog_print(flog::log *p, const char *subsystem, const char *src_file,
                uint_fast16_t src_line, const char *src_func,
                flog_msg_type_t type, flog_msg_id_t msg_id, const QString &text);
int _flog_print(flog_t *p, const char *subsystem, const char *src_file,
                uint_fast16_t src_line, const char *src_func,
                flog_msg_type_t type, flog_msg_id_t msg_id, const QString &text);
#else
int _flog_print(flog::log *p, const char *subsystem, flog_msg_type_t type,
                flog_msg_id_t msg_id, const QString &text);
int _flog_print(flog_t *p, const char *subsystem, flog_msg_type_t type,
                flog_msg_id_t msg_id, const QString &text);
#endif

#endif //FLOG_QT_HPP
