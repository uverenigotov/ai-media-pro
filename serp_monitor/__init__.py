"""Zmeelov monitoring, Direct API, report history and business registry package."""

from .business_registry import (
    assign_campaign,
    ensure_business_schema,
    list_businesses,
    list_campaign_assignments,
    save_business,
    normalize_campaign_options,
)
from .reports_api import (
    YandexDirectReport,
    YandexDirectReportError,
    YandexDirectReportsClient,
    parse_report_tsv,
)
from .store import (
    ensure_report_schema,
    get_report_snapshot_rows,
    list_report_snapshots,
    save_report_snapshot,
)

__all__ = [
    "assign_campaign",
    "ensure_business_schema",
    "list_businesses",
    "list_campaign_assignments",
    "save_business",
    "normalize_campaign_options",
    "YandexDirectReport",
    "YandexDirectReportError",
    "YandexDirectReportsClient",
    "parse_report_tsv",
    "ensure_report_schema",
    "get_report_snapshot_rows",
    "list_report_snapshots",
    "save_report_snapshot",
    "ensure_query_schema",
    "list_position_history",
    "list_query_targets",
    "save_position_snapshot",
    "save_query_target",
    "set_query_target_active",
    "ensure_competitor_schema",
    "list_competitor_observations",
    "list_competitors",
    "normalize_domain",
    "record_competitor_observation",
    "render_competitor_monitor",
    "upsert_competitor",
]

from .query_registry import (
    ensure_query_schema,
    list_position_history,
    list_query_targets,
    save_position_snapshot,
    save_query_target,
    set_query_target_active,
)

from .competitor_monitor import (
    ensure_competitor_schema,
    list_competitor_observations,
    list_competitors,
    normalize_domain,
    record_competitor_observation,
    render_competitor_monitor,
    upsert_competitor,
)
