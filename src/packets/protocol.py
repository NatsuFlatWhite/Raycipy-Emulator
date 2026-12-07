from __future__ import annotations

import struct
import time
from typing import Iterator


frameHeaderSize = 4
classIdSize = 4
maxPayloadSize = 1024 * 1024
raycityVersion = 0x052D

u16Struct = struct.Struct("<H")
u32Struct = struct.Struct("<I")
u32PairStruct = struct.Struct("<II")
u64Struct = struct.Struct("<Q")
f32Struct = struct.Struct("<f")


def GetServerTickMs() -> int:
    return int(time.monotonic() * 1000.0) & 0xFFFFFFFF


def PacketBaseLen(payload: bytes) -> int:
    return 9 if payload and payload[0] else 1


def ReadBaseU32(payload: bytes, default: int = 0) -> int:
    if not payload:
        return default
    baseLen = PacketBaseLen(payload)
    if len(payload) >= baseLen + 4:
        return struct.unpack_from("<I", payload, baseLen)[0]
    if len(payload) >= 4:
        return struct.unpack_from("<I", payload, 0)[0]
    return default


def ReadTimeSyncClientTime(payload: bytes) -> int:
    if not payload:
        return 0
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 4:
        return 0
    return struct.unpack_from("<I", payload, baseLen)[0]


def IpToWireU32(ip: str) -> int:
    try:
        parts = [int(part) & 0xFF for part in ip.split(".")]
        if len(parts) == 4:
            return struct.unpack("<I", bytes(parts))[0]
    except ValueError:
        pass
    return struct.unpack("<I", b"\x7f\x00\x00\x01")[0]


def ComputeClassId(name: str) -> int:
    a = 0
    b = 0
    for value in name.encode("ascii"):
        a = (a + value) % 0xFFF1
        b = (b + a) % 0xFFF1
    result = ((b << 16) | a) & 0xFFFFFFFF
    return result if result not in (0, 0xFFFFFFFF) else 1


pcFirstAcceptId = ComputeClassId("PcFirstAccept")
prFirstPacketId = ComputeClassId("PrFirstPacket")
prLoginAgentId = ComputeClassId("PrLoginAgent")
prEnterChannelId = ComputeClassId("PrEnterChannel")
prEnterFieldId = ComputeClassId("PrEnterField")
prTimeSyncId = ComputeClassId("PrTimeSync")


def BuildObjectPayload(classId: int, body: bytes = b"") -> bytes:
    return u32Struct.pack(classId) + body


def BuildPacket(classId: int, body: bytes = b"") -> bytes:
    return u32PairStruct.pack(classIdSize + len(body), classId) + body


def BuildPcFirstAccept() -> bytes:
    field1 = 0
    field2 = 0xA815B623 << 32
    shift = 0
    body = b"\x00" + struct.pack("<QQB", field1, field2, shift)
    return BuildPacket(pcFirstAcceptId, body)


def BuildPrFirstPacket(
    status: int = 0,
    version: int = raycityVersion,
    patchVersion: int = raycityVersion,
) -> bytes:
    body = b"\x00" + struct.pack(
        "<BHHB",
        status & 0xFF,
        version & 0xFFFF,
        patchVersion & 0xFFFF,
        0,
    )
    return BuildPacket(prFirstPacketId, body)


