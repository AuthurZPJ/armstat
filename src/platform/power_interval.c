/* SPDX-License-Identifier: GPL-2.0 */
/*
 * power_interval.c - Interval-based per-meter power averaging
 *
 * Responsibilities:
 *   - Calculate per-meter average power from endpoint samples
 *
 * Does NOT handle:
 *   - Sensor discovery (power_sensor.c)
 *   - Energy integration (removed; Power is the reported interval average)
 */

#include <math.h>

#include "power.h"

/* ============================================================================
 * STATE
 * ============================================================================ */

static double interval_avg_power_mw[MAX_POWER_METERS];
static unsigned long long prev_power_reading[MAX_POWER_METERS];
static int power_initialized[MAX_POWER_METERS];
static int power_gap[MAX_POWER_METERS];

/* ============================================================================
 * PUBLIC API
 * ============================================================================ */

/*
 * Reset per-meter power interval state.
 */
void reset_power_interval(void)
{
	for (int i = 0; i < MAX_POWER_METERS; i++) {
		interval_avg_power_mw[i] = NAN;
		prev_power_reading[i] = 0;
		power_initialized[i] = 0;
		power_gap[i] = 0;
	}
}

/*
 * Update interval statistics for one power meter.
 *
 * @index: meter slot (0..MAX_POWER_METERS-1)
 * @delta_us: time elapsed since last update (microseconds)
 * @current_power: current power reading (milliwatts)
 * @current_valid: nonzero when the current reading is usable
 */
void update_power_interval_stats(int index, unsigned long long delta_us,
				 unsigned long long current_power,
				 int current_valid)
{
	double avg_mw;

	if (index < 0 || index >= MAX_POWER_METERS)
		return;

	if (!current_valid) {
		interval_avg_power_mw[index] = NAN;
		power_initialized[index] = 0;
		power_gap[index] = 1;
		return;
	}

	/* First call or recovery - initialize without bridging a missing sample. */
	if (!power_initialized[index] || delta_us == 0) {
		prev_power_reading[index] = current_power;
		if (delta_us == 0 && !power_gap[index])
			interval_avg_power_mw[index] = (double)current_power;
		else
			interval_avg_power_mw[index] = NAN;
		power_initialized[index] = 1;
		power_gap[index] = 0;
		return;
	}

	/*
	 * Treat each meter's power as a sampled signal and integrate with a
	 * trapezoid over the shared collector interval.
	 */
	avg_mw = (double)prev_power_reading[index] / 2.0 +
		(double)current_power / 2.0;
	interval_avg_power_mw[index] = avg_mw;
	prev_power_reading[index] = current_power;
}

/*
 * Get interval-average power for one meter in milliwatts.
 */
double get_interval_avg_power_mw(int index)
{
	if (index < 0 || index >= MAX_POWER_METERS)
		return NAN;
	return interval_avg_power_mw[index];
}
