/* SPDX-License-Identifier: GPL-2.0 */
/*
 * evidence.c - evidence bundle directory, sidecars, and manifest
 */

#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "armstat_cli.h"
#include "diagnostics.h"
#include "evidence.h"
#include "formatter.h"
#include "formatter_machine.h"

#ifndef PATH_MAX
#define PATH_MAX ARMSTAT_BUNDLE_PATH_MAX
#endif

static const char *format_name(int format)
{
	switch (format) {
	case FORMAT_JSON:
		return "json";
	case FORMAT_NDJSON:
		return "ndjson";
	case FORMAT_CSV:
		return "csv";
	default:
		return "text";
	}
}

static const char *capture_filename(int format)
{
	switch (format) {
	case FORMAT_JSON:
		return "capture.json";
	case FORMAT_NDJSON:
		return "capture.ndjson";
	case FORMAT_CSV:
		return "capture.csv";
	default:
		return "capture.txt";
	}
}

static int join_path(char *buffer, size_t size, const char *directory,
		     const char *name)
{
	int written = snprintf(buffer, size, "%s/%s", directory, name);

	return written < 0 || (size_t)written >= size ? -1 : 0;
}

int evidence_bundle_create(struct evidence_bundle *bundle,
			   const char *directory, int format)
{
	const char *capture_name = capture_filename(format);

	memset(bundle, 0, sizeof(*bundle));
	bundle->capture_name = capture_name;
	if (!directory || !*directory) {
		diag_error("bundle.directory", "provide a new directory path",
			   "bundle directory must not be empty");
		return -1;
	}
	if (snprintf(bundle->directory, sizeof(bundle->directory), "%s",
		     directory) >= (int)sizeof(bundle->directory)) {
		diag_error("bundle.path_too_long", "use a shorter directory path",
			   "bundle directory path is too long");
		return -1;
	}
	if (join_path(bundle->capture_path, sizeof(bundle->capture_path),
		      directory, capture_name) < 0 ||
	    join_path(bundle->probe_path, sizeof(bundle->probe_path),
		      directory, "probe.json") < 0 ||
	    join_path(bundle->fields_path, sizeof(bundle->fields_path),
		      directory, "fields.json") < 0 ||
	    join_path(bundle->version_path, sizeof(bundle->version_path),
		      directory, "version.txt") < 0 ||
	    join_path(bundle->manifest_path, sizeof(bundle->manifest_path),
		      directory, "manifest.json") < 0) {
		diag_error("bundle.path_too_long", "use a shorter directory path",
			   "bundle output path is too long");
		return -1;
	}

	if (mkdir(directory, 0755) < 0) {
		if (errno == EEXIST)
			diag_error("bundle.exists",
				   "choose a new directory path; existing directories are not overwritten",
				   "bundle directory '%s' already exists",
				   directory);
		else
			diag_error("bundle.mkdir",
				   "ensure the parent directory exists and is writable",
				   "cannot create bundle directory '%s': %s",
				   directory, strerror(errno));
		return -1;
	}
	bundle->created = 1;
	return 0;
}

void evidence_bundle_cleanup_partial(struct evidence_bundle *bundle)
{
	if (!bundle || !bundle->created)
		return;
	unlink(bundle->capture_path);
	unlink(bundle->probe_path);
	unlink(bundle->fields_path);
	unlink(bundle->version_path);
	unlink(bundle->manifest_path);
	rmdir(bundle->directory);
	bundle->created = 0;
}

int evidence_bundle_write_fields(const struct evidence_bundle *bundle)
{
	FILE *file = fopen(bundle->fields_path, "w");

	if (!file) {
		diag_error("bundle.fields_open",
			   "ensure the bundle directory is writable",
			   "cannot open fields sidecar '%s': %s",
			   bundle->fields_path, strerror(errno));
		return -1;
	}
	list_counters_json_to(file);
	if (ferror(file) || fclose(file) != 0) {
		diag_error("bundle.fields_write", NULL,
			   "failed to write fields sidecar '%s'",
			   bundle->fields_path);
		return -1;
	}
	return 0;
}

int evidence_bundle_write_version(const struct evidence_bundle *bundle)
{
	FILE *file = fopen(bundle->version_path, "w");

	if (!file) {
		diag_error("bundle.version_open",
			   "ensure the bundle directory is writable",
			   "cannot open version sidecar '%s': %s",
			   bundle->version_path, strerror(errno));
		return -1;
	}
	write_version_report(file);
	if (ferror(file) || fclose(file) != 0) {
		diag_error("bundle.version_write", NULL,
			   "failed to write version sidecar '%s'",
			   bundle->version_path);
		return -1;
	}
	return 0;
}

