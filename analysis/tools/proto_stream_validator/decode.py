from __future__ import annotations

from typing import Any

try:
    from google.protobuf import json_format
    from google.protobuf import message
except ModuleNotFoundError as exc:  # pragma: no cover - exercised in dependency-limited envs
    json_format = None  # type: ignore[assignment]
    message = None  # type: ignore[assignment]
    _PROTOBUF_IMPORT_ERROR = exc
else:
    _PROTOBUF_IMPORT_ERROR = None

from analysis.tools.protobuf_compat import message_class_for_descriptor, unknown_field_set
from analysis.tools.proto_stream_validator.descriptors import DescriptorBundle


def _require_protobuf_runtime() -> None:
    if _PROTOBUF_IMPORT_ERROR is not None:
        raise RuntimeError(
            "python protobuf runtime is required (install package: protobuf)"
        ) from _PROTOBUF_IMPORT_ERROR


def _unknown_label(msg: Any, unknown: Any) -> str:
    """Name one unknown entry by field number, or by field name if declared.

    A declared field lands here when a proto2 enum carries an unlisted value or
    when the wire type disagrees with the schema.
    """
    field = msg.DESCRIPTOR.fields_by_number.get(unknown.field_number)
    if field is None:
        return str(unknown.field_number)
    if field.enum_type is not None and unknown.wire_type == 0:
        return f"{field.name}={unknown.data}"
    return f"{field.name}(wire type {unknown.wire_type})"


def find_unknown_fields(msg: Any, prefix: str = "") -> set[str]:
    """Return dotted paths of wire data the schema does not describe, at any depth."""
    paths = {prefix + _unknown_label(msg, unknown) for unknown in unknown_field_set(msg)}
    for field, value in msg.ListFields():
        if field.message_type is None:
            continue
        for child in [value] if hasattr(value, "ListFields") else value:
            paths |= find_unknown_fields(child, f"{prefix}{field.name}.")
    return paths


def decode_payload(
    bundle: DescriptorBundle,
    message_type: str,
    payload: bytes,
) -> dict[str, Any]:
    return decode_with_unknowns(bundle, message_type, payload)[0]


def decode_with_unknowns(
    bundle: DescriptorBundle,
    message_type: str,
    payload: bytes,
) -> tuple[dict[str, Any], set[str]]:
    """Decode a payload and list the wire fields its schema does not describe."""
    _require_protobuf_runtime()

    try:
        descriptor = bundle.pool.FindMessageTypeByName(message_type)
    except KeyError as exc:
        raise ValueError(f"unknown message type: {message_type}") from exc

    cls = message_class_for_descriptor(descriptor)
    msg = cls()

    try:
        msg.ParseFromString(payload)
    except message.DecodeError as exc:  # type: ignore[union-attr]
        raise ValueError(f"failed to decode {message_type}: {exc}") from exc

    if not msg.IsInitialized():
        missing = ", ".join(msg.FindInitializationErrors())
        raise ValueError(f"{message_type} missing required fields: {missing}")

    decoded = json_format.MessageToDict(  # type: ignore[union-attr]
        msg,
        preserving_proto_field_name=True,
    )
    unknown = find_unknown_fields(msg)
    # Navigation 0x8008 carries a serialized message inside an optional
    # bytes field. Keep the wrapper and distinguish absent from present-empty.
    if message_type == "oaa.proto.messages.VehicleEnergyForecastMessage":
        if msg.HasField("vehicle_energy_forecast"):
            decoded["vehicle_energy_forecast"], inner = decode_with_unknowns(
                bundle, "oaa.proto.messages.VehicleEnergyForecast", msg.vehicle_energy_forecast
            )
            unknown |= {f"vehicle_energy_forecast.{path}" for path in inner}
    return decoded, unknown
