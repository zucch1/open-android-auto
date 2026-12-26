import json
from pathlib import Path

from analysis.tools.proto_schema_validator.layer2_wire import run_layer2
from analysis.tools.proto_schema_validator.models import IssueKind
from analysis.tools.proto_stream_validator.descriptors import build_descriptor_bundle


def test_layer2_uses_service_and_validates_empty_and_wrapped_payloads(tmp_path):
    bundle = build_descriptor_bundle(Path.cwd(), tmp_path)
    capture = tmp_path / "frames.jsonl"
    frames = [
        ("control", 0, 0x000B, ""),  # Missing required timestamp.
        ("control", 0, 0x0010, ""),  # Valid empty acknowledgment.
        ("nav_status", 3, 0x8008, "0a021801"),
        ("nav_status", 3, 0x8008, "0a0118"),  # Malformed inner message.
        ("media_sink", 9, 0x8014, "1001"),
        ("sensor_source", 1, 0x8004, "08631002"),  # Unlisted sensor type.
    ]
    capture.write_text("".join(
        json.dumps(dict(ts_ms=0, direction="Phone->HU", service_type=service,
                        channel_id=channel, message_id=mid, message_name="", payload_hex=body))
        + "\n"
        for service, channel, mid, body in frames
    ))
    issues, stats = run_layer2(bundle, capture)
    assert stats == {"decoded": 4, "failed": 2, "unmapped": 0, "total": 6}
    assert {i.proto_message for i in issues if i.kind == IssueKind.PARSE_FAILURE} == {
        "PingRequest", "VehicleEnergyForecastMessage",
    }


def test_layer2_reports_nested_unknown_fields(tmp_path):
    """Unknown fields beside and inside declared messages must still surface."""
    bundle = build_descriptor_bundle(Path.cwd(), tmp_path)
    capture = tmp_path / "discovery.jsonl"
    # Channel 1, touch screen 1x1 with unknown field 6, plus unknown root field 31.
    capture.write_text(json.dumps(dict(
        ts_ms=0, direction="HU->Phone", service_type="control", channel_id=0,
        message_id=6, message_name="", payload_hex="0a0c080122081206080110013000f80101",
    )) + "\n")
    issues, stats = run_layer2(bundle, capture)
    assert stats["decoded"] == 1
    details = [i.detail for i in issues if i.kind == IssueKind.UNKNOWN_WIRE_FIELD]
    assert {d.split(" seen")[0] for d in details} == {
        "unknown field 31", "unknown field channels.input_channel.touch_screen_configs.6",
    }
