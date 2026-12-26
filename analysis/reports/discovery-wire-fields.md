# User switch status and head unit discovery fields

## Reproducing the observations

Use Google's [DHU 2.1 macOS arm64 archive](https://dl.google.com/android/repository/desktop-head-unit-darwin-aarch64_r02.1.zip)
from the [Android SDK index](https://dl.google.com/android/repository/repository2-3.xml).
The extracted `desktop-head-unit` SHA-256 is
`ddf0163d8879c65baea60f142c037320ad4bca3089a04c77ff7b17f1a655ccff`.
Offsets below are hexadecimal file offsets in that build. Add 0x100000000
for the preferred text address. Use a Mach-O symbol reader and disassembler
(e.g. `llvm-nm --demangle` and `llvm-objdump --disassemble --demangle`).
The evidence is static inspection of the DHU and replay of existing captures.
No live switch or new phone session was recorded.

From the repository root, compare these discovery messages privately.
The raw output includes identifying information.

```bash
for file in captures/{general,oem-vw-mib3oi-2026-04-06}/sdp_response.bin
do
  protoc --decode_raw < "$file"
  protoc -I. --decode=oaa.proto.messages.ServiceDiscoveryResponse \
    oaa/control/ServiceDiscoveryResponseMessage.proto < "$file"
done
```

The four converted recordings in [non_media](../captures/non_media) contain
the **same** 844-byte response on line 2 (SHA-256
`a4f2bc3465b00efd6d2b3c420578272fb275d310b6c13c99a7d0ed42f90ee704`).
They cover three sessions. The VW response is a separate observation.
The S25 cleanbuild response on line 6 omits both extensions. The 16.2
phone index also omits them (`proto_fields`, classes `wbo` and `vxl`).
An APK-only comparison therefore reports field 16 as extra. These fields
describe what head units send. Phone support is a separate question.

## UserSwitchStatus

In `gal::UserSwitchStatus_entries` at 0xacf4f8, read ten 24-byte records.
For this build, the low 32 bits of the pointer give the name's file offset,
the next 64-bit word gives its length and the signed little-endian int32
at record offset 16 gives its value. Names begin at 0x945690.
This snippet reads only the enum table from the extracted file.

```python
from pathlib import Path
from struct import unpack_from

data = Path("desktop-head-unit").read_bytes()
for i in range(10):
    start, size, value = unpack_from("<I4xQi", data, 0xacf4f8 + 24 * i)
    print(data[start:start + size].decode(), value)
```

The table gives OK = 0 and nine errors from -1 through -9. In particular,
incompatible phone protocol is -4, multiple user switch request is -6 and
request timeout is -9. The [public enum](../../oaa/control/ConnectedDevicesMessages.proto)
keeps its existing identifiers. Regenerate bindings. Persisted positive codes
from the old schema require explicit migration if their origin is known.

## ServiceDiscoveryResponse field 16

In the DHU, `ServiceDiscoveryResponse::_Internal::connection_configuration`
at 0x2fa504 loads member +0x78. The serializer writes that same member as
message 16 at 0x2fb2ec–0x2fb300. The two `ConnectionConfiguration` accessors
at 0x2ff6dc and 0x2ff6e4 load +0x18 and +0x20. The serializer writes them as
messages 1 (ping) and 2 (wireless TCP) at 0x2ffa10 and 0x2ffa30.
The [discovery types](../../oaa/control/DiscoveryConnectionConfigurationData.proto)
are independent of the retracted GoogleAuth family and the historical
two-field utility message.

`PingConfiguration::_InternalSerialize` at 0x2ffe88 writes four unsigned
32-bit varints. Match their source offsets through
`PingService::applyConnectionConfiguration` at 0x219e34 to the member
written by each named setter.

| Tag | Ping offset | Service offset | Setter and store | DHU and VW |
|---|---|---|---|---|
| 1 | +0x18 | +0x14 | setTimeoutMs, 0x219ab0 | 3000 ms |
| 2 | +0x1c | +0x10 | setIntervalMs, 0x219a00 | 1000 ms |
| 3 | +0x20 | +0x18 | setHighLatencyThresholdMs, 0x219b8c | 200 ms |
| 4 | +0x24 | +0x1c | setTrackedPingCount, 0x219bfc | 5 pings |

`WirelessTcpConfiguration::_InternalSerialize` at 0x3004d4 writes five
unsigned 32-bit varints from +0x18 through +0x28. Only VW supplies this
submessage in the captures compared here, with tags 3, 4 and 5 equal to
5000, 262144 and 46080. The field names stay numeric until a consumer
establishes their meanings and units.

## TouchScreenConfig field 4

`Screen::Register` reads display width and height at 0x274d0 and 0x274dc,
then stores zero at input source offset +0x2c (0x274ec).
`InputSource::addDiscoveryInfo` copies this byte to touchscreen +0x20
and sets its presence bit at 0x213c14–0x213c20. The touchscreen serializer
reads it and writes tag 0x20 followed by a single byte at 0x305080–0x30508c.
Both DHU and VW explicitly encode false (`20 00`). Preserve absence separately.
No observed true value or consumer establishes what this flag controls.

Keep field 3 separate. DHU 2.1 has a `TouchScreenType` table at 0xacf1c8
(capacitive 1, resistive 2, infrared 3) and stores 2 beside the flag.
The existing schema calls field 3 `display_type`. Its enum labels are
unreliable for these captures. Use `InputChannelConfig.display_id` for routing.
