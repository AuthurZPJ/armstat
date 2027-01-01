// SPDX-License-Identifier: GPL-2.0
/*
 * Unit tests for the section emission policy (formatter_section.c).
 *
 * Drives the policy directly with controlled field visibility, summary-mode
 * state, and CPU filter state, asserting which output sections are emitted.
 * These cover the decisions previously buried in each serializer:
 *   - default mode: SUM only, with CPU package topology retained
 *   - explicit full selection: SUM + package + CPU sections
 *   - -S: summary-only mode
 *   - --cpu filter: preserves selected SUM/package/CPU sections
 *   - clear_columns: no sections
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "armstat_cli.h"
#include "cpu_inventory.h"
#include "formatter.h"
#include "formatter_section.h"

static int failures;

#define CHECK(cond) do { \
	if (!(cond)) { \
		printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
		failures++; \
	} \
} while (0)

static void reset_policy_state(void)
{
	reset_columns();
	clear_field_overrides();
	set_section_summary_mode(0);
	set_section_default_summary_output(1);
	set_cpu_inventory_filter(NULL);
}

static void select_exact_field(const char *field_id)
{
	struct field_desc *fields = get_all_fields();
	int field_count = get_field_count();

	for (int i = 0; i < field_count; i++) {
		if (fields[i].id && strcmp(fields[i].id, field_id) == 0) {
			*fields[i].enabled_ptr = 1;
			if (fields[i].scope == FIELD_SCOPE_PACKAGE)
				enable_package(1);
			set_field_override_by_index(i, 1, 1);
			return;
		}
	}
	CHECK(0);
}

static void check_idle_collection_masks(unsigned int expected_residency,
					unsigned int expected_usage)
{
	unsigned int residency;
	unsigned int usage;

	section_get_idle_collection_masks(&residency, &usage);
	CHECK(residency == expected_residency);
	CHECK(usage == expected_usage);
}

static void test_default_mode(void)
{
	reset_policy_state();

	CHECK(section_is_summary_mode() == 0);
	CHECK(section_emit_cpu() == 0);
	CHECK(section_emit_cpu_identity() == 0);
	CHECK(show_package == 1);
	CHECK(section_emit_package() == 0);
	CHECK(section_emit_default_summary() == 1);
	CHECK(section_emit_mixed_csv() == 0);
}

static void test_cpu_or_pmu_rows_do_not_enable_package_output(void)
{
	reset_policy_state();
	enable_cpu(1);

	CHECK(show_package == 1);
	CHECK(section_emit_cpu() == 1);
	CHECK(section_emit_package() == 0);
	CHECK(section_emit_default_summary() == 1);
	CHECK(section_emit_mixed_csv() == 1);

	enable_cpu(0);
	enable_pmu(1);
	CHECK(show_package == 1);
	/* Raw PMU no longer implies CPU rows; only an explicit CPU row switch does. */
	CHECK(section_emit_cpu() == 0);
	CHECK(section_emit_package() == 0);

	enable_cpu(1);
	CHECK(section_emit_cpu() == 1);
	CHECK(section_emit_package() == 0);
}

static void test_reset_clears_explicit_package_output(void)
{
	reset_policy_state();
	enable_package(1);
	CHECK(section_emit_package() == 1);

	reset_columns();
	CHECK(show_package == 1);
	CHECK(section_emit_package() == 0);
}

static void test_all_columns_mode(void)
{
	reset_policy_state();
	set_all_columns_enabled(1);
	set_section_default_summary_output(1);

	CHECK(section_is_summary_mode() == 0);
	CHECK(section_emit_cpu() == 1);
	CHECK(section_emit_package() == 1);
	CHECK(section_emit_default_summary() == 1);
	CHECK(section_emit_mixed_csv() == 1);
}

static void test_package_and_cpu_use_mixed_csv(void)
{
	reset_policy_state();
	clear_columns();
	enable_package(1);
	enable_cpu(1);

	CHECK(section_emit_package() == 1);
	CHECK(section_emit_cpu() == 1);
	CHECK(section_emit_default_summary() == 0);
	CHECK(section_emit_mixed_csv() == 1);
}

static void test_summary_mode(void)
{
	reset_policy_state();
	set_section_summary_mode(1);

	CHECK(section_is_summary_mode() == 1);
	/* -S is summary-only; the default SUM section and mixed CSV stay off. */
	CHECK(section_emit_default_summary() == 0);
	CHECK(section_emit_mixed_csv() == 0);
}

