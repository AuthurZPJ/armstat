/* SPDX-License-Identifier: GPL-2.0 */
/*
 * ARM CPU frequency monitoring
 *
 * Current-frequency fds share a runtime budget with cpuidle counters; a single
 * devfreq source may also retain its fd. Per-CPU readings remain independent.
 *
 * Selected min/max and boost configuration reads use ephemeral descriptors.
 * Unavailable numeric sources use bounded retry backoff. Governor is a slow
 * string read. The one global boost fallback is read once per sampling cycle.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <dirent.h>
#include <fcntl.h>
#include <ctype.h>
#include <limits.h>
#include <stdint.h>
#include <strings.h>
#include <errno.h>

#include "cpufreq.h"
#include "collector.h"
#include "cpu_inventory.h"
#include "sysfs_util.h"

static int cpu_count;
static struct sysfs_counter_cache *cur_freq_cache;
static struct sysfs_counter_cache *min_freq_cache;
static struct sysfs_counter_cache *max_freq_cache;
static struct sysfs_counter_cache *boost_cache;
static int cur_freq_fd_open_count;
static int cur_freq_fd_cap;

struct cpufreq_policy_identity {
	dev_t device;
	ino_t inode;
	unsigned long long verified_sweep;
	unsigned long long generation;
	int representative;
	int valid;
};

static struct cpufreq_policy_identity *policy_identity;
static unsigned long long config_sweep;

struct cpufreq_policy_index {
	dev_t device;
	ino_t inode;
	int representative;
	int occupied;
};

static struct cpufreq_policy_index *policy_index;
static unsigned int policy_index_size;
static int policy_index_ready;

/*
 * Sysfs component names can legitimately be much longer than the handful of
 * characters we usually see in practice (for example devfreq device names).
 * Keep path buffers comfortably above NAME_MAX-derived worst cases so glibc's
 * fortified snprintf checks do not warn about truncation.
 */
#define CPUFREQ_SYSFS_PATH_LEN 512
#define CPUFREQ_NAME_LEN 256
#define CPUFREQ_MAX_CANDIDATES 16

struct uncore_devfreq_candidate {
	char name[CPUFREQ_NAME_LEN];
	int hisi_uid; /* -1 for a legacy keyword match */
};

static char uncore_freq_path[MAX_UNCORE_FREQS][CPUFREQ_SYSFS_PATH_LEN];
static char uncore_freq_device[MAX_UNCORE_FREQS][CPUFREQ_NAME_LEN];
static char uncore_freq_candidate_devices[CPUFREQ_MAX_CANDIDATES][CPUFREQ_NAME_LEN];
static int uncore_freq_candidate_count;
static struct sysfs_counter_cache uncore_freq_cache[MAX_UNCORE_FREQS];
static struct sysfs_counter_cache global_boost_cache = { .fd = -1 };
static int uncore_freq_fd_count;
static int uncore_freq_available[MAX_UNCORE_FREQS];
static int uncore_freq_caches_ready;
static int global_boost_read;
static int global_boost_status;
static unsigned long long global_boost_value;

static void ensure_uncore_freq_caches_ready(void);
static void reset_uncore_freq_caches(void);

void cpufreq_begin_sample(void)
{
	global_boost_read = 0;
}

static void rebuild_policy_index(void)
{
	if (!policy_index_ready)
		return;
	memset(policy_index, 0, policy_index_size * sizeof(*policy_index));
	for (int i = 0; i < cpu_count; i++) {
		struct cpufreq_policy_identity *identity = &policy_identity[i];
		uint64_t hash;
		unsigned int slot;

		identity->representative = i;
		if (!identity->valid)
			continue;
		hash = (uint64_t)identity->device * UINT64_C(11400714819323198485) ^
			(uint64_t)identity->inode * UINT64_C(14029467366897019727);
		hash ^= hash >> 32;
		slot = (unsigned int)hash & (policy_index_size - 1);
		while (policy_index[slot].occupied) {
			if (policy_index[slot].device == identity->device &&
			    policy_index[slot].inode == identity->inode)
				break;
			slot = (slot + 1) & (policy_index_size - 1);
		}
		if (policy_index[slot].occupied) {
			identity->representative = policy_index[slot].representative;
		} else {
			policy_index[slot].occupied = 1;
			policy_index[slot].device = identity->device;
			policy_index[slot].inode = identity->inode;
			policy_index[slot].representative = i;
		}
	}
}

