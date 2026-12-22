from __future__ import annotations
from typing import Dict, Any
import pandas as pd

from src.profiling import is_temporal_series


MAX_CATS = 40


def coerce_temporal(df: pd.DataFrame, enc: Dict[str, Any]) -> tuple[pd.DataFrame, bool]:
    if not isinstance(enc, dict):
        return df, False

    x = enc.get("x")
    if not x or x not in df.columns:
        return df, False

    series = df[x]
    if pd.api.types.is_numeric_dtype(series):
        return df, False
    if not pd.api.types.is_datetime64_any_dtype(series) and not is_temporal_series(series):
        return df, False

    converted = pd.to_datetime(series, errors="coerce", format="mixed")
    if converted.notna().sum() == 0:
        return df, False

    result = df.copy()
    result[x] = converted
    return result, True




def cap_cardinality(df: pd.DataFrame, field: str) -> tuple[pd.DataFrame, str | None]:
    if field is None or field not in df.columns:
        return df, None
    series = df[field]
    if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_datetime64_any_dtype(series):
        return df, None
    if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)
            or pd.api.types.is_categorical_dtype(series)):
        return df, None

    card = series.nunique(dropna=True)
    if card <= MAX_CATS:
        return df, None
    # top-K + Other
    counts = df[field].value_counts().nlargest(MAX_CATS)
    keep = set(counts.index)
    new = df.copy()
    new[field] = new[field].where(new[field].isin(keep), other="Other")
    return new, f"Reduced '{field}' cardinality to top-{MAX_CATS} + Other."




def audit_and_fix(
    plan: Dict[str, Any],
    df: pd.DataFrame,
) -> tuple[Dict[str, Any], pd.DataFrame, list[str]]:
    result_df = df.copy()
    notices = []
    enc = plan.get("encodings", {})
    if not isinstance(enc, dict):
        enc = {}
        notices.append("Replaced invalid encodings with an empty encoding object.")

    spec = plan.get("vegalite_spec")
    if not isinstance(spec, dict):
        spec = {}
        notices.append("Replaced missing Vega-Lite specification.")
    spec_encoding = spec.get("encoding")
    if not isinstance(spec_encoding, dict):
        spec_encoding = {}
    original_spec_encoding = spec_encoding.copy()
    histogram_y = (
        original_spec_encoding.get("y")
        if plan.get("chart_type") == "hist"
        and isinstance(original_spec_encoding.get("y"), dict)
        else None
    )

    # ensure referenced fields exist
    for key in ["x", "y", "color", "facet"]:
        col = enc.get(key)
        if col and col not in df.columns:
            notices.append(f"Removed unknown field '{col}' from {key}.")
            enc[key] = None
        elif not col:
            enc[key] = None
        spec_encoding.pop(key, None)

    # Temporal coercion is required only for a valid temporal x encoding.
    spec_x = original_spec_encoding.get("x")
    temporal_x = (
        isinstance(spec_x, dict)
        and spec_x.get("type") == "temporal"
        and enc.get("x") == spec_x.get("field")
    )
    if not temporal_x:
        x = enc.get("x")
        temporal_x = bool(
            x
            and x in result_df.columns
            and plan.get("chart_type") == "line"
            and is_temporal_series(result_df[x])
        )

    if temporal_x:
        result_df, converted = coerce_temporal(result_df, enc)
        if not converted:
            temporal_x = False
            notices.append(f"Could not validate '{enc.get('x')}' as a temporal field.")

    # Rebuild known encodings and Vega-Lite fields together.
    for key in ["x", "y", "color", "facet"]:
        field = enc.get(key)
        if not field or field not in result_df.columns:
            continue
        series = result_df[field]
        if key == "x" and temporal_x:
            spec_encoding[key] = {"field": field, "type": "temporal"}
        elif key in {"y"} or pd.api.types.is_numeric_dtype(series):
            spec_encoding[key] = {"field": field, "type": "quantitative"}
        else:
            spec_encoding[key] = {"field": field, "type": "nominal"}

    # Preserve aggregates from encodings in the synchronized Vega-Lite spec.
    aggregate = enc.get("aggregate") or {}
    if isinstance(aggregate, dict):
        y_aggregate = aggregate.get("y")
        if y_aggregate and "y" in spec_encoding:
            spec_encoding["y"]["aggregate"] = y_aggregate
    if histogram_y:
        spec_encoding["y"] = histogram_y

    # cardinality cap on category/color/facet
    for key in ["x", "color", "facet"]:
        field = enc.get(key)
        if temporal_x and key == "x":
            continue
        result_df, msg = cap_cardinality(result_df, field)
        if msg:
            notices.append(msg)

    spec["encoding"] = spec_encoding
    plan["encodings"] = enc
    plan["vegalite_spec"] = spec
    plan["encodings"] = enc
    return plan, result_df, notices