/* SPDX-License-Identifier: GPL-2.0 */
/*
 * diagnostics.c - structured stderr diagnostics and final result event
 */

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>

#include "diagnostics.h"
#include "formatter_machine.h"

static enum diagnostics_format current_format = DIAGNOSTICS_TEXT;
static enum diagnostics_mode current_mode = DIAGNOSTICS_MODE_CLI;

void diagnostics_set_format(enum diagnostics_format format)
{
	current_format = format;
}

enum diagnostics_format diagnostics_get_format(void)
{
	return current_format;
}

int diagnostics_json_enabled(void)
{
	return current_format == DIAGNOSTICS_JSON;
}

void diagnostics_set_mode(enum diagnostics_mode mode)
{
	current_mode = mode;
}

enum diagnostics_mode diagnostics_get_mode(void)
{
	return current_mode;
}

const char *diagnostics_mode_name(enum diagnostics_mode mode)
{
	switch (mode) {
	case DIAGNOSTICS_MODE_HELP:
		return "help";
	case DIAGNOSTICS_MODE_VERSION:
		return "version";
	case DIAGNOSTICS_MODE_LIST:
		return "list";
	case DIAGNOSTICS_MODE_PROBE:
		return "probe";
	case DIAGNOSTICS_MODE_DUMP_RAW:
		return "dump-raw";
	case DIAGNOSTICS_MODE_INTERVAL:
		return "interval";
	case DIAGNOSTICS_MODE_COMMAND:
		return "command";
	case DIAGNOSTICS_MODE_BUNDLE:
		return "bundle";
	default:
		return "cli";
	}
}

static char *format_message(const char *fmt, va_list args) DIAG_PRINTF(1, 0);

static char *format_message(const char *fmt, va_list args)
{
	va_list copy;
	int length;
	char *message;

	va_copy(copy, args);
	length = vsnprintf(NULL, 0, fmt, copy);
	va_end(copy);
	if (length < 0)
		return NULL;
	message = malloc((size_t)length + 1);
	if (!message)
		return NULL;
	if (vsnprintf(message, (size_t)length + 1, fmt, args) < 0) {
		free(message);
		return NULL;
	}
	return message;
}

static void write_json_string_field(const char *name, const char *value)
{
	fputs(",\"", stderr);
	fputs(name, stderr);
	fputs("\":", stderr);
	machine_write_json_string(stderr, value);
}

void diag_error(const char *code, const char *next, const char *fmt, ...)
{
	va_list args;
	char *message;

	va_start(args, fmt);
	message = format_message(fmt, args);
	va_end(args);
	if (!message) {
		fputs("Error: diagnostic formatting failed\n", stderr);
		return;
	}

	if (!diagnostics_json_enabled()) {
		fprintf(stderr, "Error: %s\n", message);
		if (next && *next)
			fprintf(stderr, "  Next: %s\n", next);
		free(message);
		return;
	}

	fprintf(stderr, "{\"diagnostic_schema_version\":%d,\"level\":\"error\"",
		DIAGNOSTIC_SCHEMA_VERSION);
	write_json_string_field("code", code ? code : "error");
	write_json_string_field("message", message);
	fputs(",\"next\":", stderr);
	if (next && *next)
		machine_write_json_string(stderr, next);
	else
		fputs("null", stderr);
	fputs("}\n", stderr);
	free(message);
}

void diag_warning(const char *code, const char *fmt, ...)
{
	va_list args;
	char *message;

	va_start(args, fmt);
	message = format_message(fmt, args);
	va_end(args);
	if (!message) {
		fputs("Warning: diagnostic formatting failed\n", stderr);
		return;
	}

	if (!diagnostics_json_enabled()) {
		fprintf(stderr, "Warning: %s\n", message);
		free(message);
		return;
	}

	fprintf(stderr, "{\"diagnostic_schema_version\":%d,\"level\":\"warning\"",
		DIAGNOSTIC_SCHEMA_VERSION);
	write_json_string_field("code", code ? code : "warning");
	write_json_string_field("message", message);
	fputs("}\n", stderr);
	free(message);
}

static void diag_message(const char *level, const char *fmt, va_list args)
	DIAG_PRINTF(2, 0);

static void diag_message(const char *level, const char *fmt, va_list args)
{
	char *message;

	message = format_message(fmt, args);
	if (!message) {
		fprintf(stderr, "diagnostic formatting failed (%s)\n", level);
		return;
	}

	if (!diagnostics_json_enabled()) {
		fprintf(stderr, "%s\n", message);
		free(message);
		return;
	}

	fprintf(stderr, "{\"diagnostic_schema_version\":%d,\"level\":",
		DIAGNOSTIC_SCHEMA_VERSION);
	machine_write_json_string(stderr, level);
	write_json_string_field("message", message);
	fputs("}\n", stderr);
	free(message);
}

void diag_info(const char *fmt, ...)
{
	va_list args;

	va_start(args, fmt);
	diag_message("info", fmt, args);
	va_end(args);
}

void diag_debug(const char *fmt, ...)
{
	va_list args;

	va_start(args, fmt);
	diag_message("debug", fmt, args);
	va_end(args);
}

void diagnostics_emit_result(int exit_code, enum diagnostics_status status,
			     long long requested_intervals,
			     long long emitted_intervals, int complete,
			     const char *interrupted_by)
{
	const char *status_name;

	if (!diagnostics_json_enabled())
		return;

	switch (status) {
	case DIAGNOSTICS_STATUS_OK:
		status_name = "ok";
		break;
	case DIAGNOSTICS_STATUS_INTERRUPTED:
		status_name = "interrupted";
		break;
	default:
		status_name = "error";
		break;
	}

	fprintf(stderr,
		"{\"diagnostic_schema_version\":%d,\"level\":\"result\","
		"\"status\":\"%s\",\"exit_code\":%d,\"mode\":",
		DIAGNOSTIC_SCHEMA_VERSION, status_name, exit_code);
	machine_write_json_string(stderr, diagnostics_mode_name(current_mode));
	fputs(",\"requested_intervals\":", stderr);
	if (requested_intervals >= 0)
		fprintf(stderr, "%lld", requested_intervals);
	else
		fputs("null", stderr);
	fputs(",\"emitted_intervals\":", stderr);
	if (emitted_intervals >= 0)
		fprintf(stderr, "%lld", emitted_intervals);
	else
		fputs("null", stderr);
	fputs(",\"complete\":", stderr);
	if (complete < 0)
		fputs("null", stderr);
	else
		fputs(complete ? "true" : "false", stderr);
	fputs(",\"interrupted_by\":", stderr);
	if (interrupted_by && *interrupted_by)
		machine_write_json_string(stderr, interrupted_by);
	else
		fputs("null", stderr);
	fputs("}\n", stderr);
}