void cpufreq_begin_config_sweep(void)
{
	if (++config_sweep == 0) {
		config_sweep = 1;
		for (int i = 0; i < cpu_count; i++)
			policy_identity[i].verified_sweep = 0;
	}
	rebuild_policy_index();
}

static void verify_config_policy(int tracked_idx)
{
	struct cpufreq_policy_identity *identity = &policy_identity[tracked_idx];
	struct stat st;
	char path[CPUFREQ_SYSFS_PATH_LEN];
	int cpu_id = get_cpu_id_by_tracked_idx(tracked_idx);
	int valid;
	int changed;

	if (identity->verified_sweep == config_sweep)
		return;
	cpu_sysfs_path(cpu_id, "cpufreq", path, sizeof(path));
	valid = stat(path, &st) == 0 && S_ISDIR(st.st_mode);
	changed = valid != identity->valid || (valid &&
		(identity->device != st.st_dev || identity->inode != st.st_ino));
	if (changed) {
		identity->generation++;
		/* A replacement policy must not inherit old fds or negative backoff. */
		sysfs_counter_close(&cur_freq_cache[tracked_idx], &cur_freq_fd_open_count);
		sysfs_counter_init(&min_freq_cache[tracked_idx]);
		sysfs_counter_init(&max_freq_cache[tracked_idx]);
		sysfs_counter_init(&boost_cache[tracked_idx]);
	}
	identity->valid = valid;
	identity->device = valid ? st.st_dev : 0;
	identity->inode = valid ? st.st_ino : 0;
	identity->verified_sweep = config_sweep;
	if (changed)
		rebuild_policy_index();
}

int cpufreq_config_group_matches(int tracked_idx, int representative)
{
	struct cpufreq_policy_identity *identity;
	struct cpufreq_policy_identity *other;

	if (!policy_identity || tracked_idx < 0 || tracked_idx >= cpu_count ||
	    representative < 0 || representative >= cpu_count)
		return 0;
	if (tracked_idx == representative)
		return 1;
	identity = &policy_identity[tracked_idx];
	other = &policy_identity[representative];
	return identity->valid && other->valid &&
		identity->device == other->device && identity->inode == other->inode;
}

int get_cpufreq_config_representative(int tracked_idx)
{
	int representative;

	if (!policy_identity || tracked_idx < 0 || tracked_idx >= cpu_count)
		return tracked_idx;
	verify_config_policy(tracked_idx);
	if (!policy_identity[tracked_idx].valid)
		return tracked_idx;
	/* Replacement identities rebuild the index before trying the next owner. */
	for (int attempts = 0; attempts < cpu_count; attempts++) {
		representative = policy_identity[tracked_idx].representative;
		verify_config_policy(representative);
		if (cpufreq_config_group_matches(tracked_idx, representative))
			return representative;
	}
	return tracked_idx;
}

unsigned long long get_cpufreq_config_generation(int tracked_idx)
{
	return policy_identity && tracked_idx >= 0 && tracked_idx < cpu_count ?
		policy_identity[tracked_idx].generation : 0;
}

void configure_cpufreq_fd_cache(int fd_cap, int collect_current)
{
	cur_freq_fd_cap = fd_cap > 0 && collect_current ? fd_cap : 0;
	if (!cur_freq_cache)
		return;
	for (int i = cpu_count - 1; i >= 0 &&
	     cur_freq_fd_open_count > cur_freq_fd_cap; i--)
		sysfs_counter_close(&cur_freq_cache[i], &cur_freq_fd_open_count);
}

int get_cpufreq_cached_fd_count(void)
{
	return cur_freq_fd_open_count + uncore_freq_fd_count;
}

static void lowercase_cstring(char *dst, size_t dst_size, const char *src)
{
	size_t i;

	if (!dst || dst_size == 0)
		return;

	if (!src) {
		dst[0] = '\0';
		return;
	}

	for (i = 0; i + 1 < dst_size && src[i] != '\0'; i++)
		dst[i] = (char)tolower((unsigned char)src[i]);
	dst[i] = '\0';
}

