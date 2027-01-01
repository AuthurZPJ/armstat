/* SPDX-License-Identifier: GPL-2.0 */
/*
 * power_sensor.c - Platform power and temperature sensor access
 *
 * Power discovers up to six hwmon "power_meter"/power1_average sources.
 *
 * Temperature discovery always uses labeled thermal_zoneN/temp and hwmon
 * tempN_input sensors, independent of NUMA topology, and exposes up to 16
 * summary slots labeled from the discovered sensor labels.
 *
 * Temperatures are reported only as platform sensor slots, never per CPU.
 * The current platform does not expose reliable per-core power telemetry
 * either, so that capability is intentionally reported as unsupported.
 */

#include <ctype.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/types.h>
#include <dirent.h>
#include <fcntl.h>
#include <limits.h>
#include "power.h"
#include "power_internal.h"
#include "collector.h"
#include "sysfs_util.h"

#define POWER_METER_NAME "power_meter"
#define POWER_METER_FILE "power1_average"
#define POWER_METER_LABEL_FILE "power1_label"
#define TEMP_LABEL_LEN 160
#define TEMP_SOURCE_LEN 16
#define POWER_LABEL_LEN 160

struct power_info {
	char sensor_path[POWER_SYSFS_PATH_LEN];
	char label[POWER_LABEL_LEN];
	int hwmon_index;
	int fd;
};

struct temp_info {
	char sensor_path[POWER_SYSFS_PATH_LEN];
	char label[TEMP_LABEL_LEN];
	char source[TEMP_SOURCE_LEN];
	int present;
	int label_is_fallback;
	int fd;
};

static struct power_info power_meters[MAX_POWER_METERS];
static int power_meter_count;
static int power_meter_candidate_count;
static char power_meter_candidate_paths[POWER_MAX_CANDIDATES][POWER_SYSFS_PATH_LEN];

static struct temp_info temp_sensors[MAX_TEMP_SENSORS];
static int temp_slot_count;
static int temp_sensor_count;
static unsigned int temp_slot_mask;
static int sensor_fds_initialized;

/* ============================================================================
 * SENSOR DISCOVERY
 * ============================================================================ */

static void trim_label(char *text)
{
	char *start = text;
	char *end;

	while (*start && isspace((unsigned char)*start))
		start++;
	end = start + strlen(start);
	while (end > start && isspace((unsigned char)end[-1]))
		end--;
	*end = '\0';
	if (start != text)
		memmove(text, start, (size_t)(end - start) + 1);
}

static void initialize_sensor_fds(void)
{
	if (sensor_fds_initialized)
		return;

	for (int i = 0; i < MAX_POWER_METERS; i++)
		power_meters[i].fd = -1;
	for (int i = 0; i < MAX_TEMP_SENSORS; i++)
		temp_sensors[i].fd = -1;
	sensor_fds_initialized = 1;
}

static void reset_sensor_state(void)
{
	initialize_sensor_fds();

	for (int i = 0; i < MAX_POWER_METERS; i++) {
		if (power_meters[i].fd >= 0)
			close(power_meters[i].fd);
		memset(&power_meters[i], 0, sizeof(power_meters[i]));
		power_meters[i].fd = -1;
	}

	for (int i = 0; i < MAX_TEMP_SENSORS; i++) {
		if (temp_sensors[i].fd >= 0)
			close(temp_sensors[i].fd);
		memset(&temp_sensors[i], 0, sizeof(temp_sensors[i]));
		temp_sensors[i].fd = -1;
	}

	power_meter_count = 0;
	power_meter_candidate_count = 0;
	memset(power_meter_candidate_paths, 0,
	       sizeof(power_meter_candidate_paths));
	temp_slot_count = 0;
	temp_sensor_count = 0;
	temp_slot_mask = 0;
}

static int read_cached_sensor_ull(int *fd, const char *path,
				  unsigned long long *raw)
{
	if (!fd || !path || !raw)
		return -1;

	if (*fd >= 0 && fd_read_ull_checked(*fd, raw) == 0)
		return 0;

	if (*fd >= 0) {
		close(*fd);
		*fd = -1;
	}
	if (sysfs_read_ull_checked(path, raw) < 0)
		return -1;

	/* Best effort: restore the fast-path descriptor after a transient error. */
	*fd = open(path, O_RDONLY | O_CLOEXEC);
	return 0;
}

