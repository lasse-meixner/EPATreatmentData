"""
SDWIS Treatment Pivot — build quarterly instance-level panels from raw
SDWIS treatment process data.

Resolves state-level reporting inconsistencies (attrition vs ghost-record
paradigms) and missing LAST_REPORTED_DATE values to produce one row per
(process instance, quarter) with reliable activity windows.
"""

from sdwis_treatment_pivot.pivot import build_instance_panel

__all__ = ["build_instance_panel"]
