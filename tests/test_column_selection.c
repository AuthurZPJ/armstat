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
#include "label_sanitize.h"

static int cli_argc(char **argv);
static struct armstat_options parse_cli_args(int argc, char **argv);
static void assert_cli_parse_error(int argc, char **argv);

static int scope_has_field(enum field_scope scope, const char *json_label)
{
	struct field_desc *fields[MAX_FIELDS];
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
	struct field_desc *fields[MAX_FIELDS];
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

/* Fields structurally selected by the CLI, before discovery availability. */
static int selected_field_count(enum field_scope scope)
{
	struct field_desc *fields = get_all_fields();
	int count = 0;

	for (int i = 0; i < get_field_count(); i++) {
		if (fields[i].scope == scope &&
		    !field_is_hidden_by_override(i))
			count++;
	}
	return count;
}

static void assert_requested_mask(enum field_scope scope,
				  enum field_series series,
				  unsigned int expected)
{
	assert(get_requested_series_mask(scope, series) == expected);
}

static void assert_view_flags(int expected, int pmu)
{
	assert(show_cpu == expected);
	assert(show_freq == expected);
	assert(show_freq_config == expected);
	assert(show_idle == expected);
	assert(show_idle_usage == expected);
	assert(show_power == expected);
	assert(show_temp == expected);
	assert(show_sysstat == expected);
	assert(show_package == expected);
	assert(show_core == expected);
	assert(show_numa == expected);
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
	struct field_desc *power = require_field("power00");

	reset_columns();
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "lpi0"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "lpi7"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "iowait_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "any_busy_min_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "any_busy_max_percent"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "idle_percent"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "lpi0_usage"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "irq"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "uncore00"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "uncore01"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "uncore02"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "uncore03"));
	/* Power fields are common summary fields, gated on meter discovery. */
	assert(show_power == 1);
	for (int meter = 0; meter < MAX_POWER_METERS; meter++) {
		char id[16];

		snprintf(id, sizeof(id), "power%02d", meter);
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, id));
	}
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
	/* The scalar uncore field was replaced by per-UID fields. */
	assert(get_field_desc("uncore_freq") == NULL);
	assert(get_field_desc("power_mw") == NULL);
	assert(get_field_desc("energy_joules") == NULL);
	assert(get_field_desc("mem_bw") == NULL);
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		char id[16];

		snprintf(id, sizeof(id), "uncore%02d", uid);
		assert(get_field_desc(id) != NULL);
	}
	for (int meter = 0; meter < MAX_POWER_METERS; meter++) {
		char id[16];

		snprintf(id, sizeof(id), "power%02d", meter);
		assert(get_field_desc(id) != NULL);
	}
	/* The old temp_vdie fields were replaced by 16 stable temp slots. */
	assert(get_field_desc("temp_vdie0") == NULL);
	assert(get_field_desc("temp_vdie3") == NULL);
	for (int slot = 0; slot < MAX_TEMP_SENSORS; slot++) {
		char id[16];

		snprintf(id, sizeof(id), "temp%d", slot);
		assert(get_field_desc(id) != NULL);
	}
}

static void test_hide_exact_field_keeps_group_alive(void)
{
	struct field_desc *fields = get_all_fields();
	int uid_index[MAX_UNCORE_FREQS];
	int summary_freq_index =
		(int)(require_field("summary_freq_mhz") - fields);

	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		char id[16];

		snprintf(id, sizeof(id), "uncore%02d", uid);
		uid_index[uid] = (int)(require_field(id) - fields);
	}

	/* -H uncore_freq is the group alias and hides every UID field. */
	reset_columns();
	assert(parse_column_option("uncore_freq", 0) == 0);

	assert(show_freq == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		char id[16];

		snprintf(id, sizeof(id), "uncore%02d", uid);
		assert(field_is_hidden_by_override(uid_index[uid]));
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, id));
	}

	reset_columns();
	assert(parse_column_option("uncore", 0) == 0);
	assert(show_freq == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(!field_is_hidden_by_override(summary_freq_index));
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++)
		assert(field_is_hidden_by_override(uid_index[uid]));

	/* -H uncore00 hides exactly one UID field, not the whole group. */
	reset_columns();
	assert(parse_column_option("uncore00", 0) == 0);
	assert(show_freq == 1);
	assert(field_is_hidden_by_override(uid_index[0]));
	for (int uid = 1; uid < MAX_UNCORE_FREQS; uid++)
		assert(!field_is_hidden_by_override(uid_index[uid]));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));

	/* -H freq hides summary/CPU/package frequency and every UID field. */
	reset_columns();
	assert(parse_column_option("freq", 0) == 0);
	assert(field_is_hidden_by_override(summary_freq_index));
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++)
		assert(field_is_hidden_by_override(uid_index[uid]));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "freq"));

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
	const char *aliases[] = {"uncore", "uncore_freq"};
	struct field_desc *fields = get_all_fields();

	clear_columns();
	assert(parse_column_option("uncore00", 1) == 0);

	assert(show_freq == 1);
	assert(show_cpu == 0);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "freq"));
	/* Runtime discovery gates UID columns; without a source none are enabled. */
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		char id[16];

		snprintf(id, sizeof(id), "uncore%02d", uid);
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, id));
	}
	assert(!field_is_hidden_by_override(
		(int)(require_field("uncore01") - fields)));

	/* The group and its alias whitelist all UID fields and request freq. */
	for (unsigned int i = 0; i < ARRAY_SIZE(aliases); i++) {
		clear_columns();
		assert(parse_column_option(aliases[i], 1) == 0);
		assert(show_freq == 1);
		assert(show_cpu == 0);
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
		assert(!scope_has_field(FIELD_SCOPE_CPU, "freq"));
	}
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
	for (int slot = 0; slot < MAX_TEMP_SENSORS; slot++) {
		char id[16];

		snprintf(id, sizeof(id), "temp%d", slot);
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, id));
	}
	assert(!scope_has_field(FIELD_SCOPE_CPU, "temp"));
}

