/* SPDX-License-Identifier: GPL-2.0 */
/*
 * power.c - Power and temperature monitoring (facade)
 *
 * This file delegates to specialized modules:
 *   - power_sensor.c: Sensor discovery and raw reading
 *   - power_interval.c: Interval-based per-meter power calculations
 *
 * Responsibilities:
 *   - Coordinate between sub-modules
 *   - Provide backward-compatible API
 *
 * Does NOT handle:
 *   - Sensor scanning (power_sensor.c)
 *   - Power calculations (power_interval.c)
 */

#include "power.h"
#include "power_internal.h"

/*
 * Initialize power subsystem
 * Delegates to power_sensor for initialization
 */
int init_power(void)
{
	if (init_power_sensor_subsystem() < 0)
		return -1;

	/* Reset per-meter power interval state */
	reset_power_interval();

	return 0;
}

/*
 * Close power subsystem
 */
void close_power(void)
{
	close_power_sensor_subsystem();

}
