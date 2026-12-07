from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
import time
from typing import Optional

from src.game.database import Character, FriendEntry, db
from src.network.chat_agent import BuildPcChatMsg, ParsePcChatMsg, chatHub, defaultChatChannelId
from src.packets.packet_registry import GetPacketName, Packet
from src.packets.protocol import (
    BuildPacket,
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


logger = logging.getLogger("MessengerAgent")

messengerAgentId = ((int(time.time()) + 3000) & 0x7FFFFFFF) or 4
defaultFriendGroupId = 1

presenceOnline = 0
presenceOffline = 1

relationNormal = 0
relationBlocked = 4
relationPending = 6

addFriendOk = 0
addFriendRequested = 1
addFriendNotFound = 2
addFriendSelf = 3
addFriendFail = 4

inviteOk = 0
inviteOffline = 1
inviteNotFound = 2
inviteInvalidRoom = 3
inviteFail = 4

messengerAgentAllowedPackets: tuple[int, ...] = (
    Packet.PqEnterField,
    Packet.PqLeaveField,
    Packet.PqMyStateChange,
    Packet.PqAddFriend,
    Packet.PqDelFriend,
    Packet.PrAdmitAddFriend,
    Packet.PqBlockFriend,
    Packet.PqOpenMsgSession,
    Packet.PqCloseMsgSession,
    Packet.PqInviteToMsgSession,
    Packet.PqChatMsgSession,
    Packet.PcChatMsgGlobal,
    Packet.PqUserChannelName,
    Packet.PqUserKick,
)


def GetMessengerAgentId() -> int:
    return messengerAgentId


def BuildPrLoginMessengerAgent(success: bool = True, agentKey: Optional[int] = None) -> bytes:
    return BuildPrLoginAgent(
        success,
        GetMessengerAgentId() if agentKey is None else agentKey,
        messengerAgentAllowedPackets,
    )


def WriteFriendInfo(
    w: PacketWriter,
    accountId: int,
    charId: int,
    charName: str,
    channelName: str,
    presenceState: int,
    relationFlag: int,
    groupId: int = defaultFriendGroupId,
    groupName: str = "",
) -> None:
    w.WriteU32(accountId & 0xFFFFFFFF)
    w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteUtf16String(charName)
    w.WriteUtf16String(channelName)
    w.WriteU8(presenceState & 0xFF)
    w.WriteU8(relationFlag & 0xFF)
    w.WriteU32((groupId or defaultFriendGroupId) & 0xFFFFFFFF)
    w.WriteUtf16String(groupName)
    w.WriteU8(1 if groupName else 0)


def WriteEmptyFriendInfo(w: PacketWriter) -> None:
    WriteFriendInfo(w, 0, 0, "", "", presenceOffline, relationNormal, defaultFriendGroupId, "")


def BuildPcFriendFirst() -> bytes:
    return BuildPacket(Packet.PcFriendFirst, b"\x00")


def BuildPcFriendList(entries: list[tuple[int, int, str, str, int, int, int, str]]) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(entries))
    for accountId, charId, charName, channelName, presenceState, relationFlag, groupId, groupName in entries:
        WriteFriendInfo(
            w,
            accountId,
            charId,
            charName,
            channelName,
            presenceState,
            relationFlag,
            groupId,
            groupName,
        )
    return BuildPacket(Packet.PcFriendList, w.ToBytes())


def BuildPcFriendState(charId: int, presenceState: int, channelName: str = "") -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteU8(presenceState & 0xFF)
    w.WriteUtf16String(channelName)
    return BuildPacket(Packet.PcFriendState, w.ToBytes())


