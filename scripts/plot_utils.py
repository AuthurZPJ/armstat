# SPDX-License-Identifier: GPL-2.0
"""Compatibility facade for shared armstat plotting helpers.

The implementation is split by concern:

- plot_core: dependency-free field, numeric, and series helpers
- plot_validation: schema, sample-range, and comparison validation
- plot_cli: argument builders, input labels, and output-path resolution
- plot_render: matplotlib rendering and figure finalization

Existing scripts, tests, and external callers can keep importing helpers from
plot_utils. New code should import them from the module that owns them.
"""

from __future__ import annotations

import math  # noqa: F401  # callers patch plot_utils.math.isfinite

from plot_cli import (
    add_label_and_recovery_arguments,
    add_metric_output_arguments,
    add_preset_argument,
    comparison_label_component,
    disambiguate_labels,
    positive_int,
    require_plot_field,
    resolve_input_labels,
    resolve_output_path,
    sanitize_filename_component,
    validate_common_plot_options,
)
from plot_core import (
    DEFAULT_PLOT_POINTS,
    FIELD_UNITS,
    SUPPORTED_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    XSeries,
    downsample_series,
    field_axis_label,
    field_display_label,
    field_list_label,
    field_unit,
    flatten_dict,
    is_finite_number,
    is_number,
    normalize_field_name,
    smooth_series,
    to_float,
)
from plot_render import (
    SPARSE_MARKER_LIMIT,
    SUPPORTED_PLOT_SUFFIXES,
    comparison_line_style,
    compute_legend_columns,
    configure_time_axis,
    create_plot_axes,
    finalize_figure_layout,
    finish_plot,
    legend_font_size,
    load_plotting_modules,
    new_plot_axes,
    plot_series_line,
    save_figure,
)
from plot_validation import (
    _comparison_source_names,  # noqa: F401
    align_comparison_x_axes,
    parse_sample_range,
    require_comparable_x_axes,
    resolve_common_preset,
    validate_schema_version,
    x_axis_kind,
)
