// SPDX-License-Identifier: GPL-2.0
/* Exercise temperature sensor discovery against a private sysfs tree. */
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/types.h>

#include "power.h"
#include "sysfs_util.h"

static char tree[128];

static const char *fixture_map_path(const char *path, char *buf, size_t len)
{
	static const char prefix[] = "/sys/";

	assert(path != NULL);
	if (strncmp(path, prefix, sizeof(prefix) - 1) == 0) {
		int written = snprintf(buf, len, "%s/%s", tree,
				       path + sizeof(prefix) - 1);

		assert(written > 0 && (size_t)written < len);
		return buf;
	}
	return path;
}

static int fixture_open(const char *path, int flags)
{
	char actual[512];

	return open(fixture_map_path(path, actual, sizeof(actual)), flags);
}

static DIR *fixture_opendir(const char *path)
{
	char actual[512];

	return opendir(fixture_map_path(path, actual, sizeof(actual)));
}

static int fixture_exists(const char *path)
{
	char actual[512];

	return sysfs_path_exists(fixture_map_path(path, actual, sizeof(actual)));
}

static char *fixture_read_str(const char *path, char *buf, size_t len)
{
	char actual[512];

	return sysfs_read_str(fixture_map_path(path, actual, sizeof(actual)),
			      buf, len);
}

static int fixture_read_int(const char *path, int *out)
{
	char actual[512];

	return sysfs_read_int_checked(fixture_map_path(path, actual,
						       sizeof(actual)), out);
}

static int fixture_read_ull(const char *path, unsigned long long *out)
{
	char actual[512];

	return sysfs_read_ull_checked(fixture_map_path(path, actual,
						       sizeof(actual)), out);
}

/* Rename public power/temperature symbols so including the source does not
 * collide with power_sensor.o linked from TEST_OBJS. */
int fixture_init_power_sensor_subsystem(void);
void fixture_close_power_sensor_subsystem(void);
int fixture_get_temp_slot_count(void);
int fixture_get_temp_sensor_count(void);
unsigned int fixture_get_temp_slot_mask(void);
int fixture_get_temp_cpu_mapping_active(void);
const char *fixture_get_temp_policy_name(void);
const char *fixture_get_temp_sensor_label(int slot);
const char *fixture_get_temp_sensor_path(int slot);
const char *fixture_get_temp_sensor_source(int slot);
int fixture_get_temp_sensor_numa_node(int slot);
const char *fixture_get_package_power_source_path(void);
int fixture_get_package_power_candidate_count(void);
const char *fixture_get_package_power_candidate_path(int index);
int fixture_read_all_temps_checked(int *temps, unsigned int *valid_mask,
				   int max_slots);
int fixture_get_per_core_power_support(void);
int fixture_read_total_power_mw(long long *power_mw);

#define init_power_sensor_subsystem fixture_init_power_sensor_subsystem
#define close_power_sensor_subsystem fixture_close_power_sensor_subsystem
#define get_temp_slot_count fixture_get_temp_slot_count
#define get_temp_sensor_count fixture_get_temp_sensor_count
#define get_temp_slot_mask fixture_get_temp_slot_mask
#define get_temp_cpu_mapping_active fixture_get_temp_cpu_mapping_active
#define get_temp_policy_name fixture_get_temp_policy_name
#define get_temp_sensor_label fixture_get_temp_sensor_label
#define get_temp_sensor_path fixture_get_temp_sensor_path
#define get_temp_sensor_source fixture_get_temp_sensor_source
#define get_temp_sensor_numa_node fixture_get_temp_sensor_numa_node
#define get_package_power_source_path fixture_get_package_power_source_path
#define get_package_power_candidate_count fixture_get_package_power_candidate_count
#define get_package_power_candidate_path fixture_get_package_power_candidate_path
#define read_all_temps_checked fixture_read_all_temps_checked
#define get_per_core_power_support fixture_get_per_core_power_support
#define read_total_power_mw fixture_read_total_power_mw
#define open fixture_open
#define opendir fixture_opendir
#define sysfs_path_exists fixture_exists
#define sysfs_read_str fixture_read_str
#define sysfs_read_int_checked fixture_read_int
#define sysfs_read_ull_checked fixture_read_ull

