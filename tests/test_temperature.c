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
const char *fixture_get_temp_policy_name(void);
const char *fixture_get_temp_sensor_label(int slot);
int fixture_get_temp_sensor_label_is_fallback(int slot);
const char *fixture_get_temp_sensor_path(int slot);
const char *fixture_get_temp_sensor_source(int slot);
int fixture_get_power_meter_count(void);
int fixture_has_power_meter(int index);
const char *fixture_get_power_meter_label(int index);
const char *fixture_get_power_meter_source_path(int index);
int fixture_get_power_meter_candidate_count(void);
const char *fixture_get_power_meter_candidate_path(int index);
int fixture_read_all_temps_checked(int *temps, unsigned int *valid_mask,
				   int max_slots);
int fixture_get_per_core_power_support(void);
int fixture_read_power_meter_mw(int index, long long *power_mw);

#define init_power_sensor_subsystem fixture_init_power_sensor_subsystem
#define close_power_sensor_subsystem fixture_close_power_sensor_subsystem
#define get_temp_slot_count fixture_get_temp_slot_count
#define get_temp_sensor_count fixture_get_temp_sensor_count
#define get_temp_slot_mask fixture_get_temp_slot_mask
#define get_temp_policy_name fixture_get_temp_policy_name
#define get_temp_sensor_label fixture_get_temp_sensor_label
#define get_temp_sensor_label_is_fallback fixture_get_temp_sensor_label_is_fallback
#define get_temp_sensor_path fixture_get_temp_sensor_path
#define get_temp_sensor_source fixture_get_temp_sensor_source
#define get_power_meter_count fixture_get_power_meter_count
#define has_power_meter fixture_has_power_meter
#define get_power_meter_label fixture_get_power_meter_label
#define get_power_meter_source_path fixture_get_power_meter_source_path
#define get_power_meter_candidate_count fixture_get_power_meter_candidate_count
#define get_power_meter_candidate_path fixture_get_power_meter_candidate_path
#define read_all_temps_checked fixture_read_all_temps_checked
#define get_per_core_power_support fixture_get_per_core_power_support
#define read_power_meter_mw fixture_read_power_meter_mw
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
#undef get_temp_policy_name
#undef get_temp_sensor_label
#undef get_temp_sensor_label_is_fallback
#undef get_temp_sensor_path
#undef get_temp_sensor_source
#undef get_power_meter_count
#undef has_power_meter
#undef get_power_meter_label
#undef get_power_meter_source_path
#undef get_power_meter_candidate_count
#undef get_power_meter_candidate_path
#undef read_all_temps_checked
#undef get_per_core_power_support
#undef read_power_meter_mw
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
	make_dir("class/hwmon/hwmon3");
	make_dir("class/hwmon/hwmon3/device");
	make_dir("class/hwmon/hwmon4");
	make_dir("class/hwmon/hwmon5");
	make_dir("class/hwmon/hwmon6");
	make_dir("class/hwmon/hwmon6/device");
	make_dir("class/hwmon/hwmon7");
	make_dir("class/hwmon/hwmon7/device");
	make_dir("class/hwmon/hwmon8");
	make_dir("class/hwmon/hwmon8/device");
	make_dir("class/hwmon/hwmon9");
	make_dir("class/hwmon/hwmon10");
	make_dir("class/hwmon/hwmon11");
	make_dir("devices");
	make_dir("devices/system");

	write_file("class/thermal/thermal_zone0/type", "soc-thermal\n");
	write_file("class/thermal/thermal_zone0/temp", "45000\n");
	write_file("class/thermal/thermal_zone1/type", "unused\n");
	write_file("class/thermal/thermal_zone1/temp", "1000\n");
	write_file("class/thermal/thermal_zone2/type", "board\n");
	write_file("class/thermal/thermal_zone2/temp", "38000\n");

	/* The hwmon name is not part of the label: tempM_label (or tempM) is. */
	write_file("class/hwmon/hwmon0/name", "scmi_sensors\n");
	write_file("class/hwmon/hwmon0/temp1_label", "board\n");
	write_file("class/hwmon/hwmon0/temp1_input", "41000\n");
	write_file("class/hwmon/hwmon0/temp3_input", "39000\n");

	/* Same label as hwmon0/temp1; the display label must be unique. */
	write_file("class/hwmon/hwmon1/name", "scmi_sensors\n");
	write_file("class/hwmon/hwmon1/temp1_label", "board\n");
	write_file("class/hwmon/hwmon1/temp1_input", "40000\n");

	write_file("class/hwmon/hwmon2/name", "soc_thermal\n");
	write_file("class/hwmon/hwmon2/temp1_label", "cluster\n");
	write_file("class/hwmon/hwmon2/temp1_input", "-5000\n");

	/*
	 * ACPI power_meter devices. Numeric hwmon ordering (3,4,5,6,7,8,10)
	 * differs from lexical ordering (hwmon10 would sort before hwmon3).
	 * hwmon10 is the seventh candidate and stays probe-only; hwmon9 has a
	 * different hwmon name; hwmon11 lacks power1_average.
	 */
	write_file("class/hwmon/hwmon3/name", "power_meter\n");
	write_file("class/hwmon/hwmon3/device/power1_average", "12000000\n");
	write_file("class/hwmon/hwmon3/device/power1_label", "PSU B\n");

	write_file("class/hwmon/hwmon4/name", "power_meter\n");
	write_file("class/hwmon/hwmon4/power1_average", "42000000\n");

	/*
	 * Old-path label duplicates hwmon3's "PSU B" (raw labels stay unchanged
	 * here; the column layer adds the #2 suffix); 1999 uW truncates to 1 mW.
	 */
	write_file("class/hwmon/hwmon5/name", "power_meter\n");
	write_file("class/hwmon/hwmon5/power1_average", "1999\n");
	write_file("class/hwmon/hwmon5/power1_label", "PSU B\n");

	/* Average under device/, label at the direct hwmon path wins. */
	write_file("class/hwmon/hwmon6/name", "power_meter\n");
	write_file("class/hwmon/hwmon6/power1_label", "PSU C\n");
	write_file("class/hwmon/hwmon6/device/power1_label", "WRONG\n");
	write_file("class/hwmon/hwmon6/device/power1_average", "3000000\n");

	/* Average direct, label only under device/ (pre-v6.15 layout). */
	write_file("class/hwmon/hwmon7/name", "power_meter\n");
	write_file("class/hwmon/hwmon7/power1_average", "4000000\n");
	write_file("class/hwmon/hwmon7/device/power1_label", "PSU D\n");

	/* Empty label falls back to the slot label in the column layer. */
	write_file("class/hwmon/hwmon8/name", "power_meter\n");
	write_file("class/hwmon/hwmon8/device/power1_average", "1000000\n");
	write_file("class/hwmon/hwmon8/device/power1_label", "\n");

	/* Not a power_meter hwmon: its power1_average is ignored. */
	write_file("class/hwmon/hwmon9/name", "other_sensor\n");
	write_file("class/hwmon/hwmon9/power1_average", "8888000\n");
	write_file("class/hwmon/hwmon9/power1_label", "Ignored\n");

	/* Seventh matching meter: candidate-only, not exposed as a field slot. */
	write_file("class/hwmon/hwmon10/name", "power_meter\n");
	write_file("class/hwmon/hwmon10/power1_average", "9999000\n");
	write_file("class/hwmon/hwmon10/power1_label", "PSU E\n");

	write_file("class/hwmon/hwmon11/name", "power_meter\n");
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
		"board#2",
		"temp3",
		"board#3",
		"cluster",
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

	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(strcmp(fixture_get_temp_policy_name(), "sensors") == 0);
	assert(fixture_get_temp_slot_count() == 7);
	assert(fixture_get_temp_sensor_count() == 7);
	assert(fixture_get_temp_slot_mask() == 0x7fU);
	assert(fixture_get_temp_sensor_label(7) == NULL);
	assert(fixture_get_temp_sensor_path(-1) == NULL);

	for (int i = 0; i < 7; i++) {
		assert(strcmp(fixture_get_temp_sensor_label(i), labels[i]) == 0);
		assert(strcmp(fixture_get_temp_sensor_source(i), sources[i]) == 0);
		assert(strcmp(fixture_get_temp_sensor_path(i), paths[i]) == 0);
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
	fixture_close_power_sensor_subsystem();

	/* Removed policy overrides must no longer alter labeled discovery. */
	assert(setenv("ARMSTAT_TEMP_POLICY", "thermal-zone-index", 1) == 0);
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(strcmp(fixture_get_temp_policy_name(), "sensors") == 0);
	assert(fixture_get_temp_sensor_count() == 7);
	assert(strcmp(fixture_get_temp_sensor_label(0), "soc-thermal") == 0);
	fixture_close_power_sensor_subsystem();
	assert(setenv("ARMSTAT_TEMP_POLICY", "disabled", 1) == 0);
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(fixture_get_temp_sensor_count() == 7);
	fixture_close_power_sensor_subsystem();
	unsetenv("ARMSTAT_TEMP_POLICY");
}

