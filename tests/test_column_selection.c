// SPDX-License-Identifier: GPL-2.0
/*
 * Minimal regression tests for exact field selection/hiding semantics.
 *
 * These tests include armstat.c directly so they can exercise the same static
 * parse_column_option() helper used by the real CLI without exporting extra
 * production-only symbols.
 */

#include <assert.h>
#include <string.h>
#include <unistd.h>

#include "armstat_cli.h"
#include "formatter.h"
#include "formatter_section.h"

static int scope_has_field(enum field_scope scope, const char *json_label)
{
	struct field_desc *fields[64];
	int count = 0;

	get_enabled_fields(scope, fields, &count);
	for (int i = 0; i < count; i++) {
		if (fields[i]->json_label &&
		    strcmp(fields[i]->json_label, json_label) == 0)
			return 1;
	}

	return 0;
}

static int scope_has_id(enum field_scope scope, const char *field_id)
{
	struct field_desc *fields[64];
	int count = 0;

	get_enabled_fields(scope, fields, &count);
	for (int i = 0; i < count; i++) {
		if (fields[i]->id && strcmp(fields[i]->id, field_id) == 0)
			return 1;
	}

	return 0;
}

static struct field_desc *require_field(const char *field_id)
{
	struct field_desc *field = get_field_desc(field_id);

	assert(field != NULL);
	return field;
}

static void assert_requested_mask(enum field_scope scope,
				  enum field_series series,
				  unsigned int expected)
{
	assert(get_requested_series_mask(scope, series) == expected);
}

static void assert_view_flags(int expected, int membw, int pmu)
{
	assert(show_cpu == expected);
	assert(show_freq == expected);
	assert(show_freq_config == expected);
	assert(show_idle == expected);
	assert(show_idle_usage == expected);
	assert(show_power == expected);
	assert(show_temp == expected);
	assert(show_sysstat == expected);
	assert(show_membw == membw);
	assert(show_package == expected);
	assert(show_core == expected);
	assert(show_numa == expected);
	assert(show_energy == expected);
	assert(show_pmu == pmu);
	assert(show_ipc == expected);
}

static void select_token(const char *token)
{
	clear_columns();
	assert(parse_column_option(token, 1) == 0);
}

static void test_default_columns_are_common_sum(void)
{
	struct field_desc *power = require_field("power_mw");

	reset_columns();
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "power"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "lpi0"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "lpi7"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "iowait_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "any_busy_min_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "any_busy_max_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "energy"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "idle_percent"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "lpi0_usage"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "irq"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "uncore_freq"));
	assert(section_emit_package() == 0);
	assert(power->scope == FIELD_SCOPE_SYSTEM);
	assert(power->common == 1);
}

static void test_field_registry_keys_are_unique(void)
{
	struct field_desc *fields = get_all_fields();
	int count = get_field_count();

	for (int i = 0; i < count; i++) {
		assert(fields[i].id != NULL);
		assert(fields[i].json_label != NULL);
		for (int j = i + 1; j < count; j++) {
			assert(strcmp(fields[i].id, fields[j].id) != 0);
			if (fields[i].scope == fields[j].scope)
				assert(strcmp(fields[i].json_label,
					      fields[j].json_label) != 0);
		}
	}
}

static void test_hide_exact_field_keeps_group_alive(void)
{
	reset_columns();
	parse_column_option("uncore_freq", 0);

	assert(show_freq == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "uncore_freq"));

	reset_columns();
	set_all_columns_enabled(1);
	clear_field_overrides();
	parse_column_option("boost", 0);

	assert(show_freq == 1);
	assert(show_freq_config == 1);
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "governor"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "boost"));
}

static void test_show_exact_field_whitelists_only_that_field(void)
{
	clear_columns();
	parse_column_option("uncore_freq", 1);

	assert(show_freq == 1);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	if (has_uncore_freq_support())
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "uncore_freq"));
	else
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "uncore_freq"));
}

