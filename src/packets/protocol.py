from __future__ import annotations

import struct
import time
from typing import Iterator


frameHeaderSize = 4
classIdSize = 4
maxPayloadSize = 1024 * 1024
raycityVersion = 0x052D
serverTickOrigin = time.monotonic() - 60.0


def GetServerTickMs() -> int:
    return int((time.monotonic() - serverTickOrigin) * 1000.0) & 0x7FFFFFFF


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
    return struct.pack("<I", classId) + body


def BuildPacket(classId: int, body: bytes = b"") -> bytes:
    payload = BuildObjectPayload(classId, body)
    return struct.pack("<I", len(payload)) + payload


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


def BuildPrEnterField(success: bool = True, enterKey: int = 1) -> bytes:
    body = b"\x00" + struct.pack("<II", enterKey if success else 0, 0 if success else 1)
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
        while len(self.buffer) >= frameHeaderSize:
            payloadLen = struct.unpack_from("<I", self.buffer)[0]
            if payloadLen < classIdSize or payloadLen > maxPayloadSize:
                del self.buffer[0]
                continue

            totalLen = frameHeaderSize + payloadLen
            if len(self.buffer) < totalLen:
                break

            payload = bytes(self.buffer[frameHeaderSize:totalLen])
            classId = struct.unpack_from("<I", payload)[0]
            body = payload[classIdSize:]
            del self.buffer[:totalLen]
            yield classId, body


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
        value = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return value

    def ReadU32(self, default: int = 0) -> int:
        if self.Remaining() < 4:
            return default
        value = struct.unpack_from("<I", self.data, self.pos)[0]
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
        self.buffer += struct.pack("B", value)

    def WriteU16(self, value: int) -> None:
        self.buffer += struct.pack("<H", value)

    def WriteU32(self, value: int) -> None:
        self.buffer += struct.pack("<I", value)

    def WriteU64(self, value: int) -> None:
        self.buffer += struct.pack("<Q", value)

    def WriteF32(self, value: float) -> None:
        self.buffer += struct.pack("<f", value)

    def WriteBytes(self, data: bytes) -> None:
        self.buffer += data

    def WriteUtf16String(self, text: str) -> None:
        encoded = text.encode("utf-16le", errors="replace")
        self.WriteU32(len(encoded) // 2)
        self.WriteBytes(encoded)

    def ToBytes(self) -> bytes:
        return bytes(self.buffer)
