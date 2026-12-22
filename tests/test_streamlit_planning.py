import pandas as pd

from streamlit_app import (
    _build_fallback_plan,
    _resolve_visualization_plan,
)
from src.guardrails import audit_and_fix, coerce_temporal
from src.profiling import is_temporal_series, profile_df


def test_successful_gemini_plan_is_preserved():
    df = pd.DataFrame({"date": pd.to_datetime(["2025-01-01"]), "value": [10]})
    gemini_plan = {
        "chart_type": "scatter",
        "encodings": {"x": "date", "y": "value"},
        "vegalite_spec": {
            "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
            "mark": "point",
            "encoding": {
                "x": {"field": "date", "type": "temporal"},
                "y": {"field": "value", "type": "quantitative"},
            },
        },
        "rationale": "Gemini selected a temporal comparison.",
    }
    candidates = [{"chart_type": "line", "encodings": {"x": "date", "y": "value"}}]

    resolved = _resolve_visualization_plan(gemini_plan, df, candidates)

    assert resolved is gemini_plan
    assert resolved["chart_type"] == "scatter"
    assert resolved["vegalite_spec"]["mark"] == "point"


def test_fallback_plan_is_built_when_gemini_returns_none():
    df = pd.DataFrame({"category": ["A", "B"], "value": [10, 20]})
    candidates = [{
        "chart_type": "bar",
        "encodings": {
            "x": "category",
            "y": "value",
            "aggregate": {"y": "sum"},
        },
    }]

    resolved = _resolve_visualization_plan(None, df, candidates)

    assert resolved is not None
    assert resolved["chart_type"] == "bar"
    assert resolved["vegalite_spec"]["encoding"]["x"] == {
        "field": "category",
        "type": "nominal",
    }
    assert resolved["vegalite_spec"]["encoding"]["y"]["aggregate"] == "sum"


def test_histogram_fallback_uses_bar_mark_and_binned_x():
    df = pd.DataFrame({"value": [1.0, 2.0, 3.0]})
    candidates = [{
        "chart_type": "hist",
        "encodings": {"x": "value"},
    }]

    plan = _build_fallback_plan(df, candidates)

    assert plan is not None
    assert plan["vegalite_spec"]["mark"] == "bar"
    assert plan["vegalite_spec"]["encoding"]["x"]["bin"] == {"maxbins": 30}
    assert plan["vegalite_spec"]["encoding"]["y"]["aggregate"] == "count"


def test_no_candidates_returns_no_plan():
    df = pd.DataFrame({"value": [1.0]})

    assert _resolve_visualization_plan(None, df, []) is None


def test_numeric_columns_are_not_temporal():
    df = pd.DataFrame({
        "year": [2020, 2021, 2022],
        "year_string": ["2020", "2021", "2022"],
    })

    profile = profile_df(df)
    columns = {column["name"]: column for column in profile["columns"]}

    assert columns["year"]["is_temporal"] is False
    assert columns["year"]["coercible_to_datetime"] is False
    assert columns["year_string"]["is_temporal"] is False
    assert is_temporal_series(df["year"]) is False


def test_actual_date_strings_are_temporal_and_coercible():
    df = pd.DataFrame({
        "date": [
            "2025-01-01",
            "2025-01-02",
            None,
            "2025-01-04",
            "2025-01-05",
            "invalid",
        ],
    })

    profile = profile_df(df)
    date_profile = profile["columns"][0]

    assert date_profile["is_temporal"] is True
    assert date_profile["coercible_to_datetime"] is True
    assert is_temporal_series(df["date"]) is True


def test_invalid_date_strings_are_not_temporal():
    df = pd.DataFrame({"date": ["invalid", "unknown", None, "bad"]})

    assert is_temporal_series(df["date"]) is False
    assert profile_df(df)["columns"][0]["is_temporal"] is False


def test_coerce_temporal_does_not_convert_numeric_x():
    df = pd.DataFrame({"year": [2020, 2021, 2022]})

    converted_df, converted = coerce_temporal(df, {"x": "year"})

    assert converted is False
    assert converted_df is df
    assert converted_df["year"].tolist() == [2020, 2021, 2022]