static int read_cached_sensor_int(int *fd, const char *path, int *value)
{
	if (!fd || !path || !value)
		return -1;

	if (*fd >= 0 && fd_read_int_checked(*fd, value) == 0)
		return 0;
	if (*fd >= 0) {
		close(*fd);
		*fd = -1;
	}
	if (sysfs_read_int_checked(path, value) < 0)
		return -1;

	*fd = open(path, O_RDONLY | O_CLOEXEC);
	return 0;
}

static int read_power_meter_value(int index, long long *power_mw)
{
	unsigned long long raw = 0;
	long long value;

	if (!power_mw || index < 0 || index >= power_meter_count ||
	    !power_meters[index].sensor_path[0])
		return -1;

	if (read_cached_sensor_ull(&power_meters[index].fd,
				   power_meters[index].sensor_path, &raw) < 0)
		return -1;
	if (raw > LLONG_MAX)
		return -1;

	/* hwmon powerN_average is in microwatts; report milliwatts. */
	value = (long long)(raw / 1000);

	*power_mw = value;
	return 0;
}

static int parse_hwmon_index(const char *name)
{
	char *end;
	long value;

	if (!name || strncmp(name, "hwmon", 5) != 0 ||
	    !isdigit((unsigned char)name[5]))
		return -1;
	errno = 0;
	value = strtol(name + 5, &end, 10);
	if (errno == ERANGE || end == name + 5 || *end != '\0' ||
	    value < 0 || value > INT_MAX)
		return -1;
	return (int)value;
}

struct power_candidate {
	char path[POWER_SYSFS_PATH_LEN];
	char label[POWER_LABEL_LEN];
	int hwmon_index;
};

static int compare_power_candidates(const void *left, const void *right)
{
	const struct power_candidate *a = left;
	const struct power_candidate *b = right;

	if (a->hwmon_index != b->hwmon_index)
		return a->hwmon_index < b->hwmon_index ? -1 : 1;
	return strcmp(a->path, b->path);
}

/*
 * Keep the lowest-index candidates in sorted order while scanning the
 * directory. readdir() order is arbitrary, and hwmon numbering is numeric
 * (hwmon2 sorts before hwmon10), so the first POWER_MAX_CANDIDATES entries
 * seen cannot simply be sorted afterwards.
 */
static void insert_power_candidate(struct power_candidate *candidates,
				   int *stored,
				   const struct power_candidate *candidate)
{
	int pos;

	if (*stored < POWER_MAX_CANDIDATES) {
		pos = (*stored)++;
	} else {
		if (compare_power_candidates(candidate,
					     &candidates[*stored - 1]) >= 0)
			return;
		pos = *stored - 1;
	}
	while (pos > 0 &&
	       compare_power_candidates(candidate, &candidates[pos - 1]) < 0) {
		candidates[pos] = candidates[pos - 1];
		pos--;
	}
	candidates[pos] = *candidate;
}

static int read_power_label_path(const char *path, char *label,
				 size_t label_len)
{
	char *text;

	if (!sysfs_path_exists(path))
		return 0;
	text = sysfs_read_str(path, label, label_len);
	if (!text || !*text)
		return 0;
	trim_label(label);
	return label[0] != '\0';
}

static int read_power_meter_label(const char *hwmon_name, char *label,
				  size_t label_len)
{
	char path[POWER_SYSFS_PATH_LEN];

	if (!label || label_len == 0)
		return 0;
	label[0] = '\0';

	snprintf(path, sizeof(path), "/sys/class/hwmon/%s/%s",
		 hwmon_name, POWER_METER_LABEL_FILE);
	if (read_power_label_path(path, label, label_len))
		return 1;
	snprintf(path, sizeof(path), "/sys/class/hwmon/%s/device/%s",
		 hwmon_name, POWER_METER_LABEL_FILE);
	if (read_power_label_path(path, label, label_len))
		return 1;
	label[0] = '\0';
	return 0;
}

