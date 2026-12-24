from __future__ import annotations

from typing import Any, Iterable

try:
    from google.protobuf import message_factory
except ModuleNotFoundError as exc:
    message_factory = None  # type: ignore[assignment]
    _PROTOBUF_IMPORT_ERROR = exc
else:
    _PROTOBUF_IMPORT_ERROR = None


def message_class_for_descriptor(descriptor: object) -> type[Any]:
    """Return the dynamic message class on modern and protobuf 4.21 runtimes."""
    if _PROTOBUF_IMPORT_ERROR is not None:
        raise RuntimeError(
            "python protobuf runtime is required (install package: protobuf)"
        ) from _PROTOBUF_IMPORT_ERROR

    get_message_class = getattr(message_factory, "GetMessageClass", None)
    if callable(get_message_class):
        return get_message_class(descriptor)

    factory = message_factory.MessageFactory()  # type: ignore[union-attr]
    return factory.GetPrototype(descriptor)


def unknown_field_set(msg: Any) -> Iterable[Any]:
    """Return a message's own unknown fields on modern and 4.21 runtimes."""
    try:
        from google.protobuf.unknown_fields import UnknownFieldSet
    except ImportError:
        return msg.UnknownFields()
    return UnknownFieldSet(msg)


def message_to_dict(msg: Any) -> dict[str, Any]:
    """Convert a message with proto field names and enum names.

    Enum values the schema does not list stay numeric. protobuf 4.21 raises on
    them when a proto2 message uses a proto3 enum, so names are applied here.
    """
    from google.protobuf import json_format

    decoded = json_format.MessageToDict(
        msg, preserving_proto_field_name=True, use_integers_for_enums=True
    )
    return _name_enums(msg.DESCRIPTOR, decoded)


def is_map_field(field: Any) -> bool:
    return field.message_type is not None and field.message_type.GetOptions().map_entry


def _name_enums(descriptor: Any, decoded: dict[str, Any]) -> dict[str, Any]:
    def convert(field: Any, value: Any) -> Any:
        if is_map_field(field):
            item_field = field.message_type.fields_by_name["value"]
            return {key: convert(item_field, item) for key, item in value.items()}
        if isinstance(value, list):
            return [convert(field, item) for item in value]
        if field.enum_type is not None:
            known = field.enum_type.values_by_number.get(value)
            return known.name if known else value
        if field.message_type is not None:
            return _name_enums(field.message_type, value)
        return value

    return {name: convert(descriptor.fields_by_name[name], value) for name, value in decoded.items()}