def test_coerce_temporal_handles_invalid_values_and_missing_values():
    df = pd.DataFrame({
        "date": [
            "2025-01-01",
            "2025-01-02",
            "2025-01-03",
            "invalid",
            None,
            "2025-01-05",
        ],
    })

    converted_df, converted = coerce_temporal(df, {"x": "date"})

    assert converted is True
    assert pd.api.types.is_datetime64_any_dtype(converted_df["date"])
    assert converted_df["date"].isna().sum() == 2


def test_cardinality_reduction_returns_transformed_dataframe():
    categories = [f"category-{index}" for index in range(50)]
    df = pd.DataFrame({"category": categories})
    plan = {
        "chart_type": "bar",
        "encodings": {"x": "category", "y": None, "color": None, "facet": None},
        "vegalite_spec": {
            "mark": "bar",
            "encoding": {"x": {"field": "category", "type": "nominal"}},
        },
    }

    checked_plan, transformed_df, notices = audit_and_fix(plan, df)

    assert transformed_df is not df
    assert transformed_df["category"].nunique(dropna=True) <= 41
    assert checked_plan["encodings"]["x"] == "category"
    assert checked_plan["vegalite_spec"]["encoding"]["x"]["field"] == "category"
    assert any("cardinality" in notice for notice in notices)


def test_cardinality_reduction_does_not_apply_to_numeric_fields():
    df = pd.DataFrame({"value": list(range(50))})
    plan = {
        "chart_type": "hist",
        "encodings": {"x": "value", "y": None, "color": None, "facet": None},
        "vegalite_spec": {
            "mark": "bar",
            "encoding": {
                "x": {"field": "value", "type": "quantitative", "bin": {"maxbins": 30}},
                "y": {"aggregate": "count", "type": "quantitative"},
            },
        },
    }

    checked_plan, transformed_df, notices = audit_and_fix(plan, df)

    pd.testing.assert_frame_equal(transformed_df, df)
    assert transformed_df["value"].nunique() == 50
    assert not any("cardinality" in notice for notice in notices)
    assert checked_plan["vegalite_spec"]["encoding"]["y"]["aggregate"] == "count"


def test_audit_preserves_original_uploaded_dataframe():
    df = pd.DataFrame({"category": [f"value-{index}" for index in range(50)]})
    original = df.copy(deep=True)
    plan = {
        "chart_type": "bar",
        "encodings": {"x": "category"},
        "vegalite_spec": {
            "mark": "bar",
            "encoding": {"x": {"field": "category", "type": "nominal"}},
        },
    }

    _, transformed_df, _ = audit_and_fix(plan, df)

    pd.testing.assert_frame_equal(df, original)
    assert transformed_df is not df


def test_audit_removes_unknown_fields_from_encodings_and_spec():
    df = pd.DataFrame({"value": [1, 2, 3]})
    plan = {
        "chart_type": "scatter",
        "encodings": {"x": "missing", "y": "value", "color": "missing_color"},
        "vegalite_spec": {
            "mark": "point",
            "encoding": {
                "x": {"field": "missing", "type": "nominal"},
                "y": {"field": "value", "type": "quantitative"},
                "color": {"field": "missing_color", "type": "nominal"},
            },
        },
    }

    checked_plan, _, notices = audit_and_fix(plan, df)
    spec_encoding = checked_plan["vegalite_spec"]["encoding"]

    assert checked_plan["encodings"]["x"] is None
    assert checked_plan["encodings"]["color"] is None
    assert "x" not in spec_encoding
    assert "color" not in spec_encoding
    assert spec_encoding["y"]["field"] == "value"
    assert any("Removed unknown field" in notice for notice in notices)


def test_audit_coerces_valid_temporal_x_and_syncs_spec():
    df = pd.DataFrame({
        "date": ["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04"],
        "value": [1, 2, 3, 4],
    })
    plan = {
        "chart_type": "line",
        "encodings": {"x": "date", "y": "value"},
        "vegalite_spec": {
            "mark": "line",
            "encoding": {
                "x": {"field": "date", "type": "temporal"},
                "y": {"field": "value", "type": "quantitative"},
            },
        },
    }

    checked_plan, transformed_df, _ = audit_and_fix(plan, df)

    assert pd.api.types.is_datetime64_any_dtype(transformed_df["date"])
    assert checked_plan["vegalite_spec"]["encoding"]["x"] == {
        "field": "date",
        "type": "temporal",
    }
