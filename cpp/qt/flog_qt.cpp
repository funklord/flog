//! Flog for Qt, see flog_qt.hpp

//! @file flog_qt.cpp
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)

#include "flog_qt.hpp"
#include <QCoreApplication>
#include <QHash>
#include <QLoggingCategory>
#include <QMessageLogContext>
#include <QMetaObject>
#include <QMutex>
#include <QThread>
#include <atomic>

namespace flog::qt {

namespace {

std::atomic<flog::log *> capture_into{nullptr};
QtMessageHandler previous_handler = nullptr;
bool keep_previous_handler = true;
bool handler_installed = false;

//! Set while to_qt hands an entry to Qt, so the handler does not capture
//! it back into flog: with both directions on, an entry would otherwise
//! go round for ever. Per thread, since Qt logs from any.
thread_local bool forwarding = false;
//! Set while the handler delivers a message it captured. Such a message
//! came from Qt and is on its way to Qt's own output through the previous
//! handler, so to_qt does not hand it back: Qt does not re-enter a handler
//! for a message logged inside one, but prints it with its default output
//! instead, and it would appear twice (measured, Qt 6.8).
thread_local bool capturing = false;

flog_msg_type_t from_qt(QtMsgType type)
{
	switch(type) {
	case QtDebugMsg:    return(FLOG_DEBUG);
	case QtInfoMsg:     return(FLOG_INFO);
	case QtWarningMsg:  return(FLOG_WARNING);
	case QtCriticalMsg: return(FLOG_ERROR);
	case QtFatalMsg:    return(FLOG_CRITICAL);
	}
	return(FLOG_WARNING);
}


void handler(QtMsgType type, const QMessageLogContext &context, const QString &message)
{
	flog::log *into = capture_into.load();
	if(into && !forwarding) {
		//! Qt's "default" category is the program's plain qDebug(): no
		//! subsystem beyond the log's own name.
		QByteArray subsystem;
		if(context.category && qstrcmp(context.category, "default") != 0)
			subsystem = QByteArray(context.category).replace('.', '/');
		const QByteArray text = message.toUtf8();
		flog_msg_t entry = {};
		entry.subsystem = subsystem.isEmpty() ? nullptr : subsystem.constData();
#ifdef FLOG_CONFIG_SRC_INFO
		entry.src_file = context.file;
		entry.src_line = context.line > 0 ? static_cast<uint_fast16_t>(context.line) : 0;
		entry.src_func = context.function;
#endif
#ifdef FLOG_CONFIG_TIMESTAMP
#ifdef FLOG_CONFIG_TIMESTAMP_USEC
		gettimeofday(&entry.timestamp, nullptr);
#else
		entry.timestamp = time(nullptr);
#endif
#endif
		entry.type = from_qt(type);
		entry.text = text.constData();
		//! Saved and put back, not set false: a capture nested inside
		//! another's output must not end the outer one's guard (review,
		//! 2026-12-15, found in the Python bridge's same pattern).
		const bool was_capturing = capturing;
		capturing = true;
		into->deliver(entry);
		capturing = was_capturing;
	}
	if(previous_handler && (keep_previous_handler || forwarding))
		previous_handler(type, context, message);
}


//! A category that lives as long as the program: QLoggingCategory keeps a
//! pointer to its name, so the name's bytes are kept beside it.
struct held_category {
	QByteArray name;
	QLoggingCategory category;
	held_category(const QByteArray &n, QtMsgType threshold)
	    : name(n), category(name.constData(), threshold) {}
};

//! Categories live until the program ends, and are deleted then.
struct category_registry {
	QMutex lock;
	QHash<QByteArray, held_category *> held;
	~category_registry() { qDeleteAll(held); }
};

category_registry &categories()
{
	static category_registry registry;
	return(registry);
}

const QLoggingCategory &category_for(const QByteArray &name)
{
	category_registry &r = categories();
	QMutexLocker lock(&r.lock);
	held_category *&held = r.held[name];
	if(!held) {
		//! Trace is off unless a rule names it: its categories begin with
		//! info as their threshold, so debug -- which carries trace -- is
		//! off by default.
		const bool trace = name.startsWith("trace.");
		held = new held_category(name, trace ? QtInfoMsg : QtDebugMsg);
	}
	return(held->category);
}

} // namespace


void capture_messages(flog::log &into, bool keep_previous)
{
	capture_into.store(&into);
	keep_previous_handler = keep_previous;
	if(!handler_installed) {
		previous_handler = qInstallMessageHandler(handler);
		handler_installed = true;
	}
}


void release_messages()
{
	if(handler_installed) {
		qInstallMessageHandler(previous_handler);
		handler_installed = false;
	}
	capture_into.store(nullptr);
}


QByteArray category_name(const char *subsystem, flog_msg_type_t type)
{
	QByteArray name = subsystem && subsystem[0] ? QByteArray(subsystem).replace('/', '.')
	                                            : QByteArray("flog");
	if(type & FLOG_TRACE)
		name.prepend("trace.");
	return(name);
}


int to_qt(void *, const flog_msg_t &entry)
{
	if(capturing)
		return(0);
	const QByteArray name = category_name(entry.subsystem, entry.type);
	const QLoggingCategory &category = category_for(name);
#ifdef FLOG_CONFIG_SRC_INFO
	const QMessageLogger logger(entry.src_file, static_cast<int>(entry.src_line), entry.src_func);
#else
	const QMessageLogger logger;
#endif
	const QString text = entry.text ? QString::fromUtf8(entry.text) : QString();
	const bool was_forwarding = forwarding;
	forwarding = true;
	if(entry.type & (FLOG_CRITICAL | FLOG_ERROR))
		logger.critical(category).noquote() << text;
	else if(entry.type & FLOG_WARNING)
		logger.warning(category).noquote() << text;
	else if(entry.type & (FLOG_NOTE | FLOG_INFO | FLOG_VERBOSE))
		logger.info(category).noquote() << text;
	else
		logger.debug(category).noquote() << text;
	forwarding = was_forwarding;
	return(0);
}


QString level_name(flog_msg_type_t type)
{
	switch(type) {
	case FLOG_CRITICAL: return(QCoreApplication::translate("flog", "Critical"));
	case FLOG_ERROR:    return(QCoreApplication::translate("flog", "Error"));
	case FLOG_WARNING:  return(QCoreApplication::translate("flog", "Warning"));
	case FLOG_NOTE:     return(QCoreApplication::translate("flog", "Note"));
	case FLOG_INFO:     return(QCoreApplication::translate("flog", "Info"));
	case FLOG_VERBOSE:  return(QCoreApplication::translate("flog", "Verbose"));
	case FLOG_DEBUG:    return(QCoreApplication::translate("flog", "Debug"));
	case FLOG_TRACE:    return(QCoreApplication::translate("flog", "Trace"));
	default:            return(QString());
	}
}


entry_model::entry_model(int capacity, QObject *parent)
    : QAbstractTableModel(parent), capacity_(capacity > 0 ? capacity : 1)
{
}


int entry_model::output(void *model, const flog_msg_t &entry)
{
	entry_model *m = static_cast<entry_model *>(model);
	row r;
#if defined(FLOG_CONFIG_TIMESTAMP) && defined(FLOG_CONFIG_TIMESTAMP_USEC)
	r.time = QDateTime::fromMSecsSinceEpoch(static_cast<qint64>(entry.timestamp.tv_sec) * 1000
	                                        + entry.timestamp.tv_usec / 1000);
#elif defined(FLOG_CONFIG_TIMESTAMP)
	r.time = QDateTime::fromSecsSinceEpoch(static_cast<qint64>(entry.timestamp));
#else
	r.time = QDateTime::currentDateTime();
#endif
	r.level = entry.type;
	r.subsystem = entry.subsystem ? QString::fromUtf8(entry.subsystem) : QString();
	r.text = entry.text ? QString::fromUtf8(entry.text) : QString();
	//! The entry's strings are borrowed for this call only, so they are
	//! copied above, here, before crossing to the model's thread.
	if(QThread::currentThread() == m->thread())
		m->append(std::move(r));
	else
		QMetaObject::invokeMethod(m, [m, r]() mutable { m->append(std::move(r)); },
		                          Qt::QueuedConnection);
	return(0);
}


void entry_model::append(row r)
{
	if(rows_.size() >= capacity_) {
		beginRemoveRows(QModelIndex(), 0, 0);
		rows_.removeFirst();
		endRemoveRows();
	}
	const int at = static_cast<int>(rows_.size());
	beginInsertRows(QModelIndex(), at, at);
	rows_.append(std::move(r));
	endInsertRows();
}


int entry_model::rowCount(const QModelIndex &parent) const
{
	return(parent.isValid() ? 0 : static_cast<int>(rows_.size()));
}


int entry_model::columnCount(const QModelIndex &parent) const
{
	return(parent.isValid() ? 0 : column_count);
}


QVariant entry_model::data(const QModelIndex &index, int role) const
{
	if(!index.isValid() || index.row() >= rows_.size() || role != Qt::DisplayRole)
		return(QVariant());
	const row &r = rows_.at(index.row());
	switch(index.column()) {
	case time_column:      return(r.time.toString(Qt::ISODateWithMs));
	case level_column:     return(level_name(r.level));
	case subsystem_column: return(r.subsystem);
	case text_column:      return(r.text);
	}
	return(QVariant());
}


QVariant entry_model::headerData(int section, Qt::Orientation orientation, int role) const
{
	if(orientation != Qt::Horizontal || role != Qt::DisplayRole)
		return(QVariant());
	switch(section) {
	case time_column:      return(QCoreApplication::translate("flog", "Time"));
	case level_column:     return(QCoreApplication::translate("flog", "Level"));
	case subsystem_column: return(QCoreApplication::translate("flog", "Subsystem"));
	case text_column:      return(QCoreApplication::translate("flog", "Text"));
	}
	return(QVariant());
}


flog_msg_type_t entry_model::level_at(int row) const
{
	return(row >= 0 && row < rows_.size() ? rows_.at(row).level : FLOG_NONE);
}

} // namespace flog::qt


#ifdef FLOG_CONFIG_SRC_INFO
int _flog_print(flog::log *p, const char *subsystem, const char *src_file,
                uint_fast16_t src_line, const char *src_func,
                flog_msg_type_t type, flog_msg_id_t msg_id, const QString &text)
{
	return(_flog_print(p, subsystem, src_file, src_line, src_func, type, msg_id,
	                   text.toUtf8().constData()));
}

int _flog_print(flog_t *p, const char *subsystem, const char *src_file,
                uint_fast16_t src_line, const char *src_func,
                flog_msg_type_t type, flog_msg_id_t msg_id, const QString &text)
{
	return(_flog_print(p, subsystem, src_file, src_line, src_func, type, msg_id,
	                   text.toUtf8().constData()));
}
#else
int _flog_print(flog::log *p, const char *subsystem, flog_msg_type_t type,
                flog_msg_id_t msg_id, const QString &text)
{
	return(_flog_print(p, subsystem, type, msg_id, text.toUtf8().constData()));
}

int _flog_print(flog_t *p, const char *subsystem, flog_msg_type_t type,
                flog_msg_id_t msg_id, const QString &text)
{
	return(_flog_print(p, subsystem, type, msg_id, text.toUtf8().constData()));
}
#endif