static void test_sensor_cap_and_invalid_reading(void)
{
	int values[16];
	unsigned int valid_mask = 0;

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
	assert(strcmp(fixture_get_temp_sensor_label(3), "board#2") == 0);
	assert(strcmp(fixture_get_temp_sensor_label(4), "temp3") == 0);
	assert(strcmp(fixture_get_temp_sensor_label(5), "temp100") == 0);
	assert(strcmp(fixture_get_temp_sensor_label(15), "temp110") == 0);
	assert(!fixture_get_temp_sensor_label_is_fallback(2));
	assert(!fixture_get_temp_sensor_label_is_fallback(3));
	assert(fixture_get_temp_sensor_label_is_fallback(4));
	assert(fixture_get_temp_sensor_label_is_fallback(15));
	fixture_close_power_sensor_subsystem();
}

static void test_thermal_zone_missing_type_falls_back_to_zone_name(void)
{
	/* A thermal zone without a readable type uses thermal_zoneN as label. */
	make_dir("class/thermal/thermal_zone3");
	write_file("class/thermal/thermal_zone3/temp", "36000\n");
	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(strcmp(fixture_get_temp_sensor_label(3), "thermal_zone3") == 0);
	assert(strcmp(fixture_get_temp_sensor_source(3), "thermal_zone") == 0);
	assert(strcmp(fixture_get_temp_sensor_path(3),
		      "/sys/class/thermal/thermal_zone3/temp") == 0);
	fixture_close_power_sensor_subsystem();
}

