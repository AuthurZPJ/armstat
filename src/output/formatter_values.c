/* SPDX-License-Identifier: GPL-2.0 */
/*
 * formatter_values.c - Typed field accessors for interval records
 *
 * columns.c stores these functions in the field descriptor table. They only
 * read the already materialized interval_record and never collect or derive
 * interval data. Declarations are private to formatter_fields.h.
 */

#include <math.h>

#include "formatter.h"
#include "formatter_fields.h"
#include "pmu.h"
#include "topology.h"
#include "cpu_inventory.h"

/* ============================================================================
 * LOOKUP HELPERS
 * ============================================================================ */

static const struct cpu_row *get_cpu_row(const struct interval_record *rec,
					 int row_idx)
{
	if (!rec || row_idx < 0 || row_idx >= rec->cpu_row_count)
		return NULL;

	return &rec->cpu_rows[row_idx];
}

int get_cpu_row_id(const struct interval_record *rec, int row_idx)
{
	const struct cpu_row *row = get_cpu_row(rec, row_idx);

	if (!row)
		return -1;

	return get_cpu_id_by_tracked_idx(row->tracked_idx);
}

/* ============================================================================
 * FIELD GETTERS
 * ============================================================================ */

/*
 * Get CPU package ID
 */
#define DEFINE_CPU_TOPOLOGY_GETTER(name, lookup)			\
int get_cpu_##name(const struct interval_record *rec, int row_idx)	\
{									\
	return lookup(get_cpu_row_id(rec, row_idx));			\
}

DEFINE_CPU_TOPOLOGY_GETTER(package, get_package_id)
DEFINE_CPU_TOPOLOGY_GETTER(core, get_core_id)
DEFINE_CPU_TOPOLOGY_GETTER(numa_node, get_numa_node)

/* --- Frequency getters --- */

#define DEFINE_CPU_FREQ_GETTER(name, member, valid_member)		\
double get_cpu_##name(const struct interval_record *rec, int row_idx)	\
{									\
	const struct cpu_row *row = get_cpu_row(rec, row_idx);		\
									\
	if (!row || !row->freq.valid_member)				\
		return NAN;						\
	return row->freq.member / 1000.0;				\
}

DEFINE_CPU_FREQ_GETTER(freq_mhz, cur_freq, cur_freq_valid)
DEFINE_CPU_FREQ_GETTER(min_freq_mhz, min_freq, min_freq_valid)
DEFINE_CPU_FREQ_GETTER(max_freq_mhz, max_freq, max_freq_valid)

const char *get_cpu_governor(const struct interval_record *rec, int row_idx)
{
	const struct cpu_row *row = get_cpu_row(rec, row_idx);

	if (!row || !row->freq.governor[0])
		return NULL;
	return row->freq.governor;
}

int get_cpu_boost(const struct interval_record *rec, int row_idx)
{
	const struct cpu_row *row = get_cpu_row(rec, row_idx);

	if (!row)
		return -1;
	return row->freq.boost < 0 ? -1 : !!row->freq.boost;
}

/* --- Idle/busy getters --- */

#define DEFINE_CPU_PERCENT_GETTER(name, member)				\
double get_cpu_##name(const struct interval_record *rec, int row_idx)	\
{									\
	const struct cpu_row *row = get_cpu_row(rec, row_idx);		\
									\
	return row ? row->member : 0;					\
}

DEFINE_CPU_PERCENT_GETTER(busy_percent, busy_percent)
DEFINE_CPU_PERCENT_GETTER(idle_percent, idle_percent)
DEFINE_CPU_PERCENT_GETTER(iowait_percent, iowait_percent)

double get_cpu_ipc(const struct interval_record *rec, int row_idx)
{
	const struct cpu_row *row = get_cpu_row(rec, row_idx);

	if (!row)
		return NAN;
	if (!pmu_is_active())
		return NAN;
	return row->ipc;
}

double get_cpu_irq(const struct interval_record *rec, int row_idx)
{
	const struct cpu_row *row = get_cpu_row(rec, row_idx);

	if (!row)
		return NAN;
	return row->irq;
}

/* --- Per-idle-state getters --- */

