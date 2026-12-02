import json

from scripts.export_usage_diagnostic import sanitize_packet


def test_sanitized_usage_packet_replaces_ids_and_reconciles_daily_weekly_views():
    packet = sanitize_packet({
        "database": "triton_integration_test",
        "property_id": 417,
        "outorga_id": 28,
        "scope": {"timezone": "America/Sao_Paulo", "start": "2026-11-01"},
        "summary": {"measured_volume_m3": "15", "daily_assigned_volume_m3": "10",
                    "unassigned_cross_day_volume_m3": "5", "monthly_reference_limit_m3": "20"},
        "counts": {},
        "weekly_series": [{"week": "01-07", "volume_m3": "10"}],
        "intervals": [{"reading_id": 9001, "hydrometer_id": 77, "outorga_link_id": 53,
                        "resolved_outorga_id": 28, "volume_m3": "10", "unit": "m3",
                        "external_id": "device-secret-id"}],
        "review_items": [{"reading_id": 9002, "hydrometer_id": 77, "outorga_link_id": None,
                           "volume_m3": "5", "unit": "m3", "reason": "cross-day"}],
    })

    serialized = json.dumps(packet)
    for private_id in ("417", "28", "9001", "9002", "77", "53", "device-secret-id"):
        assert private_id not in serialized
    assert packet["scope"]["property_ref"] == "P001"
    assert packet["scope"]["outorga_ref"] == "O001"
    assert packet["intervals"][0]["reading_ref"] == "R001"
    assert packet["intervals"][0]["meter_ref"] == "M001"
    assert packet["review_items"][0]["reading_ref"] == "R002"
    assert packet["review_items"][0]["meter_ref"] == "M001"
    assert packet["view_totals"] == {
        "monthly_m3": "15", "daily_assigned_m3": "10", "weekly_assigned_m3": "10",
        "cross_day_unassigned_m3": "5", "weekly_equals_daily_assigned": True,
        "monthly_limit_percent": "75.0",
    }