static int discover_power_meters(void)
{
	struct power_candidate candidates[POWER_MAX_CANDIDATES];
	int stored = 0;
	int total = 0;
	DIR *hwmon_dir;
	struct dirent *entry;
	char name_path[POWER_SYSFS_PATH_LEN];
	char power_path[POWER_SYSFS_PATH_LEN];
	char name_buf[256];
	char *name;

	hwmon_dir = opendir("/sys/class/hwmon");
	if (!hwmon_dir)
		return -1;

	while ((entry = readdir(hwmon_dir)) != NULL) {
		int hwmon_index = parse_hwmon_index(entry->d_name);
		int direct_exists;
		struct power_candidate candidate;

		if (hwmon_index < 0)
			continue;

		snprintf(name_path, sizeof(name_path),
			 "/sys/class/hwmon/%s/name", entry->d_name);
		name = sysfs_read_str(name_path, name_buf, sizeof(name_buf));
		if (!*name)
			continue;

		if (strcmp(name, POWER_METER_NAME) != 0)
			continue;

		snprintf(power_path, sizeof(power_path),
			 "/sys/class/hwmon/%s/%s", entry->d_name,
			 POWER_METER_FILE);
		direct_exists = sysfs_path_exists(power_path);
		if (!direct_exists) {
			snprintf(power_path, sizeof(power_path),
				 "/sys/class/hwmon/%s/device/%s",
				 entry->d_name, POWER_METER_FILE);
		}
		if (!direct_exists && !sysfs_path_exists(power_path))
			continue;

		copy_cstring(candidate.path, sizeof(candidate.path), power_path);
		candidate.label[0] = '\0';
		read_power_meter_label(entry->d_name, candidate.label,
				       sizeof(candidate.label));
		candidate.hwmon_index = hwmon_index;
		insert_power_candidate(candidates, &stored, &candidate);
		total++;
	}

	closedir(hwmon_dir);
	if (stored <= 0)
		return -1;

	power_meter_candidate_count = total;
	for (int i = 0; i < stored; i++) {
		copy_cstring(power_meter_candidate_paths[i],
			     sizeof(power_meter_candidate_paths[i]),
			     candidates[i].path);
	}

	power_meter_count = stored < MAX_POWER_METERS ? stored : MAX_POWER_METERS;
	for (int i = 0; i < power_meter_count; i++) {
		struct power_info *meter = &power_meters[i];

		copy_cstring(meter->sensor_path, sizeof(meter->sensor_path),
			     candidates[i].path);
		copy_cstring(meter->label, sizeof(meter->label),
			     candidates[i].label);
		meter->hwmon_index = candidates[i].hwmon_index;
		meter->fd = open(meter->sensor_path, O_RDONLY | O_CLOEXEC);
	}
	return 0;
}

static int compare_integers(const void *left, const void *right)
{
	int a = *(const int *)left;
	int b = *(const int *)right;

	return (a > b) - (a < b);
}

static int parse_prefixed_number(const char *name, const char *prefix,
				 const char *suffix, int *id_out)
{
	size_t prefix_len = strlen(prefix);
	const char *digits;
	char *end;
	long value;

	if (strncmp(name, prefix, prefix_len) != 0)
		return 0;
	digits = name + prefix_len;
	if (!isdigit((unsigned char)*digits))
		return 0;
	errno = 0;
	value = strtol(digits, &end, 10);
	if (errno == ERANGE || value < 0 || value > INT_MAX ||
	    strcmp(end, suffix) != 0)
		return 0;
	*id_out = (int)value;
	return 1;
}

/* Collect and sort all matching directory names (thermal_zone3, hwmon12, ...). */
static int collect_integer_entries(const char *dir_path, const char *prefix,
				   const char *suffix, int **ids_out)
{
	DIR *dir;
	struct dirent *entry;
	int *ids = NULL;
	int count = 0;
	int capacity = 0;

	if (!ids_out)
		return 0;
	*ids_out = NULL;
	dir = opendir(dir_path);
	if (!dir)
		return 0;

	while ((entry = readdir(dir)) != NULL) {
		int id;

		if (!parse_prefixed_number(entry->d_name, prefix, suffix, &id))
			continue;
		if (count == capacity) {
			int new_capacity = capacity ? capacity * 2 : 16;
			int *resized = realloc(ids, (size_t)new_capacity *
					       sizeof(*ids));

			if (!resized)
				break;
			ids = resized;
			capacity = new_capacity;
		}
		ids[count++] = id;
	}
	closedir(dir);
	if (count > 1)
		qsort(ids, (size_t)count, sizeof(ids[0]), compare_integers);
	*ids_out = ids;
	return count;
}