static int devfreq_name_looks_like_uncore(const char *name)
{
	static const struct {
		const char *word;
		int token_boundary;
	} keywords[] = {
		{ "uncore", 0 },
		{ "interconnect", 0 },
		{ "fabric", 0 },
		{ "ccix", 0 },
		{ "noc", 1 },
		{ "cci", 1 },
		{ "ccn", 1 },
		{ "cmn", 1 },
	};
	char lower_name[CPUFREQ_NAME_LEN];

	if (!name || !*name)
		return 0;

	lowercase_cstring(lower_name, sizeof(lower_name), name);
	for (size_t i = 0; i < sizeof(keywords) / sizeof(keywords[0]); i++) {
		const char *word = keywords[i].word;
		size_t word_len = strlen(word);
		const char *match = lower_name;

		while ((match = strstr(match, word)) != NULL) {
			int before_ok = match == lower_name ||
				!isalnum((unsigned char)match[-1]);
			int after_ok = !match[word_len] ||
				!isalpha((unsigned char)match[word_len]);

			if (!keywords[i].token_boundary ||
			    (before_ok && after_ok))
				return 1;
			match += word_len;
		}
	}

	return 0;
}

/*
 * Parse the ACPI UID suffix of a HiSilicon uncore devfreq device name
 * (HISI04F1:00 .. HISI04F1:ff).  Return 1 when the name has the HISI04F1
 * prefix and a two-digit hexadecimal UID, even when the UID is outside the
 * four exposed field slots; such devices still appear in probe candidates.
 */
static int parse_hisi_uncore_uid(const char *name, int *uid)
{
	static const char prefix[] = "HISI04F1:";
	const char *suffix;
	char *end;
	long value;

	if (!name || !uid ||
	    strncasecmp(name, prefix, sizeof(prefix) - 1) != 0)
		return 0;
	suffix = name + sizeof(prefix) - 1;
	if (!isxdigit((unsigned char)suffix[0]) ||
	    !isxdigit((unsigned char)suffix[1]) || suffix[2] != '\0')
		return 0;
	errno = 0;
	value = strtol(suffix, &end, 16);
	if (errno == ERANGE || end != suffix + 2 || value < 0 || value > 0xff)
		return 0;
	*uid = (int)value;
	return 1;
}

static int compare_uncore_candidates(const void *left, const void *right)
{
	const struct uncore_devfreq_candidate *a = left;
	const struct uncore_devfreq_candidate *b = right;

	return strcmp(a->name, b->name);
}

static int compare_uncore_candidate_names(const void *left, const void *right)
{
	return strcmp((const char *)left, (const char *)right);
}

static void assign_uncore_slot_at(int slot, const char *device,
				  const char *devfreq_root)
{
	if (slot < 0 || slot >= MAX_UNCORE_FREQS || !device || !*device)
		return;

	copy_cstring(uncore_freq_device[slot],
		     sizeof(uncore_freq_device[slot]), device);
	snprintf(uncore_freq_path[slot], sizeof(uncore_freq_path[slot]),
		 "%s/%s/cur_freq", devfreq_root, device);
	uncore_freq_available[slot] = 1;
}

static int uncore_devfreq_entry_matches(const char *devfreq_root,
					const char *name, int *hisi_uid)
{
	char path[CPUFREQ_SYSFS_PATH_LEN];
	int uid = -1;

	if (!name || name[0] == '.')
		return 0;
	snprintf(path, sizeof(path), "%s/%s/cur_freq",
		 devfreq_root, name);
	if (!sysfs_path_exists(path))
		return 0;
	if (parse_hisi_uncore_uid(name, &uid)) {
		if (hisi_uid)
			*hisi_uid = uid;
		return 1;
	}
	if (devfreq_name_looks_like_uncore(name)) {
		if (hisi_uid)
			*hisi_uid = -1;
		return 1;
	}
	return 0;
}

