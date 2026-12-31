/* SPDX-License-Identifier: GPL-2.0 */
/*
 * diagnostics.h - machine-readable and human-readable stderr diagnostics
 *
 * Human-readable text remains the default. With --diagnostics=json every
 * diagnostic is emitted as one JSON object per line on stderr, and the
 * process finishes with one "level": "result" object.
 */

#ifndef ARMSTAT_DIAGNOSTICS_H
#define ARMSTAT_DIAGNOSTICS_H

#define DIAGNOSTIC_SCHEMA_VERSION 1

enum diagnostics_format {
	DIAGNOSTICS_TEXT = 0,
	DIAGNOSTICS_JSON,
};

enum diagnostics_mode {
	DIAGNOSTICS_MODE_CLI = 0,
	DIAGNOSTICS_MODE_HELP,
	DIAGNOSTICS_MODE_VERSION,
	DIAGNOSTICS_MODE_LIST,
	DIAGNOSTICS_MODE_PROBE,
	DIAGNOSTICS_MODE_DUMP_RAW,
	DIAGNOSTICS_MODE_INTERVAL,
	DIAGNOSTICS_MODE_COMMAND,
	DIAGNOSTICS_MODE_BUNDLE,
};

enum diagnostics_status {
	DIAGNOSTICS_STATUS_OK = 0,
	DIAGNOSTICS_STATUS_ERROR,
	DIAGNOSTICS_STATUS_INTERRUPTED,
};

#if defined(__GNUC__)
#define DIAG_PRINTF(format_index, first_arg) \
	__attribute__((format(printf, format_index, first_arg)))
#else
#define DIAG_PRINTF(format_index, first_arg)
#endif

void diagnostics_set_format(enum diagnostics_format format);
enum diagnostics_format diagnostics_get_format(void);
int diagnostics_json_enabled(void);
void diagnostics_set_mode(enum diagnostics_mode mode);
enum diagnostics_mode diagnostics_get_mode(void);
const char *diagnostics_mode_name(enum diagnostics_mode mode);

void diag_error(const char *code, const char *next, const char *fmt, ...)
	DIAG_PRINTF(3, 4);
void diag_warning(const char *code, const char *fmt, ...) DIAG_PRINTF(2, 3);
void diag_info(const char *fmt, ...) DIAG_PRINTF(1, 2);
void diag_debug(const char *fmt, ...) DIAG_PRINTF(1, 2);

/*
 * Emit the final machine-readable result in JSON diagnostics mode.
 * requested/emitted use -1 for not applicable; complete uses -1 for unknown.
 */
void diagnostics_emit_result(int exit_code, enum diagnostics_status status,
			     long long requested_intervals,
			     long long emitted_intervals, int complete,
			     const char *interrupted_by);

#endif /* ARMSTAT_DIAGNOSTICS_H */