static void test_temp_and_idle_field_metadata(void)
{
	struct field_desc *summary_temp = require_field("temp0");
	struct field_desc *cpu_lpi0 = require_field("idle_state0");
	struct field_desc *cpu_lpi0_usage = require_field("idle_state_usage0");

	assert((summary_temp->group_mask & FIELD_GROUP_TEMP) != 0);
	assert(summary_temp->common == 1);
	assert(cpu_lpi0->common == 1);
	assert(cpu_lpi0_usage->common == 0);
	assert(summary_temp->series == FIELD_SERIES_SUMMARY_TEMP);
	assert(summary_temp->series_index == 0);
	assert(summary_temp->enabled_ptr == &show_temp);
	assert(strcmp(summary_temp->unit, "degC") == 0);
	assert(get_field_desc("cpu_temp_c") == NULL);
	for (int slot = 0; slot < MAX_TEMP_SENSORS; slot++) {
		char id[16], label[16], json[16];
		struct field_desc *field;

		snprintf(id, sizeof(id), "temp%d", slot);
		snprintf(label, sizeof(label), "Temp%d", slot + 1);
		snprintf(json, sizeof(json), "temp%d", slot);
		field = require_field(id);
		assert(field->scope == FIELD_SCOPE_SYSTEM);
		assert(field->type == FIELD_TYPE_DOUBLE);
		assert(field->decimals == 2);
		assert(field->common == 1);
		assert(strcmp(field->unit, "degC") == 0);
		assert(strcmp(field->label, label) == 0);
		assert(strcmp(field->json_label, json) == 0);
		assert(field->group_mask == FIELD_GROUP_TEMP);
		assert(field->series == FIELD_SERIES_SUMMARY_TEMP);
		assert(field->series_index == slot);
		assert(field->enabled_ptr == &show_temp);
	}
	assert(cpu_lpi0->series == FIELD_SERIES_IDLE_STATE_RESIDENCY);
	assert(cpu_lpi0->series_index == 0);
	assert(cpu_lpi0_usage->series == FIELD_SERIES_IDLE_STATE_USAGE);
	assert(cpu_lpi0_usage->series_index == 0);
	assert(strcmp(cpu_lpi0_usage->json_label, "lpi0_usage") == 0);
	assert(strcmp(cpu_lpi0->label, cpu_lpi0_usage->label) != 0);
}

static int temp_field_index(int slot)
{
	char id[16];

	snprintf(id, sizeof(id), "temp%d", slot);
	return (int)(require_field(id) - get_all_fields());
}

