from types import SimpleNamespace

import pytest

from analysis.tools import protobuf_compat


def test_message_class_uses_modern_module_api(monkeypatch):
    descriptor = object()
    expected = type("ModernMessage", (), {})
    fake_module = SimpleNamespace(GetMessageClass=lambda value: expected if value is descriptor else None)
    monkeypatch.setattr(protobuf_compat, "message_factory", fake_module)
    monkeypatch.setattr(protobuf_compat, "_PROTOBUF_IMPORT_ERROR", None)

    assert protobuf_compat.message_class_for_descriptor(descriptor) is expected


def test_message_class_falls_back_to_legacy_factory(monkeypatch):
    descriptor = object()
    expected = type("LegacyMessage", (), {})

    class LegacyFactory:
        def GetPrototype(self, value):
            assert value is descriptor
            return expected

    fake_module = SimpleNamespace(MessageFactory=LegacyFactory)
    monkeypatch.setattr(protobuf_compat, "message_factory", fake_module)
    monkeypatch.setattr(protobuf_compat, "_PROTOBUF_IMPORT_ERROR", None)

    assert protobuf_compat.message_class_for_descriptor(descriptor) is expected


def test_maps_match_native_conversion_and_report_nested_unknowns():
    pytest.importorskip("google.protobuf")
    from google.protobuf import descriptor_pb2, descriptor_pool, json_format

    from analysis.tools.proto_stream_validator.decode import find_unknown_fields

    file = descriptor_pb2.FileDescriptorProto(name="maps.proto", package="t", syntax="proto3")
    enum = file.enum_type.add(name="E")
    enum.value.add(name="ZERO", number=0)
    enum.value.add(name="ONE", number=1)
    file.message_type.add(name="Child").field.add(name="e", number=1, label=1, type=14, type_name=".t.E")
    holder = file.message_type.add(name="Holder")
    values = {"names": (14, ".t.E"), "counts": (5, None), "children": (11, ".t.Child")}
    for number, (name, (kind, type_name)) in enumerate(values.items(), 1):
        entry = holder.nested_type.add(name=f"{name.title()}Entry")
        entry.options.map_entry = True
        entry.field.add(name="key", number=1, label=1, type=9)
        entry.field.add(name="value", number=2, label=1, type=kind, type_name=type_name)
        holder.field.add(name=name, number=number, label=3, type=11, type_name=f".t.Holder.{entry.name}")
    pool = descriptor_pool.DescriptorPool()
    pool.AddSerializedFile(file.SerializeToString())
    msg = protobuf_compat.message_class_for_descriptor(pool.FindMessageTypeByName("t.Holder"))()
    msg.names["a"] = 1
    msg.names["b"] = 9
    msg.counts["value"] = 3
    # Child field 5 is not in the schema.
    msg.children["value"].MergeFromString(bytes.fromhex("08012801"))

    decoded = protobuf_compat.message_to_dict(msg)
    assert decoded == {
        "names": {"a": "ONE", "b": 9}, "counts": {"value": 3}, "children": {"value": {"e": "ONE"}},
    }
    assert decoded == json_format.MessageToDict(msg, preserving_proto_field_name=True)
    assert find_unknown_fields(msg) == {"children.5"}