static void test_show_exact_package_field_enables_package_section(void)
{
	clear_columns();
	set_section_default_summary_output(1);
	parse_column_option("pkg_freq_mhz", 1);

	assert(show_package == 1);
	assert(scope_has_field(FIELD_SCOPE_PACKAGE, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(section_emit_package() == 1);
}

static void test_explicit_package_group_and_hide_control_output(void)
{
	reset_columns();
	assert(parse_column_option("pkg", 1) == 0);
	assert(section_emit_package() == 1);

	select_token("package");
	assert(section_emit_package() == 1);

	set_all_columns_enabled(1);
	clear_field_overrides();
	assert(parse_column_option("pkg", 0) == 0);
	assert(section_emit_cpu() == 1);
	assert(section_emit_default_summary() == 1);
	assert(section_emit_package() == 0);
	assert(!scope_has_field(FIELD_SCOPE_CPU, "package"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));
}

static void test_idle_selection_obeys_runtime_lpi_availability(void)
{
	static const struct {
		const char *token;
		int enables_iowait;
	} cases[] = {
		{"Idle%", 0},
		{"idle", 1},
	};

	for (unsigned int i = 0; i < ARRAY_SIZE(cases); i++) {
		clear_columns();
		parse_column_option(cases[i].token, 1);

		assert(show_idle == 1);
		if (cases[i].enables_iowait)
			assert(show_iowait == 1);
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "idle_percent"));
		assert(scope_has_field(FIELD_SCOPE_CPU, "idle_percent"));
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "lpi0"));
		assert(!scope_has_field(FIELD_SCOPE_CPU, "lpi0"));
	}
}

static void test_temp_group_whitelist_obeys_runtime_temp_availability(void)
{
	clear_columns();
	parse_column_option("temp", 1);
	update_temp_field_visibility();

	assert(show_temp == 1);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "temp0"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "temp1"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "temp"));
}

static void test_temp_and_idle_field_metadata(void)
{
	struct field_desc *summary_temp = require_field("temp_vdie0");
	struct field_desc *cpu_lpi0 = require_field("idle_state0");
	struct field_desc *cpu_lpi0_usage = require_field("idle_state_usage0");

	assert((summary_temp->group_mask & FIELD_GROUP_TEMP) != 0);
	assert(summary_temp->common == 1);
	assert(cpu_lpi0->common == 1);
	assert(cpu_lpi0_usage->common == 0);
	assert(summary_temp->series == FIELD_SERIES_SUMMARY_TEMP);
	assert(summary_temp->series_index == 0);
	assert(summary_temp->enabled_ptr == &show_temp);
	assert(get_field_desc("cpu_temp_c") == NULL);
	assert(cpu_lpi0->series == FIELD_SERIES_IDLE_STATE_RESIDENCY);
	assert(cpu_lpi0->series_index == 0);
	assert(cpu_lpi0_usage->series == FIELD_SERIES_IDLE_STATE_USAGE);
	assert(cpu_lpi0_usage->series_index == 0);
	assert(strcmp(cpu_lpi0_usage->json_label, "lpi0_usage") == 0);
	assert(strcmp(cpu_lpi0->label, cpu_lpi0_usage->label) != 0);
}