static void test_cpu_filter_preserves_selected_aggregation(void)
{
	reset_policy_state();
	set_all_columns_enabled(1);
	set_section_default_summary_output(1);

	CHECK(section_emit_package() == 1);
	CHECK(section_emit_default_summary() == 1);

	CHECK(set_cpu_inventory_filter("0") == 0);
	CHECK(section_emit_package() == 1);
	CHECK(section_emit_default_summary() == 1);
	CHECK(section_emit_cpu() == 1);
	CHECK(section_emit_mixed_csv() == 1);

	/* A filter does not override an explicit CPU-only view. */
	set_section_default_summary_output(0);
	enable_package(0);
	CHECK(section_emit_default_summary() == 0);
	CHECK(section_emit_package() == 0);
	CHECK(section_emit_cpu() == 1);
	CHECK(section_emit_mixed_csv() == 0);
}

static void test_cpu_filter_keeps_explicit_aggregate_only_output(void)
{
	reset_policy_state();
	clear_columns();
	select_exact_field("pkg_freq_mhz");
	CHECK(set_cpu_inventory_filter("0") == 0);

	CHECK(section_emit_cpu() == 0);
	CHECK(section_emit_package() == 1);

	reset_policy_state();
	clear_columns();
	enable_sysstat(1);
	set_section_default_summary_output(1);
	CHECK(set_cpu_inventory_filter("0") == 0);

	CHECK(section_emit_cpu() == 0);
	CHECK(section_emit_default_summary() == 1);
}

static void test_clear_columns(void)
{
	reset_policy_state();
	enable_package(1);
	clear_columns();

	CHECK(section_emit_cpu() == 0);
	CHECK(section_emit_cpu_identity() == 0);
	CHECK(section_emit_package() == 0);
	CHECK(section_emit_default_summary() == 0);
	CHECK(section_emit_mixed_csv() == 0);
	CHECK(section_has_output() == 0);
}

static void test_pmu_summary_survives_empty_registry_field_selection(void)
{
	reset_policy_state();
	clear_columns();
	enable_cpu(1);
	enable_pmu(1);
	set_section_default_summary_output(1);

	CHECK(any_fields_enabled(FIELD_SCOPE_SYSTEM) == 0);
	CHECK(section_emit_default_summary() == 1);
	CHECK(section_emit_cpu() == 1);
	CHECK(section_emit_package() == 0);
	CHECK(section_emit_mixed_csv() == 1);

	set_section_summary_mode(1);
	CHECK(section_has_output() == 1);
	CHECK(section_emit_mixed_csv() == 0);
}

static void test_cpu_row_key_requires_selected_data_or_another_scope(void)
{
	reset_policy_state();
	clear_columns();
	enable_cpu(1);
	CHECK(section_emit_cpu_identity() == 1);
	CHECK(section_has_output() == 0);

	select_exact_field("core");
	CHECK(section_has_output() == 1);

	reset_policy_state();
	clear_columns();
	enable_cpu(1);
	select_exact_field("numa_node");
	CHECK(section_has_output() == 1);

	/* Missing CPU metrics cannot invalidate an independently selected SUM. */
	reset_policy_state();
	clear_columns();
	enable_cpu(1);
	select_exact_field("summary_freq_mhz");
	set_section_default_summary_output(1);
	CHECK(any_fields_enabled(FIELD_SCOPE_CPU) == 0);
	CHECK(section_emit_default_summary() == 1);
	CHECK(section_has_output() == 1);
}

static void test_summary_rejects_cpu_only_selection(void)
{
	reset_policy_state();
	clear_columns();
	enable_cpu(1);
	set_section_summary_mode(1);

	CHECK(section_emit_cpu() == 1);
	CHECK(section_has_output() == 0);

	enable_sysstat(1);
	CHECK(section_has_output() == 1);
}

static void test_idle_collection_masks_follow_emitted_sections(void)
{
	reset_policy_state();
	check_idle_collection_masks(0xffU, 0U);

	clear_columns();
	CHECK(parse_column_option("lpi0", 1) == 0);
	check_idle_collection_masks(0x1U, 0U);

	set_section_summary_mode(1);
	check_idle_collection_masks(0x1U, 0U);

	reset_policy_state();
	clear_columns();
	CHECK(parse_column_option("lpi0_usage", 1) == 0);
	check_idle_collection_masks(0U, 0x1U);

	set_section_summary_mode(1);
	check_idle_collection_masks(0U, 0U);
}

int main(void)
{
	test_default_mode();
	test_cpu_or_pmu_rows_do_not_enable_package_output();
	test_reset_clears_explicit_package_output();
	test_all_columns_mode();
	test_package_and_cpu_use_mixed_csv();
	test_summary_mode();
	test_cpu_filter_preserves_selected_aggregation();
	test_cpu_filter_keeps_explicit_aggregate_only_output();
	test_clear_columns();
	test_pmu_summary_survives_empty_registry_field_selection();
	test_cpu_row_key_requires_selected_data_or_another_scope();
	test_summary_rejects_cpu_only_selection();
	test_idle_collection_masks_follow_emitted_sections();

	if (failures) {
		printf("test_section_policy: %d failure(s)\n", failures);
		return 1;
	}
	printf("test_section_policy: all tests passed\n");
	return 0;
}