static int discover_uncore_freq_source_at(const char *devfreq_root)
{
	struct uncore_devfreq_candidate *candidates = NULL;
	DIR *dir;
	struct dirent *entry;
	int stored = 0;
	int total = 0;
	int found = 0;

	uncore_freq_candidate_count = 0;
	memset(uncore_freq_candidate_devices, 0,
	       sizeof(uncore_freq_candidate_devices));
	memset(uncore_freq_path, 0, sizeof(uncore_freq_path));
	memset(uncore_freq_device, 0, sizeof(uncore_freq_device));
	memset(uncore_freq_available, 0, sizeof(uncore_freq_available));
	reset_uncore_freq_caches();

	dir = opendir(devfreq_root);
	if (!dir)
		return -1;

	while ((entry = readdir(dir)) != NULL) {
		if (uncore_devfreq_entry_matches(devfreq_root,
						 entry->d_name, NULL))
			total++;
	}
	if (total <= 0) {
		closedir(dir);
		return -1;
	}
	candidates = calloc((size_t)total, sizeof(*candidates));
	if (!candidates) {
		closedir(dir);
		return -1;
	}
	rewinddir(dir);
	while ((entry = readdir(dir)) != NULL && stored < total) {
		int hisi_uid = -1;

		if (!uncore_devfreq_entry_matches(devfreq_root,
						  entry->d_name, &hisi_uid))
			continue;
		copy_cstring(candidates[stored].name,
			     sizeof(candidates[stored].name),
			     entry->d_name);
		candidates[stored].hisi_uid = hisi_uid;
		stored++;
	}
	closedir(dir);
	uncore_freq_candidate_count = total;

	if (stored > 0) {
		qsort(candidates, (size_t)stored, sizeof(candidates[0]),
		      compare_uncore_candidates);

		/* HISI04F1:<uid> devices own their UID slot first. */
		for (int i = 0; i < stored; i++) {
			int uid = candidates[i].hisi_uid;

			if (uid >= 0 && uid < MAX_UNCORE_FREQS &&
			    !uncore_freq_available[uid])
				assign_uncore_slot_at(uid, candidates[i].name,
						      devfreq_root);
		}

		/* Legacy keyword matches fill remaining slots in sorted name order. */
		for (int i = 0; i < stored; i++) {
			int slot = -1;

			if (candidates[i].hisi_uid >= 0)
				continue;
			for (int candidate_slot = 0;
			     candidate_slot < MAX_UNCORE_FREQS;
			     candidate_slot++) {
				if (!uncore_freq_available[candidate_slot]) {
					slot = candidate_slot;
					break;
				}
			}
			if (slot >= 0)
				assign_uncore_slot_at(slot, candidates[i].name,
						      devfreq_root);
		}

		/*
		 * Probe candidates are capped at 16, but must include every device
		 * exposed in a UID slot even when >16 legacy names sort ahead of it.
		 */
		int candidate_slots = 0;
		for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
			const char *name;
			int duplicate = 0;

			if (!uncore_freq_available[uid])
				continue;
			name = uncore_freq_device[uid];
			for (int i = 0; i < candidate_slots; i++) {
				if (strcmp(uncore_freq_candidate_devices[i],
					   name) == 0) {
					duplicate = 1;
					break;
				}
			}
			if (duplicate ||
			    candidate_slots >= CPUFREQ_MAX_CANDIDATES)
				continue;
			copy_cstring(
				uncore_freq_candidate_devices[candidate_slots],
				sizeof(uncore_freq_candidate_devices[
					candidate_slots]),
				name);
			candidate_slots++;
		}
		for (int i = 0;
		     i < stored && candidate_slots < CPUFREQ_MAX_CANDIDATES;
		     i++) {
			int duplicate = 0;

			for (int j = 0; j < candidate_slots; j++) {
				if (strcmp(uncore_freq_candidate_devices[j],
					   candidates[i].name) == 0) {
					duplicate = 1;
					break;
				}
			}
			if (duplicate)
				continue;
			copy_cstring(
				uncore_freq_candidate_devices[candidate_slots],
				sizeof(uncore_freq_candidate_devices[
					candidate_slots]),
				candidates[i].name);
			candidate_slots++;
		}
		qsort(uncore_freq_candidate_devices, (size_t)candidate_slots,
		      sizeof(uncore_freq_candidate_devices[0]),
		      compare_uncore_candidate_names);

		for (int i = 0; i < MAX_UNCORE_FREQS; i++) {
			if (uncore_freq_available[i])
				found = 1;
		}
	}
	free(candidates);
	return found ? 0 : -1;
}