static void test_p1_field_metadata_and_order(void)
{
	struct field_desc *total = require_field("total_busy_percent");
	struct field_desc *any_min = require_field("any_busy_min_percent");
	struct field_desc *any_max = require_field("any_busy_max_percent");
	struct field_desc *cpu_irq = require_field("cpu_irq");
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	int summary_count = 0;
	int cpu_count = 0;
	int package_count = 0;
	int common_count = 0;
	int total_idx = -1;
	int any_min_idx = -1;
	int any_max_idx = -1;
	int iowait_idx = -1;
	int energy_idx = -1;
	int cpu_iowait_idx = -1;
	int cpu_irq_idx = -1;

	assert(field_count == 62);
	assert(total->scope == FIELD_SCOPE_SYSTEM);
	assert(total->type == FIELD_TYPE_DOUBLE);
	assert(total->decimals == 2);
	assert(total->group_mask == FIELD_GROUP_IDLE);
	assert(total->common == 0);
	assert(strcmp(total->label, "TotlBusy%") == 0);
	assert(strcmp(total->json_label, "total_busy_percent") == 0);
	assert(strcmp(total->unit, "%") == 0);
	assert(total->enabled_ptr == &show_idle);
	assert(strcmp(any_min->label, "AnyBusyMin%") == 0);
	assert(strcmp(any_min->json_label, "any_busy_min_percent") == 0);
	assert(strcmp(any_max->label, "AnyBusyMax%") == 0);
	assert(strcmp(any_max->json_label, "any_busy_max_percent") == 0);
	assert(any_min->common == 0 && any_max->common == 0);
	assert(any_min->group_mask == FIELD_GROUP_IDLE);
	assert(any_max->group_mask == FIELD_GROUP_IDLE);
	assert(cpu_irq->scope == FIELD_SCOPE_CPU);
	assert(cpu_irq->type == FIELD_TYPE_DOUBLE);
	assert(cpu_irq->decimals == 0);
	assert(cpu_irq->group_mask == FIELD_GROUP_SYSSTAT);
	assert(cpu_irq->common == 0);
	assert(strcmp(cpu_irq->label, "IRQ") == 0);
	assert(strcmp(cpu_irq->json_label, "irq") == 0);
	assert(strcmp(cpu_irq->unit, "count/interval") == 0);
	assert(cpu_irq->enabled_ptr == &show_sysstat);

	for (int i = 0; i < field_count; i++) {
		const char *id = fields[i].id;

		if (fields[i].common)
			common_count++;
		if (fields[i].scope == FIELD_SCOPE_SYSTEM)
			summary_count++;
		else if (fields[i].scope == FIELD_SCOPE_CPU)
			cpu_count++;
		else if (fields[i].scope == FIELD_SCOPE_PACKAGE)
			package_count++;
		if (strcmp(id, "total_busy_percent") == 0)
			total_idx = i;
		else if (strcmp(id, "any_busy_min_percent") == 0)
			any_min_idx = i;
		else if (strcmp(id, "any_busy_max_percent") == 0)
			any_max_idx = i;
		else if (strcmp(id, "iowait_percent") == 0)
			iowait_idx = i;
		else if (strcmp(id, "energy_joules") == 0)
			energy_idx = i;
		else if (strcmp(id, "cpu_iowait_percent") == 0)
			cpu_iowait_idx = i;
		else if (strcmp(id, "cpu_irq") == 0)
			cpu_irq_idx = i;
	}
	assert(common_count == 35);
	assert(summary_count == 27);
	assert(cpu_count == 29);
	assert(package_count == 6);
	assert(iowait_idx >= 0 && total_idx == iowait_idx + 1);
	assert(any_min_idx == total_idx + 1);
	assert(any_max_idx == any_min_idx + 1);
	assert(energy_idx == any_max_idx + 1);
	assert(cpu_iowait_idx >= 0 && cpu_irq_idx == cpu_iowait_idx + 1);
	assert(cpu_irq_idx == field_count - 1);
}

static void test_idle_residency_and_usage_are_independently_selectable(void)
{
	select_token("lpi0_usage");
	assert(scope_has_field(FIELD_SCOPE_CPU, "lpi0_usage"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "lpi0"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "lpi0"));
	assert(get_enabled_series_mask(
		FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_USAGE) == 1U);
	assert(get_enabled_series_mask(
		FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY) == 0U);

	select_token("lpi0");
	assert(scope_has_field(FIELD_SCOPE_CPU, "lpi0"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "lpi0"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "lpi0_usage"));
	assert(get_enabled_series_mask(
		FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY) == 1U);
	assert(get_enabled_series_mask(
		FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_USAGE) == 0U);
}

static void test_all_columns_include_ipc_and_membw_without_raw_pmu(void)
{
	clear_columns();
	set_all_columns_enabled(1);

	assert_view_flags(1, 1, 0);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "ipc"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "irq"));
}

static void test_show_all_remains_union_with_later_tokens(void)
{
	select_token("all,summary_freq_mhz");

	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "power"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));

	select_token("all,freq");

	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "power"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));
}

static void test_hide_all_turns_off_explicit_pmu_and_ipc(void)
{
	clear_columns();
	enable_pmu(1);
	enable_ipc(1);
	assert(parse_column_option("membw", 1) == 0);

	parse_column_option("all", 0);

	assert_view_flags(0, 0, 0);
}