#include "../src/platform/power_sensor.c"

#undef init_power_sensor_subsystem
#undef close_power_sensor_subsystem
#undef get_temp_slot_count
#undef get_temp_sensor_count
#undef get_temp_slot_mask
#undef get_temp_cpu_mapping_active
#undef get_temp_policy_name
#undef get_temp_sensor_label
#undef get_temp_sensor_path
#undef get_temp_sensor_source
#undef get_temp_sensor_numa_node
#undef get_package_power_source_path
#undef get_package_power_candidate_count
#undef get_package_power_candidate_path
#undef read_all_temps_checked
#undef get_per_core_power_support
#undef read_total_power_mw
#undef open
#undef opendir
#undef sysfs_path_exists
#undef sysfs_read_str
#undef sysfs_read_int_checked
#undef sysfs_read_ull_checked

static void make_dir(const char *relative)
{
	char path[512];

	snprintf(path, sizeof(path), "%s/%s", tree, relative);
	assert(mkdir(path, 0700) == 0);
}

static void ensure_dir(const char *relative)
{
	char path[512];

	snprintf(path, sizeof(path), "%s/%s", tree, relative);
	if (mkdir(path, 0700) == 0)
		return;
	assert(errno == EEXIST);
}

static void write_file(const char *relative, const char *content)
{
	char path[512];
	FILE *file;

	snprintf(path, sizeof(path), "%s/%s", tree, relative);
	file = fopen(path, "w");
	assert(file != NULL);
	assert(fputs(content, file) >= 0);
	assert(fclose(file) == 0);
}

static void setup_tree(void)
{
	char pattern[] = "/tmp/armstat-temp-XXXXXX";
	char *created = mkdtemp(pattern);

	assert(created != NULL);
	snprintf(tree, sizeof(tree), "%s", created);

	make_dir("class");
	make_dir("class/thermal");
	make_dir("class/thermal/thermal_zone0");
	make_dir("class/thermal/thermal_zone1");
	make_dir("class/thermal/thermal_zone2");
	make_dir("class/hwmon");
	make_dir("class/hwmon/hwmon0");
	make_dir("class/hwmon/hwmon1");
	make_dir("class/hwmon/hwmon2");
	make_dir("devices");
	make_dir("devices/system");

	write_file("class/thermal/thermal_zone0/type", "soc-thermal\n");
	write_file("class/thermal/thermal_zone0/temp", "45000\n");
	write_file("class/thermal/thermal_zone1/type", "unused\n");
	write_file("class/thermal/thermal_zone1/temp", "1000\n");
	write_file("class/thermal/thermal_zone2/type", "board\n");
	write_file("class/thermal/thermal_zone2/temp", "38000\n");

	write_file("class/hwmon/hwmon0/name", "scmi_sensors\n");
	write_file("class/hwmon/hwmon0/temp1_label", "board\n");
	write_file("class/hwmon/hwmon0/temp1_input", "41000\n");
	write_file("class/hwmon/hwmon0/temp3_input", "39000\n");

	/* Same chip/label as hwmon0/temp1; the display label must be unique. */
	write_file("class/hwmon/hwmon1/name", "scmi_sensors\n");
	write_file("class/hwmon/hwmon1/temp1_label", "board\n");
	write_file("class/hwmon/hwmon1/temp1_input", "40000\n");

	write_file("class/hwmon/hwmon2/name", "soc_thermal\n");
	write_file("class/hwmon/hwmon2/temp1_label", "cluster\n");
	write_file("class/hwmon/hwmon2/temp1_input", "-5000\n");
}

static void cleanup_tree(void)
{
	char command[256];
	int written;

	written = snprintf(command, sizeof(command), "rm -rf '%s'", tree);
	assert(written > 0 && (size_t)written < sizeof(command));
	assert(system(command) == 0);
}

