"""Canonical examples of report workflows, for builders and agents.

The step profile and the authoring schema show the Template configuration, and the
authoring schema a whole workflow that returns its figures beside the report; unit tests
keep both valid against the current validators.
"""

from __future__ import annotations

from typing import Any

TEMPLATE_REPORT_EXAMPLE: dict[str, Any] = {
    "format": "report",
    "inputs": [
        {"name": "kpis", "type": "object", "required": True, "source": "state.outputs.kpis"},
        {
            "name": "regions",
            "type": "array",
            "required": True,
            "source": "state.outputs.regions",
        },
    ],
    "report": {
        "schema_version": 1,
        "title": "Weekly sales",
        "locale": "en-US",
        "time_zone": "Europe/Berlin",
        "datasets": [{"id": "regions", "source": {"input": "regions"}}],
        "components": [
            {
                "id": "revenue_total",
                "type": "metric",
                "label": "Revenue",
                "value": {"input": "kpis", "path": "revenue"},
                "format": {"type": "currency", "currency": "EUR"},
                "comparison": {
                    "label": "vs previous week",
                    "value": {"input": "kpis", "path": "revenue_change"},
                    "format": {"type": "percent", "maximum_fraction_digits": 1},
                },
            },
            {
                "id": "region_table",
                "type": "table",
                "caption": "Revenue by region",
                "dataset": "regions",
                "columns": [
                    {
                        "id": "region",
                        "field": "region",
                        "label": "Region",
                        "format": {"type": "text"},
                    },
                    {
                        "id": "revenue",
                        "field": "revenue",
                        "label": "Revenue",
                        "format": {"type": "currency", "currency": "EUR"},
                    },
                ],
                "empty_text": "No regional sales this week.",
            },
            {
                "id": "region_chart",
                "type": "chart",
                "chart_type": "bar",
                "title": "Revenue by region",
                "description": "Bar chart of weekly revenue in euros for each sales region.",
                "dataset": "regions",
                "category": {"field": "region", "label": "Region", "format": {"type": "text"}},
                "series": [
                    {
                        "id": "revenue",
                        "field": "revenue",
                        "label": "Revenue",
                        "format": {"type": "currency", "currency": "EUR"},
                    }
                ],
                "empty_text": "No regional sales this week.",
            },
        ],
    },
    "result_target": "state.outputs.sales_report",
}

#: A report for people and the same final rows, with what they mean, for an assistant: a
#: model is given a report as its summary only (ADR 0059 decision 11). The report is built
#: from the figures, so the two cannot differ.
FIGURES_INTERFACE_EXAMPLE: dict[str, Any] = {
    "enabled": True,
    "input_mode": "fields",
    "strict_inputs": True,
    "trigger_channels": ["ui", "api", "mcp"],
    "expected_inputs": [
        {
            "name": "week_start",
            "type": "string",
            "format": "date",
            "required": True,
            "description": "The first day of the week, for example 2027-01-04",
        }
    ],
    "expected_outputs": [
        {
            "name": "figures",
            "type": "object",
            "required": True,
            "description": "The rows of the report with the measure, period, time zone, units and time of calculation",
        },
        {"name": "sales_report", "type": "object", "required": True},
    ],
    "report_output": "sales_report",
}

FIGURES_STEPS_EXAMPLE: list[dict[str, Any]] = [
    {
        "step_id": "week",
        "step_kind": "set_variable",
        "override": {
            "set_variable": {
                "target": "state.answer.week_start",
                "value": {"source": "state.inputs.week_start"},
            }
        },
    },
    {
        "step_id": "sales",
        "step_kind": "dataset_query",
        "override": {
            "dataset_query": {
                "dataset_id": "your_dataset",
                "query_template_id": "your_approved_query",
                "query_version": 1,
                "params": {"week_start": "state.inputs.week_start"},
                "row_limit": 200,
                "result_target": "state.answer.sales",
            }
        },
    },
    {
        "step_id": "figures",
        "step_kind": "transform",
        "override": {
            "transform": {
                "input": {"source": "state.answer"},
                "result_target": "state.outputs.figures",
                "fields": [
                    {"to": "measure", "from": "sales.about.measure", "type": "text"},
                    {"to": "period", "from": "sales.about.period", "type": "text"},
                    {"to": "week_start", "from": "week_start", "type": "text"},
                    {"to": "time_zone", "from": "sales.about.time_zone", "type": "text"},
                    {"to": "exclusions", "from": "sales.about.exclusions", "type": "text"},
                    {"to": "calculated_at", "from": "sales.about.calculated_at", "type": "text"},
                    {"to": "units", "value": {"literal": {"revenue": "EUR"}}, "type": "json"},
                    {"to": "rows", "from": "sales.rows", "type": "json", "required": True},
                    {
                        "to": "truncated",
                        "from": "sales.truncated",
                        "default": False,
                        "type": "json",
                    },
                ],
            }
        },
    },
    {
        "step_id": "report",
        "step_kind": "template",
        "override": {
            "template": {
                "format": "report",
                "inputs": [
                    {
                        "name": "figures",
                        "type": "object",
                        "required": True,
                        "source": "state.outputs.figures",
                    },
                    {
                        "name": "rows",
                        "type": "array",
                        "required": True,
                        "source": "state.outputs.figures.rows",
                    },
                ],
                "report": {
                    "schema_version": 1,
                    "title": "Weekly sales",
                    "locale": "en-US",
                    "time_zone": "Europe/Berlin",
                    "datasets": [{"id": "regions", "source": {"input": "rows"}}],
                    "components": [
                        TEMPLATE_REPORT_EXAMPLE["report"]["components"][1],
                        {
                            "id": "meaning",
                            "type": "text",
                            "style": "paragraph",
                            "segments": [
                                {
                                    "value": {"input": "figures", "path": "measure"},
                                    "format": {"type": "text"},
                                },
                                {"text": " Left out: "},
                                {
                                    "value": {"input": "figures", "path": "exclusions"},
                                    "format": {"type": "text"},
                                },
                            ],
                        },
                    ],
                },
                "result_target": "state.outputs.sales_report",
            }
        },
    },
]

__all__ = ["FIGURES_INTERFACE_EXAMPLE", "FIGURES_STEPS_EXAMPLE", "TEMPLATE_REPORT_EXAMPLE"]
