from __future__ import annotations

import asyncio
import logging
import struct
import time
from dataclasses import dataclass
from typing import Optional

from src.packets.packet_registry import ComputeClassId, GetPacketName, Packet, packetIds
from src.packets.protocol import BuildObjectPayload, GetServerTickMs


logger = logging.getLogger("UdpServer")

gopCarStatusPacketId = ComputeClassId("GopCarStatus")

udpChecksumXor = 0x4F3816C3
altUdpChecksumXor = 0xC9F84A90
udpSeedStep = 0x01473F19
maxTrackedUdpPeers = 512

knownFallbackPacketIds = frozenset((
    Packet.PqUdpEcho,
    Packet.PrUdpEcho,
    Packet.PqTimeSync,
    Packet.PrTimeSync,
    Packet.PrEnterField,
))

lastEnterKey = 8
lastUpdateReason = "default"
udpHandshakeGeneration = 0

u32Struct = struct.Struct("<I")
u32QuadStruct = struct.Struct("<IIII")
cachedTrafficHandlers: Optional[tuple] = None


def ResolveTrafficHandlers():
    global cachedTrafficHandlers
    if cachedTrafficHandlers is None:
        from src.network.traffic_agent import ParseGopCarStatus, trafficWorld

        cachedTrafficHandlers = (ParseGopCarStatus, trafficWorld)
    return cachedTrafficHandlers


def UpdateUdpEnterKey(enterKey: int, reason: str = "") -> None:
    global lastEnterKey, lastUpdateReason, udpHandshakeGeneration
    if enterKey:
        lastEnterKey = enterKey & 0xFFFFFFFF
    lastUpdateReason = reason or "runtime"
    udpHandshakeGeneration = (udpHandshakeGeneration + 1) & 0xFFFFFFFF
    logger.debug(
        "UDP enter key armed enterKey=%d generation=%d reason=%s",
        lastEnterKey,
        udpHandshakeGeneration,
        lastUpdateReason,
    )


def MaskU32(value: int) -> int:
    return value & 0xFFFFFFFF


