/* SPDX-License-Identifier: GPL-2.0 */
/*
 * evidence.h - self-contained evidence bundle paths, sidecars, and manifest
 */

#ifndef ARMSTAT_EVIDENCE_H
#define ARMSTAT_EVIDENCE_H

#ifndef ARMSTAT_BUNDLE_PATH_MAX
#define ARMSTAT_BUNDLE_PATH_MAX 4096
#endif

struct evidence_bundle {
	char directory[ARMSTAT_BUNDLE_PATH_MAX];
	char capture_path[ARMSTAT_BUNDLE_PATH_MAX];
	char probe_path[ARMSTAT_BUNDLE_PATH_MAX];
	char fields_path[ARMSTAT_BUNDLE_PATH_MAX];
	char version_path[ARMSTAT_BUNDLE_PATH_MAX];
	char manifest_path[ARMSTAT_BUNDLE_PATH_MAX];
	const char *capture_name;
	int created;
};

int evidence_bundle_create(struct evidence_bundle *bundle,
			   const char *directory, int format);
void evidence_bundle_cleanup_partial(struct evidence_bundle *bundle);
int evidence_bundle_write_fields(const struct evidence_bundle *bundle);
int evidence_bundle_write_version(const struct evidence_bundle *bundle);
int evidence_bundle_write_manifest(const struct evidence_bundle *bundle,
				   int argc, char *argv[], int format,
				   long long requested_intervals,
				   unsigned long long emitted_intervals,
				   int complete, int exit_code,
				   const char *interrupted_by);

#endif /* ARMSTAT_EVIDENCE_H */