static void test_membw_selection_and_hide_overrides(void)
{
	const char *selections[] = {"membw", "mem", "mem_bw"};
	const char *unions[] = {"all,membw", "membw,all", "mem_bw,all"};
	struct field_desc *field = require_field("mem_bw");

	assert(field->scope == FIELD_SCOPE_SYSTEM);
	assert(field->group_mask == FIELD_GROUP_MEMBW);
	assert(strcmp(field->unit, "MiB/s") == 0);
	for (unsigned int i = 0; i < sizeof(selections) / sizeof(selections[0]); i++) {
		select_token(selections[i]);
		assert(show_membw == 1);
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
		assert(!any_fields_enabled(FIELD_SCOPE_CPU));
		assert(show_ipc == 0 && show_pmu == 0);
	}

	for (unsigned int i = 0; i < sizeof(unions) / sizeof(unions[0]); i++) {
		select_token(unions[i]);
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
		assert(scope_has_field(FIELD_SCOPE_CPU, "governor"));
		assert(parse_column_option("membw", 0) == 0);
		assert(parse_column_option("all", 1) == 0);
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	}

	/* all itself now includes MemBW; a later -H still wins. */
	select_token("all");
	assert(show_membw == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(parse_column_option("mem_bw", 0) == 0);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(parse_column_option("all", 1) == 0);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
}

static void test_groups_ignore_case_and_separate_frequency_configuration(void)
{
	select_token("FrEq");
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "min"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "governor"));
	assert(show_cpu == 1);
	assert(section_emit_cpu() == 1);
	assert(section_emit_package() == 0);

	assert(parse_column_option("FREQ-CONFIG", 1) == 0);
	assert(section_emit_cpu() == 1);
	assert(section_emit_package() == 0);
	assert(scope_has_field(FIELD_SCOPE_CPU, "min"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "max"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "boost"));
	assert(parse_column_option("freq-config", 0) == 0);
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "min"));
}

static void test_cpu_scope_groups_add_cpu_rows(void)
{
	const char *groups[] = {
		"cpu", "core", "numa", "freq", "freq-config", "idle",
		"idle-usage", "pmu", "sysstat", "ipc",
	};
	const char *summary_groups[] = {"freq", "idle", "ipc", "sysstat"};

	for (unsigned int i = 0; i < ARRAY_SIZE(groups); i++) {
		clear_columns();
		set_section_summary_mode(0);
		set_section_default_summary_output(1);
		assert(parse_column_option(groups[i], 1) == 0);
		assert(show_cpu == 1);
		assert(section_emit_cpu() == 1);
		assert(section_emit_package() == 0);
	}

	/* freq: SUM and CPU frequency columns, CPU rows, no package rows. */
	select_token("freq");
	assert(show_cpu == 1 && show_freq == 1);
	assert(section_emit_cpu() == 1 && section_emit_package() == 0);
	assert(section_emit_default_summary() == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "min"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "governor"));

	/* idle: SUM and CPU utilization columns plus CPU rows. */
	select_token("idle");
	assert(show_cpu == 1 && show_idle == 1 && show_iowait == 1);
	assert(section_emit_cpu() == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "iowait_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "any_busy_min_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "any_busy_max_percent"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "busy_percent"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "idle_percent"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "iowait_percent"));

	/* ipc: SUM and CPU IPC fields, CPU rows. */
	select_token("ipc");
	assert(show_cpu == 1 && show_ipc == 1);
	assert(section_emit_cpu() == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "ipc"));

	/* pmu: raw PMU stays opt-in, but CPU rows are part of the view. */
	select_token("pmu");
	assert(show_pmu == 1 && show_cpu == 1);
	assert(section_emit_cpu() == 1);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));

	/* all: full base view still expands SUM, package, and CPU rows. */
	select_token("all");
	assert(show_cpu == 1 && show_package == 1);
	assert(section_emit_cpu() == 1 && section_emit_package() == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "any_busy_min_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "any_busy_max_percent"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "irq"));
	assert(show_membw == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(!show_pmu);

	/* sysstat/irq select summary sysstat plus CPU IRQ rows. */
	select_token("sysstat");
	assert(show_cpu == 1 && show_sysstat == 1);
	assert(section_emit_cpu() == 1 && section_emit_package() == 0);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "interrupts"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "soft_interrupts"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "irq"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));

	select_token("irq");
	assert(show_cpu == 1 && show_sysstat == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "interrupts"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "irq"));

	/* The IRQ label/group alias resolves to sysstat before the field label. */
	select_token("IRQ");
	assert(show_cpu == 1 && show_sysstat == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "interrupts"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "irq"));

	select_token("cpu_irq");
	assert(show_cpu == 1 && show_sysstat == 1);
	assert(scope_has_field(FIELD_SCOPE_CPU, "irq"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "interrupts"));

	/* -S suppresses CPU rows at serialization while keeping SUM fields. */
	for (unsigned int i = 0; i < ARRAY_SIZE(summary_groups); i++) {
		clear_columns();
		set_section_summary_mode(1);
		assert(parse_column_option(summary_groups[i], 1) == 0);
		assert(section_is_summary_mode() == 1);
		assert(section_emit_mixed_csv() == 0);
		assert(any_fields_enabled(FIELD_SCOPE_SYSTEM));
	}
	set_section_summary_mode(0);
}