static int discover_uncore_freq_source(void)
{
	return discover_uncore_freq_source_at("/sys/class/devfreq");
}

int get_uncore_freq_candidate_count(void)
{
	return uncore_freq_candidate_count;
}

const char *get_uncore_freq_candidate_device(int index)
{
	if (index < 0 || index >= uncore_freq_candidate_count ||
	    index >= CPUFREQ_MAX_CANDIDATES)
		return NULL;
	return uncore_freq_candidate_devices[index];
}

int has_uncore_freq_uid(int uid)
{
	return uid >= 0 && uid < MAX_UNCORE_FREQS &&
	       uncore_freq_available[uid];
}

const char *get_uncore_freq_device_name_uid(int uid)
{
	return has_uncore_freq_uid(uid) ? uncore_freq_device[uid] : NULL;
}

int get_cpufreq_probe_info(struct cpufreq_probe_info *info)
{
	char path[CPUFREQ_SYSFS_PATH_LEN];
	char buf[64];
	int cpu_id;

	if (!info)
		return -1;

	memset(info, 0, sizeof(*info));
	info->cpu_id = -1;
	cpu_id = get_cpu_id_by_tracked_idx(0);
	if (cpu_id < 0)
		return -1;

	info->cpu_id = cpu_id;
	info->cpu_available = 1;
	if (cpu_sysfs_path(cpu_id, "cpufreq/scaling_driver", path,
			   sizeof(path)) == 0) {
		char *driver = sysfs_read_str(path, buf, sizeof(buf));

		if (driver && *driver)
			copy_cstring(info->driver, sizeof(info->driver), driver);
	}
	if (cpu_sysfs_path(cpu_id, "cpufreq/cpuinfo_cur_freq", path,
			   sizeof(path)) == 0)
		info->cpuinfo_cur_freq_available = sysfs_path_exists(path);
	if (cpu_sysfs_path(cpu_id, "cpufreq/scaling_cur_freq", path,
			   sizeof(path)) == 0)
		info->scaling_cur_freq_available = sysfs_path_exists(path);

	return 0;
}

int read_cpu_freq(int tracked_idx, unsigned int *freq)
{
	char path[CPUFREQ_SYSFS_PATH_LEN];
	const char *source_path = NULL;
	unsigned long long freq_raw = 0;
	int cpu_id;

	if (!freq || tracked_idx < 0 || tracked_idx >= cpu_count)
		return -1;

	cpu_id = get_cpu_id_by_tracked_idx(tracked_idx);
	if (cpu_id < 0)
		return -1;

	if (cur_freq_cache && cur_freq_cache[tracked_idx].fd < 0) {
		cpu_sysfs_path(cpu_id, "cpufreq/cpuinfo_cur_freq", path, sizeof(path));
		source_path = path;
	}
	if (!cur_freq_cache ||
	    sysfs_counter_read(&cur_freq_cache[tracked_idx], source_path, &freq_raw,
			       &cur_freq_fd_open_count, cur_freq_fd_cap) < 0 ||
	    freq_raw == 0 || freq_raw > UINT_MAX)
		return -1;

	*freq = (unsigned int)freq_raw;
	return 0;
}

int read_cpu_min_max_freq_selected(int tracked_idx,
				 unsigned int *min, int *min_valid,
				 unsigned int *max, int *max_valid,
				 int read_min, int read_max)
{
	char path[CPUFREQ_SYSFS_PATH_LEN];
	unsigned long long raw = 0;
	int cpu_id;

	if (!min || !min_valid || !max || !max_valid)
		return -1;
	*min = 0;
	*max = 0;
	*min_valid = 0;
	*max_valid = 0;

	cpu_id = get_cpu_id_by_tracked_idx(tracked_idx);
	if (cpu_id < 0 || tracked_idx < 0 || tracked_idx >= cpu_count)
		return -1;

	cpu_sysfs_path(cpu_id, "cpufreq/scaling_min_freq", path, sizeof(path));
	if (read_min && min_freq_cache &&
	    sysfs_counter_read(&min_freq_cache[tracked_idx], path, &raw,
			       NULL, 0) == 0 && raw <= UINT_MAX) {
		*min = (unsigned int)raw;
		*min_valid = 1;
	}

	cpu_sysfs_path(cpu_id, "cpufreq/scaling_max_freq", path, sizeof(path));
	if (read_max && max_freq_cache &&
	    sysfs_counter_read(&max_freq_cache[tracked_idx], path, &raw,
			       NULL, 0) == 0 && raw <= UINT_MAX) {
		*max = (unsigned int)raw;
		*max_valid = 1;
	}

	return *min_valid || *max_valid ? 0 : -1;
}

