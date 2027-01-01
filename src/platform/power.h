/* SPDX-License-Identifier: GPL-2.0 */
#ifndef ARMSTAT_POWER_H
#define ARMSTAT_POWER_H

#define POWER_SYSFS_PATH_LEN 512
#define POWER_MAX_CANDIDATES 16
#define MAX_POWER_METERS 6
#define MAX_TEMP_SENSORS 16

/* ============================================================================
 * POWER FACADE
 * Stable API consumed by collector / formatter layers.
 * ============================================================================ */

/* Initialize and cleanup the power subsystem.
 * Discovers hwmon power_meter and thermal_zone sensors. */
int init_power(void);
void close_power(void);

/* Raw power / temperature readings */

/* Checked per-meter power read (mW). Returns 0 on success, -1 if unavailable. */
int read_power_meter_mw(int index, long long *power_mw);

/* Checked bulk read; valid_mask bit N marks temps[N] as current. */
int read_all_temps_checked(int *temps, unsigned int *valid_mask,
			   int max_slots);

/* Capability / inventory queries */

/*
 * Temperature sensors are exposed in dense slots in discovery order:
 * thermal_zoneN/temp then hwmon tempN_input. Temperatures are never assigned
 * to individual CPUs. Slot count is the highest used slot plus one; sensor
 * count is the number of present sensors. Labels prefer the discovered
 * sensor label (thermal zone type or hwmon tempN_label) and otherwise fall
 * back to thermal_zoneN or tempM; up to 16 summary temperature fields
 * temp0..temp15 map to these slots.
 */
int get_temp_slot_count(void);
int get_temp_sensor_count(void);
unsigned int get_temp_slot_mask(void);
/* The only discovery mode is labeled sensors; this reports "sensors". */
const char *get_temp_policy_name(void);
const char *get_temp_sensor_label(int slot);
/* True when the raw label is a synthesized hwmon tempM fallback. */
int get_temp_sensor_label_is_fallback(int slot);
const char *get_temp_sensor_path(int slot);
const char *get_temp_sensor_source(int slot);
int get_power_meter_count(void);
int has_power_meter(int index);
const char *get_power_meter_label(int index);
const char *get_power_meter_source_path(int index);
int get_power_meter_candidate_count(void);
const char *get_power_meter_candidate_path(int index);

/* Whether per-core power telemetry is available on this platform. */
int get_per_core_power_support(void);

/* ============================================================================
 * POWER INTERVAL MODULE (power_interval.c)
 * Interval-based per-meter power calculations
 * ============================================================================ */

/* Interval-based per-meter power statistics */
void reset_power_interval(void);
void update_power_interval_stats(int index, unsigned long long delta_us,
				 unsigned long long current_power,
				 int current_valid);
double get_interval_avg_power_mw(int index);

#endif /* ARMSTAT_POWER_H */
