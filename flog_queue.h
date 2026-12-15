//! Flog - a queued connection: entries cross from one context to another

//! @file flog_queue.h
//! @author Nabeel Sowan (nabeel.sowan@vibes.se)
//!
//! A log's entries are delivered by a function call in the context that
//! emits them. Where that context must not do the delivering -- an
//! interrupt handler, a real-time thread, a thread that must not block on a
//! file -- the entries are queued and delivered elsewhere: the producer
//! connects its log to the queue's inlet, and the consumer calls
//! flog_queue_drain(), which emits each queued entry into the outlet log
//! and so continues the chain from there.
//!
//! ONE PRODUCER, ONE CONSUMER, NO LOCK. The producer writes only `tail` and
//! the consumer only `head`, so an interrupt handler may fill a queue the
//! main loop drains without a critical section -- hal9001's ring_buffer.h
//! is the same design. One producing context per queue: two threads, or a
//! thread and a handler, emitting into one queue would both write `tail`.
//!
//! THE INDEX IS ONE BYTE ON 8-BIT AND 16-BIT PARTS (holder, 2026-12-15):
//! there a wider index is two loads, and an interrupt between them tears
//! it, while a byte is read and written whole. So such a queue holds at
//! most 254 entries. Elsewhere the index is 32 bits. Define
//! FLOG_CONFIG_QUEUE_INDEX to choose.
//!
//! An entry is several fields, so it must be written whole before the
//! index that publishes it: the index is stored with release and loaded
//! with acquire ordering (GCC's and Clang's __atomic builtins, which on a
//! single byte need no library, measured with avr-gcc). A compiler without
//! them gets a volatile index, enough on a single core whose compiler keeps
//! volatile accesses in order.
//!
//! The entry's strings are borrowed for the length of the call that emits
//! it, so a slot holds copies, truncated to its sizes, and counts what it
//! cut. A full queue drops the entry and counts it, never blocking the
//! producer; the next drain reports what was dropped.

#ifndef FLOG_QUEUE_H
#define FLOG_QUEUE_H

#include "flog.h"
#include <stdint.h>

//! C linkage for a C++ consumer, which calls these from the C library.
#ifdef __cplusplus
extern "C" {
#endif

//! @def FLOG_CONFIG_QUEUE_INDEX
//! The type of a queue's indices, and so its bound: uint8_t on parts whose
//! int is 16 bits -- 8-bit and 16-bit microcontrollers -- uint32_t
//! elsewhere.
#ifndef FLOG_CONFIG_QUEUE_INDEX
#if defined(__SIZEOF_INT__) && __SIZEOF_INT__ < 4
#define FLOG_CONFIG_QUEUE_INDEX uint8_t
#else
#define FLOG_CONFIG_QUEUE_INDEX uint32_t
#endif
#endif
typedef FLOG_CONFIG_QUEUE_INDEX flog_queue_index_t;

//! @def FLOG_CONFIG_QUEUE_TEXT_MAX
//! A slot's room for the text, terminator included. Small by default,
//! since every slot pays it on a part with two kilobytes of RAM; longer
//! text is cut and counted.
#ifndef FLOG_CONFIG_QUEUE_TEXT_MAX
#define FLOG_CONFIG_QUEUE_TEXT_MAX 80
#endif

//! @def FLOG_CONFIG_QUEUE_SUBSYSTEM_MAX
//! A slot's room for the subsystem path, terminator included.
#ifndef FLOG_CONFIG_QUEUE_SUBSYSTEM_MAX
#define FLOG_CONFIG_QUEUE_SUBSYSTEM_MAX 32
#endif


//! @def FLOG_CONFIG_QUEUE_SOURCE_MAX
//! A slot's room for the source file and for the function, each, with
//! FLOG_CONFIG_SRC_INFO; cut and counted beyond it.
#ifndef FLOG_CONFIG_QUEUE_SOURCE_MAX
#define FLOG_CONFIG_QUEUE_SOURCE_MAX 48
#endif


//! One queued entry: the fields of a flog_msg_t, its strings copied --
//! the source file and function too. Those are string literals when flog's
//! macros made the entry, but not when an entry was built another way, and
//! a pointer kept across the queue then outlived what it pointed at (review,
//! 2026-12-15: use after free, and after return).
typedef struct {
	flog_msg_type_t type;
	flog_msg_id_t msg_id;
#ifdef FLOG_CONFIG_TIMESTAMP
	flog_timestamp_t timestamp;
#endif
#ifdef FLOG_CONFIG_SRC_INFO
	uint_fast16_t src_line;
	uint8_t has_src_file;
	uint8_t has_src_func;
	char src_file[FLOG_CONFIG_QUEUE_SOURCE_MAX];
	char src_func[FLOG_CONFIG_QUEUE_SOURCE_MAX];
#endif
	uint8_t has_subsystem;
	uint8_t has_text;
	char subsystem[FLOG_CONFIG_QUEUE_SUBSYSTEM_MAX];
	char text[FLOG_CONFIG_QUEUE_TEXT_MAX];
} flog_queue_slot_t;


//! A queue: the caller's storage, slots included.
typedef struct {
	flog_t inlet;                       //!< connect producing logs here
	flog_t *outlet;                     //!< where drained entries are emitted
	flog_queue_slot_t *slots;           //!< the caller's array of slots
	flog_queue_index_t size;            //!< number of slots; holds size - 1
	volatile flog_queue_index_t head;   //!< next to drain: written by the consumer
	volatile flog_queue_index_t tail;   //!< next free: written by the producer
	volatile flog_queue_index_t dropped;   //!< entries refused when full, counting up and wrapping
	volatile flog_queue_index_t truncated; //!< entries whose strings were cut, likewise
	flog_queue_index_t dropped_reported;   //!< what the consumer has reported, so far
	flog_queue_index_t truncated_reported; //!< likewise
} flog_queue_t;


int flog_queue_init(flog_queue_t *q, flog_queue_slot_t *slots,
                    flog_queue_index_t size, flog_t *outlet);
flog_queue_index_t flog_queue_drain(flog_queue_t *q);

#ifdef __cplusplus
}
#endif

#endif //FLOG_QUEUE_H