static void write_manifest_command(FILE *file, int argc, char *argv[])
{
	fputs("  \"command\": [", file);
	for (int i = 0; i < argc; i++) {
		if (i)
			fputs(", ", file);
		machine_write_json_string(file, argv[i] ? argv[i] : "");
	}
	fputs("],\n", file);
}

int evidence_bundle_write_manifest(const struct evidence_bundle *bundle,
				   int argc, char *argv[], int format,
				   long long requested_intervals,
				   unsigned long long emitted_intervals,
				   int complete, int exit_code,
				   const char *interrupted_by)
{
	char temporary[ARMSTAT_BUNDLE_PATH_MAX + 16];
	struct tm *utc;
	time_t now = time(NULL);
	FILE *file;
	bool interrupted = interrupted_by && *interrupted_by;
	bool capture_complete = complete && exit_code == 0;
	const char *status = exit_code == 0 ? "ok" : "error";

	if (interrupted && requested_intervals > 0 &&
	    emitted_intervals < (unsigned long long)requested_intervals)
		status = "interrupted";
	if (snprintf(temporary, sizeof(temporary), "%s.tmp",
		     bundle->manifest_path) >= (int)sizeof(temporary)) {
		diag_error("bundle.path_too_long", "use a shorter directory path",
			   "bundle manifest path is too long");
		return -1;
	}
	file = fopen(temporary, "w");
	if (!file) {
		diag_error("bundle.manifest_open",
			   "ensure the bundle directory is writable",
			   "cannot open manifest '%s': %s",
			   bundle->manifest_path, strerror(errno));
		return -1;
	}
	utc = gmtime(&now);
	fputs("{\n  \"manifest_schema_version\": 1,\n", file);
	fputs("  \"armstat_version\": ", file);
	machine_write_json_string(file, armstat_version_string());
	fputs(",\n  \"mode\": \"bundle\",\n", file);
	fputs("  \"status\": ", file);
	machine_write_json_string(file, status);
	fprintf(file, ",\n  \"exit_code\": %d,\n", exit_code);
	fprintf(file, "  \"created_at_unix\": %lld,\n", (long long)now);
	fputs("  \"created_at_utc\": ", file);
	if (utc) {
		char timestamp[32];

		strftime(timestamp, sizeof(timestamp), "%Y-%m-%dT%H:%M:%SZ",
			 utc);
		machine_write_json_string(file, timestamp);
	} else {
		fputs("null", file);
	}
	fputs(",\n", file);
	write_manifest_command(file, argc, argv);
	fputs("  \"capture\": {\n", file);
	fputs("    \"file\": ", file);
	machine_write_json_string(file, bundle->capture_name);
	fputs(",\n    \"format\": ", file);
	machine_write_json_string(file, format_name(format));
	fputs(",\n    \"schema_version\": ", file);
	if (format == FORMAT_TEXT)
		fputs("null", file);
	else
		fputs("9", file);
	fprintf(file, ",\n    \"requested_intervals\": %lld,\n",
		requested_intervals);
	fprintf(file, "    \"emitted_intervals\": %llu,\n",
		emitted_intervals);
	fprintf(file, "    \"complete\": %s,\n",
		capture_complete ? "true" : "false");
	fputs("    \"interrupted_by\": ", file);
	if (interrupted)
		machine_write_json_string(file, interrupted_by);
	else
		fputs("null", file);
	fputs("\n  },\n  \"probe\": {\"file\": \"probe.json\", \"schema_version\": 2, \"status\": \"ok\"},\n",
	      file);
	fputs("  \"fields\": {\"file\": \"fields.json\", \"list_schema_version\": 2, \"status\": \"ok\"},\n",
	      file);
	fputs("  \"version_file\": \"version.txt\",\n", file);
	fputs("  \"diagnostics\": ", file);
	machine_write_json_string(file,
				  diagnostics_json_enabled() ? "json" : "text");
	fputs("\n}\n", file);
	if (ferror(file) || fclose(file) != 0) {
		unlink(temporary);
		diag_error("bundle.manifest_write", NULL,
			   "failed to write manifest '%s'",
			   bundle->manifest_path);
		return -1;
	}
	if (rename(temporary, bundle->manifest_path) < 0) {
		unlink(temporary);
		diag_error("bundle.manifest_write", NULL,
			   "failed to publish manifest '%s': %s",
			   bundle->manifest_path, strerror(errno));
		return -1;
	}
	return 0;
}