static void test_temp_group_selection_and_hide(void)
{
	char *temp_group[] = {"armstat", "-s", "temp", NULL};
	char *temp_one[] = {"armstat", "-s", "temp0", NULL};
	char *temp_hide_one[] = {
		"armstat", "-s", "temp", "-H", "temp0", NULL,
	};
	char *temp_hide_all[] = {
		"armstat", "-s", "temp",
		"-H",
		"temp0,temp1,temp2,temp3,temp4,temp5,temp6,temp7,"
		"temp8,temp9,temp10,temp11,temp12,temp13,temp14,temp15",
		NULL,
	};
	char *temp_group_hidden[] = {
		"armstat", "-s", "temp", "-H", "temp", NULL,
	};
	char *temp_one_hide_self[] = {
		"armstat", "-s", "temp0", "-H", "temp0", NULL,
	};
	char *temp_one_hide_sibling[] = {
		"armstat", "-s", "temp0", "-H", "temp1", NULL,
	};
	char *hide_temp_default[] = {"armstat", "-H", "temp", NULL};
	char *hide_temp_one[] = {"armstat", "-H", "temp0", NULL};
	char *old_temp_show[] = {"armstat", "-s", "temp_vdie0", NULL};
	char *old_temp_hide[] = {"armstat", "-H", "temp_vdie0", NULL};
	int freq_index = (int)(require_field("summary_freq_mhz") -
			       get_all_fields());

	/* -s temp selects all 16 summary slots without CPU rows. */
	parse_cli_args(cli_argc(temp_group), temp_group);
	assert(show_temp == 1 && show_cpu == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	for (int slot = 0; slot < MAX_TEMP_SENSORS; slot++)
		assert(!field_is_hidden_by_override(temp_field_index(slot)));
	assert(field_is_hidden_by_override(freq_index));

	/* -s temp0 is an exact whitelist for one slot. */
	parse_cli_args(cli_argc(temp_one), temp_one);
	assert(show_temp == 1 && show_cpu == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	assert(!field_is_hidden_by_override(temp_field_index(0)));
	for (int slot = 1; slot < MAX_TEMP_SENSORS; slot++)
		assert(field_is_hidden_by_override(temp_field_index(slot)));
	assert(field_is_hidden_by_override(freq_index));

	/* -H temp0 subtracts only one slot from the selected group. */
	parse_cli_args(cli_argc(temp_hide_one), temp_hide_one);
	assert(show_temp == 1 && show_cpu == 0);
	assert(field_is_hidden_by_override(temp_field_index(0)));
	for (int slot = 1; slot < MAX_TEMP_SENSORS; slot++)
		assert(!field_is_hidden_by_override(temp_field_index(slot)));

	assert_cli_parse_error(cli_argc(temp_hide_all), temp_hide_all);
	assert_cli_parse_error(cli_argc(temp_group_hidden),
			       temp_group_hidden);
	assert_cli_parse_error(cli_argc(temp_one_hide_self),
			       temp_one_hide_self);
	parse_cli_args(cli_argc(temp_one_hide_sibling),
		       temp_one_hide_sibling);
	assert(show_temp == 1);
	assert(!field_is_hidden_by_override(temp_field_index(0)));
	assert(field_is_hidden_by_override(temp_field_index(1)));

	/* -H temp hides all 16 from the default view; -H temp0 hides one. */
	parse_cli_args(cli_argc(hide_temp_default), hide_temp_default);
	assert(show_temp == 0 && show_cpu == 0);
	for (int slot = 0; slot < MAX_TEMP_SENSORS; slot++)
		assert(field_is_hidden_by_override(temp_field_index(slot)));
	assert(!field_is_hidden_by_override(freq_index));
	parse_cli_args(cli_argc(hide_temp_one), hide_temp_one);
	assert(show_temp == 1 && show_cpu == 0);
	assert(field_is_hidden_by_override(temp_field_index(0)));
	for (int slot = 1; slot < MAX_TEMP_SENSORS; slot++)
		assert(!field_is_hidden_by_override(temp_field_index(slot)));
	assert(!field_is_hidden_by_override(freq_index));

	/* Old temp_vdie IDs are unknown items, not aliases. */
	assert_cli_parse_error(cli_argc(old_temp_show), old_temp_show);
	assert_cli_parse_error(cli_argc(old_temp_hide), old_temp_hide);
}

static void test_uncore_uid_field_metadata_and_order(void)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	int summary_freq_idx = -1;
	int busy_idx = -1;

	assert(get_field_desc("uncore_freq") == NULL);
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		char id[16], label[16], json[16];
		struct field_desc *field;

		snprintf(id, sizeof(id), "uncore%02d", uid);
		snprintf(label, sizeof(label), "Uncore%02d", uid);
		snprintf(json, sizeof(json), "uncore%02d", uid);
		field = require_field(id);
		assert(field->scope == FIELD_SCOPE_SYSTEM);
		assert(field->type == FIELD_TYPE_DOUBLE);
		assert(field->decimals == 2);
		assert(field->common == 1);
		assert(strcmp(field->unit, "MHz") == 0);
		assert(strcmp(field->label, label) == 0);
		assert(strcmp(field->json_label, json) == 0);
		assert(field->group_mask ==
		       (FIELD_GROUP_FREQ | FIELD_GROUP_UNCORE));
		assert(field->series == FIELD_SERIES_UNCORE_FREQ);
		assert(field->series_index == uid);
		assert(field->enabled_ptr == &show_freq);
		assert(field->description != NULL &&
		       strstr(field->description, "devfreq") != NULL);
		assert(field->availability != NULL &&
		       strstr(field->availability, "HISI04F1:0") != NULL);
	}

	for (int i = 0; i < field_count; i++) {
		if (strcmp(fields[i].id, "summary_freq_mhz") == 0)
			summary_freq_idx = i;
		else if (strcmp(fields[i].id, "busy_percent") == 0)
			busy_idx = i;
	}
	assert(summary_freq_idx >= 0);
	assert(busy_idx == summary_freq_idx + MAX_UNCORE_FREQS + 1);
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		char id[16];

		snprintf(id, sizeof(id), "uncore%02d", uid);
		assert(strcmp(fields[summary_freq_idx + 1 + uid].id, id) == 0);
	}
}