static void test_group_rows_respect_hide_and_repeated_show(void)
{
	/* -H cpu after -s freq leaves the summary frequency view. */
	select_token("freq");
	assert(parse_column_option("cpu", 0) == 0);
	assert(show_cpu == 0 && section_emit_cpu() == 0);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));

	/* A later CPU-row group restores rows and clears the hide override. */
	assert(parse_column_option("freq", 1) == 0);
	assert(show_cpu == 1 && section_emit_cpu() == 1);

	/* -H freq hides the fields; the group's row switch stays enabled. */
	select_token("freq");
	assert(parse_column_option("freq", 0) == 0);
	assert(show_cpu == 1 && section_emit_cpu() == 1);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(section_has_output() == 0);
}

static void test_stable_ids_select_one_scope_and_aliases_keep_rows_opt_in(void)
{
	select_token("idle_percent");
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "idle_percent"));
	assert(!scope_has_field(FIELD_SCOPE_PACKAGE, "idle_percent"));
	assert(section_emit_cpu() == 0);
	assert(section_emit_package() == 0);

	select_token("cpu_busy_percent");
	assert(scope_has_field(FIELD_SCOPE_CPU, "busy_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(!scope_has_field(FIELD_SCOPE_PACKAGE, "busy_percent"));
	assert(section_emit_cpu() == 1);
	assert(section_emit_package() == 0);

	select_token("Busy%");
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "busy_percent"));
	assert(section_emit_cpu() == 0);
	assert(section_emit_package() == 0);

	select_token("Min");
	assert(scope_has_field(FIELD_SCOPE_CPU, "min"));
	assert(section_emit_cpu() == 1);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(section_emit_package() == 0);

	select_token("Governor");
	assert(scope_has_field(FIELD_SCOPE_CPU, "governor"));
	assert(section_emit_cpu() == 1);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));

	select_token("idle");
	assert(parse_column_option("idle_percent", 0) == 0);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "idle_percent"));
}

static void test_residency_and_usage_hiding_preserves_the_other_family(void)
{
	reset_columns();
	set_all_columns_enabled(1);
	clear_field_overrides();
	assert(parse_column_option("idle_state_usage0", 0) == 0);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_USAGE,
			      0xfeU);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY,
			      0xffU);
	assert_requested_mask(FIELD_SCOPE_SYSTEM,
			      FIELD_SERIES_IDLE_STATE_RESIDENCY, 0xffU);

	reset_columns();
	set_all_columns_enabled(1);
	clear_field_overrides();
	assert(parse_column_option("idle_state0", 0) == 0);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY,
			      0xfeU);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_USAGE,
			      0xffU);
	assert_requested_mask(FIELD_SCOPE_SYSTEM,
			      FIELD_SERIES_IDLE_STATE_RESIDENCY, 0xffU);

	assert(parse_column_option("idle", 0) == 0);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY,
			      0U);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_USAGE,
			      0xffU);

	reset_columns();
	set_all_columns_enabled(1);
	clear_field_overrides();
	assert(parse_column_option("idle-usage", 0) == 0);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_USAGE,
			      0U);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY,
			      0xffU);
}