static int read_temp_text(const char *path, char *buf, size_t buf_len)
{
	char *value = sysfs_read_str(path, buf, buf_len);

	if (!value || !*value)
		return 0;
	trim_label(buf);
	return *buf ? 1 : 0;
}

static int temp_label_in_use(const char *label)
{
	for (int i = 0; i < MAX_TEMP_SENSORS; i++) {
		if (!temp_sensors[i].present)
			continue;
		if (strcmp(temp_sensors[i].label, label) == 0)
			return 1;
	}
	return 0;
}

static void store_temp_sensor(int slot, const char *path, const char *label,
			      const char *source, int label_is_fallback)
{
	struct temp_info *sensor;
	char unique[TEMP_LABEL_LEN];
	int suffix = 1;

	if (slot < 0 || slot >= MAX_TEMP_SENSORS)
		return;
	sensor = &temp_sensors[slot];

	copy_cstring(unique, sizeof(unique), label && *label ? label : "temp");
	while (temp_label_in_use(unique)) {
		suffix++;
		snprintf(unique, sizeof(unique), "%.*s#%d",
			 (int)sizeof(unique) - 14,
			 label && *label ? label : "temp", suffix);
	}

	copy_cstring(sensor->sensor_path, sizeof(sensor->sensor_path), path);
	copy_cstring(sensor->label, sizeof(sensor->label), unique);
	copy_cstring(sensor->source, sizeof(sensor->source), source);
	sensor->present = 1;
	sensor->label_is_fallback = label_is_fallback;
	sensor->fd = open(path, O_RDONLY | O_CLOEXEC);
	if (slot + 1 > temp_slot_count)
		temp_slot_count = slot + 1;
	temp_slot_mask |= 1U << slot;
	temp_sensor_count++;
}

static void discover_generic_temp_sensors(void)
{
	int *ids = NULL;
	int count;
	int slot = 0;

	count = collect_integer_entries("/sys/class/thermal", "thermal_zone",
					"", &ids);
	for (int i = 0; i < count && slot < MAX_TEMP_SENSORS; i++) {
		char temp_path[POWER_SYSFS_PATH_LEN];
		char type_path[POWER_SYSFS_PATH_LEN];
		char label[TEMP_LABEL_LEN];

		snprintf(temp_path, sizeof(temp_path),
			 "/sys/class/thermal/thermal_zone%d/temp", ids[i]);
		if (!sysfs_path_exists(temp_path))
			continue;
		snprintf(type_path, sizeof(type_path),
			 "/sys/class/thermal/thermal_zone%d/type", ids[i]);
		if (!read_temp_text(type_path, label, sizeof(label)))
			snprintf(label, sizeof(label), "thermal_zone%d", ids[i]);
		store_temp_sensor(slot++, temp_path, label, "thermal_zone", 0);
	}
	free(ids);
	ids = NULL;

	count = collect_integer_entries("/sys/class/hwmon", "hwmon", "", &ids);
	for (int i = 0; i < count && slot < MAX_TEMP_SENSORS; i++) {
		char chip_dir[POWER_SYSFS_PATH_LEN];
		int *channels = NULL;
		int channel_count;

		snprintf(chip_dir, sizeof(chip_dir),
			 "/sys/class/hwmon/hwmon%d", ids[i]);

		channel_count = collect_integer_entries(chip_dir, "temp",
							"_input", &channels);
		for (int channel = 0; channel < channel_count &&
		     slot < MAX_TEMP_SENSORS; channel++) {
			char temp_path[POWER_SYSFS_PATH_LEN];
			char label_path[POWER_SYSFS_PATH_LEN];
			char sensor_label[64];

			snprintf(temp_path, sizeof(temp_path),
				 "/sys/class/hwmon/hwmon%d/temp%d_input",
				 ids[i], channels[channel]);
			if (!sysfs_path_exists(temp_path))
				continue;
			snprintf(label_path, sizeof(label_path),
				 "/sys/class/hwmon/hwmon%d/temp%d_label",
				 ids[i], channels[channel]);
			if (!read_temp_text(label_path, sensor_label,
					    sizeof(sensor_label))) {
				snprintf(sensor_label, sizeof(sensor_label),
					 "temp%d", channels[channel]);
				store_temp_sensor(slot++, temp_path, sensor_label,
						  "hwmon", 1);
			} else {
				store_temp_sensor(slot++, temp_path, sensor_label,
						  "hwmon", 0);
			}
		}
		free(channels);
	}
	free(ids);

}

