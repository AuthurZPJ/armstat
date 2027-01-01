/* SPDX-License-Identifier: GPL-2.0 */
#ifndef ARMSTAT_CPUFREQ_H
#define ARMSTAT_CPUFREQ_H

#include <stddef.h>

#define MAX_UNCORE_FREQS 4

struct cpu_freq_info {
	int cpu_id;
	unsigned int cur_freq;		/* kHz */
	int cur_freq_valid;
	unsigned int min_freq;		/* kHz */
	int min_freq_valid;
	unsigned int max_freq;		/* kHz */
	int max_freq_valid;
	int boost;			/* 0/1, or -1 if unavailable */
	char governor[32];
};

struct cpufreq_probe_info {
	int cpu_id;			/* first tracked CPU, or -1 */
	int cpu_available;
	char driver[32];
	int cpuinfo_cur_freq_available;
	int scaling_cur_freq_available;
};

/* Report cpufreq driver and current-frequency source availability for probe. */
int get_cpufreq_probe_info(struct cpufreq_probe_info *info);

/* Read current CPU frequency in kHz (tracked_idx) */
int read_cpu_freq(int tracked_idx, unsigned int *freq);

/* Read min/max frequency with independent validity for min and max. */
int read_cpu_min_max_freq_selected(int tracked_idx,
				 unsigned int *min, int *min_valid,
				 unsigned int *max, int *max_valid,
				 int read_min, int read_max);

/* Set the persistent current-frequency cache share; existing fds may shrink. */
void configure_cpufreq_fd_cache(int fd_cap, int collect_current);
int get_cpufreq_cached_fd_count(void);
void cpufreq_begin_sample(void);

/* Slow configuration sharing requires a verified common sysfs directory. */
void cpufreq_begin_config_sweep(void);
int get_cpufreq_config_representative(int tracked_idx);
int cpufreq_config_group_matches(int tracked_idx, int representative);
unsigned long long get_cpufreq_config_generation(int tracked_idx);

/* Read CPU governor (tracked_idx) */
int read_cpu_governor(int tracked_idx, char *governor, size_t len);

/* Read CPU boost state (0/1), returns -1 if unavailable (tracked_idx) */
int read_cpu_boost(int tracked_idx, int *boost);

/*
 * Uncore frequency is exposed as up to four summary fields keyed by the
 * ACPI UID of the HISI04F1 devfreq device (uncore00..uncore03).  Other
 * devfreq devices matching the legacy uncore keywords fill remaining UID
 * slots in sorted name order.
 */
int read_uncore_freq(int uid, unsigned long long *freq_hz);

/* Whether any uncore devfreq cur_freq path was discovered (read may fail). */
int has_uncore_freq_support(void);

/* Whether UID slot @uid has a discovered devfreq cur_freq path. */
int has_uncore_freq_uid(int uid);

/* Return the device name for UID @uid, or NULL if unavailable. */
const char *get_uncore_freq_device_name_uid(int uid);

/* Return the first available device name, or NULL if none was discovered. */
const char *get_uncore_freq_device_name(void);

/* All matching devfreq devices, including candidates beyond the four fields. */
int get_uncore_freq_candidate_count(void);
const char *get_uncore_freq_candidate_device(int index);

/* Initialize cpufreq subsystem */
int init_cpufreq(void);

/* Number of tracked CPUs represented by the current cached-fd set. */
int get_cpufreq_tracked_count(void);

/* Close cached file descriptors */
void close_cpufreq(void);

#endif /* ARMSTAT_CPUFREQ_H */
