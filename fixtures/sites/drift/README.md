# drift fixture

Same app as `shop` (rendered by `fixtures/server.py`), but with renamed buttons
and test ids when drift is on. Drift is on when the URL has `?drift=1` or the
test sets `site.state.drift = True`. See `DRIFT_LABELS` in the server for the
mapping (e.g. "Add to cart" → "Add to bag", `add-to-cart` → `add-to-bag`).