static void test_power_meter_field_metadata_and_order(void)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();
	int summary_freq_idx = -1;
	int busy_idx = -1;
	int ipc_idx = -1;
	int temp0_idx = -1;
	int temp15_idx = -1;

	for (int meter = 0; meter < MAX_POWER_METERS; meter++) {
		char id[16], label[16], json[16];
		struct field_desc *field;

		snprintf(id, sizeof(id), "power%02d", meter);
		snprintf(label, sizeof(label), "power%d", meter + 1);
		snprintf(json, sizeof(json), "power%02d", meter);
		field = require_field(id);
		assert(field->scope == FIELD_SCOPE_SYSTEM);
		assert(field->type == FIELD_TYPE_DOUBLE);
		assert(field->decimals == 2);
		assert(field->common == 1);
		assert(strcmp(field->unit, "mW") == 0);
		assert(strcmp(field->label, label) == 0);
		assert(strcmp(field->json_label, json) == 0);
		assert(field->group_mask == FIELD_GROUP_POWER);
		assert(field->series == FIELD_SERIES_POWER_METER);
		assert(field->series_index == meter);
		assert(field->enabled_ptr == &show_power);
		assert(field->description != NULL &&
		       strstr(field->description, "ACPI power meter") != NULL);
		assert(field->availability != NULL &&
		       strstr(field->availability, "power_meter") != NULL);
	}

	for (int i = 0; i < field_count; i++) {
		if (strcmp(fields[i].id, "summary_freq_mhz") == 0)
			summary_freq_idx = i;
		else if (strcmp(fields[i].id, "busy_percent") == 0)
			busy_idx = i;
		else if (strcmp(fields[i].id, "ipc") == 0)
			ipc_idx = i;
		else if (strcmp(fields[i].id, "temp0") == 0)
			temp0_idx = i;
		else if (strcmp(fields[i].id, "temp15") == 0)
			temp15_idx = i;
	}
	assert(summary_freq_idx >= 0 && busy_idx >= 0 && ipc_idx >= 0 &&
	       temp0_idx >= 0 && temp15_idx >= 0);
	/* Common summary order: Freq, Uncore00..03, Busy%, IPC, power00..05, temp0..15. */
	assert(busy_idx == summary_freq_idx + MAX_UNCORE_FREQS + 1);
	assert(ipc_idx == busy_idx + 1);
	for (int meter = 0; meter < MAX_POWER_METERS; meter++) {
		char id[16];

		snprintf(id, sizeof(id), "power%02d", meter);
		assert(strcmp(fields[ipc_idx + 1 + meter].id, id) == 0);
	}
	assert(temp0_idx == ipc_idx + 1 + MAX_POWER_METERS);
	assert(temp15_idx == temp0_idx + MAX_TEMP_SENSORS - 1);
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
	int summary_common_count = 0;
	int cpu_count = 0;
	int package_count = 0;
	int common_count = 0;
	int total_idx = -1;
	int any_min_idx = -1;
	int any_max_idx = -1;
	int iowait_idx = -1;
	int ctx_idx = -1;
	int intr_idx = -1;
	int soft_idx = -1;
	int cpu_iowait_idx = -1;
	int cpu_irq_idx = -1;

	assert(field_count == 80);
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
		if (fields[i].scope == FIELD_SCOPE_SYSTEM) {
			summary_count++;
			if (fields[i].common)
				summary_common_count++;
		} else if (fields[i].scope == FIELD_SCOPE_CPU)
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
		else if (strcmp(id, "ctx_switches") == 0)
			ctx_idx = i;
		else if (strcmp(id, "interrupts") == 0)
			intr_idx = i;
		else if (strcmp(id, "soft_interrupts") == 0)
			soft_idx = i;
		else if (strcmp(id, "cpu_iowait_percent") == 0)
			cpu_iowait_idx = i;
		else if (strcmp(id, "cpu_irq") == 0)
			cpu_irq_idx = i;
	}
	assert(common_count == 55);
	assert(summary_count == 45);
	assert(summary_common_count == 37);
	assert(cpu_count == 29);
	assert(package_count == 6);
	assert(get_field_desc("temp0") != NULL);
	assert(get_field_desc("temp15") != NULL);
	assert(iowait_idx >= 0 && total_idx == iowait_idx + 1);
	assert(any_min_idx == total_idx + 1);
	assert(any_max_idx == any_min_idx + 1);
	assert(ctx_idx == any_max_idx + 1);
	assert(intr_idx == ctx_idx + 1);
	assert(soft_idx == intr_idx + 1);
	assert(cpu_iowait_idx >= 0 && cpu_irq_idx == cpu_iowait_idx + 1);
	assert(cpu_irq_idx == field_count - 1);
}