#define DEFINE_CPU_IDLE_STATE_GETTER(state_idx)				\
double get_cpu_idle_state##state_idx(const struct interval_record *rec,	\
				    int row_idx)			\
{									\
	const struct cpu_row *row = get_cpu_row(rec, row_idx);		\
									\
	if (!row)							\
		return NAN;						\
	return row->idle_state_pct[state_idx];				\
}

DEFINE_CPU_IDLE_STATE_GETTER(0)
DEFINE_CPU_IDLE_STATE_GETTER(1)
DEFINE_CPU_IDLE_STATE_GETTER(2)
DEFINE_CPU_IDLE_STATE_GETTER(3)
DEFINE_CPU_IDLE_STATE_GETTER(4)
DEFINE_CPU_IDLE_STATE_GETTER(5)
DEFINE_CPU_IDLE_STATE_GETTER(6)
DEFINE_CPU_IDLE_STATE_GETTER(7)

/* --- Idle-state usage-rate getters --- */

#define DEFINE_CPU_IDLE_STATE_USAGE_GETTER(state_idx)				\
double get_cpu_idle_state_usage##state_idx(const struct interval_record *rec,	\
				    int row_idx)			\
{									\
	const struct cpu_row *row = get_cpu_row(rec, row_idx);		\
									\
	if (!row)							\
		return NAN;						\
	return row->idle_state_usage[state_idx];				\
}

DEFINE_CPU_IDLE_STATE_USAGE_GETTER(0)
DEFINE_CPU_IDLE_STATE_USAGE_GETTER(1)
DEFINE_CPU_IDLE_STATE_USAGE_GETTER(2)
DEFINE_CPU_IDLE_STATE_USAGE_GETTER(3)
DEFINE_CPU_IDLE_STATE_USAGE_GETTER(4)
DEFINE_CPU_IDLE_STATE_USAGE_GETTER(5)
DEFINE_CPU_IDLE_STATE_USAGE_GETTER(6)
DEFINE_CPU_IDLE_STATE_USAGE_GETTER(7)

/* --- Temperature getters --- */

/* Temperature slot getters for SUM level. */
static double get_temp_by_slot(const struct interval_record *rec, int slot)
{
	if (!rec || slot < 0 || slot >= rec->temp_count ||
	    !(rec->temp_valid_mask & (1U << slot)))
		return NAN;
	return rec->temps[slot] / 1000.0;
}

#define DEFINE_TEMP_SLOT_GETTER(slot_idx)				\
double get_temp_slot##slot_idx(const struct interval_record *rec, int row_idx)	\
{									\
	(void)row_idx;							\
	return get_temp_by_slot(rec, slot_idx);				\
}

DEFINE_TEMP_SLOT_GETTER(0)
DEFINE_TEMP_SLOT_GETTER(1)
DEFINE_TEMP_SLOT_GETTER(2)
DEFINE_TEMP_SLOT_GETTER(3)
DEFINE_TEMP_SLOT_GETTER(4)
DEFINE_TEMP_SLOT_GETTER(5)
DEFINE_TEMP_SLOT_GETTER(6)
DEFINE_TEMP_SLOT_GETTER(7)
DEFINE_TEMP_SLOT_GETTER(8)
DEFINE_TEMP_SLOT_GETTER(9)
DEFINE_TEMP_SLOT_GETTER(10)
DEFINE_TEMP_SLOT_GETTER(11)
DEFINE_TEMP_SLOT_GETTER(12)
DEFINE_TEMP_SLOT_GETTER(13)
DEFINE_TEMP_SLOT_GETTER(14)
DEFINE_TEMP_SLOT_GETTER(15)

/* --- Package getters --- */

static const struct package_row *get_package_row(
	const struct interval_record *rec,
	int pkg_idx)
{
	if (!rec || pkg_idx < 0 || pkg_idx >= rec->package_count)
		return NULL;

	return &rec->packages[pkg_idx];
}

/* cpu parameter is actually package index for package-scope fields */
#define DEFINE_PKG_INT_GETTER(name, member)				\
int get_pkg_##name(const struct interval_record *rec, int row_idx)	\
{									\
	const struct package_row *pkg = get_package_row(rec, row_idx);	\
	return pkg ? pkg->member : 0;					\
}

#define DEFINE_PKG_DOUBLE_GETTER(name, member)				\
double get_pkg_##name(const struct interval_record *rec, int row_idx)	\
{									\
	const struct package_row *pkg = get_package_row(rec, row_idx);	\
	return pkg ? pkg->member : 0;					\
}