static void test_requested_idle_states_exist_before_runtime_discovery(void)
{
	select_token("idle_state_usage7");
	assert(section_emit_cpu() == 1);
	/* Discovery has not populated any runtime-visible state yet. */
	show_idle_state[7] = 0;
	assert(get_enabled_series_mask(FIELD_SCOPE_CPU,
		FIELD_SERIES_IDLE_STATE_USAGE) == 0U);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_USAGE,
			      0x80U);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY,
			      0U);
	assert_requested_mask(FIELD_SCOPE_SYSTEM,
			      FIELD_SERIES_IDLE_STATE_RESIDENCY, 0U);

	select_token("sum_idle_state7");
	assert_requested_mask(FIELD_SCOPE_SYSTEM,
			      FIELD_SERIES_IDLE_STATE_RESIDENCY, 0x80U);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY,
			      0U);

	select_token("IDLE-USAGE");
	assert(section_emit_cpu() == 1);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_USAGE,
			      0xffU);
	assert_requested_mask(FIELD_SCOPE_CPU, FIELD_SERIES_IDLE_STATE_RESIDENCY,
			      0U);
}

static void test_no_perf_hides_ipc_without_narrowing_selected_metrics(void)
{
	char *default_view[] = {"armstat", "-P", NULL};
	char *live[] = {"armstat", "--with-cpu", "-P", NULL};
	char *full[] = {"armstat", "-s", "all", "-P", NULL};
	char *cpu[] = {"armstat", "-s", "cpu", "-P", NULL};
	char **views[] = {default_view, live, full, cpu};
	int counts[] = {2, 3, 4, 4};

	for (int i = 0; i < ARRAY_SIZE(views); i++) {
		struct armstat_options opts = default_options;

		reset_columns();
		optind = 1;
		assert(parse_args(counts[i], views[i], &opts) == 0);
		assert(apply_default_pmu_events(&opts) == 0);
		assert(opts.no_perf == 1 && opts.pmu_auto == 0);
		assert(opts.pmu_events == NULL);
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "ipc"));
		assert(!scope_has_field(FIELD_SCOPE_CPU, "ipc"));
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq") == (i != 3));
		assert(scope_has_field(FIELD_SCOPE_CPU, "freq") == (i != 0));
		assert(scope_has_field(FIELD_SCOPE_CPU, "busy_percent") == (i != 0));
		assert(section_emit_cpu() == (i != 0));
		assert(section_emit_default_summary() == (i != 3));
		assert(section_emit_package() == (i == 2));
		assert(show_membw == (i == 2));
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw") == (i == 2));
	}
}

static int cli_argc(char **argv)
{
	int argc = 0;

	while (argv[argc])
		argc++;
	return argc;
}

static struct armstat_options parse_cli_args(int argc, char **argv)
{
	struct armstat_options opts = default_options;

	reset_columns();
	optind = 1;
	assert(parse_args(argc, argv, &opts) == 0);
	return opts;
}

static void assert_cli_parse_error(int argc, char **argv)
{
	struct armstat_options opts = default_options;

	reset_columns();
	optind = 1;
	assert(parse_args(argc, argv, &opts) < 0);
}

