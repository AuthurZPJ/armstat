/* SPDX-License-Identifier: GPL-2.0 */
/*
 * power_sensor.c - Platform power and temperature sensor access
 *
 * Power expects one hwmon "power_meter"/power1_average source.
 *
 * Temperature discovery has two modes:
 *   - "sensors" (default): labeled thermal_zoneN/temp and hwmon
 *     tempN_input sensors, independent of NUMA topology.
 *   - "thermal-zone-index": legacy thermal_zoneN -> NUMA N mapping retained
 *     for CPU-row Temp compatibility.
 * "none"/"disabled" disables temperature discovery.
 *
 * The current platform does not expose reliable per-core power/temperature
 * telemetry, so those capabilities are intentionally reported as unsupported.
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
#include "sysfs_util.h"

#define POWER_METER_NAME "power_meter"
#define PACKAGE_POWER_FILE "power1_average"
#define MAX_TEMP_SENSORS 16
#define TEMP_LABEL_LEN 160
#define TEMP_SOURCE_LEN 16

enum summary_temp_policy {
	SUMMARY_TEMP_POLICY_NONE = 0,
	SUMMARY_TEMP_POLICY_SENSORS,
	/*
	 * Legacy compatibility policy: thermal_zoneN/temp is mapped to NUMA/die N.
	 * Default discovery no longer assumes this relationship.
	 */
	SUMMARY_TEMP_POLICY_THERMAL_ZONE_INDEX,
};

struct power_info {
	char sensor_path[POWER_SYSFS_PATH_LEN];
	int is_microwatts;
};

struct temp_info {
	char sensor_path[POWER_SYSFS_PATH_LEN];
	char label[TEMP_LABEL_LEN];
	char source[TEMP_SOURCE_LEN];
	int numa_node;		/* Only set by legacy thermal-zone-index mode. */
	int present;
	int fd;
};

static struct power_info package_power_sensor;
static int package_power_available;
static int package_power_candidate_count;
static char package_power_candidate_paths[POWER_MAX_CANDIDATES][POWER_SYSFS_PATH_LEN];
static int package_power_fd = -1;

static struct temp_info temp_sensors[MAX_TEMP_SENSORS];
static int temp_slot_count;
static int temp_sensor_count;
static unsigned int temp_slot_mask;
static int temp_cpu_mapping_active;
static enum summary_temp_policy summary_temp_policy;

/* ============================================================================
 * SENSOR DISCOVERY
 * ============================================================================ */

static void copy_sysfs_path(char dest[POWER_SYSFS_PATH_LEN], const char *src)
{
	if (!src) {
		dest[0] = '\0';
		return;
	}

	snprintf(dest, POWER_SYSFS_PATH_LEN, "%s", src);
}

static void copy_text(char *dest, size_t dest_len, const char *src)
{
	size_t len;

	if (!dest || dest_len == 0)
		return;
	if (!src) {
		dest[0] = '\0';
		return;
	}
	len = strlen(src);
	if (len >= dest_len)
		len = dest_len - 1;
	memcpy(dest, src, len);
	dest[len] = '\0';
}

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

static const char *summary_temp_policy_to_string(enum summary_temp_policy policy)
{
	switch (policy) {
	case SUMMARY_TEMP_POLICY_SENSORS:
		return "sensors";
	case SUMMARY_TEMP_POLICY_THERMAL_ZONE_INDEX:
		return "thermal-zone-index";
	case SUMMARY_TEMP_POLICY_NONE:
	default:
		return "none";
	}
}

static enum summary_temp_policy select_summary_temp_policy(void)
{
	const char *override = getenv("ARMSTAT_TEMP_POLICY");

	if (!override || !*override)
		return SUMMARY_TEMP_POLICY_SENSORS;

	if (strcmp(override, "sensors") == 0 || strcmp(override, "auto") == 0)
		return SUMMARY_TEMP_POLICY_SENSORS;
	if (strcmp(override, "thermal-zone-index") == 0)
		return SUMMARY_TEMP_POLICY_THERMAL_ZONE_INDEX;
	if (strcmp(override, "none") == 0 || strcmp(override, "disabled") == 0)
		return SUMMARY_TEMP_POLICY_NONE;

	/* Validation rejects unknown strings before discovery reaches this path. */
	return SUMMARY_TEMP_POLICY_NONE;
}

static int validate_summary_temp_policy(void)
{
	const char *override = getenv("ARMSTAT_TEMP_POLICY");

	if (!override || !*override ||
	    strcmp(override, "sensors") == 0 ||
	    strcmp(override, "auto") == 0 ||
	    strcmp(override, "thermal-zone-index") == 0 ||
	    strcmp(override, "none") == 0 ||
	    strcmp(override, "disabled") == 0)
		return 0;

	fprintf(stderr,
		"Error: unknown ARMSTAT_TEMP_POLICY '%s' "
		"(expected sensors, auto, thermal-zone-index, none, or disabled)\n",
		override);
	return -1;
}