static void test_default_sensors_policy_decoupled_from_numa(void)
{
	int values[16];
	unsigned int valid_mask = 0;
	static const char *const labels[] = {
		"soc-thermal",
		"unused",
		"board",
		"scmi_sensors/board",
		"scmi_sensors/temp3",
		"scmi_sensors/board#2",
		"soc_thermal/cluster",
	};
	static const int expected_values[] = {
		45000, 1000, 38000, 41000, 39000, 40000, -5000
	};
	static const char *const sources[] = {
		"thermal_zone", "thermal_zone", "thermal_zone",
		"hwmon", "hwmon", "hwmon", "hwmon",
	};
	static const char *const paths[] = {
		"/sys/class/thermal/thermal_zone0/temp",
		"/sys/class/thermal/thermal_zone1/temp",
		"/sys/class/thermal/thermal_zone2/temp",
		"/sys/class/hwmon/hwmon0/temp1_input",
		"/sys/class/hwmon/hwmon0/temp3_input",
		"/sys/class/hwmon/hwmon1/temp1_input",
		"/sys/class/hwmon/hwmon2/temp1_input",
	};

	unsetenv("ARMSTAT_TEMP_POLICY");
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(strcmp(fixture_get_temp_policy_name(), "sensors") == 0);
	assert(fixture_get_temp_slot_count() == 7);
	assert(fixture_get_temp_sensor_count() == 7);
	assert(fixture_get_temp_slot_mask() == 0x7fU);
	assert(!fixture_get_temp_cpu_mapping_active());
	assert(fixture_get_temp_sensor_label(7) == NULL);
	assert(fixture_get_temp_sensor_path(-1) == NULL);

	for (int i = 0; i < 7; i++) {
		assert(strcmp(fixture_get_temp_sensor_label(i), labels[i]) == 0);
		assert(strcmp(fixture_get_temp_sensor_source(i), sources[i]) == 0);
		assert(strcmp(fixture_get_temp_sensor_path(i), paths[i]) == 0);
		assert(fixture_get_temp_sensor_numa_node(i) == -1);
	}

	assert(fixture_read_all_temps_checked(values, &valid_mask, 16) == 0);
	assert(valid_mask == 0x7fU);
	for (int i = 0; i < 7; i++)
		assert(values[i] == expected_values[i]);
	for (int i = 7; i < 16; i++)
		assert(values[i] == 0);

	fixture_close_power_sensor_subsystem();
	assert(fixture_get_temp_slot_count() == 0);
	assert(fixture_get_temp_sensor_count() == 0);
	assert(fixture_get_temp_slot_mask() == 0);

	/* NUMA directories do not change default sensor discovery. */
	ensure_dir("devices/system/node");
	ensure_dir("devices/system/node/node0");
	ensure_dir("devices/system/node/node2");
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(strcmp(fixture_get_temp_policy_name(), "sensors") == 0);
	assert(fixture_get_temp_sensor_count() == 7);
	assert(strcmp(fixture_get_temp_sensor_label(0), "soc-thermal") == 0);
	assert(!fixture_get_temp_cpu_mapping_active());
	fixture_close_power_sensor_subsystem();
}

static void test_auto_alias_matches_sensors(void)
{
	assert(setenv("ARMSTAT_TEMP_POLICY", "auto", 1) == 0);
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(strcmp(fixture_get_temp_policy_name(), "sensors") == 0);
	assert(fixture_get_temp_sensor_count() == 7);
	assert(strcmp(fixture_get_temp_sensor_label(0), "soc-thermal") == 0);
	fixture_close_power_sensor_subsystem();
	unsetenv("ARMSTAT_TEMP_POLICY");
}