def BuildPrMyStateChange(presenceState: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(presenceState & 0xFF)
    return BuildPacket(Packet.PrMyStateChange, w.ToBytes())


def BuildPrAddFriend(
    status: int,
    friendTuple: Optional[tuple[int, int, str, str, int, int, int, str]] = None,
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    if friendTuple is not None:
        WriteFriendInfo(w, *friendTuple)
    else:
        WriteEmptyFriendInfo(w)
    return BuildPacket(Packet.PrAddFriend, w.ToBytes())


def BuildPqAdmitAddFriend(requesterCharId: int, requesterName: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(requesterCharId & 0xFFFFFFFF)
    w.WriteUtf16String(requesterName)
    return BuildPacket(Packet.PqAdmitAddFriend, w.ToBytes())


def BuildPrDelFriend(status: int, friendCharId: int, groupId: int = defaultFriendGroupId) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteU32(friendCharId & 0xFFFFFFFF)
    w.WriteU32((groupId or defaultFriendGroupId) & 0xFFFFFFFF)
    return BuildPacket(Packet.PrDelFriend, w.ToBytes())


def BuildPrBlockFriend(status: int, friendCharId: int, isBlock: bool) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteU32(friendCharId & 0xFFFFFFFF)
    w.WriteU8(1 if isBlock else 0)
    return BuildPacket(Packet.PrBlockFriend, w.ToBytes())


def BuildPrOpenMsgSession(status: int, sessionId: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteU32(sessionId & 0xFFFFFFFF)
    return BuildPacket(Packet.PrOpenMsgSession, w.ToBytes())


def BuildPcOpenMsgSession(sessionId: int, memberIds: list[int], memberNames: list[str]) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(sessionId & 0xFFFFFFFF)
    w.WriteU32(len(memberIds))
    for charId in memberIds:
        w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteU32(len(memberNames))
    for name in memberNames:
        w.WriteUtf16String(name)
    return BuildPacket(Packet.PcOpenMsgSession, w.ToBytes())


def BuildPrCloseMsgSession(sessionId: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(sessionId & 0xFFFFFFFF)
    return BuildPacket(Packet.PrCloseMsgSession, w.ToBytes())


def BuildPrInviteToMsgSession(status: int, sessionId: int, targetCharId: int, targetName: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteU32(sessionId & 0xFFFFFFFF)
    w.WriteU32(targetCharId & 0xFFFFFFFF)
    w.WriteUtf16String(targetName)
    return BuildPacket(Packet.PrInviteToMsgSession, w.ToBytes())


def BuildPrChatMsgSession(status: int, sessionId: int, senderName: str, message: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteU32(sessionId & 0xFFFFFFFF)
    w.WriteUtf16String(senderName)
    w.WriteUtf16String(message)
    return BuildPacket(Packet.PrChatMsgSession, w.ToBytes())


def BuildPcChatMsgSession(sessionId: int, senderName: str, message: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(sessionId & 0xFFFFFFFF)
    w.WriteUtf16String(senderName)
    w.WriteUtf16String(message)
    return BuildPacket(Packet.PcChatMsgSession, w.ToBytes())


def BuildPcUserEnterMsgSession(sessionId: int, charId: int, charName: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(sessionId & 0xFFFFFFFF)
    w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteUtf16String(charName)
    return BuildPacket(Packet.PcUserEnterMsgSession, w.ToBytes())


def BuildPcUserLeaveMsgSession(sessionId: int, charId: int, charName: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(sessionId & 0xFFFFFFFF)
    w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteUtf16String(charName)
    return BuildPacket(Packet.PcUserLeaveMsgSession, w.ToBytes())


def BuildPrUserChannelName(status: int, targetName: str, channelName: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteUtf16String(targetName)
    w.WriteUtf16String(channelName)
    return BuildPacket(Packet.PrUserChannelName, w.ToBytes())


def BuildPrUserKick(status: int, targetName: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteUtf16String(targetName)
    return BuildPacket(Packet.PrUserKick, w.ToBytes())


def FindFriendEntry(char: Character, friendCharId: int) -> Optional[FriendEntry]:
    for entry in char.friends:
        if entry.charId == friendCharId:
            return entry
    return None


def UpsertFriendEntry(
    char: Character,
    target: Character,
    *,
    pending: bool = False,
    blocked: Optional[bool] = None,
) -> FriendEntry:
    entry = FindFriendEntry(char, target.charId)
    if entry is None:
        entry = FriendEntry(
            charId=target.charId,
            accountId=target.accountId,
            name=target.name,
            blocked=bool(blocked) if blocked is not None else False,
            pending=pending,
            groupId=defaultFriendGroupId,
            groupName="",
        )
        char.friends.append(entry)
    else:
        entry.accountId = target.accountId
        entry.name = target.name
        entry.pending = pending
        if blocked is not None:
            entry.blocked = bool(blocked)
    return entry


def RemoveFriendEntry(char: Character, friendCharId: int) -> bool:
    before = len(char.friends)
    char.friends = [entry for entry in char.friends if entry.charId != friendCharId]
    return len(char.friends) < before


def HasBlocked(owner: Optional[Character], targetCharId: int) -> bool:
    if owner is None:
        return False
    entry = FindFriendEntry(owner, targetCharId)
    return bool(entry and entry.blocked)


@dataclass
class MsgSession:
    sessionId: int
    members: dict[int, MessengerAgentSession] = field(default_factory=dict)

    def MemberLists(self) -> tuple[list[int], list[str]]:
        ids: list[int] = []
        names: list[str] = []
        for charId, session in self.members.items():
            ids.append(charId)
            names.append(session.charName)
        return ids, names


class MessengerHub:
    def __init__(self):
        self.sessions: set[MessengerAgentSession] = set()
        self.sessionsByCharId: dict[int, MessengerAgentSession] = {}
        self.sessionsByName: dict[str, MessengerAgentSession] = {}
        self.msgSessionsById: dict[int, MsgSession] = {}
        self.nextMsgSessionId = 1

    def Reset(self) -> None:
        self.sessions.clear()
        self.sessionsByCharId.clear()
        self.sessionsByName.clear()
        self.msgSessionsById.clear()
        self.nextMsgSessionId = 1

    def RegisterSession(self, session: MessengerAgentSession) -> None:
        self.DetachIdentity(session)
        self.sessions.add(session)
        if session.charId > 0:
            self.sessionsByCharId[session.charId] = session
            session.registeredCharId = session.charId
        nameKey = session.charName.strip().lower()
        if nameKey:
            self.sessionsByName[nameKey] = session
            session.registeredNameKey = nameKey

    def DetachIdentity(self, session: MessengerAgentSession) -> None:
        if session.registeredCharId and self.sessionsByCharId.get(session.registeredCharId) is session:
            del self.sessionsByCharId[session.registeredCharId]
        session.registeredCharId = 0
        if session.registeredNameKey and self.sessionsByName.get(session.registeredNameKey) is session:
            del self.sessionsByName[session.registeredNameKey]
        session.registeredNameKey = ""

    def UnregisterSession(self, session: MessengerAgentSession) -> None:
        for sessionId in list(self.msgSessionsById):
            msgSession = self.msgSessionsById.get(sessionId)
            if msgSession and msgSession.members.get(session.charId) is session:
                self.LeaveMsgSession(sessionId, session, sendCloseReply=False)
        self.DetachIdentity(session)
        self.sessions.discard(session)

    def FindByCharId(self, charId: int) -> Optional[MessengerAgentSession]:
        session = self.sessionsByCharId.get(charId)
        if session is not None and not session.writer.is_closing():
            return session
        return None

    def FindByName(self, charName: str) -> Optional[MessengerAgentSession]:
        nameKey = charName.strip().lower()
        if not nameKey:
            return None
        session = self.sessionsByName.get(nameKey)
        if session is not None and not session.writer.is_closing():
            return session
        return None

    def ResolveChannelName(self, charId: int) -> str:
        chatSession = chatHub.FindByCharId(charId)
        channelId = chatSession.channelId if (chatSession and chatSession.channelId > 0) else defaultChatChannelId
        return f"채널 {channelId}"

    def MakeFriendTuple(self, entry: FriendEntry) -> tuple[int, int, str, str, int, int, int, str]:
        liveChar = db.GetCharacter(entry.charId)
        accountId = liveChar.accountId if liveChar else entry.accountId
        charName = liveChar.name if liveChar else entry.name
        liveSession = self.FindByCharId(entry.charId)
        isOnline = liveSession is not None and liveSession.presenceState == presenceOnline and not entry.pending
        state = presenceOnline if isOnline else presenceOffline
        channelName = self.ResolveChannelName(entry.charId) if isOnline else ""
        if entry.blocked:
            relationFlag = relationBlocked
        elif entry.pending:
            relationFlag = relationPending
        else:
            relationFlag = relationNormal
        return (
            accountId,
            entry.charId,
            charName,
            channelName,
            state,
            relationFlag,
            entry.groupId or defaultFriendGroupId,
            entry.groupName,
        )

    def NotifyFriendsState(self, charId: int, presenceState: int) -> None:
        if charId <= 0:
            return
        channelName = self.ResolveChannelName(charId) if presenceState == presenceOnline else ""
        pkt = BuildPcFriendState(charId, presenceState, channelName)
        for peerSession in list(self.sessions):
            if peerSession.charId == charId or peerSession.writer.is_closing():
                continue
            peerChar = peerSession.ResolveCharacter()
            if not peerChar:
                continue
            entry = FindFriendEntry(peerChar, charId)
            if entry is not None and not entry.pending:
                peerSession.Send(pkt)

    def CreateMsgSession(self, initialMembers: list[MessengerAgentSession]) -> MsgSession:
        sessionId = self.nextMsgSessionId
        self.nextMsgSessionId += 1
        msgSession = MsgSession(sessionId=sessionId)
        for member in initialMembers:
            msgSession.members[member.charId] = member
        self.msgSessionsById[sessionId] = msgSession
        return msgSession

    def LeaveMsgSession(
        self,
        sessionId: int,
        session: MessengerAgentSession,
        *,
        sendCloseReply: bool = True,
    ) -> None:
        msgSession = self.msgSessionsById.get(sessionId)
        if sendCloseReply:
            session.Send(BuildPrCloseMsgSession(sessionId))
        if msgSession is None:
            return
        if msgSession.members.get(session.charId) is not session:
            return
        del msgSession.members[session.charId]
        if not msgSession.members:
            self.msgSessionsById.pop(sessionId, None)
            return
        leavePkt = BuildPcUserLeaveMsgSession(sessionId, session.charId, session.charName)
        for member in list(msgSession.members.values()):
            if not member.writer.is_closing():
                member.Send(leavePkt)


messengerHub = MessengerHub()


class MessengerAgentSession:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.buffer = PacketBuffer()
        self.char: Optional[Character] = None
        self.charId = 0
        self.accountId = 0
        self.charName = ""
        self.registeredCharId = 0
        self.registeredNameKey = ""
        self.presenceState = presenceOnline
        self.fieldId = 0
        self.inField = False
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
            logger.exception("MessengerAgent session error (%s): %s", self.peer, err)
        finally:
            self.inField = False
            self.fieldId = 0
            leavingCharId = self.charId
            wasOnline = self.presenceState == presenceOnline
            messengerHub.UnregisterSession(self)
            if leavingCharId > 0 and wasOnline and messengerHub.FindByCharId(leavingCharId) is None:
                messengerHub.NotifyFriendsState(leavingCharId, presenceOffline)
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
        elif packetType == Packet.PqMyStateChange:
            self.OnMyStateChange(payload)
        elif packetType == Packet.PqAddFriend:
            self.OnAddFriend(payload)
        elif packetType == Packet.PrAdmitAddFriend:
            self.OnAdmitAddFriend(payload)
        elif packetType == Packet.PqDelFriend:
            self.OnDelFriend(payload)
        elif packetType == Packet.PqBlockFriend:
            self.OnBlockFriend(payload)
        elif packetType == Packet.PqOpenMsgSession:
            self.OnOpenMsgSession(payload)
        elif packetType == Packet.PqCloseMsgSession:
            self.OnCloseMsgSession(payload)
        elif packetType == Packet.PqInviteToMsgSession:
            self.OnInviteToMsgSession(payload)
        elif packetType == Packet.PqChatMsgSession:
            self.OnChatMsgSession(payload)
        elif packetType == Packet.PcChatMsgGlobal:
            self.OnChatMsgGlobal(payload)
        elif packetType == Packet.PqUserChannelName:
            self.OnUserChannelName(payload)
        elif packetType == Packet.PqUserKick:
            self.OnUserKick(payload)
        elif packetType == Packet.PqTimeSync:
            clientTime = ReadTimeSyncClientTime(payload)
            self.Send(BuildPrTimeSync(clientTime, GetServerTickMs()))
        elif packetType == Packet.PqKeepAlive:
            pass
        else:
            logger.debug("Unhandled messenger packet class=0x%08X name=%s len=%d", packetType, name, len(payload))

    def SendInitialFriendSync(self, char: Optional[Character]) -> None:
        self.Send(BuildPcFriendFirst())
        if char is None:
            self.Send(BuildPcFriendList([]))
            return
        friendTuples = [messengerHub.MakeFriendTuple(entry) for entry in char.friends]
        self.Send(BuildPcFriendList(friendTuples))
        staleRequesterIds: list[int] = []
        for requesterId in list(char.pendingFriendRequests):
            requesterChar = db.GetCharacter(requesterId)
            if requesterChar:
                self.Send(BuildPqAdmitAddFriend(requesterChar.charId, requesterChar.name))
            else:
                staleRequesterIds.append(requesterId)
        if staleRequesterIds:
            staleSet = set(staleRequesterIds)
            char.pendingFriendRequests = [reqId for reqId in char.pendingFriendRequests if reqId not in staleSet]
            db.Save()

    def OnLoginAgent(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        r.ReadU32()
        selectedCharId = r.ReadU32()
        char = self.ResolveCharacter(selectedCharId)
        self.SyncIdentityFromChar(char, selectedCharId)
        self.presenceState = presenceOnline
        messengerHub.RegisterSession(self)
        self.Send(BuildPrLoginMessengerAgent(True, GetMessengerAgentId()))
        self.SendInitialFriendSync(char)
        if self.charId > 0:
            messengerHub.NotifyFriendsState(self.charId, presenceOnline)

    def OnEnterField(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        fieldId = r.ReadU32()
        self.fieldId = fieldId
        self.inField = True
        self.Send(BuildPrEnterField(True, 0, 1))

    def OnMyStateChange(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        requestedState = presenceOnline if r.ReadU8() == presenceOnline else presenceOffline
        self.presenceState = requestedState
        self.Send(BuildPrMyStateChange(requestedState))
        if self.charId > 0:
            messengerHub.NotifyFriendsState(self.charId, requestedState)

    def OnAddFriend(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        targetName = r.ReadUtf16String(64).strip()
        char = self.ResolveCharacter()
        if not char or not targetName:
            self.Send(BuildPrAddFriend(addFriendFail))
            return

        targetChar = db.GetCharacterByName(targetName)
        if targetChar is None:
            self.Send(BuildPrAddFriend(addFriendNotFound))
            return
        if targetChar.charId == char.charId:
            self.Send(BuildPrAddFriend(addFriendSelf))
            return

        existing = FindFriendEntry(char, targetChar.charId)
        if existing is not None and not existing.pending:
            self.Send(BuildPrAddFriend(addFriendFail, messengerHub.MakeFriendTuple(existing)))
            return

        if targetChar.charId in char.pendingFriendRequests:
            char.pendingFriendRequests = [reqId for reqId in char.pendingFriendRequests if reqId != targetChar.charId]
            selfEntry = UpsertFriendEntry(char, targetChar, pending=False)
            targetEntry = UpsertFriendEntry(targetChar, char, pending=False)
            db.Save()
            self.Send(BuildPrAddFriend(addFriendOk, messengerHub.MakeFriendTuple(selfEntry)))
            targetSession = messengerHub.FindByCharId(targetChar.charId)
            if targetSession is not None:
                targetSession.Send(BuildPrAddFriend(addFriendOk, messengerHub.MakeFriendTuple(targetEntry)))
            return

        pendingEntry = UpsertFriendEntry(char, targetChar, pending=True)
        if char.charId not in targetChar.pendingFriendRequests:
            targetChar.pendingFriendRequests.append(char.charId)
        db.Save()
        self.Send(BuildPrAddFriend(addFriendRequested, messengerHub.MakeFriendTuple(pendingEntry)))

        targetSession = messengerHub.FindByCharId(targetChar.charId)
        if targetSession is not None:
            targetSession.Send(BuildPqAdmitAddFriend(char.charId, char.name))

    def OnAdmitAddFriend(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        admit = r.ReadU8()
        requesterCharId = r.ReadU32()
        requesterName = r.ReadUtf16String(64).strip()
        char = self.ResolveCharacter()
        if not char:
            return

        requesterChar = db.GetCharacter(requesterCharId) if requesterCharId else None
        if requesterChar is None and requesterName:
            requesterChar = db.GetCharacterByName(requesterName)
        if requesterChar is None:
            char.pendingFriendRequests = [reqId for reqId in char.pendingFriendRequests if reqId != requesterCharId]
            db.Save()
            return

        char.pendingFriendRequests = [
            reqId for reqId in char.pendingFriendRequests if reqId != requesterChar.charId
        ]
        requesterSession = messengerHub.FindByCharId(requesterChar.charId)

        if admit == 1:
            selfEntry = UpsertFriendEntry(char, requesterChar, pending=False)
            reqEntry = UpsertFriendEntry(requesterChar, char, pending=False)
            db.Save()
            self.Send(BuildPrAddFriend(addFriendOk, messengerHub.MakeFriendTuple(selfEntry)))
            if requesterSession is not None:
                requesterSession.Send(BuildPrAddFriend(addFriendOk, messengerHub.MakeFriendTuple(reqEntry)))
                if self.presenceState == presenceOnline:
                    requesterSession.Send(
                        BuildPcFriendState(char.charId, presenceOnline, messengerHub.ResolveChannelName(char.charId))
                    )
        else:
            RemoveFriendEntry(requesterChar, char.charId)
            db.Save()
            if requesterSession is not None:
                requesterSession.Send(BuildPrDelFriend(0, char.charId, defaultFriendGroupId))

    def OnDelFriend(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        friendCharId = r.ReadU32()
        groupId = r.ReadU32() or defaultFriendGroupId
        char = self.ResolveCharacter()
        if not char:
            self.Send(BuildPrDelFriend(1, friendCharId, groupId))
            return
        removed = RemoveFriendEntry(char, friendCharId)
        if removed:
            targetChar = db.GetCharacter(friendCharId)
            if targetChar and char.charId in targetChar.pendingFriendRequests:
                targetChar.pendingFriendRequests = [
                    reqId for reqId in targetChar.pendingFriendRequests if reqId != char.charId
                ]
            db.Save()
        self.Send(BuildPrDelFriend(0 if removed else 1, friendCharId, groupId))

    def OnBlockFriend(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        friendCharId = r.ReadU32()
        r.ReadU32()
        isBlock = bool(r.ReadU8())
        char = self.ResolveCharacter()
        if not char:
            self.Send(BuildPrBlockFriend(1, friendCharId, isBlock))
            return
        entry = FindFriendEntry(char, friendCharId)
        if entry is None:
            self.Send(BuildPrBlockFriend(1, friendCharId, isBlock))
            return
        entry.blocked = isBlock
        db.Save()
        self.Send(BuildPrBlockFriend(0, friendCharId, isBlock))

    def OnOpenMsgSession(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        targetCharId = r.ReadU32()
        targetName = r.ReadUtf16String(64).strip()
        if self.presenceState != presenceOnline:
            self.Send(BuildPrOpenMsgSession(1, 0))
            return

        targetSession = messengerHub.FindByCharId(targetCharId) if targetCharId else None
        if targetSession is None and targetName:
            targetSession = messengerHub.FindByName(targetName)
        if targetSession is None or targetSession.presenceState != presenceOnline or targetSession is self:
            self.Send(BuildPrOpenMsgSession(1, 0))
            return
        if HasBlocked(targetSession.ResolveCharacter(), self.charId):
            self.Send(BuildPrOpenMsgSession(1, 0))
            return

        msgSession = messengerHub.CreateMsgSession([self, targetSession])
        memberIds, memberNames = msgSession.MemberLists()
        openPkt = BuildPcOpenMsgSession(msgSession.sessionId, memberIds, memberNames)
        self.Send(BuildPrOpenMsgSession(0, msgSession.sessionId))
        self.Send(openPkt)
        targetSession.Send(openPkt)

    def OnCloseMsgSession(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        sessionId = r.ReadU32()
        messengerHub.LeaveMsgSession(sessionId, self, sendCloseReply=True)

    def OnInviteToMsgSession(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        sessionId = r.ReadU32()
        targetName = r.ReadUtf16String(64).strip()

        msgSession = messengerHub.msgSessionsById.get(sessionId)
        if msgSession is None or msgSession.members.get(self.charId) is not self:
            self.Send(BuildPrInviteToMsgSession(inviteInvalidRoom, sessionId, 0, targetName))
            return

        targetChar = db.GetCharacterByName(targetName)
        if targetChar is None:
            self.Send(BuildPrInviteToMsgSession(inviteNotFound, sessionId, 0, targetName))
            return

        targetSession = messengerHub.FindByCharId(targetChar.charId)
        if targetSession is None or targetSession.presenceState != presenceOnline:
            self.Send(BuildPrInviteToMsgSession(inviteOffline, sessionId, targetChar.charId, targetChar.name))
            return

        if targetSession.charId in msgSession.members or HasBlocked(targetChar, self.charId):
            self.Send(BuildPrInviteToMsgSession(inviteFail, sessionId, targetChar.charId, targetChar.name))
            return

        existingMembers = list(msgSession.members.values())
        msgSession.members[targetSession.charId] = targetSession
        self.Send(BuildPrInviteToMsgSession(inviteOk, sessionId, targetSession.charId, targetSession.charName))

        enterPkt = BuildPcUserEnterMsgSession(sessionId, targetSession.charId, targetSession.charName)
        for member in existingMembers:
            if not member.writer.is_closing():
                member.Send(enterPkt)

        memberIds, memberNames = msgSession.MemberLists()
        targetSession.Send(BuildPcOpenMsgSession(sessionId, memberIds, memberNames))

    def OnChatMsgSession(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        sessionId = r.ReadU32()
        message = r.ReadUtf16String(512)
        if not message:
            return

        msgSession = messengerHub.msgSessionsById.get(sessionId)
        if msgSession is None or msgSession.members.get(self.charId) is not self:
            self.Send(BuildPrChatMsgSession(1, sessionId, self.charName, message))
            return

        chatPkt = BuildPcChatMsgSession(sessionId, self.charName, message)
        for member in list(msgSession.members.values()):
            if not member.writer.is_closing():
                member.Send(chatPkt)

    def OnChatMsgGlobal(self, payload: bytes) -> None:
        parsed = ParsePcChatMsg(payload)
        if parsed is None:
            return
        msgType, senderName, targetName, message = parsed
        if not message:
            return
        resolvedSender = senderName.strip() or self.charName
        senderChatSession = chatHub.FindByCharId(self.charId) if self.charId else None
        if senderChatSession is None and resolvedSender:
            senderChatSession = chatHub.FindByName(resolvedSender)
        chatHub.BroadcastAll(
            BuildPcChatMsg(msgType, resolvedSender, targetName, message),
            excludeSession=senderChatSession,
        )

    def OnUserChannelName(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        targetName = r.ReadUtf16String(64).strip()
        targetSession = messengerHub.FindByName(targetName)
        if targetSession is not None:
            channelName = messengerHub.ResolveChannelName(targetSession.charId)
            self.Send(BuildPrUserChannelName(0, targetSession.charName, channelName))
            return
        chatSession = chatHub.FindByName(targetName)
        if chatSession is not None:
            channelId = chatSession.channelId or 1
            self.Send(BuildPrUserChannelName(0, chatSession.charName or targetName, f"채널 {channelId}"))
            return
        self.Send(BuildPrUserChannelName(1, targetName, ""))

    def OnUserKick(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        targetName = r.ReadUtf16String(64).strip()
        targetMessenger = messengerHub.FindByName(targetName)
        targetChat = chatHub.FindByName(targetName)
        if targetMessenger is None and targetChat is None:
            self.Send(BuildPrUserKick(1, targetName))
            return
        resolvedName = (
            targetMessenger.charName if targetMessenger else (targetChat.charName if targetChat else targetName)
        )
        if targetMessenger is not None and not targetMessenger.writer.is_closing():
            targetMessenger.writer.close()
        if targetChat is not None and not targetChat.writer.is_closing():
            targetChat.writer.close()
        self.Send(BuildPrUserKick(0, resolvedName))


async def StartMessengerAgent(host: str = "0.0.0.0", port: int = 2184):
    server = await asyncio.start_server(
        lambda reader, writer: MessengerAgentSession(reader, writer).Run(),
        host,
        port,
    )
    logger.info("MessengerAgent listening on %s:%d", host, port)
    return server