static void test_power_group_selection_and_hide(void)
{
	/* Default common SUM structurally includes all six power fields. */
	char *default_only_power[] = {
		"armstat",
		"-H",
		"summary_freq_mhz,uncore00,uncore01,uncore02,uncore03,"
		"busy_percent,ipc,"
		"temp0,temp1,temp2,temp3,temp4,temp5,temp6,temp7,"
		"temp8,temp9,temp10,temp11,temp12,temp13,temp14,temp15,"
		"sum_idle_state0,sum_idle_state1,sum_idle_state2,sum_idle_state3,"
		"sum_idle_state4,sum_idle_state5,sum_idle_state6,sum_idle_state7",
		NULL,
	};
	char *default_power_hidden[] = {
		"armstat",
		"-H",
		"summary_freq_mhz,uncore00,uncore01,uncore02,uncore03,"
		"busy_percent,ipc,"
		"temp0,temp1,temp2,temp3,temp4,temp5,temp6,temp7,"
		"temp8,temp9,temp10,temp11,temp12,temp13,temp14,temp15,"
		"sum_idle_state0,sum_idle_state1,sum_idle_state2,sum_idle_state3,"
		"sum_idle_state4,sum_idle_state5,sum_idle_state6,sum_idle_state7,"
		"power",
		NULL,
	};
	char *power_group[] = {"armstat", "-s", "power", NULL};
	char *power_one[] = {"armstat", "-s", "power00", NULL};
	char *power_hide_one[] = {
		"armstat", "-s", "power", "-H", "power00", NULL,
	};
	char *power_hide_all[] = {
		"armstat", "-s", "power",
		"-H", "power00,power01,power02,power03,power04,power05", NULL,
	};
	char *power_group_hidden[] = {
		"armstat", "-s", "power", "-H", "power", NULL,
	};
	char *power_one_hide_self[] = {
		"armstat", "-s", "power00", "-H", "power00", NULL,
	};
	char *power_one_hide_sibling[] = {
		"armstat", "-s", "power00", "-H", "power01", NULL,
	};
	char *hide_power_default[] = {"armstat", "-H", "power", NULL};
	char *hide_power_one[] = {
		"armstat", "-H", "power00", NULL,
	};
	char *removed_j[] = {"armstat", "-J", NULL};
	char *removed_joules[] = {"armstat", "--joules", NULL};
	char *removed_energy_show[] = {"armstat", "-s", "energy", NULL};
	char *removed_energy_hide[] = {"armstat", "-H", "energy", NULL};
	char *removed_joules_hide[] = {"armstat", "-H", "joules", NULL};
	char *probe_j[] = {"armstat", "--probe", "-J", NULL};
	struct armstat_options opts;

	parse_cli_args(cli_argc(default_only_power), default_only_power);
	assert(show_power == 1 && show_cpu == 0);
	assert(section_default_summary_output() == 1);
	assert_cli_parse_error(cli_argc(default_power_hidden),
			       default_power_hidden);

	opts = parse_cli_args(cli_argc(power_group), power_group);
	assert(show_power == 1 && show_cpu == 0);
	assert(section_emit_cpu() == 0 && section_emit_package() == 0);
	assert(section_default_summary_output() == 1);
	assert(opts.summary_mode == 0);
	parse_cli_args(cli_argc(power_one), power_one);
	assert(show_power == 1 && show_cpu == 0);
	assert(section_emit_cpu() == 0);
	parse_cli_args(cli_argc(power_hide_one), power_hide_one);
	assert(show_power == 1);
	assert_cli_parse_error(cli_argc(power_hide_all), power_hide_all);
	assert_cli_parse_error(cli_argc(power_group_hidden),
			       power_group_hidden);
	assert_cli_parse_error(cli_argc(power_one_hide_self),
			       power_one_hide_self);
	parse_cli_args(cli_argc(power_one_hide_sibling),
		       power_one_hide_sibling);
	assert(show_power == 1);

	/* -H power hides all six meters and leaves the rest of the default view. */
	parse_cli_args(cli_argc(hide_power_default), hide_power_default);
	assert(show_power == 0 && show_cpu == 0);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "busy_percent"));
	parse_cli_args(cli_argc(hide_power_one), hide_power_one);
	assert(show_power == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));

	/* Removed Energy/Joules options and group names are unknown now. */
	assert_cli_parse_error(cli_argc(removed_j), removed_j);
	assert_cli_parse_error(cli_argc(removed_joules), removed_joules);
	assert_cli_parse_error(cli_argc(removed_energy_show),
			       removed_energy_show);
	assert_cli_parse_error(cli_argc(removed_energy_hide),
			       removed_energy_hide);
	assert_cli_parse_error(cli_argc(removed_joules_hide),
			       removed_joules_hide);
	assert_cli_parse_error(cli_argc(probe_j), probe_j);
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