static unsigned int discover_numa_node_mask(void)
{
	DIR *dir;
	struct dirent *entry;
	unsigned int mask = 0;

	dir = opendir("/sys/devices/system/node");
	if (!dir)
		return 0;

	while ((entry = readdir(dir)) != NULL) {
		int node_id;
		char tail;

		if (sscanf(entry->d_name, "node%d%c", &node_id, &tail) == 1 &&
		    node_id >= 0 && node_id < MAX_TEMP_SENSORS)
			mask |= 1U << node_id;
	}

	closedir(dir);
	return mask;
}

static void reset_sensor_state(void)
{
	if (package_power_fd >= 0) {
		close(package_power_fd);
		package_power_fd = -1;
	}

	memset(&package_power_sensor, 0, sizeof(package_power_sensor));

	for (int i = 0; i < MAX_TEMP_SENSORS; i++) {
		if (temp_sensors[i].fd >= 0)
			close(temp_sensors[i].fd);
		memset(&temp_sensors[i], 0, sizeof(temp_sensors[i]));
		temp_sensors[i].fd = -1;
		temp_sensors[i].numa_node = -1;
	}

	package_power_available = 0;
	package_power_candidate_count = 0;
	memset(package_power_candidate_paths, 0, sizeof(package_power_candidate_paths));
	temp_slot_count = 0;
	temp_sensor_count = 0;
	temp_slot_mask = 0;
	temp_cpu_mapping_active = 0;
	summary_temp_policy = SUMMARY_TEMP_POLICY_NONE;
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

static int read_package_power_value(long long *power_mw)
{
	unsigned long long raw = 0;
	long long value;

	if (!power_mw || !package_power_available)
		return -1;

	if (read_cached_sensor_ull(&package_power_fd,
				   package_power_sensor.sensor_path, &raw) < 0)
		return -1;
	if (raw > LLONG_MAX)
		return -1;

	value = (long long)raw;
	if (package_power_sensor.is_microwatts)
		value /= 1000;

	*power_mw = value;
	return 0;
}

static int discover_package_power_sensor(void)
{
	DIR *hwmon_dir;
	struct dirent *entry;
	char name_path[POWER_SYSFS_PATH_LEN];
	char power_path[POWER_SYSFS_PATH_LEN];
	char matched_path[POWER_SYSFS_PATH_LEN] = "";
	char name_buf[256];
	char *name;

	hwmon_dir = opendir("/sys/class/hwmon");
	if (!hwmon_dir)
		return -1;

	while ((entry = readdir(hwmon_dir)) != NULL) {
		if (strncmp(entry->d_name, "hwmon", 5) != 0)
			continue;

		snprintf(name_path, sizeof(name_path),
			 "/sys/class/hwmon/%s/name", entry->d_name);
		name = sysfs_read_str(name_path, name_buf, sizeof(name_buf));
		if (!*name)
			continue;

		if (strcmp(name, POWER_METER_NAME) != 0)
			continue;

		snprintf(power_path, sizeof(power_path),
			 "/sys/class/hwmon/%s/%s", entry->d_name, PACKAGE_POWER_FILE);
		if (!sysfs_path_exists(power_path))
			continue;

		if (package_power_candidate_count < POWER_MAX_CANDIDATES)
			copy_sysfs_path(package_power_candidate_paths[
					package_power_candidate_count], power_path);
		package_power_candidate_count++;
		if (package_power_candidate_count == 1)
			copy_sysfs_path(matched_path, power_path);
	}

	closedir(hwmon_dir);
	if (package_power_candidate_count != 1)
		return -1;

	copy_sysfs_path(package_power_sensor.sensor_path, matched_path);
	package_power_sensor.is_microwatts = 1;
	package_power_fd = open(matched_path, O_RDONLY | O_CLOEXEC);
	package_power_available = 1;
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
			      const char *source, int numa_node)
{
	struct temp_info *sensor;
	char unique[TEMP_LABEL_LEN];
	int suffix = 1;

	if (slot < 0 || slot >= MAX_TEMP_SENSORS)
		return;
	sensor = &temp_sensors[slot];

	copy_text(unique, sizeof(unique), label && *label ? label : "temp");
	while (temp_label_in_use(unique)) {
		suffix++;
		snprintf(unique, sizeof(unique), "%.*s#%d",
			 (int)sizeof(unique) - 14,
			 label && *label ? label : "temp", suffix);
	}

	copy_sysfs_path(sensor->sensor_path, path);
	copy_text(sensor->label, sizeof(sensor->label), unique);
	copy_text(sensor->source, sizeof(sensor->source), source);
	sensor->numa_node = numa_node;
	sensor->present = 1;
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
		store_temp_sensor(slot++, temp_path, label, "thermal_zone", -1);
	}
	free(ids);
	ids = NULL;

	count = collect_integer_entries("/sys/class/hwmon", "hwmon", "", &ids);
	for (int i = 0; i < count && slot < MAX_TEMP_SENSORS; i++) {
		char chip_dir[POWER_SYSFS_PATH_LEN];
		char chip_name_path[POWER_SYSFS_PATH_LEN];
		char chip_name[64];
		int *channels = NULL;
		int channel_count;

		snprintf(chip_dir, sizeof(chip_dir),
			 "/sys/class/hwmon/hwmon%d", ids[i]);
		snprintf(chip_name_path, sizeof(chip_name_path),
			 "/sys/class/hwmon/hwmon%d/name", ids[i]);
		if (!read_temp_text(chip_name_path, chip_name, sizeof(chip_name)))
			snprintf(chip_name, sizeof(chip_name), "hwmon%d", ids[i]);

		channel_count = collect_integer_entries(chip_dir, "temp",
							"_input", &channels);
		for (int channel = 0; channel < channel_count &&
		     slot < MAX_TEMP_SENSORS; channel++) {
			char temp_path[POWER_SYSFS_PATH_LEN];
			char label_path[POWER_SYSFS_PATH_LEN];
			char sensor_label[64];
			char label[TEMP_LABEL_LEN];

			snprintf(temp_path, sizeof(temp_path),
				 "/sys/class/hwmon/hwmon%d/temp%d_input",
				 ids[i], channels[channel]);
			if (!sysfs_path_exists(temp_path))
				continue;
			snprintf(label_path, sizeof(label_path),
				 "/sys/class/hwmon/hwmon%d/temp%d_label",
				 ids[i], channels[channel]);
			if (!read_temp_text(label_path, sensor_label,
					    sizeof(sensor_label)))
				snprintf(sensor_label, sizeof(sensor_label),
					 "temp%d", channels[channel]);
			snprintf(label, sizeof(label), "%s/%s", chip_name,
				 sensor_label);
			store_temp_sensor(slot++, temp_path, label, "hwmon", -1);
		}
		free(channels);
	}
	free(ids);

	temp_cpu_mapping_active = 0;
}