static void test_declarative_cli_selection_semantics(void)
{
	char *all[] = {"armstat", "-s", "all", NULL};
	char *short_all[] = {"armstat", "-a", NULL};
	char *long_all[] = {"armstat", "--all", NULL};
	char *with_cpu[] = {"armstat", "--with-cpu", NULL};
	char *all_hide_membw[] = {"armstat", "-s", "all", "-H", "mem_bw", NULL};
	char *hide_membw_all[] = {"armstat", "-H", "mem_bw", "-s", "all", NULL};
	char *all_hide_ipc[] = {"armstat", "-s", "all", "-H", "ipc", NULL};
	char *hide_ipc_all[] = {"armstat", "-H", "ipc", "-s", "all", NULL};
	char *all_hide_cpu[] = {"armstat", "-s", "all", "-H", "cpu", NULL};
	char *all_hide_pkg[] = {"armstat", "-s", "all", "-H", "pkg", NULL};
	char *summary_all[] = {"armstat", "-S", "-s", "all", NULL};
	char *summary_short_all[] = {"armstat", "-S", "-a", NULL};
	char *cpu_with_cpu[] = {"armstat", "-s", "cpu", "--with-cpu", NULL};
	char *with_cpu_cpu[] = {"armstat", "--with-cpu", "-s", "cpu", NULL};
	char *freq_with_cpu[] = {"armstat", "-s", "freq", "--with-cpu", NULL};
	char *ipc_hidden_again[] = {"armstat", "-I", "-H", "ipc", "-I", NULL};
	char *pmu_hidden_ipc[] = {"armstat", "-I", "-H", "pmu", "-I", NULL};
	char *pair_hide_pmu[] = {
		"armstat", "-p", "cycles,instructions", "-H", "pmu", NULL,
	};
	char *hide_all[] = {"armstat", "-H", "all", NULL};
	char *hide_all_j[] = {"armstat", "-H", "all", "-J", NULL};
	char *j_hide_all[] = {"armstat", "-J", "-H", "all", NULL};
	char *hide_all_a[] = {"armstat", "-H", "all", "-a", NULL};
	char *a_hide_all[] = {"armstat", "-a", "-H", "all", NULL};
	char *all_hide_all[] = {"armstat", "-s", "all", "-H", "all", NULL};
	char *hide_all_i[] = {"armstat", "-H", "all", "-I", NULL};
	char *hide_all_p[] = {
		"armstat", "-H", "all", "-p", "cycles", NULL,
	};
	char *summary_cpu[] = {"armstat", "-S", "-s", "cpu", NULL};
	char *summary_cpu_irq[] = {"armstat", "-S", "-s", "cpu_irq", NULL};
	char *summary_pkg[] = {"armstat", "-S", "-s", "pkg", NULL};
	char *pmu_hide_pmu[] = {"armstat", "-s", "pmu", "-H", "pmu", NULL};
	char *ipc_hide_ipc[] = {"armstat", "-s", "ipc", "-H", "ipc", NULL};
	struct armstat_options opts;

	/* -a, --all, and -s all are the full view including MemBW/package rows. */
	char **full_views[] = {all, short_all, long_all};
	for (unsigned int i = 0; i < ARRAY_SIZE(full_views); i++) {
		opts = parse_cli_args(cli_argc(full_views[i]), full_views[i]);
		assert(show_membw == 1 && show_package == 1);
		assert(show_cpu == 1 && show_pmu == 0);
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ctx_switches"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
		assert(scope_has_id(FIELD_SCOPE_CPU, "cpu_idle_percent"));
		assert(scope_has_id(FIELD_SCOPE_CPU, "idle_state_usage0"));
		assert(scope_has_id(FIELD_SCOPE_CPU, "cpu_irq"));
		assert(section_emit_cpu() == 1);
		assert(section_emit_package() == 1);
		assert(opts.summary_mode == 0);
	}

	opts = parse_cli_args(cli_argc(with_cpu), with_cpu);
	assert(show_cpu == 1 && show_membw == 0);
	assert(show_pmu == 0 && show_sysstat == 0 && show_idle_usage == 0);
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "governor"));
	assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(section_emit_package() == 0);

	/* -H always subtracts, regardless of order. */
	char **hide_membw_orders[] = {all_hide_membw, hide_membw_all};
	for (unsigned int i = 0; i < ARRAY_SIZE(hide_membw_orders); i++) {
		parse_cli_args(cli_argc(hide_membw_orders[i]),
			       hide_membw_orders[i]);
		assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ctx_switches"));
		assert(scope_has_id(FIELD_SCOPE_CPU, "cpu_irq"));
		assert(section_emit_package() == 1);
	}
	char **hide_ipc_orders[] = {all_hide_ipc, hide_ipc_all};
	for (unsigned int i = 0; i < ARRAY_SIZE(hide_ipc_orders); i++) {
		parse_cli_args(cli_argc(hide_ipc_orders[i]),
			       hide_ipc_orders[i]);
		assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "ipc"));
		assert(!scope_has_id(FIELD_SCOPE_CPU, "cpu_ipc"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ctx_switches"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
	}

	parse_cli_args(cli_argc(all_hide_cpu), all_hide_cpu);
	assert(show_cpu == 0 && section_emit_cpu() == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(section_emit_package() == 1);

	parse_cli_args(cli_argc(all_hide_pkg), all_hide_pkg);
	assert(show_package == 0 && section_emit_package() == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_PACKAGE));
	assert(!scope_has_id(FIELD_SCOPE_CPU, "package"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "core"));
	assert(section_emit_cpu() == 1);
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));

	/* -S keeps all selected summary fields only. */
	char **summary_full[] = {summary_all, summary_short_all};
	for (unsigned int i = 0; i < ARRAY_SIZE(summary_full); i++) {
		opts = parse_cli_args(cli_argc(summary_full[i]),
				      summary_full[i]);
		assert(opts.summary_mode == 1);
		assert(section_is_summary_mode() == 1);
		assert(section_emit_cpu() == 0 && section_emit_package() == 0);
		assert(!any_fields_enabled(FIELD_SCOPE_CPU));
		assert(!any_fields_enabled(FIELD_SCOPE_PACKAGE));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ctx_switches"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "energy_joules"));
	}

	/* --with-cpu on explicit CPU selection stays CPU-common only. */
	parse_cli_args(cli_argc(cpu_with_cpu), cpu_with_cpu);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(scope_has_id(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(section_emit_cpu() == 1);
	assert(section_emit_default_summary() == 0);

	parse_cli_args(cli_argc(with_cpu_cpu), with_cpu_cpu);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(scope_has_id(FIELD_SCOPE_CPU, "governor"));

	parse_cli_args(cli_argc(freq_with_cpu), freq_with_cpu);
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "freq_mhz"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "governor"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "cpu_busy_percent"));

	/* Repeated -I after -H ipc does not restore hidden IPC fields; raw PMU stays. */
	parse_cli_args(cli_argc(ipc_hidden_again), ipc_hidden_again);
	assert(show_pmu == 1);
	assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(!scope_has_id(FIELD_SCOPE_CPU, "cpu_ipc"));
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));

	parse_cli_args(cli_argc(pmu_hidden_ipc), pmu_hidden_ipc);
	assert(show_pmu == 0);
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "cpu_ipc"));

	parse_cli_args(cli_argc(pair_hide_pmu), pair_hide_pmu);
	assert(show_pmu == 0 && show_cpu == 0);
	assert(section_emit_cpu() == 0);
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(!scope_has_id(FIELD_SCOPE_CPU, "cpu_ipc"));

	/* Structurally empty selections fail during parse_args. */
	char **empty_views[] = {
		hide_all, hide_all_j, j_hide_all, hide_all_a, a_hide_all,
		all_hide_all, hide_all_i, hide_all_p, summary_cpu,
		summary_cpu_irq, summary_pkg, pmu_hide_pmu, ipc_hide_ipc,
	};
	for (unsigned int i = 0; i < ARRAY_SIZE(empty_views); i++)
		assert_cli_parse_error(cli_argc(empty_views[i]),
				       empty_views[i]);
}