static void test_power_meter_paths_labels_candidates_and_reads(void)
{
	static const char *const expected_labels[] = {
		"PSU B", NULL, "PSU B", "PSU C", "PSU D", NULL,
	};
	static const char *const expected_sources[] = {
		"/sys/class/hwmon/hwmon3/device/power1_average",
		"/sys/class/hwmon/hwmon4/power1_average",
		"/sys/class/hwmon/hwmon5/power1_average",
		"/sys/class/hwmon/hwmon6/device/power1_average",
		"/sys/class/hwmon/hwmon7/power1_average",
		"/sys/class/hwmon/hwmon8/device/power1_average",
	};
	static const long long expected_mw[] = {
		12000, 42000, 1, 3000, 4000, 1000,
	};
	static const char *const expected_candidates[] = {
		"/sys/class/hwmon/hwmon3/device/power1_average",
		"/sys/class/hwmon/hwmon4/power1_average",
		"/sys/class/hwmon/hwmon5/power1_average",
		"/sys/class/hwmon/hwmon6/device/power1_average",
		"/sys/class/hwmon/hwmon7/power1_average",
		"/sys/class/hwmon/hwmon8/device/power1_average",
		"/sys/class/hwmon/hwmon10/power1_average",
	};
	long long mw;

	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(fixture_get_power_meter_count() == MAX_POWER_METERS);
	for (int meter = 0; meter < MAX_POWER_METERS; meter++) {
		const char *label = fixture_get_power_meter_label(meter);

		assert(fixture_has_power_meter(meter));
		if (expected_labels[meter]) {
			assert(label != NULL);
			assert(strcmp(label, expected_labels[meter]) == 0);
		} else {
			/* No usable label: the column/probe layer falls back. */
			assert(label == NULL);
		}
		assert(strcmp(fixture_get_power_meter_source_path(meter),
			      expected_sources[meter]) == 0);
		mw = -1;
		assert(fixture_read_power_meter_mw(meter, &mw) == 0);
		assert(mw == expected_mw[meter]);
	}

	assert(!fixture_has_power_meter(-1));
	assert(!fixture_has_power_meter(MAX_POWER_METERS));
	assert(fixture_get_power_meter_label(-1) == NULL);
	assert(fixture_get_power_meter_label(MAX_POWER_METERS) == NULL);
	assert(fixture_get_power_meter_source_path(-1) == NULL);
	assert(fixture_get_power_meter_source_path(MAX_POWER_METERS) == NULL);
	assert(fixture_read_power_meter_mw(-1, &mw) < 0);
	assert(fixture_read_power_meter_mw(MAX_POWER_METERS, &mw) < 0);
	assert(fixture_read_power_meter_mw(0, NULL) < 0);
	/* Duplicate raw labels are preserved for the column layer to disambiguate. */
	assert(strcmp(fixture_get_power_meter_label(0),
		      fixture_get_power_meter_label(2)) == 0);

	/* All matches stay candidates; only the first six become meter slots. */
	assert(fixture_get_power_meter_candidate_count() == 7);
	for (int index = 0; index < 7; index++) {
		assert(strcmp(fixture_get_power_meter_candidate_path(index),
			      expected_candidates[index]) == 0);
	}
	assert(fixture_get_power_meter_candidate_path(-1) == NULL);
	assert(fixture_get_power_meter_candidate_path(7) == NULL);

	/* A malformed value invalidates only that meter and recovers later. */
	write_file("class/hwmon/hwmon4/power1_average", "bad\n");
	assert(fixture_read_power_meter_mw(1, &mw) < 0);
	assert(fixture_read_power_meter_mw(0, &mw) == 0 && mw == 12000);
	write_file("class/hwmon/hwmon4/power1_average", "42000000\n");
	assert(fixture_read_power_meter_mw(1, &mw) == 0 && mw == 42000);

	fixture_close_power_sensor_subsystem();
	assert(fixture_get_power_meter_count() == 0);
	assert(!fixture_has_power_meter(0));
	assert(fixture_get_power_meter_label(0) == NULL);
	assert(fixture_get_power_meter_source_path(0) == NULL);
	assert(fixture_get_power_meter_candidate_count() == 0);
	assert(fixture_get_power_meter_candidate_path(0) == NULL);
}

static void test_sensor_init_preserves_stdin(void)
{
	int saved_stdin = dup(STDIN_FILENO);
	int null_fd = open("/dev/null", O_RDONLY);

	assert(null_fd >= 0);
	assert(dup2(null_fd, STDIN_FILENO) >= 0);
	close(null_fd);
	assert(fcntl(STDIN_FILENO, F_GETFD) >= 0);

	assert(fixture_init_power_sensor_subsystem() == 0);
	assert(fcntl(STDIN_FILENO, F_GETFD) >= 0);
	fixture_close_power_sensor_subsystem();
	assert(fcntl(STDIN_FILENO, F_GETFD) >= 0);

	if (saved_stdin >= 0) {
		assert(dup2(saved_stdin, STDIN_FILENO) >= 0);
		close(saved_stdin);
	} else {
		close(STDIN_FILENO);
	}
}

int main(void)
{
	setup_tree();
	test_sensor_init_preserves_stdin();
	test_default_sensors_policy_decoupled_from_numa();
	test_sensor_cap_and_invalid_reading();
	test_power_meter_paths_labels_candidates_and_reads();
	test_thermal_zone_missing_type_falls_back_to_zone_name();
	cleanup_tree();
	puts("temperature sensor tests passed");
	return 0;
}
