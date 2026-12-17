//! Flog - Message ID definitions for the F logging library

//! @file flog_msg_id.h
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)
//!
//! Useful for saving space on embedded systems, performance etc.
//! if FLOG_NO_MSG_ID_STRINGS is defined then the static string
//! data will not be included. This can be used for deeply embedded
//! systems where string generation isn't strictly necessary,
//! and can be decoded by the receiver.


#ifndef FLOG_MSG_ID_H
#define FLOG_MSG_ID_H

//! A target names its own configuration with FLOG_CONFIG_FILE, as lwIP's
//! lwipopts.h: config.h defines its options outright, so a build could not
//! turn one off from outside -- and a microcontroller must, starting with
//! the timestamp, which needs a sys/time.h avr-libc does not have.
#ifdef FLOG_CONFIG_FILE
#include FLOG_CONFIG_FILE
#else
#include "config.h"
#endif

//! C linkage for a C++ consumer, which calls these from the C library.
#ifdef __cplusplus
extern "C" {
#endif

//! The lowest message ID; a msg_id below it is an errno value. See config.h.
#ifndef FLOG_CONFIG_MSG_ID_FIRST
#define FLOG_CONFIG_MSG_ID_FIRST 8000
#endif
#if FLOG_CONFIG_MSG_ID_FIRST < 1
#error FLOG_CONFIG_MSG_ID_FIRST must be at least 1: a msg_id of 0 means none
#endif

//! Amount of msg_id entries reserved for passing errno values, 0 included
#define FLOG_MSG_ID_AMOUNT_RESERVED_FOR_ERRNO FLOG_CONFIG_MSG_ID_FIRST


//! Built in message ids, these are used internally by flog
#define FLOG_MSG_IDS_BUILTIN \
X(FLOG_MSG_MARK,                   "Mark"                  ) \
X(FLOG_MSG_ASSERTION_FAILED,       "Assertion failed"      ) \
X(FLOG_MSG_FUNCTION_START,         "Function start"        ) \
X(FLOG_MSG_FUNCTION_END,           "Function end"          )


//! Extended message ids, useful but not entirely necessary
#ifdef FLOG_CONFIG_MSG_ID_STRINGS_EXTENDED
#define FLOG_MSG_IDS_EXTENDED \
X(FLOG_MSG_CANNOT_READ_FROM_STDIN, "Cannot read from stdin") \
X(FLOG_MSG_CANNOT_READ_FILE,       "Cannot read from file" ) \
X(FLOG_MSG_CANNOT_OPEN_SOCKET,     "Cannot open socket"    )
#else
#define FLOG_MSG_IDS_EXTENDED
#endif


//! Message ids for stdio output module
#if defined(FLOG_CONFIG_OUTPUT_STDIO) || defined(FLOG_CONFIG_MSG_ID_STRINGS_EXTENDED)
#define FLOG_MSG_IDS_OUTPUT_STDIO \
X(FLOG_MSG_CANNOT_WRITE_TO_STDOUT, "Cannot write to stdout") \
X(FLOG_MSG_CANNOT_WRITE_TO_STDERR, "Cannot write to stderr")
#else
#define FLOG_MSG_IDS_OUTPUT_STDIO
#endif


//! Message ids for file output module
#if defined(FLOG_CONFIG_OUTPUT_FILE) || defined(FLOG_CONFIG_MSG_ID_STRINGS_EXTENDED)
#define FLOG_MSG_IDS_OUTPUT_FILE \
X(FLOG_MSG_CANNOT_OPEN_FILE,       "Cannot open file"      ) \
X(FLOG_MSG_CANNOT_WRITE_FILE,      "Cannot write to file"  ) \
X(FLOG_MSG_SET_OUTPUT_FILE,        "Please set output file")
#else
#define FLOG_MSG_IDS_OUTPUT_FILE
#endif


// Custom message ids, if they are not defined, define to null
#ifndef FLOG_MSG_IDS_CUSTOM
#define FLOG_MSG_IDS_CUSTOM
#endif


//! List of message id lists to be used
#define FLOG_MSG_IDS \
FLOG_MSG_IDS_BUILTIN \
FLOG_MSG_IDS_EXTENDED \
FLOG_MSG_IDS_OUTPUT_STDIO \
FLOG_MSG_IDS_OUTPUT_FILE \
FLOG_MSG_IDS_CUSTOM


#define X(id, str) id,
typedef enum {
	FLOG_MSG_NONE = 0,
	FLOG_MSG_ID_LOWERBOUND = (FLOG_MSG_ID_AMOUNT_RESERVED_FOR_ERRNO-1),
	FLOG_MSG_IDS
	FLOG_MSG_ID_AMOUNT,
	//! The widest ID the standard record carries (u16). It makes every ID a
	//! program numbers for itself a value of this enum: C++ leaves a cast
	//! past the enumerators' bits undefined, and with a low
	//! FLOG_CONFIG_MSG_ID_FIRST those end at 7.
	FLOG_MSG_ID_UPPERBOUND = 0xffff
} flog_msg_id_t;
#undef X


#ifdef __cplusplus
}
#endif

#endif //FLOG_MSG_ID_H
