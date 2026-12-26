from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("google.protobuf")

from analysis.tools.protobuf_compat import message_class_for_descriptor
from analysis.tools.proto_stream_validator import message_map
from analysis.tools.proto_stream_validator.decode import decode_payload, decode_with_unknowns
from analysis.tools.proto_stream_validator.descriptors import build_descriptor_bundle


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    return build_descriptor_bundle(Path.cwd(), tmp_path_factory.mktemp("wire"))


def test_build_descriptor_bundle_writes_descriptor_set(bundle):
    assert bundle.descriptor_set_path.exists()


def test_decode_payload_ping_request(bundle):
    decoded = decode_payload(
        bundle,
        "oaa.proto.messages.PingRequest",
        bytes.fromhex("0801"),
    )

    assert decoded == {"timestamp": "1"}


def test_decode_payload_rejects_malformed_wire_bytes(bundle):
    with pytest.raises(ValueError):
        decode_payload(bundle, "oaa.proto.messages.PingRequest", bytes.fromhex("08"))


def test_all_dispatch_targets_exist(bundle):
    for mapping in (
        message_map._MESSAGE_TYPE_BY_SERVICE,
        message_map._UNIVERSAL_MESSAGES,
        message_map._MESSAGE_TYPE_BY_NAME,
    ):
        for name in set(mapping.values()):
            assert bundle.pool.FindMessageTypeByName(name).full_name == name


def test_required_field_missing(bundle):
    with pytest.raises(ValueError, match="PingRequest missing required fields: timestamp"):
        decode_payload(bundle, "oaa.proto.messages.PingRequest", b"")


@pytest.mark.parametrize("service", ["", "control"])
def test_empty_shutdown_ack(bundle, service):
    name = message_map.resolve_message_type("HU->Phone", 0, 0x0010, service_type=service)
    assert name == "oaa.proto.messages.ByeByeResponse"
    assert decode_payload(bundle, name, b"") == {}


@pytest.mark.parametrize("service", ["navigation", "nav_status"])
def test_energy_forecast_wrapper(bundle, service):
    name = message_map.resolve_message_type("Phone->HU", 9, 0x8008, service_type=service)
    assert name == "oaa.proto.messages.VehicleEnergyForecastMessage"
    assert decode_payload(bundle, name, bytes.fromhex("0a021801")) == {
        "vehicle_energy_forecast": {"forecast_quality": "FORECAST_QUALITY_LOW"}
    }
    assert decode_payload(bundle, name, b"") == {}
    assert decode_payload(bundle, name, bytes.fromhex("0a00")) == {"vehicle_energy_forecast": {}}
    with pytest.raises(ValueError, match="failed to decode .*VehicleEnergyForecast:"):
        decode_payload(bundle, name, bytes.fromhex("0a0118"))


@pytest.mark.parametrize(("name", "payload", "expected"), [
    ("oaa.proto.data.TouchScreenConfig", "0801100130007801", {"6", "15"}),
    # A declared proto2 enum field with a value the schema does not list.
    ("oaa.proto.messages.MediaPlaybackStatus", "0863", {"playback_state=99"}),
    ("oaa.proto.messages.MediaPlaybackStatus", "08ffffffffffffffffff01", {"playback_state=-1"}),
    ("oaa.proto.data.InputChannelConfig", "12060801100130001206080110012800",
     {"touch_screen_configs.6", "touch_screen_configs.5"}),
    # The energy forecast travels as serialized bytes inside its wrapper.
    ("oaa.proto.messages.VehicleEnergyForecastMessage", "0a03f80701", {"vehicle_energy_forecast.127"}),
    ("oaa.proto.messages.PingRequest", "0801", set()),
])
def test_unknown_fields_are_found_at_every_depth(bundle, name, payload, expected):
    assert decode_with_unknowns(bundle, name, bytes.fromhex(payload))[1] == expected


def test_unlisted_proto3_enum_values_stay_numeric_beside_named_ones(bundle):
    """protobuf 4.21 used to raise on this sensor type instead of decoding it."""
    assert decode_payload(bundle, "oaa.proto.messages.SensorError", bytes.fromhex("08631002")) == {
        "sensor_type": 99, "error_status": "SENSOR_ERROR_TRANSIENT",
    }


@pytest.mark.parametrize(("code", "label"), [
    (0, "OK"),
    (-1, "ERROR_NO_RFCOMM_CONNECTION"),
    (-2, "ERROR_BT_CLOSED_BEFORE_START"),
    (-3, "ERROR_BT_CLOSED_AFTER_START"),
    (-4, "ERROR_INCOMPATIBLE_PROTOCOL_VERSION"),
    (-5, "ERROR_PHONE_UNABLE_TO_CONNECT_WIFI"),
    (-6, "ERROR_MULTIPLE_REQUEST"),
    (-7, "ERROR_HU_INTERNAL"),
    (-8, "ERROR_INVALID_REQUEST"),
    (-9, "ERROR_REQUEST_TIMEOUT"),
])
def test_user_switch_status_wire_values(bundle, code, label):
    name = message_map.resolve_message_type("Phone->HU", 0, 0x0019, service_type="control")
    # Negative enum values are sign-extended to ten-byte varints.
    wire = b"\x08\x00" if not code else bytes([8, 256 + code]) + b"\xff" * 8 + b"\x01"
    status = "USER_SWITCH_" + label
    assert decode_payload(bundle, name, wire) == {"status": status}
    response = message_class_for_descriptor(bundle.pool.FindMessageTypeByName(name))
    assert response(status=status).SerializeToString() == wire


@pytest.mark.parametrize("capture", ["general", "oem-vw-mib3oi-2026-04-06"])
def test_discovery_wire_extensions(bundle, capture):
    wire = (Path("captures") / capture / "sdp_response.bin").read_bytes()
    decoded, unknown = decode_with_unknowns(bundle, "oaa.proto.messages.ServiceDiscoveryResponse", wire)
    screens = [screen for channel in decoded["channels"]
               for screen in channel.get("input_channel", {}).get("touch_screen_configs", [])]
    assert len(screens) == 1 and screens[0]["touch_flag_4"] is False
    config = decoded["connection_configuration"]
    assert config["ping_configuration"] == {
        "timeout_ms": 3000, "interval_ms": 1000,
        "high_latency_threshold_ms": 200, "tracked_ping_count": 5,
    }
    if capture == "general":
        assert "wireless_tcp_configuration" not in config
    else:
        assert config["wireless_tcp_configuration"] == {
            "field_3": 5000, "field_4": 262144, "field_5": 46080,
        }
    assert not any(path.startswith("connection_configuration.") for path in unknown)


def test_touch_flag_presence(bundle):
    name = "oaa.proto.data.TouchScreenConfig"
    assert decode_payload(bundle, name, bytes.fromhex("08011001")) == {"width": 1, "height": 1}
    assert decode_payload(bundle, name, bytes.fromhex("080110012001"))["touch_flag_4"] is True


@pytest.mark.parametrize(("message", "tags"), [
    ("DiscoveryPingConfiguration", range(1, 5)),
    ("DiscoveryWirelessTcpConfiguration", range(1, 6)),
])
def test_discovery_unsigned_fields(bundle, message, tags):
    desc = bundle.pool.FindMessageTypeByName("oaa.proto.data." + message)
    for tag in tags:
        field = desc.fields_by_number[tag]
        assert field.type == field.TYPE_UINT32
        assert field.has_presence
