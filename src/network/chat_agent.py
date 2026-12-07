from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from src.game.database import Character, db
from src.packets.packet_registry import GetPacketName, Packet
from src.packets.protocol import (
    BuildPacket,
    BuildPrEnterChannel,
    BuildPrEnterField,
    BuildPrFirstPacket,
    BuildPrLoginAgent,
    BuildPrTimeSync,
    GetServerTickMs,
    PacketBuffer,
    PacketReader,
    PacketWriter,
    ReadTimeSyncClientTime,
)


logger = logging.getLogger("ChatAgent")

chatAgentId = ((int(time.time()) + 2000) & 0x7FFFFFFF) or 3
defaultChatChannelId = 1
maxRelayPeerCount = 256

chatTypeGeneral = 0
chatTypeWhisper = 1
chatTypeShout = 2
chatTypeParty = 4
chatTypeServer = 5
chatTypeNotice = 6
chatTypeSystem = 7
chatTypeAdmin = 8
chatTypePlain = 9
chatTypeRace = 10

chatAgentAllowedPackets: tuple[int, ...] = (
    Packet.PqEnterField,
    Packet.PqLeaveField,
    Packet.PqEnterChannel,
    Packet.PqLeaveChannel,
    Packet.PcChatMsg,
    Packet.PqTcpRelay,
)


def GetChatAgentId() -> int:
    return chatAgentId


def BuildPrLoginChatAgent(success: bool = True, agentKey: Optional[int] = None) -> bytes:
    return BuildPrLoginAgent(
        success,
        GetChatAgentId() if agentKey is None else agentKey,
        chatAgentAllowedPackets,
    )