int read_cpu_governor(int tracked_idx, char *governor, size_t len)
{
	char path[CPUFREQ_SYSFS_PATH_LEN];
	char gov_buf[32];
	char *gov;
	int cpu_id;

	if (!governor || len == 0)
		return -1;

	cpu_id = get_cpu_id_by_tracked_idx(tracked_idx);
	if (cpu_id < 0)
		return -1;

	cpu_sysfs_path(cpu_id, "cpufreq/scaling_governor", path, sizeof(path));

	gov = sysfs_read_str(path, gov_buf, sizeof(gov_buf));
	if (!*gov)
		return -1;

	copy_cstring(governor, len, gov);
	return 0;
}

int read_cpu_boost(int tracked_idx, int *boost)
{
	char path[CPUFREQ_SYSFS_PATH_LEN];
	unsigned long long value = 0;
	int cpu_id;

	cpu_id = get_cpu_id_by_tracked_idx(tracked_idx);
	if (!boost || cpu_id < 0 || tracked_idx < 0 || tracked_idx >= cpu_count)
		return -1;

	/* Try per-CPU boost file first */
	cpu_sysfs_path(cpu_id, "cpufreq/boost", path, sizeof(path));
	if (boost_cache &&
	    sysfs_counter_read(&boost_cache[tracked_idx], path, &value,
			       NULL, 0) == 0 && value <= 1) {
		*boost = (int)value;
		return 0;
	}

	/* Fall back to global boost file */
	if (!global_boost_read || !sysfs_counter_sample_active()) {
		global_boost_read = 1;
		global_boost_status = sysfs_counter_read(&global_boost_cache,
			"/sys/devices/system/cpu/cpufreq/boost",
			&global_boost_value, NULL, 0);
	}
	if (global_boost_status == 0 && global_boost_value <= 1) {
		*boost = (int)global_boost_value;
		return 0;
	}

	return -1;
}

/*
 * The cache array is zero-initialized, so initialize fd fields to -1 before
 * any failure-path close.  Re-discovery closes old descriptors first.
 */
static void ensure_uncore_freq_caches_ready(void)
{
	if (uncore_freq_caches_ready)
		return;

	for (int i = 0; i < MAX_UNCORE_FREQS; i++)
		sysfs_counter_init(&uncore_freq_cache[i]);
	uncore_freq_caches_ready = 1;
}

static void reset_uncore_freq_caches(void)
{
	ensure_uncore_freq_caches_ready();
	for (int i = 0; i < MAX_UNCORE_FREQS; i++)
		sysfs_counter_close(&uncore_freq_cache[i],
				    &uncore_freq_fd_count);
}

int read_uncore_freq(int uid, unsigned long long *freq_hz)
{
	unsigned long long value = 0;

	if (!freq_hz || !has_uncore_freq_uid(uid) ||
	    uncore_freq_path[uid][0] == '\0')
		return -1;

	if (sysfs_counter_read(&uncore_freq_cache[uid],
			       uncore_freq_path[uid], &value,
			       &uncore_freq_fd_count, MAX_UNCORE_FREQS) < 0 ||
	    value == 0)
		return -1;

	*freq_hz = value;
	return 0;
}

int has_uncore_freq_support(void)
{
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		if (uncore_freq_available[uid])
			return 1;
	}
	return 0;
}

const char *get_uncore_freq_device_name(void)
{
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		if (uncore_freq_available[uid])
			return uncore_freq_device[uid];
	}
	return NULL;
}