static void discover_legacy_numa_temp_sensors(void)
{
	unsigned int node_mask = discover_numa_node_mask();

	if (!node_mask)
		return;

	for (int zone = 0; zone < MAX_TEMP_SENSORS; zone++) {
		char temp_path[POWER_SYSFS_PATH_LEN];
		char type_path[POWER_SYSFS_PATH_LEN];
		char label[TEMP_LABEL_LEN];

		if (!(node_mask & (1U << zone)))
			continue;

		snprintf(temp_path, sizeof(temp_path),
			 "/sys/class/thermal/thermal_zone%d/temp", zone);
		if (!sysfs_path_exists(temp_path))
			continue;
		snprintf(type_path, sizeof(type_path),
			 "/sys/class/thermal/thermal_zone%d/type", zone);
		if (!read_temp_text(type_path, label, sizeof(label)))
			snprintf(label, sizeof(label), "Temp%d", zone);
		store_temp_sensor(zone, temp_path, label, "thermal_zone", zone);
	}
	temp_cpu_mapping_active = temp_sensor_count > 0;
}

static void discover_temp_sensors(void)
{
	summary_temp_policy = select_summary_temp_policy();

	switch (summary_temp_policy) {
	case SUMMARY_TEMP_POLICY_SENSORS:
		discover_generic_temp_sensors();
		break;
	case SUMMARY_TEMP_POLICY_THERMAL_ZONE_INDEX:
		discover_legacy_numa_temp_sensors();
		break;
	case SUMMARY_TEMP_POLICY_NONE:
	default:
		break;
	}
}

/*
 * Scan for platform power and temperature sensors
 */
static int scan_power_sensors(void)
{
	reset_sensor_state();

	/*
	 * Package power comes from the single hwmon power_meter device.
	 * Per-core power is not implemented on this platform.
	 */
	discover_package_power_sensor();

	discover_temp_sensors();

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

int get_temp_cpu_mapping_active(void)
{
	return temp_cpu_mapping_active;
}

const char *get_temp_policy_name(void)
{
	return summary_temp_policy_to_string(summary_temp_policy);
}

const char *get_temp_sensor_label(int slot)
{
	const struct temp_info *sensor = get_temp_slot(slot);

	return sensor ? sensor->label : NULL;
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

int get_temp_sensor_numa_node(int slot)
{
	const struct temp_info *sensor = get_temp_slot(slot);

	return sensor ? sensor->numa_node : -1;
}

const char *get_package_power_source_path(void)
{
	return package_power_available ? package_power_sensor.sensor_path : NULL;
}

int get_package_power_candidate_count(void)
{
	return package_power_candidate_count;
}

const char *get_package_power_candidate_path(int index)
{
	if (index < 0 || index >= package_power_candidate_count ||
	    index >= POWER_MAX_CANDIDATES)
		return NULL;
	return package_power_candidate_paths[index];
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

int read_total_power_mw(long long *power_mw)
{
	return read_package_power_value(power_mw);
}

/*
 * Initialize power sensor subsystem
 */
int init_power_sensor_subsystem(void)
{
	if (validate_summary_temp_policy() < 0)
		return -1;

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
