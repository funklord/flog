//! Config for flog on an 8-bit AVR part, and the check that it builds

//! @file config_avr.h
//!
//! Selected with -DFLOG_CONFIG_FILE='"config_avr.h"'; `make check-avr`
//! compiles the library with it for an ATmega328P (2 KB of RAM). What is
//! left out, and why: the timestamp (no clock, and no sys/time.h in
//! avr-libc), source location (its strings cost flash), the file and stdio
//! outputs (a part logs through its own output function, as hal9001's
//! log_putc), and the message ID strings (embedded targets prefer IDs,
//! decoded by the receiver), and the errno range below the message IDs: a
//! part has no errno to pass, and IDs from 1 fit in eight bits. Sizes are small, every one a bound.

#define FLOG_CONFIG_MSG_TYPE_ENUM_API
#define FLOG_CONFIG_ALLOW_NULL_MESSAGES
#define FLOG_CONFIG_RECURSIVE_MAX_STACK_DEPTH 4
#define FLOG_CONFIG_MAX_LOGS 4
#define FLOG_CONFIG_NAME_MAX 8
#define FLOG_CONFIG_FILENAME_MAX 16
#define FLOG_CONFIG_TEXT_MAX 64
#define FLOG_CONFIG_STR_MAX 96
#define FLOG_CONFIG_ABORT_ON_ASSERT
#define FLOG_CONFIG_STRING_OUTPUT
#define FLOG_CONFIG_MSG_ID_FIRST 1