def CryptUdpPayload(data: bytes, seed: int) -> tuple[bytes, int, int]:
    seed &= 0xFFFFFFFF
    k0 = (seed ^ 0x14B307C8) & 0xFFFFFFFF
    k1 = (seed ^ 0x8CBF12AC) & 0xFFFFFFFF
    k2 = (seed ^ 0x240397C1) & 0xFFFFFFFF
    k3 = (seed ^ 0xF3BD29C0) & 0xFFFFFFFF
    keyBytes = u32QuadStruct.pack(k0, k1, k2, k3)
    out = bytearray(len(data))
    inChecksum = 0
    outChecksum = 0
    blockEnd = (len(data) // 16) * 16
    unpackQuad = u32QuadStruct.unpack_from
    packQuadInto = u32QuadStruct.pack_into
    for offset in range(0, blockEnd, 16):
        a, b, c, d = unpackQuad(data, offset)
        inChecksum ^= a ^ b ^ c ^ d
        aOut = a ^ k0
        bOut = b ^ k1
        cOut = c ^ k2
        dOut = d ^ k3
        outChecksum ^= aOut ^ bOut ^ cOut ^ dOut
        packQuadInto(out, offset, aOut, bOut, cOut, dOut)
    for index, value in enumerate(data[blockEnd:]):
        outByte = value ^ keyBytes[index]
        inChecksum ^= (value & 0xFF) << index
        outChecksum ^= (outByte & 0xFF) << index
        out[blockEnd + index] = outByte
    return bytes(out), inChecksum & 0xFFFFFFFF, outChecksum & 0xFFFFFFFF


def BuildUdpFrame(payload: bytes, seed: int, checksumXor: int = udpChecksumXor) -> bytes:
    seed &= 0xFFFFFFFF
    encrypted, plainChecksum, ignoredEncChecksum = CryptUdpPayload(payload, seed)
    checksum = (plainChecksum ^ seed ^ checksumXor) & 0xFFFFFFFF
    return u32Struct.pack(seed) + encrypted + u32Struct.pack(checksum)


def DecryptUdpFrame(data: bytes) -> tuple[Optional[int], bytes, bool]:
    if len(data) < 8:
        return None, b"", False
    seed = u32Struct.unpack_from(data, 0)[0]
    encrypted = data[4:-4]
    receivedChecksum = u32Struct.unpack_from(data, len(data) - 4)[0]
    plain, encryptedChecksum, plainChecksum = CryptUdpPayload(encrypted, seed)
    expected = (
        (plainChecksum ^ seed ^ udpChecksumXor) & 0xFFFFFFFF,
        (plainChecksum ^ seed ^ altUdpChecksumXor) & 0xFFFFFFFF,
        (encryptedChecksum ^ seed ^ udpChecksumXor) & 0xFFFFFFFF,
        (encryptedChecksum ^ seed ^ altUdpChecksumXor) & 0xFFFFFFFF,
    )
    return seed, plain, receivedChecksum in expected


def BuildPrUdpEchoPayload(header: bytes, enterKey: int) -> bytes:
    return header + BuildObjectPayload(
        Packet.PrUdpEcho,
        b"\x00" + struct.pack("<I", enterKey & 0xFFFFFFFF),
    )


def ExtractClientTimeSync(payload: bytes, packetOffset: int) -> int:
    bodyOffset = packetOffset + 4
    if len(payload) <= bodyOffset:
        return 0
    baseLen = 9 if payload[bodyOffset] else 1
    timeOffset = bodyOffset + baseLen
    if len(payload) < timeOffset + 4:
        return 0
    return struct.unpack_from("<I", payload, timeOffset)[0]


def BuildPrTimeSyncPayload(header: bytes, clientTime: int, serverTime: int) -> bytes:
    # PrTimeSync (0x00435740): u8 base, u32 clientSendTime, u32 serverRecvTime, u32 serverSendTime.
    return header + BuildObjectPayload(
        Packet.PrTimeSync,
        b"\x00" + struct.pack("<III", clientTime & 0xFFFFFFFF, serverTime & 0xFFFFFFFF, serverTime & 0xFFFFFFFF),
    )


def BuildFallbackHeader(enterKey: int) -> bytes:
    return struct.pack("<IIB", enterKey & 0xFFFFFFFF, 0, 0)


def ReadClassIdAt(payload: bytes, offset: int) -> Optional[int]:
    if len(payload) < offset + 4:
        return None
    return struct.unpack_from("<I", payload, offset)[0]


def FindKnownPacket(payload: bytes) -> tuple[Optional[int], int]:
    for offset in (9, 0, 4, 8, 13):
        classId = ReadClassIdAt(payload, offset)
        if classId in packetIds:
            return classId, offset
    for offset in range(0, max(0, len(payload) - 3)):
        classId = ReadClassIdAt(payload, offset)
        if classId in knownFallbackPacketIds:
            return classId, offset
    return None, -1


@dataclass(slots=True)
class UdpPeerState:
    header: bytes
    enterKey: int
    lastSeed: int
    sentEnterField: bool = False
    handshakeLogCount: int = 0
    handshakeGeneration: int = 0


class RaycityUdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, label: str):
        self.label = label
        self.transport: Optional[asyncio.DatagramTransport] = None
        self.peers: dict[tuple[str, int], UdpPeerState] = {}
        seed = int(time.time() * 1000) & 0xFFFFFFFF
        self.nextSeed = seed or 1

    def connection_made(self, transport):
        self.transport = transport

    def connection_lost(self, exc):
        pass

    def FormatPeer(self, addr: tuple[str, int]) -> str:
        return f"{addr[0]}:{addr[1]}"

    def AllocateSeed(self, lastSeed: int = 0) -> int:
        baseSeed = lastSeed if lastSeed else self.nextSeed
        seed = MaskU32(baseSeed + udpSeedStep) or 1
        self.nextSeed = seed
        return seed

    def datagram_received(self, data: bytes, addr):
        if not isinstance(addr, tuple) or len(addr) < 2:
            return
        peer = (addr[0], int(addr[1]))
        debugEnabled = logger.isEnabledFor(logging.DEBUG)
        if debugEnabled:
            logger.debug(
                "RAW UDP %s data len=%d head=%s from %s",
                self.label,
                len(data),
                data[:64].hex(" "),
                self.FormatPeer(peer),
            )

        seed, payload, checksumValid = DecryptUdpFrame(data)
        plainPacket, packetOffset = FindKnownPacket(payload)
        plainHeader = payload[:9] if len(payload) >= 9 else b""

        if plainPacket is None and len(data) >= 4:
            plainLen = struct.unpack_from("<I", data, 0)[0]
            if 0 <= plainLen <= len(data) - 4:
                plainPayload = data[4 : 4 + plainLen]
                plainPacket, packetOffset = FindKnownPacket(plainPayload)
                if plainPacket is not None:
                    payload = plainPayload
                    plainHeader = payload[:9] if len(payload) >= 9 else b""

        enterKey = lastEnterKey or 1
        if len(plainHeader) >= 4:
            headerKey = struct.unpack_from("<I", plainHeader, 0)[0]
            if headerKey:
                enterKey = headerKey
        header = plainHeader if len(plainHeader) == 9 else BuildFallbackHeader(enterKey)

        state = self.peers.get(peer)
        if state is None:
            if len(self.peers) >= maxTrackedUdpPeers:
                oldestPeer = next(iter(self.peers))
                del self.peers[oldestPeer]
            state = UdpPeerState(
                header=header,
                enterKey=enterKey,
                lastSeed=seed or 0,
                handshakeGeneration=udpHandshakeGeneration,
            )
            self.peers[peer] = state
        else:
            if state.handshakeGeneration != udpHandshakeGeneration:
                state.sentEnterField = False
                state.handshakeGeneration = udpHandshakeGeneration
            state.header = header
            state.enterKey = enterKey
            state.lastSeed = seed or state.lastSeed

        if debugEnabled:
            logger.debug(
                "UDP %s decoded packet=%s class=0x%08X offset=%d seed=%s checksumValid=%s header=%s enterKey=%d armedKey=%d generation=%d reason=%s from %s",
                self.label,
                GetPacketName(plainPacket),
                plainPacket or 0,
                packetOffset,
                f"0x{seed:08X}" if seed is not None else "n/a",
                checksumValid,
                header.hex(" "),
                enterKey,
                lastEnterKey,
                udpHandshakeGeneration,
                lastUpdateReason,
                self.FormatPeer(peer),
            )

        if plainPacket == Packet.PqUdpEcho:
            self.SendUdpEcho(peer, state, "pqUdpEcho", allowRepeat=True)
        elif plainPacket is None:
            self.SendUdpEcho(peer, state, "rawUdp", allowRepeat=False)
        elif plainPacket == Packet.PqTimeSync:
            clientTime = ExtractClientTimeSync(payload, packetOffset)
            self.SendTimeSync(peer, state, clientTime)
        elif plainPacket == gopCarStatusPacketId and self.label in ("traffic", "game"):
            self.HandleGopCarStatus(payload, packetOffset)

    def HandleGopCarStatus(self, payload: bytes, packetOffset: int) -> None:
        bodyOffset = packetOffset + 4
        if len(payload) <= bodyOffset:
            return
        parseGopCarStatus, trafficWorld = ResolveTrafficHandlers()
        parsed = parseGopCarStatus(payload[bodyOffset:])
        if parsed is None:
            return
        objectId, x, y, z, vx, vy, ignoredVz = parsed
        trafficWorld.UpdateLiveStatusFromUdp(objectId, x, y, z, vx, vy)

    def SendTimeSync(self, peer: tuple[str, int], state: UdpPeerState, clientTime: int) -> None:
        if self.transport is None:
            return
        serverTime = GetServerTickMs()
        payload = BuildPrTimeSyncPayload(state.header, clientTime, serverTime)
        replySeed = self.AllocateSeed(state.lastSeed)
        state.lastSeed = replySeed
        frame = BuildUdpFrame(payload, replySeed, udpChecksumXor)
        self.transport.sendto(frame, peer)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "SENT UDP PrTimeSync len=%d class=0x%08X serverTime=%d header=%s to %s",
                len(frame),
                Packet.PrTimeSync,
                serverTime,
                state.header.hex(" "),
                self.FormatPeer(peer),
            )

    def SendUdpEcho(
        self,
        peer: tuple[str, int],
        state: UdpPeerState,
        reason: str,
        *,
        allowRepeat: bool = False,
    ) -> None:
        if self.transport is None or (state.sentEnterField and not allowRepeat):
            return
        enterKey = state.enterKey or lastEnterKey or 1
        echoPayload = BuildPrUdpEchoPayload(state.header, enterKey)
        replySeed = self.AllocateSeed(state.lastSeed)
        state.lastSeed = replySeed
        echoFrame = BuildUdpFrame(echoPayload, replySeed, udpChecksumXor)
        self.transport.sendto(echoFrame, peer)
        state.sentEnterField = True
        if state.handshakeLogCount == 0:
            logger.info(
                "SENT UDP PrUdpEcho reason=%s len=%d class=0x%08X enterKey=%d generation=%d to %s",
                reason,
                len(echoFrame),
                Packet.PrUdpEcho,
                enterKey,
                state.handshakeGeneration,
                self.FormatPeer(peer),
            )
        else:
            logger.debug(
                "SENT UDP PrUdpEcho reason=%s len=%d class=0x%08X enterKey=%d generation=%d to %s",
                reason,
                len(echoFrame),
                Packet.PrUdpEcho,
                enterKey,
                state.handshakeGeneration,
                self.FormatPeer(peer),
            )
        state.handshakeLogCount += 1


async def StartUdpServer(host: str = "0.0.0.0", port: int = 2180, label: str = "login"):
    loop = asyncio.get_running_loop()
    transport, ignoredProtocol = await loop.create_datagram_endpoint(
        lambda: RaycityUdpProtocol(label),
        local_addr=(host, port),
    )
    return transport
