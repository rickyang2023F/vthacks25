from __future__ import annotations
import pandas as pd
from typing import Dict, Any


def is_temporal_series(s: pd.Series) -> bool:
    if pd.api.types.is_datetime64_any_dtype(s):
        return True
    if not pd.api.types.is_object_dtype(s) and not pd.api.types.is_string_dtype(s):
        return False

    non_null = s.dropna()
    if non_null.empty:
        return False
    if non_null.map(lambda value: isinstance(value, (bool, int, float))).any():
        return False
    if pd.api.types.is_string_dtype(s):
        numeric = pd.to_numeric(non_null, errors="coerce")
        if float(numeric.notna().mean()) >= 0.8:
            return False

    parsed = pd.to_datetime(non_null, errors="coerce", format="mixed")
    valid_ratio = float(parsed.notna().mean())
    return valid_ratio >= 0.8 and parsed.nunique(dropna=True) > 1


def profile_df(df: pd.DataFrame) -> Dict[str, Any]:
    prof = {"n_rows": int(len(df)), "columns": []}
    for c in df.columns:
        s = df[c]
        is_temporal = is_temporal_series(s)
        col = {
        "name": c,
        "dtype": str(s.dtype),
        "is_temporal": is_temporal,
        "is_numeric": pd.api.types.is_numeric_dtype(s),
        "cardinality": int(s.nunique(dropna=True)),
        "pct_missing": float(s.isna().mean()),
        }
        if not is_temporal:
            col["coercible_to_datetime"] = False
        else:
            col["coercible_to_datetime"] = True
        prof["columns"].append(col)
    return prof