static void test_all_columns_include_ipc_without_raw_pmu(void)
{
	clear_columns();
	set_all_columns_enabled(1);

	assert_view_flags(1, 0);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ipc"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "ipc"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "irq"));
	assert(show_power == 1);
}

static void test_show_all_remains_union_with_later_tokens(void)
{
	select_token("all,summary_freq_mhz");

	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(show_power == 1);

	select_token("all,freq");

	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(show_power == 1);
}

static void test_hide_all_turns_off_explicit_pmu_and_ipc(void)
{
	clear_columns();
	enable_pmu(1);
	enable_ipc(1);
	assert(parse_column_option("power", 1) == 0);
	assert(show_power == 1);

	parse_column_option("all", 0);

	assert_view_flags(0, 0);
	assert(show_power == 0);
}

static void test_removed_membw_items_are_unknown(void)
{
	char *group[] = {"armstat", "-s", "membw", NULL};
	char *alias[] = {"armstat", "-s", "mem", NULL};
	char *field[] = {"armstat", "-s", "mem_bw", NULL};
	char *hide[] = {"armstat", "-H", "membw", NULL};
	char *hide_field[] = {"armstat", "-H", "mem_bw", NULL};
	char *union_all[] = {"armstat", "-s", "all,membw", NULL};
	char *all_then_group[] = {"armstat", "-s", "all", "-s", "membw", NULL};
	char *hide_then_all[] = {"armstat", "-H", "membw", "-s", "all", NULL};
	char *all_view[] = {"armstat", "-s", "all", NULL};

	assert(get_field_desc("mem_bw") == NULL);
	assert_cli_parse_error(cli_argc(group), group);
	assert_cli_parse_error(cli_argc(alias), alias);
	assert_cli_parse_error(cli_argc(field), field);
	assert_cli_parse_error(cli_argc(hide), hide);
	assert_cli_parse_error(cli_argc(hide_field), hide_field);
	assert_cli_parse_error(cli_argc(union_all), union_all);
	assert_cli_parse_error(cli_argc(all_then_group), all_then_group);
	assert_cli_parse_error(cli_argc(hide_then_all), hide_then_all);

	/* The full view still selects every remaining field, without MemBW. */
	parse_cli_args(cli_argc(all_view), all_view);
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
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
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
	/* The summary-only power group has no CPU rows either. */
	clear_columns();
	set_section_summary_mode(1);
	assert(parse_column_option("power", 1) == 0);
	assert(section_is_summary_mode() == 1);
	assert(section_emit_mixed_csv() == 0);
	assert(show_power == 1);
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
		assert(show_sysstat == (i == 2));
		assert(scope_has_field(FIELD_SCOPE_SYSTEM, "ctx_switches") == (i == 2));
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "mem_bw"));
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

/*
 * Structural parse results prove how many UID fields each token selects even
 * without a devfreq source: hiding N selected fields leaves the rest, and
 * hiding every selected field fails the structural emptiness check.
 */