def BuildPcChatMsg(
    msgType: int,
    senderName: str = "",
    targetName: str = "",
    message: str = "",
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(Packet.ChatMsg)
    w.WriteU8(msgType & 0xFF)
    w.WriteUtf16String(senderName)
    w.WriteUtf16String(targetName)
    w.WriteUtf16String(message)
    return BuildPacket(Packet.PcChatMsg, w.ToBytes())


def ParsePcChatMsg(payload: bytes) -> Optional[tuple[int, str, str, str]]:
    r = PacketReader(payload)
    r.SkipPacketBase()
    classId = r.ReadU32()
    if classId != Packet.ChatMsg:
        return None
    msgType = r.ReadU8()
    senderName = r.ReadUtf16String(64)
    targetName = r.ReadUtf16String(64)
    message = r.ReadUtf16String(512)
    return msgType, senderName, targetName, message


def ParsePqTcpRelay(payload: bytes) -> Optional[tuple[list[int], int, bytes]]:
    r = PacketReader(payload)
    r.SkipPacketBase()
    peerCount = r.ReadU32()
    if peerCount > maxRelayPeerCount or r.Remaining() < peerCount * 4 + 4:
        return None
    peerIds = [r.ReadU32() for idx in range(peerCount)]
    innerClassId = r.ReadU32()
    if innerClassId == 0:
        return None
    innerBody = r.ReadBytes(r.Remaining())
    return peerIds, innerClassId, innerBody


class ChatHub:
    def __init__(self):
        self.sessions: set[ChatAgentSession] = set()
        self.sessionsByCharId: dict[int, ChatAgentSession] = {}
        self.sessionsByAccountId: dict[int, set[ChatAgentSession]] = {}
        self.sessionsByName: dict[str, ChatAgentSession] = {}
        self.channelSessions: dict[int, set[ChatAgentSession]] = {}

    def Reset(self) -> None:
        self.sessions.clear()
        self.sessionsByCharId.clear()
        self.sessionsByAccountId.clear()
        self.sessionsByName.clear()
        self.channelSessions.clear()

    def RegisterSession(
        self,
        session: ChatAgentSession,
        channelId: int = defaultChatChannelId,
    ) -> None:
        self.DetachIdentity(session)
        self.sessions.add(session)
        if session.charId > 0:
            self.sessionsByCharId[session.charId] = session
            session.registeredCharId = session.charId
        if session.accountId > 0:
            self.sessionsByAccountId.setdefault(session.accountId, set()).add(session)
            session.registeredAccountId = session.accountId
        nameKey = session.charName.strip().lower()
        if nameKey:
            self.sessionsByName[nameKey] = session
            session.registeredNameKey = nameKey
        self.EnterChannel(session, channelId if channelId > 0 else defaultChatChannelId)

    def DetachIdentity(self, session: ChatAgentSession) -> None:
        if session.registeredCharId and self.sessionsByCharId.get(session.registeredCharId) is session:
            del self.sessionsByCharId[session.registeredCharId]
        session.registeredCharId = 0
        if session.registeredAccountId:
            acctSessions = self.sessionsByAccountId.get(session.registeredAccountId)
            if acctSessions is not None:
                acctSessions.discard(session)
                if not acctSessions:
                    del self.sessionsByAccountId[session.registeredAccountId]
        session.registeredAccountId = 0
        if session.registeredNameKey and self.sessionsByName.get(session.registeredNameKey) is session:
            del self.sessionsByName[session.registeredNameKey]
        session.registeredNameKey = ""

    def UnregisterSession(self, session: ChatAgentSession) -> None:
        self.LeaveChannel(session)
        self.DetachIdentity(session)
        self.sessions.discard(session)

    def EnterChannel(self, session: ChatAgentSession, channelId: int) -> None:
        self.LeaveChannel(session)
        resolvedChannel = channelId if channelId > 0 else defaultChatChannelId
        session.channelId = resolvedChannel
        self.channelSessions.setdefault(resolvedChannel, set()).add(session)

    def LeaveChannel(self, session: ChatAgentSession) -> None:
        if session.channelId <= 0:
            return
        members = self.channelSessions.get(session.channelId)
        if members is not None:
            members.discard(session)
            if not members:
                del self.channelSessions[session.channelId]
        session.channelId = 0

    def FindByName(self, charName: str) -> Optional[ChatAgentSession]:
        nameKey = charName.strip().lower()
        if not nameKey:
            return None
        session = self.sessionsByName.get(nameKey)
        if session is not None and not session.writer.is_closing():
            return session
        return None

    def FindByCharId(self, charId: int) -> Optional[ChatAgentSession]:
        session = self.sessionsByCharId.get(charId)
        if session is not None and not session.writer.is_closing():
            return session
        return None

    def BroadcastChannel(
        self,
        channelId: int,
        data: bytes,
        *,
        excludeSession: Optional[ChatAgentSession] = None,
    ) -> int:
        members = self.channelSessions.get(channelId)
        if not members:
            return 0
        sentCount = 0
        for session in list(members):
            if session is excludeSession or session.writer.is_closing():
                continue
            session.Send(data)
            sentCount += 1
        return sentCount

    def BroadcastAll(
        self,
        data: bytes,
        *,
        excludeSession: Optional[ChatAgentSession] = None,
    ) -> int:
        sentCount = 0
        for session in list(self.sessions):
            if session is excludeSession or session.writer.is_closing():
                continue
            session.Send(data)
            sentCount += 1
        return sentCount

    def RelayToPeers(
        self,
        peerIds: list[int],
        data: bytes,
        *,
        excludeSession: Optional[ChatAgentSession] = None,
    ) -> int:
        if not peerIds:
            return 0
        delivered: set[ChatAgentSession] = set()
        for peerId in dict.fromkeys(peerIds):
            session = self.sessionsByCharId.get(peerId)
            if session is not None and session is not excludeSession and not session.writer.is_closing():
                if session not in delivered:
                    session.Send(data)
                    delivered.add(session)
            acctSessions = self.sessionsByAccountId.get(peerId)
            if acctSessions:
                for acctSession in list(acctSessions):
                    if acctSession is excludeSession or acctSession.writer.is_closing() or acctSession in delivered:
                        continue
                    acctSession.Send(data)
                    delivered.add(acctSession)
        return len(delivered)


chatHub = ChatHub()


def NotifyRelaxBonus(charId: int) -> bool:
    if charId <= 0:
        return False
    session = chatHub.FindByCharId(charId)
    if session is None:
        return False
    session.Send(BuildPcChatMsg(chatTypeSystem, "", "", "<휴식 보너스 경험치를 받았습니다.>"))
    return True


class ChatAgentSession:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.buffer = PacketBuffer()
        self.char: Optional[Character] = None
        self.charId = 0
        self.accountId = 0
        self.charName = ""
        self.registeredCharId = 0
        self.registeredAccountId = 0
        self.registeredNameKey = ""
        self.channelId = defaultChatChannelId
        self.fieldId = 0
        self.inField = False
        self.channelWelcomeSent = False
        peer = writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if peer else "?"

    def Send(self, data: bytes) -> None:
        if not self.writer.is_closing():
            self.writer.write(data)

    def ResolveCharacter(self, preferredCharId: int = 0) -> Optional[Character]:
        if preferredCharId:
            char = db.GetCharacter(preferredCharId)
            if char:
                self.char = char
                return char
        if self.char:
            liveChar = db.GetCharacter(self.char.charId)
            if liveChar:
                self.char = liveChar
            return self.char
        latest = db.LatestCharacter()
        if latest:
            self.char = latest
        return self.char

    def SyncIdentityFromChar(self, char: Optional[Character], fallbackCharId: int = 0) -> None:
        if char is not None:
            self.char = char
            self.charId = char.charId
            self.accountId = char.accountId
            self.charName = char.name
        elif fallbackCharId > 0 and self.charId == 0:
            self.charId = fallbackCharId

    async def Run(self) -> None:
        try:
            while True:
                data = await asyncio.wait_for(self.reader.read(4096), timeout=300.0)
                if not data:
                    break
                self.buffer.Feed(data)
                for packetType, payload in self.buffer.ReadPackets():
                    await self.HandlePacket(packetType, payload)
                await self.writer.drain()
        except (asyncio.TimeoutError, ConnectionResetError):
            pass
        except Exception as err:
            logger.exception("ChatAgent session error (%s): %s", self.peer, err)
        finally:
            self.inField = False
            self.fieldId = 0
            chatHub.UnregisterSession(self)
            self.writer.close()

    async def HandlePacket(self, packetType: int, payload: bytes) -> None:
        name = GetPacketName(packetType)
        logger.debug("RECV %s class=0x%08X len=%d from %s", name, packetType, len(payload), self.peer)

        if packetType == Packet.PqFirstPacket:
            self.Send(BuildPrFirstPacket())
        elif packetType == Packet.PqLoginAgent:
            self.OnLoginAgent(payload)
        elif packetType == Packet.PqEnterField:
            self.OnEnterField(payload)
        elif packetType == Packet.PqLeaveField:
            self.inField = False
            self.fieldId = 0
        elif packetType == Packet.PqEnterChannel:
            self.OnEnterChannel(payload)
        elif packetType == Packet.PqLeaveChannel:
            self.OnLeaveChannel()
        elif packetType == Packet.PcChatMsg:
            self.OnChatMsg(payload)
        elif packetType == Packet.PqTcpRelay:
            self.OnTcpRelay(payload)
        elif packetType == Packet.PqTimeSync:
            clientTime = ReadTimeSyncClientTime(payload)
            self.Send(BuildPrTimeSync(clientTime, GetServerTickMs()))
        elif packetType == Packet.PqKeepAlive:
            pass
        else:
            logger.debug("Unhandled chat packet class=0x%08X name=%s len=%d", packetType, name, len(payload))

    def OnLoginAgent(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        r.ReadU32()
        selectedCharId = r.ReadU32()
        char = self.ResolveCharacter(selectedCharId)
        self.SyncIdentityFromChar(char, selectedCharId)
        chatHub.RegisterSession(self, self.channelId or defaultChatChannelId)
        self.Send(BuildPrLoginChatAgent(True, GetChatAgentId()))
        logger.debug(
            "PqLoginAgent chat charId=%d name=%r channel=%d from %s",
            self.charId,
            self.charName,
            self.channelId,
            self.peer,
        )

    def OnEnterField(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        fieldId = r.ReadU32()
        prevCharId = self.charId
        prevName = self.charName
        char = self.ResolveCharacter()
        self.SyncIdentityFromChar(char)
        if self not in chatHub.sessions or self.charId != prevCharId or self.charName != prevName:
            chatHub.RegisterSession(self, self.channelId or defaultChatChannelId)
        self.fieldId = fieldId
        self.inField = True
        self.Send(BuildPrEnterField(True, 0, 1))
        if not self.channelWelcomeSent:
            self.channelWelcomeSent = True
            self.Send(BuildPrEnterChannel(True, self.channelId or defaultChatChannelId))

    def OnEnterChannel(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        requestedChannel = r.ReadU32()
        targetChannel = requestedChannel if requestedChannel > 0 else defaultChatChannelId
        chatHub.RegisterSession(self, targetChannel)
        self.channelWelcomeSent = True
        self.Send(BuildPrEnterChannel(True, targetChannel))
        logger.debug("PqEnterChannel charId=%d channel=%d from %s", self.charId, targetChannel, self.peer)

    def OnLeaveChannel(self) -> None:
        chatHub.LeaveChannel(self)

    def OnChatMsg(self, payload: bytes) -> None:
        parsed = ParsePcChatMsg(payload)
        if parsed is None:
            return
        msgType, senderName, targetName, message = parsed
        if not message:
            return

        if not self.charName:
            self.SyncIdentityFromChar(self.ResolveCharacter())
        resolvedSender = senderName.strip() or self.charName

        if msgType == chatTypeWhisper:
            cleanTarget = targetName.strip()
            if not cleanTarget:
                return
            targetSession = chatHub.FindByName(cleanTarget)
            if targetSession is None:
                notice = f"'{cleanTarget}' 님은 현재 접속 중이 아닙니다."
                self.Send(BuildPcChatMsg(chatTypeSystem, "", "", notice))
                return
            if targetSession is self:
                return
            targetSession.Send(
                BuildPcChatMsg(chatTypeWhisper, resolvedSender, targetSession.charName or cleanTarget, message)
            )
            return

        if msgType in (chatTypeServer, chatTypeNotice, chatTypeAdmin):
            chatHub.BroadcastAll(
                BuildPcChatMsg(msgType, resolvedSender, targetName, message),
                excludeSession=self,
            )
            return

        if msgType in (chatTypeGeneral, chatTypeShout, chatTypeParty, chatTypePlain, chatTypeRace):
            activeChannel = self.channelId or defaultChatChannelId
            chatHub.BroadcastChannel(
                activeChannel,
                BuildPcChatMsg(msgType, resolvedSender, targetName, message),
                excludeSession=self,
            )

    def OnTcpRelay(self, payload: bytes) -> None:
        parsed = ParsePqTcpRelay(payload)
        if parsed is None:
            return
        peerIds, innerClassId, innerBody = parsed
        frame = BuildPacket(innerClassId, innerBody)
        chatHub.RelayToPeers(peerIds, frame, excludeSession=self)


async def StartChatAgent(host: str = "0.0.0.0", port: int = 2183):
    server = await asyncio.start_server(
        lambda reader, writer: ChatAgentSession(reader, writer).Run(),
        host,
        port,
    )
    logger.info("ChatAgent listening on %s:%d", host, port)
    return server