/*
 * Scan for platform power and temperature sensors
 */
static int scan_power_sensors(void)
{
	reset_sensor_state();

	/*
	 * Power comes from ACPI power_meter hwmon devices (up to six meters).
	 * Per-core power is not implemented on this platform.
	 */
	discover_power_meters();

	discover_generic_temp_sensors();

	return 0;
}

/* ============================================================================
 * QUERY FUNCTIONS
 * ============================================================================ */

static const struct temp_info *get_temp_slot(int slot)
{
	if (slot < 0 || slot >= MAX_TEMP_SENSORS ||
	    !temp_sensors[slot].present)
		return NULL;
	return &temp_sensors[slot];
}

int get_temp_slot_count(void)
{
	return temp_slot_count;
}

int get_temp_sensor_count(void)
{
	return temp_sensor_count;
}

unsigned int get_temp_slot_mask(void)
{
	return temp_slot_mask;
}

const char *get_temp_policy_name(void)
{
	return "sensors";
}

const char *get_temp_sensor_label(int slot)
{
	const struct temp_info *sensor = get_temp_slot(slot);

	return sensor ? sensor->label : NULL;
}

int get_temp_sensor_label_is_fallback(int slot)
{
	const struct temp_info *sensor = get_temp_slot(slot);

	return sensor ? sensor->label_is_fallback : 0;
}

const char *get_temp_sensor_path(int slot)
{
	const struct temp_info *sensor = get_temp_slot(slot);

	return sensor ? sensor->sensor_path : NULL;
}

const char *get_temp_sensor_source(int slot)
{
	const struct temp_info *sensor = get_temp_slot(slot);

	return sensor ? sensor->source : NULL;
}

int get_power_meter_count(void)
{
	return power_meter_count;
}

int has_power_meter(int index)
{
	return index >= 0 && index < power_meter_count;
}

const char *get_power_meter_label(int index)
{
	if (!has_power_meter(index) || !power_meters[index].label[0])
		return NULL;
	return power_meters[index].label;
}

const char *get_power_meter_source_path(int index)
{
	if (!has_power_meter(index))
		return NULL;
	return power_meters[index].sensor_path;
}

int get_power_meter_candidate_count(void)
{
	return power_meter_candidate_count;
}

const char *get_power_meter_candidate_path(int index)
{
	if (index < 0 || index >= power_meter_candidate_count ||
	    index >= POWER_MAX_CANDIDATES)
		return NULL;
	return power_meter_candidate_paths[index];
}

int read_all_temps_checked(int *temps, unsigned int *valid_mask,
			   int max_slots)
{
	if (!temps || !valid_mask || max_slots < 0 || max_slots > 16)
		return -1;

	*valid_mask = 0;
	for (int i = 0; i < max_slots; i++)
		temps[i] = 0;

	for (int slot = 0; slot < max_slots && slot < temp_slot_count; slot++) {
		struct temp_info *sensor = &temp_sensors[slot];
		int value;

		if (!sensor->present)
			continue;
		if (read_cached_sensor_int(&sensor->fd, sensor->sensor_path,
					   &value) < 0)
			continue;
		temps[slot] = value;
		*valid_mask |= 1U << slot;
	}

	return 0;
}

int get_per_core_power_support(void)
{
	return 0;
}

int read_power_meter_mw(int index, long long *power_mw)
{
	return read_power_meter_value(index, power_mw);
}

/*
 * Initialize power sensor subsystem
 */
int init_power_sensor_subsystem(void)
{
	/* Scan for sensors */
	scan_power_sensors();

	return 0;
}

/*
 * Close power sensor subsystem
 */
void close_power_sensor_subsystem(void)
{
	reset_sensor_state();
}
