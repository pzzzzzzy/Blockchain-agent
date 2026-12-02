from btc_risk_agent.regime_dashboard import render_market_regime_dashboard


def test_dashboard_separates_live_and_historical_evidence():
    snapshot = {
        "generated_at_utc": "2026-12-01T00:00:00+00:00",
        "live_snapshot": {
            "venue": "kraken",
            "evaluated_at_utc": "2026-12-01T00:00:00+00:00",
            "request": {"amount_usd": 10_000},
            "results": [{
                "pair": "BTC-USD",
                "market_regime": "normal",
                "data_quality": "PASS",
                "confidence": 0.98,
                "triggered_signals": [],
                "key_metrics": {
                    "coverage_ratio": 50.0,
                    "book_impact_pct": 0.01,
                    "volatility_z_score": 1.0,
                    "return_5min_pct": -0.1,
                },
            }],
        },
        "historical_replay": {
            "source": {
                "window_start_utc": "2021-10-30T00:00:00Z",
                "window_end_utc": "2021-12-05T00:00:00Z",
            },
            "thresholds": {
                "return_5min_pct_lte": -3.0,
                "volatility_z_score_gte": 2.0,
            },
            "matches": [{
                "event_time_utc": "2021-12-04T05:25:00+00:00",
                "previous_close_usd": 48867.0,
                "current_close_usd": 47345.8,
                "return_5min_pct": -3.113,
                "volatility_z_score": 3.892,
                "prior_baseline_samples": 33,
                "triggered_signals": ["rapid_price_decline", "abnormal_volatility"],
            }],
        },
        "validation_matrix": [{
            "regime": "normal",
            "evidence_type": "真实实时行情",
            "validation": "已验证",
            "scope_note": "实时验证。",
        }],
    }
    html = render_market_regime_dashboard(snapshot)
    assert "多资产实时结果" in html
    assert "Historical Flash-Crash Replay" in html
    assert "不代表完整市场状态分类" in html
    assert "BTC-USD" in html
    assert "-3.113%" in html


def test_dashboard_escapes_live_signal_text():
    snapshot = {
        "generated_at_utc": "2026-12-01T00:00:00+00:00",
        "live_snapshot": {
            "venue": "kraken",
            "evaluated_at_utc": "2026-12-01T00:00:00+00:00",
            "request": {"amount_usd": 10_000},
            "results": [{
                "pair": "BTC-USD",
                "market_regime": "unknown",
                "data_quality": "FAIL",
                "confidence": 0.0,
                "triggered_signals": ["<unsafe>"],
                "key_metrics": {},
            }],
        },
        "historical_replay": {
            "source": {"window_start_utc": "a", "window_end_utc": "b"},
            "thresholds": {"return_5min_pct_lte": -3.0, "volatility_z_score_gte": 2.0},
            "matches": [],
        },
        "validation_matrix": [],
    }
    html = render_market_regime_dashboard(snapshot)
    assert "&lt;unsafe&gt;" in html
    assert "<unsafe>" not in html


def test_dashboard_renders_v2_baseline_controls_and_counterexample():
    baseline = {
        "method": "calendar_ewma_half_life_30d",
        "historical_mean": 3.0,
        "historical_std": 1.0,
        "z_score": 3.0,
        "sample_count": 40,
        "effective_sample_size": 35.0,
        "is_reliable": True,
    }
    raw = {**baseline, "method": "equal_weight", "z_score": 2.5, "effective_sample_size": 40.0}
    flash = {
        "pair": "BTC-USD",
        "sample_type": "flash_crash",
        "event_time_utc": "2021-12-04T05:25:00+00:00",
        "return_5min_pct": -3.1,
        "rv_24h_pct": 6.8,
        "market_regime": "flash_crash",
        "prior_baseline_samples": 40,
        "raw_baseline": raw,
        "history_quality": {"warnings": []},
        "half_lives": [
            {"half_life_days": days, "baseline": {**baseline, "z_score": value},
             "formal_adjustment_applied": True, "research_only": False, "fallback_reason": None}
            for days, value in ((14, 3.4), (30, 3.0), (60, 2.8))
        ],
    }
    sol = {
        **flash,
        "pair": "SOL-USD",
        "sample_type": "rapid_decline_only",
        "market_regime": "normal",
        "raw_baseline": {**raw, "z_score": 1.9},
        "half_lives": [
            {"half_life_days": days, "baseline": {**baseline, "z_score": value},
             "formal_adjustment_applied": False, "research_only": True, "fallback_reason": None}
            for days, value in ((14, 4.1), (30, 2.7), (60, 2.2))
        ],
    }
    snapshot = {
        "generated_at_utc": "2026-12-02T00:00:00+00:00",
        "test_summary": {"passed": 48},
        "live_snapshot": {
            "venue": "kraken", "evaluated_at_utc": "2026-12-02T00:00:00+00:00",
            "request": {"amount_usd": 10_000},
            "results": [{
                "pair": "BTC-USD", "market_regime": "normal", "data_quality": "PASS",
                "confidence": 0.98, "triggered_signals": [], "key_metrics": {},
                "regime_aware_baseline": {
                    "status": "available", "market_regime": "normal",
                    "raw_baseline": raw, "adjusted_baseline": None,
                    "baseline_method": "equal_weight", "adjustment_applied": False,
                    "adjustment_reason": "Normal retains raw baseline.", "fallback_reason": None,
                    "history_quality": {"warnings": ["stale_history"], "latest_age_days": 14,
                                        "maximum_calendar_gap_days": 49},
                },
            }],
        },
        "historical_replay": {"matches": []},
        "historical_baseline_experiment": {
            "cache": {"window": {"start_utc": "2021-10-30Z", "end_utc": "2021-12-05Z"}},
            "event": {"prior_baseline_samples": 34},
            "baseline_result": {"raw_baseline": {**raw, "z_score": 3.956},
                                "adjusted_baseline": {**baseline, "z_score": 4.008}},
        },
        "multi_asset_sensitivity": {
            "assets": [
                {"pair": "BTC-USD", "status": "available_complete",
                 "cache": {"window": {"start_utc": "2021-07-01Z", "end_utc": "2022-01-01Z"},
                           "coverage": {"coverage_pct": 100.0, "missing_candles": 0}},
                 "samples": [flash]},
                {"pair": "SOL-USD", "status": "available_complete",
                 "cache": {"window": {}, "coverage": {"coverage_pct": 100.0, "missing_candles": 0}},
                 "samples": [sol]},
            ]
        },
    }

    html = render_market_regime_dashboard(snapshot)

    assert "Market Regime Monitor V2" in html
    assert 'id="asset-select"' in html
    assert 'data-half-life="14"' in html
    assert "同一 BTC 事件的不同历史窗口" in html
    assert "SOL 急跌反例" in html
    assert "stale_history" in html
    assert "Research-only" in html