static void test_uncore_uid_group_alias_and_freq_selection(void)
{
	char *uncore_group[] = {"armstat", "-s", "uncore", NULL};
	char *uncore_alias[] = {"armstat", "-s", "uncore_freq", NULL};
	char *uncore_uid[] = {"armstat", "-s", "uncore00", NULL};
	char *summary_uncore[] = {"armstat", "-S", "-s", "uncore00", NULL};
	char *uncore_hide_one[] = {
		"armstat", "-s", "uncore", "-H", "uncore00", NULL,
	};
	char *uncore_hide_three[] = {
		"armstat", "-s", "uncore",
		"-H", "uncore00,uncore01,uncore02", NULL,
	};
	char *uncore_hide_all[] = {
		"armstat", "-s", "uncore",
		"-H", "uncore00,uncore01,uncore02,uncore03", NULL,
	};
	char *alias_hide_three[] = {
		"armstat", "-s", "uncore_freq",
		"-H", "uncore00,uncore01,uncore02", NULL,
	};
	char *alias_hide_all[] = {
		"armstat", "-s", "uncore_freq",
		"-H", "uncore00,uncore01,uncore02,uncore03", NULL,
	};
	char *uid_hide_sibling[] = {
		"armstat", "-s", "uncore00", "-H", "uncore01", NULL,
	};
	char *uid_hide_self[] = {
		"armstat", "-s", "uncore00", "-H", "uncore00", NULL,
	};
	char *freq_hide_uncore[] = {
		"armstat", "-s", "freq",
		"-H", "freq_mhz,summary_freq_mhz,uncore", NULL,
	};
	char *freq_hide_three[] = {
		"armstat", "-s", "freq",
		"-H", "freq_mhz,summary_freq_mhz,uncore00,uncore01,uncore02",
		NULL,
	};
	char *freq_hide_all[] = {
		"armstat", "-s", "freq",
		"-H",
		"freq_mhz,summary_freq_mhz,uncore00,uncore01,uncore02,uncore03",
		NULL,
	};
	char *freq_hide_group[] = {
		"armstat", "-s", "freq", "-H", "uncore", NULL,
	};
	char *hide_uncore_default[] = {"armstat", "-H", "uncore", NULL};
	char *hide_alias_default[] = {"armstat", "-H", "uncore_freq", NULL};

	/* -s uncore and -s uncore_freq select all four UID fields, no CPU rows. */
	parse_cli_args(cli_argc(uncore_group), uncore_group);
	assert(show_freq == 1 && show_cpu == 0);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(!scope_has_field(FIELD_SCOPE_CPU, "freq"));
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	parse_cli_args(cli_argc(uncore_alias), uncore_alias);
	assert(show_freq == 1 && show_cpu == 0);
	assert(!scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	parse_cli_args(cli_argc(uncore_uid), uncore_uid);
	assert(show_freq == 1 && show_cpu == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_SYSTEM));
	parse_cli_args(cli_argc(summary_uncore), summary_uncore);
	assert(show_freq == 1 && show_cpu == 0);
	assert(section_is_summary_mode() == 1);

	/* Hiding one or three UIDs leaves the rest of the group selected. */
	parse_cli_args(cli_argc(uncore_hide_one), uncore_hide_one);
	assert(show_freq == 1 && show_cpu == 0);
	parse_cli_args(cli_argc(uncore_hide_three), uncore_hide_three);
	assert(show_freq == 1 && show_cpu == 0);
	assert_cli_parse_error(cli_argc(uncore_hide_all), uncore_hide_all);
	parse_cli_args(cli_argc(alias_hide_three), alias_hide_three);
	assert_cli_parse_error(cli_argc(alias_hide_all), alias_hide_all);

	/* An exact UID token selects only that field. */
	parse_cli_args(cli_argc(uid_hide_sibling), uid_hide_sibling);
	assert(show_freq == 1 && show_cpu == 0);
	assert_cli_parse_error(cli_argc(uid_hide_self), uid_hide_self);

	/* -s freq includes all four UID fields in addition to the freq fields. */
	parse_cli_args(cli_argc(freq_hide_three), freq_hide_three);
	assert(show_freq == 1 && show_cpu == 1);
	assert_cli_parse_error(cli_argc(freq_hide_all), freq_hide_all);
	assert_cli_parse_error(cli_argc(freq_hide_uncore), freq_hide_uncore);
	parse_cli_args(cli_argc(freq_hide_group), freq_hide_group);
	assert(show_freq == 1 && show_cpu == 1);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	assert(scope_has_field(FIELD_SCOPE_CPU, "freq"));

	/* -H uncore leaves the summary/CPU frequency view and rows untouched. */
	parse_cli_args(cli_argc(hide_uncore_default), hide_uncore_default);
	assert(show_freq == 1 && show_cpu == 0);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
	for (int uid = 0; uid < MAX_UNCORE_FREQS; uid++) {
		char id[16];

		snprintf(id, sizeof(id), "uncore%02d", uid);
		assert(!scope_has_field(FIELD_SCOPE_SYSTEM, id));
	}
	parse_cli_args(cli_argc(hide_alias_default), hide_alias_default);
	assert(show_freq == 1 && show_cpu == 0);
	assert(scope_has_field(FIELD_SCOPE_SYSTEM, "freq"));
}

