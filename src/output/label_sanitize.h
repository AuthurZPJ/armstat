/* SPDX-License-Identifier: GPL-2.0 */
#ifndef ARMSTAT_LABEL_SANITIZE_H
#define ARMSTAT_LABEL_SANITIZE_H

#include <stddef.h>

/*
 * Sanitize a discovered sensor label for a human text header.
 *
 * ASCII control characters, spaces, and tabs become '_'; output is truncated
 * to 31 bytes plus NUL.  The caller chooses a fallback when the result is
 * empty.  This mirrors the historical columns.c behavior byte-for-byte.
 */
static inline void sanitize_summary_label(const char *label, char *out,
					  size_t out_len)
{
	size_t length = 0;

	if (!out || out_len == 0)
		return;
	if (label) {
		for (const unsigned char *p = (const unsigned char *)label;
		     *p && length + 1 < out_len && length < 31; p++) {
			unsigned char c = *p;

			if (c < 0x20 || c == 0x7f || c == ' ' || c == '\t')
				c = '_';
			out[length++] = (char)c;
		}
	}
	out[length] = '\0';
}

#endif /* ARMSTAT_LABEL_SANITIZE_H */