int init_cpufreq(void)
{
	cpu_count = get_tracked_cpu_count();
	if (cpu_count <= 0)
		return -1;

	cur_freq_cache = calloc(cpu_count, sizeof(*cur_freq_cache));
	min_freq_cache = calloc(cpu_count, sizeof(*min_freq_cache));
	max_freq_cache = calloc(cpu_count, sizeof(*max_freq_cache));
	boost_cache = calloc(cpu_count, sizeof(*boost_cache));
	policy_identity = calloc(cpu_count, sizeof(*policy_identity));
	policy_index_size = 1;
	while (policy_index_size < (unsigned int)cpu_count * 2)
		policy_index_size *= 2;
	policy_index = calloc(policy_index_size, sizeof(*policy_index));
	policy_index_ready = 0;
	if (!cur_freq_cache || !min_freq_cache || !max_freq_cache || !boost_cache ||
	    !policy_identity || !policy_index) {
		/* calloc fds are not initialized yet; free without closing fd 0. */
		free(cur_freq_cache);
		free(min_freq_cache);
		free(max_freq_cache);
		free(boost_cache);
		free(policy_identity);
		free(policy_index);
		policy_identity = NULL;
		policy_index = NULL;
		policy_index_size = 0;
		cur_freq_cache = min_freq_cache = max_freq_cache = boost_cache = NULL;
		cpu_count = 0;
		return -1;
	}

	cur_freq_fd_open_count = 0;
	cur_freq_fd_cap = 0;
	for (int i = 0; i < cpu_count; i++) {
		sysfs_counter_init(&cur_freq_cache[i]);
		sysfs_counter_init(&min_freq_cache[i]);
		sysfs_counter_init(&max_freq_cache[i]);
		sysfs_counter_init(&boost_cache[i]);
	}
	config_sweep = 0;
	cpufreq_begin_config_sweep();
	for (int i = 0; i < cpu_count; i++)
		verify_config_policy(i);
	policy_index_ready = 1;
	rebuild_policy_index();

	memset(uncore_freq_path, 0, sizeof(uncore_freq_path));
	memset(uncore_freq_device, 0, sizeof(uncore_freq_device));
	uncore_freq_candidate_count = 0;
	memset(uncore_freq_candidate_devices, 0,
	       sizeof(uncore_freq_candidate_devices));
	memset(uncore_freq_available, 0, sizeof(uncore_freq_available));
	ensure_uncore_freq_caches_ready();
	sysfs_counter_init(&global_boost_cache);
	uncore_freq_fd_count = 0;
	cpufreq_begin_sample();
	discover_uncore_freq_source();

	return 0;
}

int get_cpufreq_tracked_count(void)
{
	return cpu_count;
}

void close_cpufreq(void)
{
	if (cur_freq_cache) {
		for (int i = 0; i < cpu_count; i++) {
			sysfs_counter_close(&cur_freq_cache[i], &cur_freq_fd_open_count);
		}
		free(cur_freq_cache);
		cur_freq_cache = NULL;
	}
	free(min_freq_cache);
	free(max_freq_cache);
	free(boost_cache);
	free(policy_identity);
	free(policy_index);
	policy_identity = NULL;
	policy_index = NULL;
	policy_index_size = 0;
	policy_index_ready = 0;
	config_sweep = 0;
	min_freq_cache = max_freq_cache = boost_cache = NULL;
	cur_freq_fd_open_count = 0;
	cur_freq_fd_cap = 0;

	ensure_uncore_freq_caches_ready();
	for (int i = 0; i < MAX_UNCORE_FREQS; i++)
		sysfs_counter_close(&uncore_freq_cache[i], &uncore_freq_fd_count);
	sysfs_counter_close(&global_boost_cache, NULL);
	cpufreq_begin_sample();
	memset(uncore_freq_available, 0, sizeof(uncore_freq_available));
	memset(uncore_freq_path, 0, sizeof(uncore_freq_path));
	memset(uncore_freq_device, 0, sizeof(uncore_freq_device));
	uncore_freq_candidate_count = 0;
	memset(uncore_freq_candidate_devices, 0,
	       sizeof(uncore_freq_candidate_devices));
	cpu_count = 0;
}