static void test_declarative_cli_selection_semantics(void)
{
	char *all[] = {"armstat", "-s", "all", NULL};
	char *short_all[] = {"armstat", "-a", NULL};
	char *long_all[] = {"armstat", "--all", NULL};
	char *with_cpu[] = {"armstat", "--with-cpu", NULL};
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

	/* -a, --all, and -s all are the full view including package rows. */
	char **full_views[] = {all, short_all, long_all};
	for (unsigned int i = 0; i < ARRAY_SIZE(full_views); i++) {
		opts = parse_cli_args(cli_argc(full_views[i]), full_views[i]);
		assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 45);
		assert(selected_field_count(FIELD_SCOPE_CPU) == 29);
		assert(selected_field_count(FIELD_SCOPE_PACKAGE) == 6);
		assert(show_package == 1);
		assert(show_cpu == 1 && show_pmu == 0);
		assert(show_power == 1);
		assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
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
	assert(show_cpu == 1);
	assert(show_pmu == 0 && show_sysstat == 0 && show_idle_usage == 0);
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "summary_freq_mhz"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "governor"));
	assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
	assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "idle_percent"));
	assert(section_emit_package() == 0);

	/* -H always subtracts, regardless of order. */
	char **hide_ipc_orders[] = {all_hide_ipc, hide_ipc_all};
	for (unsigned int i = 0; i < ARRAY_SIZE(hide_ipc_orders); i++) {
		parse_cli_args(cli_argc(hide_ipc_orders[i]),
			       hide_ipc_orders[i]);
		assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "ipc"));
		assert(!scope_has_id(FIELD_SCOPE_CPU, "cpu_ipc"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	}

	parse_cli_args(cli_argc(all_hide_cpu), all_hide_cpu);
	assert(show_cpu == 0 && section_emit_cpu() == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_CPU));
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ctx_switches"));
	assert(section_emit_package() == 1);

	parse_cli_args(cli_argc(all_hide_pkg), all_hide_pkg);
	assert(show_package == 0 && section_emit_package() == 0);
	assert(!any_fields_enabled(FIELD_SCOPE_PACKAGE));
	assert(!scope_has_id(FIELD_SCOPE_CPU, "package"));
	assert(scope_has_id(FIELD_SCOPE_CPU, "core"));
	assert(section_emit_cpu() == 1);
	assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ctx_switches"));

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
		assert(selected_field_count(FIELD_SCOPE_SYSTEM) == 45);
		assert(selected_field_count(FIELD_SCOPE_CPU) == 0);
		assert(selected_field_count(FIELD_SCOPE_PACKAGE) == 0);
		assert(!scope_has_id(FIELD_SCOPE_SYSTEM, "mem_bw"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "ctx_switches"));
		assert(scope_has_id(FIELD_SCOPE_SYSTEM, "total_busy_percent"));
		assert(show_power == 1);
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
		hide_all, hide_all_a, a_hide_all, all_hide_all, hide_all_i,
		hide_all_p, summary_cpu, summary_cpu_irq, summary_pkg,
		pmu_hide_pmu, ipc_hide_ipc,
	};
	for (unsigned int i = 0; i < ARRAY_SIZE(empty_views); i++)
		assert_cli_parse_error(cli_argc(empty_views[i]),
				       empty_views[i]);
}

static void test_label_sanitization(void)
{
	char out[32];
	char long_label[48];

	sanitize_summary_label("board", out, sizeof(out));
	assert(strcmp(out, "board") == 0);
	sanitize_summary_label("PSU B\t1\n", out, sizeof(out));
	assert(strcmp(out, "PSU_B_1_") == 0);
	sanitize_summary_label(NULL, out, sizeof(out));
	assert(out[0] == '\0');
	sanitize_summary_label("", out, sizeof(out));
	assert(out[0] == '\0');
	sanitize_summary_label("x", out, 1);
	assert(out[0] == '\0');
	memset(long_label, 'x', sizeof(long_label) - 1);
	long_label[sizeof(long_label) - 1] = '\0';
	sanitize_summary_label(long_label, out, sizeof(out));
	assert(strlen(out) == 31);
}

int main(void)
{
	test_field_registry_keys_are_unique();
	test_label_sanitization();
	test_default_columns_are_common_sum();
	test_hide_exact_field_keeps_group_alive();
	test_show_exact_field_whitelists_only_that_field();
	test_show_exact_package_field_enables_package_section();
	test_explicit_package_group_and_hide_control_output();
	test_idle_selection_obeys_runtime_lpi_availability();
	test_temp_group_whitelist_obeys_runtime_temp_availability();
	test_temp_and_idle_field_metadata();
	test_temp_group_selection_and_hide();
	test_uncore_uid_field_metadata_and_order();
	test_power_meter_field_metadata_and_order();
	test_p1_field_metadata_and_order();
	test_power_group_selection_and_hide();
	test_idle_residency_and_usage_are_independently_selectable();
	test_all_columns_include_ipc_without_raw_pmu();
	test_show_all_remains_union_with_later_tokens();
	test_hide_all_turns_off_explicit_pmu_and_ipc();
	test_removed_membw_items_are_unknown();
	test_groups_ignore_case_and_separate_frequency_configuration();
	test_cpu_scope_groups_add_cpu_rows();
	test_group_rows_respect_hide_and_repeated_show();
	test_stable_ids_select_one_scope_and_aliases_keep_rows_opt_in();
	test_residency_and_usage_hiding_preserves_the_other_family();
	test_requested_idle_states_exist_before_runtime_discovery();
	test_no_perf_hides_ipc_without_narrowing_selected_metrics();
	test_uncore_uid_group_alias_and_freq_selection();
	test_declarative_cli_selection_semantics();
	return 0;
}