int main(void)
{
	test_field_registry_keys_are_unique();
	test_default_columns_are_common_sum();
	test_hide_exact_field_keeps_group_alive();
	test_show_exact_field_whitelists_only_that_field();
	test_show_exact_package_field_enables_package_section();
	test_explicit_package_group_and_hide_control_output();
	test_idle_selection_obeys_runtime_lpi_availability();
	test_temp_group_whitelist_obeys_runtime_temp_availability();
	test_temp_and_idle_field_metadata();
	test_p1_field_metadata_and_order();
	test_idle_residency_and_usage_are_independently_selectable();
	test_all_columns_include_ipc_and_membw_without_raw_pmu();
	test_show_all_remains_union_with_later_tokens();
	test_hide_all_turns_off_explicit_pmu_and_ipc();
	test_membw_selection_and_hide_overrides();
	test_groups_ignore_case_and_separate_frequency_configuration();
	test_cpu_scope_groups_add_cpu_rows();
	test_group_rows_respect_hide_and_repeated_show();
	test_stable_ids_select_one_scope_and_aliases_keep_rows_opt_in();
	test_residency_and_usage_hiding_preserves_the_other_family();
	test_requested_idle_states_exist_before_runtime_discovery();
	test_no_perf_hides_ipc_without_narrowing_selected_metrics();
	test_declarative_cli_selection_semantics();
	return 0;
}