DEFINE_PKG_INT_GETTER(package_id, package_id)
DEFINE_PKG_DOUBLE_GETTER(avg_mhz, avg_mhz)
DEFINE_PKG_DOUBLE_GETTER(idle_percent, idle_percent)
DEFINE_PKG_DOUBLE_GETTER(busy_percent, busy_percent)
DEFINE_PKG_DOUBLE_GETTER(iowait_percent, iowait_percent)
DEFINE_PKG_INT_GETTER(cpu_count, cpu_count)

/* --- Summary getters --- */

#define DEFINE_SUMMARY_GETTER(name, member, fallback)			\
double get_summary_##name(const struct interval_record *rec, int row_idx)	\
{									\
	(void)row_idx;							\
	return rec ? rec->summary.member : (fallback);			\
}

DEFINE_SUMMARY_GETTER(avg_mhz, avg_mhz, NAN)

#define DEFINE_SUMMARY_UNCORE_GETTER(uid)				\
double get_summary_uncore##uid(const struct interval_record *rec, int row_idx)	\
{									\
	(void)row_idx;							\
	return rec ? rec->summary.uncore_freq_mhz[uid] : NAN;		\
}

DEFINE_SUMMARY_UNCORE_GETTER(0)
DEFINE_SUMMARY_UNCORE_GETTER(1)
DEFINE_SUMMARY_UNCORE_GETTER(2)
DEFINE_SUMMARY_UNCORE_GETTER(3)

DEFINE_SUMMARY_GETTER(busy_percent, busy_percent, 0)
DEFINE_SUMMARY_GETTER(idle_percent, idle_percent, 0)
DEFINE_SUMMARY_GETTER(iowait_percent, iowait_percent, 0)
DEFINE_SUMMARY_GETTER(total_busy_percent, total_busy_percent, NAN)
DEFINE_SUMMARY_GETTER(any_busy_min_percent, any_busy_min_percent, NAN)
DEFINE_SUMMARY_GETTER(any_busy_max_percent, any_busy_max_percent, NAN)

#define DEFINE_SUMMARY_IDLE_STATE_GETTER(state_idx)				\
double get_summary_idle_state##state_idx(const struct interval_record *rec,	\
					 int row_idx)			\
{									\
	(void)row_idx;							\
	if (!rec)							\
		return 0;						\
	return rec->summary_idle_state_pct[state_idx];			\
}

DEFINE_SUMMARY_IDLE_STATE_GETTER(0)
DEFINE_SUMMARY_IDLE_STATE_GETTER(1)
DEFINE_SUMMARY_IDLE_STATE_GETTER(2)
DEFINE_SUMMARY_IDLE_STATE_GETTER(3)
DEFINE_SUMMARY_IDLE_STATE_GETTER(4)
DEFINE_SUMMARY_IDLE_STATE_GETTER(5)
DEFINE_SUMMARY_IDLE_STATE_GETTER(6)
DEFINE_SUMMARY_IDLE_STATE_GETTER(7)

#define DEFINE_SUMMARY_POWER_GETTER(idx)					\
double get_summary_power##idx(const struct interval_record *rec, int row_idx)	\
{									\
	(void)row_idx;							\
	return rec ? rec->summary.power_mw[idx] : NAN;			\
}

DEFINE_SUMMARY_POWER_GETTER(0)
DEFINE_SUMMARY_POWER_GETTER(1)
DEFINE_SUMMARY_POWER_GETTER(2)
DEFINE_SUMMARY_POWER_GETTER(3)
DEFINE_SUMMARY_POWER_GETTER(4)
DEFINE_SUMMARY_POWER_GETTER(5)

DEFINE_SUMMARY_GETTER(ctx_switches, ctx_switches, NAN)
DEFINE_SUMMARY_GETTER(interrupts, interrupts, NAN)
DEFINE_SUMMARY_GETTER(soft_interrupts, soft_interrupts, NAN)

double get_summary_ipc(const struct interval_record *rec, int row_idx)
{
	(void)row_idx;
	if (!rec)
		return NAN;
	if (!pmu_is_active())
		return NAN;
	return rec->summary.ipc;
}