static void test_sensor_cap_and_invalid_reading(void)
{
	int values[16];
	unsigned int valid_mask = 0;

	unsetenv("ARMSTAT_TEMP_POLICY");
	assert(fixture_init_power_sensor_subsystem() == 0);

	/* One unreadable sensor clears only its slot; recovery re-baselines it. */
	write_file("class/thermal/thermal_zone0/temp", "bad\n");
	assert(fixture_read_all_temps_checked(values, &valid_mask, 16) == 0);
	assert(valid_mask == 0x7eU);
	assert(values[0] == 0 && values[1] == 1000);
	write_file("class/thermal/thermal_zone0/temp", "45000\n");
	assert(fixture_read_all_temps_checked(values, &valid_mask, 16) == 0);
	assert(valid_mask == 0x7fU && values[0] == 45000);
	fixture_close_power_sensor_subsystem();

	/* Numeric ordering selects the lowest 16 sensor slots deterministically. */
	for (int channel = 100; channel < 120; channel++) {
		char relative[96];

		snprintf(relative, sizeof(relative),
			 "class/hwmon/hwmon0/temp%d_input", channel);
		write_file(relative, "20000\n");
	}
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(fixture_get_temp_slot_count() == 16);
	assert(fixture_get_temp_sensor_count() == 16);
	assert(fixture_get_temp_slot_mask() == 0xffffU);
	assert(strcmp(fixture_get_temp_sensor_label(2), "board") == 0);
	assert(strcmp(fixture_get_temp_sensor_label(3),
		      "scmi_sensors/board") == 0);
	assert(strcmp(fixture_get_temp_sensor_label(4),
		      "scmi_sensors/temp3") == 0);
	assert(strcmp(fixture_get_temp_sensor_label(5),
		      "scmi_sensors/temp100") == 0);
	assert(strcmp(fixture_get_temp_sensor_label(15),
		      "scmi_sensors/temp110") == 0);
	fixture_close_power_sensor_subsystem();
}

static void test_legacy_thermal_zone_index_keeps_sparse_numa_slots(void)
{
	int values[16];
	unsigned int valid_mask = 0;

	/* Legacy mapping is the only mode that consults NUMA nodes. */
	ensure_dir("devices/system/node");
	ensure_dir("devices/system/node/node0");
	ensure_dir("devices/system/node/node2");
	(void)setenv("ARMSTAT_TEMP_POLICY", "thermal-zone-index", 1);
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(strcmp(fixture_get_temp_policy_name(), "thermal-zone-index") == 0);
	assert(fixture_get_temp_cpu_mapping_active());
	assert(fixture_get_temp_slot_count() == 3);
	assert(fixture_get_temp_sensor_count() == 2);
	assert(fixture_get_temp_slot_mask() == 0x5U);

	assert(strcmp(fixture_get_temp_sensor_label(0), "soc-thermal") == 0);
	assert(strcmp(fixture_get_temp_sensor_path(0),
		      "/sys/class/thermal/thermal_zone0/temp") == 0);
	assert(fixture_get_temp_sensor_numa_node(0) == 0);
	assert(fixture_get_temp_sensor_label(1) == NULL);
	assert(strcmp(fixture_get_temp_sensor_label(2), "board") == 0);
	assert(fixture_get_temp_sensor_numa_node(2) == 2);

	assert(fixture_read_all_temps_checked(values, &valid_mask, 16) == 0);
	assert(valid_mask == 0x5U);
	assert(values[0] == 45000 && values[2] == 38000);
	assert(values[1] == 0);

	fixture_close_power_sensor_subsystem();
	unsetenv("ARMSTAT_TEMP_POLICY");
}

static void test_none_disables_temperature(void)
{
	(void)setenv("ARMSTAT_TEMP_POLICY", "disabled", 1);
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(strcmp(fixture_get_temp_policy_name(), "none") == 0);
	assert(fixture_get_temp_slot_count() == 0);
	assert(fixture_get_temp_sensor_count() == 0);
	assert(fixture_get_temp_slot_mask() == 0);
	assert(!fixture_get_temp_cpu_mapping_active());
	assert(fixture_get_temp_sensor_label(0) == NULL);
	fixture_close_power_sensor_subsystem();
	unsetenv("ARMSTAT_TEMP_POLICY");
}

int main(void)
{
	setup_tree();
	test_default_sensors_policy_decoupled_from_numa();
	test_auto_alias_matches_sensors();
	test_sensor_cap_and_invalid_reading();
	test_legacy_thermal_zone_index_keeps_sparse_numa_slots();
	test_none_disables_temperature();
	cleanup_tree();
	puts("temperature sensor tests passed");
	return 0;
}