def BuildPrLoginAgent(
    success: bool,
    agentKey: int,
    allowedPackets: tuple[int, ...] = (),
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(0 if success else 1)
    w.WriteU32(agentKey & 0xFFFFFFFF)
    packets = allowedPackets if success else ()
    w.WriteU32(len(packets))
    for packetId in packets:
        w.WriteU32(packetId & 0xFFFFFFFF)
    return BuildPacket(prLoginAgentId, w.ToBytes())


def BuildPrEnterChannel(success: bool = True, channelId: int = 1) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(0 if success else 1)
    w.WriteU32(channelId & 0xFFFFFFFF)
    return BuildPacket(prEnterChannelId, w.ToBytes())


def BuildPrEnterField(success: bool = True, townIndex: int = 0, townCount: int = 1) -> bytes:
    resolvedIndex = max(0, int(townIndex)) if success else 0
    resolvedCount = max(1, int(townCount)) if success else 0
    body = b"\x00" + struct.pack("<II", resolvedIndex & 0xFFFFFFFF, resolvedCount & 0xFFFFFFFF)
    return BuildPacket(prEnterFieldId, body)


def BuildPrTimeSync(clientTime: int, serverTime: int) -> bytes:
    body = b"\x00" + struct.pack(
        "<III",
        clientTime & 0xFFFFFFFF,
        serverTime & 0xFFFFFFFF,
        serverTime & 0xFFFFFFFF,
    )
    return BuildPacket(prTimeSyncId, body)


class PacketBuffer:
    def __init__(self):
        self.buffer = bytearray()

    def Feed(self, data: bytes) -> None:
        self.buffer.extend(data)

    def ReadPackets(self) -> Iterator[tuple[int, bytes]]:
        buf = self.buffer
        offset = 0
        try:
            while len(buf) - offset >= frameHeaderSize:
                payloadLen = u32Struct.unpack_from(buf, offset)[0]
                if payloadLen < classIdSize or payloadLen > maxPayloadSize:
                    offset += 1
                    continue

                totalLen = frameHeaderSize + payloadLen
                if len(buf) - offset < totalLen:
                    break

                classId = u32Struct.unpack_from(buf, offset + frameHeaderSize)[0]
                bodyStart = offset + frameHeaderSize + classIdSize
                bodyEnd = offset + totalLen
                body = bytes(buf[bodyStart:bodyEnd])
                offset = bodyEnd
                yield classId, body
        finally:
            if offset:
                del buf[:offset]


class PacketReader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def Remaining(self) -> int:
        return len(self.data) - self.pos

    def ReadU8(self, default: int = 0) -> int:
        if self.Remaining() < 1:
            return default
        value = self.data[self.pos]
        self.pos += 1
        return value

    def ReadU16(self, default: int = 0) -> int:
        if self.Remaining() < 2:
            return default
        value = u16Struct.unpack_from(self.data, self.pos)[0]
        self.pos += 2
        return value

    def ReadU32(self, default: int = 0) -> int:
        if self.Remaining() < 4:
            return default
        value = u32Struct.unpack_from(self.data, self.pos)[0]
        self.pos += 4
        return value

    def ReadBytes(self, count: int) -> bytes:
        value = self.data[self.pos:self.pos + count]
        self.pos += len(value)
        return value

    def ReadUtf16String(self, maxChars: int = 256) -> str:
        if self.Remaining() < 4:
            return ""
        charCount = self.ReadU32()
        if charCount <= 0 or charCount > maxChars:
            return ""
        byteCount = charCount * 2
        if self.Remaining() < byteCount:
            return ""
        raw = self.ReadBytes(byteCount)
        return raw.decode("utf-16le", errors="ignore").split("\x00", 1)[0]

    def SkipPacketBase(self) -> int:
        flag = self.ReadU8()
        if flag and self.Remaining() >= 8:
            self.ReadBytes(8)
        return flag


class PacketWriter:
    def __init__(self):
        self.buffer = bytearray()

    def WriteU8(self, value: int) -> None:
        self.buffer.append(value & 0xFF)

    def WriteU16(self, value: int) -> None:
        self.buffer.extend(u16Struct.pack(value))

    def WriteU32(self, value: int) -> None:
        self.buffer.extend(u32Struct.pack(value))

    def WriteU64(self, value: int) -> None:
        self.buffer.extend(u64Struct.pack(value))

    def WriteF32(self, value: float) -> None:
        self.buffer.extend(f32Struct.pack(value))

    def WriteBytes(self, data: bytes) -> None:
        self.buffer.extend(data)

    def WriteUtf16String(self, text: str) -> None:
        encoded = text.encode("utf-16le", errors="replace")
        self.buffer.extend(u32Struct.pack(len(encoded) // 2))
        self.buffer.extend(encoded)

    def ToBytes(self) -> bytes:
        return bytes(self.buffer)
