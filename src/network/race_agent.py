from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
import time
from typing import Optional

from src.game.bonus_system import ApplyRainBonus, GrantExpWithBonuses
from src.game.database import AddCharacterMoney, Character, GetCarTrunkOwnerId, GetSelectedCar, db, maxMoney
from src.network.chat_agent import BuildPcChatMsg, NotifyRelaxBonus, ParsePcChatMsg
from src.packets.packet_registry import GetPacketName, Packet
from src.packets.protocol import (
    BuildPacket,
    BuildPrEnterField,
    BuildPrFirstPacket,
    BuildPrLoginAgent,
    BuildPrTimeSync,
    GetServerTickMs,
    IpToWireU32,
    PacketBuffer,
    PacketReader,
    PacketWriter,
    ReadTimeSyncClientTime,
)


logger = logging.getLogger("RaceAgent")

raceAgentId = (int(time.time()) & 0x7FFFFFFF) or 1

raceMaxSlots = 8
raceStartCountDownMs = 3500
raceFinishCountDownMs = 10000
raceRoomsPerPage = 10

raceChannels: tuple[tuple[str, int, int], ...] = (
    ("초보 채널", 1, 50),
    ("중수 채널", 30, 120),
    ("고수 채널", 100, 0xFFFF),
    ("자유 채널", 1, 0xFFFF),
)

raceTrackRewardRatio: dict[int, float] = {
    1: 1.2274,
    2: 1.1484,
    3: 1.2591,
    4: 1.2524,
    5: 1.2247,
    6: 1.2657,
    7: 0.7500,
    8: 1.2099,
    9: 1.3196,
    10: 1.4300,
    11: 1.3040,
    12: 1.2500,
    14: 1.2500,
    15: 1.2500,
    16: 1.1500,
    17: 1.0000,
}

raceDefaultTrackId = 1

raceTeamRankPoints: tuple[int, ...] = (10, 8, 6, 5, 4, 3, 2, 1)

raceAgentAllowedPackets: tuple[int, ...] = (
    Packet.PqEnterField,
    Packet.PqLeaveField,
    Packet.PqEnterRace,
    Packet.PqGetRaceList,
    Packet.PqMakeRace,
    Packet.PqJoinRace,
    Packet.PqQuickJoinRace,
    Packet.PqLeaveRace,
    Packet.PqUpdateReady,
    Packet.PqUpdateMyTeam,
    Packet.PqUpdateRaceTrack,
    Packet.PqRaceChangeSlot,
    Packet.PqRaceKick,
    Packet.PqRaceStart,
    Packet.PqRaceLoadingDone,
    Packet.PqRaceCheckPoint,
    Packet.PqRaceGoalIn,
)


def GetRaceAgentId() -> int:
    return raceAgentId


def BuildPrLoginRaceAgent(success: bool = True, agentKey: Optional[int] = None) -> bytes:
    return BuildPrLoginAgent(
        success,
        GetRaceAgentId() if agentKey is None else agentKey,
        raceAgentAllowedPackets,
    )


@dataclass(slots=True)
class RaceMember:
    slotIdx: int
    charId: int
    charName: str
    charLevel: int
    carId: int
    carName: str
    carLevel: int
    state: int
    peerId: int
    ipWire: int
    port: int
    session: Optional[RaceAgentSession] = None
    loadingDone: bool = False
    checkpointIdx: int = 0
    checkpointTimeMs: int = 0
    finishTimeMs: Optional[int] = None
    finishOrder: int = 0


@dataclass(slots=True)
class RaceRoom:
    roomId: int
    channelIdx: int
    raceMode: int
    title: str
    password: str
    trackId: int
    hostCharId: int
    isRacing: bool = False
    members: dict[int, RaceMember] = field(default_factory=dict)
    closedSlots: set[int] = field(default_factory=set)
    startTickMs: int = 0
    finishSequence: int = 0
    checkpointFirstMs: dict[int, int] = field(default_factory=dict)
    finishTimerTask: Optional[asyncio.Task] = None

    def OpenSlotCount(self) -> int:
        return max(1, raceMaxSlots - len(self.closedSlots))

    def ActiveMemberCount(self) -> int:
        return len(self.members)

    def IsFull(self) -> bool:
        return self.ActiveMemberCount() >= self.OpenSlotCount()

    def FindFreeSlot(self, preferredTeam: Optional[int] = None) -> Optional[int]:
        occupied = {member.slotIdx for member in self.members.values()} | self.closedSlots
        for slotIdx in range(raceMaxSlots):
            if slotIdx in occupied:
                continue
            if preferredTeam is not None and self.raceMode == 2 and (slotIdx % 2) != preferredTeam:
                continue
            return slotIdx
        return None


@dataclass(slots=True)
class RaceResultEntry:
    rank: int
    team: int
    charId: int
    charName: str
    carLevel: int
    finishTimeMs: int
    teamPoints: int
    baseRp: int
    bonusRp: int
    rainReward: int
    bonusFlags: int = 0


def WriteRaceMember(w: PacketWriter, member: RaceMember) -> None:
    w.WriteU8(member.slotIdx & 0xFF)
    w.WriteU8(member.state & 0xFF)
    if member.state == 3:
        return
    w.WriteU32(member.charId & 0xFFFFFFFF)
    w.WriteUtf16String(member.charName)
    w.WriteU16(member.charLevel & 0xFFFF)
    w.WriteUtf16String(member.carName)
    w.WriteU16(member.carLevel & 0xFFFF)
    w.WriteU32(member.peerId & 0xFFFFFFFF)
    w.WriteU32(member.ipWire & 0xFFFFFFFF)
    w.WriteU32(member.ipWire & 0xFFFFFFFF)
    w.WriteU16(member.port & 0xFFFF)
    w.WriteU16(member.port & 0xFFFF)


def WriteClosedRaceSlot(w: PacketWriter, slotIdx: int) -> None:
    w.WriteU8(slotIdx & 0xFF)
    w.WriteU8(3)


def WriteRaceRoomInfo(w: PacketWriter, room: RaceRoom) -> None:
    w.WriteU8(room.raceMode & 0xFF)
    w.WriteU8(1 if room.password else 0)
    w.WriteUtf16String(room.title)
    w.WriteU32(room.trackId & 0xFFFFFFFF)
    w.WriteU32(room.hostCharId & 0xFFFFFFFF)
    w.WriteU8(0 if room.isRacing else 1)


def BuildPrEnterRace() -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(raceChannels))
    for name, minLevel, maxLevel in raceChannels:
        w.WriteUtf16String(name)
        w.WriteU16(minLevel & 0xFFFF)
        w.WriteU16(maxLevel & 0xFFFF)
    return BuildPacket(Packet.PrEnterRace, w.ToBytes())


def BuildPrGetRaceList(rooms: list[RaceRoom]) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(rooms))
    for room in rooms:
        w.WriteU32(room.roomId & 0xFFFFFFFF)
        w.WriteU8(room.raceMode & 0xFF)
        w.WriteU8(1 if room.password else 0)
        w.WriteUtf16String(room.title)
        w.WriteU8(room.ActiveMemberCount() & 0xFF)
        w.WriteU8(room.OpenSlotCount() & 0xFF)
        w.WriteU8(0 if room.isRacing else 1)
    return BuildPacket(Packet.PrGetRaceList, w.ToBytes())


def BuildPrMakeRace(status: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    return BuildPacket(Packet.PrMakeRace, w.ToBytes())


def BuildPrJoinRace(roomId: int, status: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(roomId & 0xFFFFFFFF)
    w.WriteU8(status & 0xFF)
    return BuildPacket(Packet.PrJoinRace, w.ToBytes())


def BuildPrLeaveRace(status: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    return BuildPacket(Packet.PrLeaveRace, w.ToBytes())


def BuildPcInitRace(room: RaceRoom) -> bytes:
    orderedMembers = sorted(room.members.values(), key=lambda entry: entry.slotIdx)
    closedSlots = sorted(room.closedSlots)
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(room.roomId & 0xFFFFFFFF)
    w.WriteU32(len(orderedMembers) + len(closedSlots))
    for member in orderedMembers:
        WriteRaceMember(w, member)
    for slotIdx in closedSlots:
        WriteClosedRaceSlot(w, slotIdx)
    WriteRaceRoomInfo(w, room)
    return BuildPacket(Packet.PcInitRace, w.ToBytes())


def BuildPcTermRace(roomId: int, reason: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(roomId & 0xFFFFFFFF)
    w.WriteU8(reason & 0xFF)
    return BuildPacket(Packet.PcTermRace, w.ToBytes())


def BuildPcAddRaceMember(member: RaceMember) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    WriteRaceMember(w, member)
    return BuildPacket(Packet.PcAddRaceMember, w.ToBytes())


def BuildPcUpdateRaceMember(slotIdx: int, charId: int, state: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(slotIdx & 0xFF)
    w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteU8(state & 0xFF)
    return BuildPacket(Packet.PcUpdateRaceMember, w.ToBytes())


def BuildPcDelRaceMember(charId: int, hostCharId: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteU32(hostCharId & 0xFFFFFFFF)
    return BuildPacket(Packet.PcDelRaceMember, w.ToBytes())


def BuildPcRaceChangeSlot(slotIdx: int, isClosed: bool) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(slotIdx & 0xFF)
    w.WriteU8(1 if isClosed else 0)
    return BuildPacket(Packet.PcRaceChangeSlot, w.ToBytes())


def BuildPcRefreshRaceInfo(room: RaceRoom) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(room.roomId & 0xFFFFFFFF)
    WriteRaceRoomInfo(w, room)
    return BuildPacket(Packet.PcRefreshRaceInfo, w.ToBytes())


def BuildPrRaceStart(status: int, trackId: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteU32(trackId & 0xFFFFFFFF)
    return BuildPacket(Packet.PrRaceStart, w.ToBytes())


def BuildPrRaceLoadingDone(charId: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(charId & 0xFFFFFFFF)
    return BuildPacket(Packet.PrRaceLoadingDone, w.ToBytes())


def BuildPcRaceStartCountDown(serverStartTickMs: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(serverStartTickMs & 0xFFFFFFFF)
    return BuildPacket(Packet.PcRaceStartCountDown, w.ToBytes())


def BuildPrRaceCheckPoint(elapsedMs: int, diffFromLeaderMs: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(max(0, int(elapsedMs)) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(diffFromLeaderMs)) & 0xFFFFFFFF)
    return BuildPacket(Packet.PrRaceCheckPoint, w.ToBytes())


def BuildPcRaceUpdateTP(rankedCharIds: list[int], checkPointIdx: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(rankedCharIds))
    for charId in rankedCharIds:
        w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteU32(checkPointIdx & 0xFFFFFFFF)
    return BuildPacket(Packet.PcRaceUpdateTP, w.ToBytes())


def BuildPrRaceGoalIn(charId: int, elapsedMs: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(charId & 0xFFFFFFFF)
    w.WriteU32(elapsedMs & 0xFFFFFFFF)
    return BuildPacket(Packet.PrRaceGoalIn, w.ToBytes())


def BuildPcRaceFinishCountDown(serverFinishTickMs: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(serverFinishTickMs & 0xFFFFFFFF)
    return BuildPacket(Packet.PcRaceFinishCountDown, w.ToBytes())


def BuildPcRaceResult(teamScores: list[int], entries: list[RaceResultEntry]) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    scores = teamScores if len(teamScores) >= 2 else [0, 0]
    w.WriteU32(len(scores))
    for score in scores:
        w.WriteU32(max(0, int(score)) & 0xFFFFFFFF)
    w.WriteU32(len(entries))
    for entry in entries:
        w.WriteU16(entry.rank & 0xFFFF)
        w.WriteU8(entry.team & 0xFF)
        w.WriteU32(entry.charId & 0xFFFFFFFF)
        w.WriteUtf16String(entry.charName)
        w.WriteU16(entry.carLevel & 0xFFFF)
        w.WriteU32(entry.finishTimeMs & 0xFFFFFFFF)
        w.WriteU32(entry.rainReward & 0xFFFFFFFF)
        w.WriteU32(entry.baseRp & 0xFFFFFFFF)
        w.WriteU32(entry.bonusRp & 0xFFFFFFFF)
        w.WriteU32(entry.teamPoints & 0xFFFFFFFF)
        w.WriteU8(entry.bonusFlags & 0xFF)
    return BuildPacket(Packet.PcRaceResult, w.ToBytes())


class RaceRoomHub:
    def __init__(self):
        self.roomsById: dict[int, RaceRoom] = {}
        self.roomByCharId: dict[int, int] = {}
        self.nextRoomId = 1

    def Reset(self) -> None:
        for room in self.roomsById.values():
            self.CancelFinishTimer(room)
        self.roomsById.clear()
        self.roomByCharId.clear()
        self.nextRoomId = 1

    def CancelFinishTimer(self, room: RaceRoom) -> None:
        task = room.finishTimerTask
        room.finishTimerTask = None
        if task and not task.done():
            task.cancel()

    def IsChannelValid(self, channelIdx: int) -> bool:
        return 0 <= channelIdx < len(raceChannels)

    def CanCarEnterChannel(self, channelIdx: int, carLevel: int) -> bool:
        if not self.IsChannelValid(channelIdx):
            return False
        ignoredName, minLevel, maxLevel = raceChannels[channelIdx]
        return minLevel <= carLevel < maxLevel

    def GetRoomForChar(self, charId: int) -> Optional[RaceRoom]:
        roomId = self.roomByCharId.get(charId)
        if roomId is None:
            return None
        room = self.roomsById.get(roomId)
        if room is None or charId not in room.members:
            self.roomByCharId.pop(charId, None)
            return None
        return room

    def IsCharInRace(self, charId: int) -> bool:
        return self.GetRoomForChar(charId) is not None

    def ListRooms(self, channelIdx: int, waitingOnly: bool, page: int) -> list[RaceRoom]:
        filtered = [
            room
            for room in sorted(self.roomsById.values(), key=lambda entry: entry.roomId)
            if room.channelIdx == channelIdx and (not waitingOnly or not room.isRacing)
        ]
        start = max(0, page) * raceRoomsPerPage
        return filtered[start:start + raceRoomsPerPage]

    def Broadcast(
        self,
        room: RaceRoom,
        packet: bytes,
        *,
        excludeCharId: Optional[int] = None,
    ) -> None:
        for charId, member in list(room.members.items()):
            if excludeCharId is not None and charId == excludeCharId:
                continue
            session = member.session
            if session and not session.writer.is_closing():
                session.Send(packet)

    def CreateRoom(
        self,
        session: RaceAgentSession,
        channelIdx: int,
        raceMode: int,
        title: str,
        maxPlayers: int,
        password: str,
    ) -> tuple[int, Optional[RaceRoom]]:
        charId = session.raceCharId
        if charId <= 0:
            return 2, None
        if charId in self.roomByCharId:
            return 3, None
        if not self.IsChannelValid(channelIdx):
            return 4, None
        if not self.CanCarEnterChannel(channelIdx, session.raceCarLevel):
            return 5, None

        clampedMax = max(2, min(raceMaxSlots, int(maxPlayers or raceMaxSlots)))
        normalizedMode = 2 if raceMode == 2 else 1
        resolvedTitle = title.strip() or f"{session.raceCharName}의 방"
        closedSlots = set(range(clampedMax, raceMaxSlots))

        roomId = self.nextRoomId
        self.nextRoomId += 1

        hostMember = RaceMember(
            slotIdx=0,
            charId=charId,
            charName=session.raceCharName,
            charLevel=session.raceCharLevel,
            carId=session.raceCarId,
            carName=session.raceCarName,
            carLevel=session.raceCarLevel,
            state=2,
            peerId=charId,
            ipWire=session.peerIpWire,
            port=session.peerPort,
            session=session,
        )
        room = RaceRoom(
            roomId=roomId,
            channelIdx=channelIdx,
            raceMode=normalizedMode,
            title=resolvedTitle,
            password=password,
            trackId=raceDefaultTrackId,
            hostCharId=charId,
            members={charId: hostMember},
            closedSlots=closedSlots,
        )
        self.roomsById[roomId] = room
        self.roomByCharId[charId] = roomId
        return 0, room

    def JoinRoom(
        self,
        session: RaceAgentSession,
        channelIdx: int,
        roomId: int,
        password: str,
        *,
        skipPasswordCheck: bool = False,
    ) -> tuple[int, Optional[RaceRoom], Optional[RaceMember]]:
        charId = session.raceCharId
        if charId <= 0:
            return 2, None, None
        if charId in self.roomByCharId:
            return 3, None, None
        if not self.IsChannelValid(channelIdx):
            return 4, None, None
        if not self.CanCarEnterChannel(channelIdx, session.raceCarLevel):
            return 5, None, None

        room = self.roomsById.get(roomId)
        if room is None or room.channelIdx != channelIdx:
            return 6, None, None
        if not skipPasswordCheck and room.password and room.password != password:
            return 7, None, None
        if room.isRacing or room.IsFull():
            return 8, None, None

        preferredTeam = None
        if room.raceMode == 2:
            team0Count = sum(1 for member in room.members.values() if (member.slotIdx % 2) == 0)
            team1Count = sum(1 for member in room.members.values() if (member.slotIdx % 2) == 1)
            preferredTeam = 0 if team0Count <= team1Count else 1
        slotIdx = room.FindFreeSlot(preferredTeam)
        if slotIdx is None:
            slotIdx = room.FindFreeSlot(None)
        if slotIdx is None:
            return 8, None, None

        newMember = RaceMember(
            slotIdx=slotIdx,
            charId=charId,
            charName=session.raceCharName,
            charLevel=session.raceCharLevel,
            carId=session.raceCarId,
            carName=session.raceCarName,
            carLevel=session.raceCarLevel,
            state=0,
            peerId=charId,
            ipWire=session.peerIpWire,
            port=session.peerPort,
            session=session,
        )
        room.members[charId] = newMember
        self.roomByCharId[charId] = room.roomId
        return 0, room, newMember

    def QuickJoinRoom(
        self,
        session: RaceAgentSession,
        channelIdx: int,
        raceMode: int,
    ) -> tuple[int, Optional[RaceRoom], Optional[RaceMember]]:
        charId = session.raceCharId
        if charId <= 0:
            return 2, None, None
        if charId in self.roomByCharId:
            return 3, None, None
        if not self.IsChannelValid(channelIdx):
            return 4, None, None
        if not self.CanCarEnterChannel(channelIdx, session.raceCarLevel):
            return 5, None, None

        for room in sorted(self.roomsById.values(), key=lambda entry: entry.roomId):
            if room.channelIdx != channelIdx or room.isRacing or room.password or room.IsFull():
                continue
            if raceMode in (1, 2) and room.raceMode != raceMode:
                continue
            return self.JoinRoom(session, channelIdx, room.roomId, "", skipPasswordCheck=True)
        return 9, None, None

    def RemoveMember(
        self,
        charId: int,
        *,
        reason: int = 0,
        sendLeaveReply: bool = False,
        notifyRemoved: bool = True,
    ) -> Optional[RaceRoom]:
        room = self.GetRoomForChar(charId)
        if room is None:
            return None

        removed = room.members.pop(charId, None)
        self.roomByCharId.pop(charId, None)
        if removed is None:
            return None

        if notifyRemoved and removed.session and not removed.session.writer.is_closing():
            if sendLeaveReply:
                removed.session.Send(BuildPrLeaveRace(0))
            removed.session.Send(BuildPcTermRace(room.roomId, reason))

        if not room.members:
            self.CancelFinishTimer(room)
            self.roomsById.pop(room.roomId, None)
            return room

        hostChanged = False
        if room.hostCharId == charId:
            nextHost = min(room.members.values(), key=lambda entry: entry.slotIdx)
            room.hostCharId = nextHost.charId
            nextHost.state = 2
            hostChanged = True

        self.Broadcast(room, BuildPcDelRaceMember(charId, room.hostCharId))
        if hostChanged:
            newHost = room.members[room.hostCharId]
            self.Broadcast(room, BuildPcUpdateRaceMember(newHost.slotIdx, newHost.charId, newHost.state))
            self.Broadcast(room, BuildPcRefreshRaceInfo(room))

        if room.isRacing:
            if all(member.loadingDone for member in room.members.values()) and room.startTickMs == 0:
                self.StartRaceCountDown(room)
            elif all(member.finishTimeMs is not None for member in room.members.values()):
                self.FinalizeRace(room)

        return room

    def StartRaceCountDown(self, room: RaceRoom) -> None:
        startTickMs = (GetServerTickMs() + raceStartCountDownMs) & 0x7FFFFFFF
        room.startTickMs = startTickMs
        self.Broadcast(room, BuildPcRaceStartCountDown(startTickMs))

    def ScheduleFinishTimer(self, room: RaceRoom) -> None:
        self.CancelFinishTimer(room)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def FinishAfterTimeout() -> None:
            try:
                await asyncio.sleep(raceFinishCountDownMs / 1000.0)
                if room.roomId in self.roomsById and room.isRacing:
                    self.FinalizeRace(room)
                    for member in list(room.members.values()):
                        if member.session and not member.session.writer.is_closing():
                            try:
                                await member.session.writer.drain()
                            except (ConnectionResetError, BrokenPipeError):
                                pass
            except asyncio.CancelledError:
                pass

        room.finishTimerTask = loop.create_task(FinishAfterTimeout())

    def ComputeRankedCharIds(self, room: RaceRoom) -> list[int]:
        ordered = sorted(
            room.members.values(),
            key=lambda member: (
                0 if member.finishTimeMs is not None else 1,
                member.finishOrder if member.finishTimeMs is not None else 0,
                -member.checkpointIdx,
                member.checkpointTimeMs,
                member.slotIdx,
            ),
        )
        return [member.charId for member in ordered]

    def FinalizeRace(self, room: RaceRoom) -> None:
        self.CancelFinishTimer(room)
        if not room.isRacing:
            return

        ordered = sorted(
            room.members.values(),
            key=lambda member: (
                0 if member.finishTimeMs is not None else 1,
                member.finishOrder if member.finishTimeMs is not None else 0,
                member.finishTimeMs if member.finishTimeMs is not None else 0xFFFFFFFF,
                -member.checkpointIdx,
                member.slotIdx,
            ),
        )

        rewardRatio = raceTrackRewardRatio.get(room.trackId, 1.2)
        teamScores = [0, 0]
        entries: list[RaceResultEntry] = []
        rankCounter = 0

        for member in ordered:
            finished = member.finishTimeMs is not None
            if finished:
                rankCounter += 1
                rank = rankCounter
                finishMs = max(0, int(member.finishTimeMs))
            else:
                rank = 0xFFFF
                finishMs = 0xFFFFFFFF

            team = ((member.slotIdx % 2) + 1) if room.raceMode == 2 else 0
            teamPoints = 0
            if room.raceMode == 2 and finished and 1 <= rank <= len(raceTeamRankPoints):
                teamPoints = raceTeamRankPoints[rank - 1]
                teamScores[team - 1] += teamPoints

            if finished:
                baseRain = max(500, int((2500 - (rank - 1) * 250) * rewardRatio))
                baseRp = max(10, int((40 - (rank - 1) * 4) * rewardRatio))
                bonusRp = 5 if rank == 1 else 0
                expGain = max(50, int((150 - (rank - 1) * 15) * rewardRatio))
            else:
                baseRain = 200
                baseRp = 5
                bonusRp = 0
                expGain = 20

            rainReward = ApplyRainBonus(baseRain)

            entries.append(
                RaceResultEntry(
                    rank=rank,
                    team=team,
                    charId=member.charId,
                    charName=member.charName,
                    carLevel=member.carLevel,
                    finishTimeMs=finishMs,
                    teamPoints=teamPoints,
                    baseRp=baseRp,
                    bonusRp=bonusRp,
                    rainReward=rainReward,
                    bonusFlags=0,
                )
            )

            char = db.GetCharacter(member.charId)
            if char:
                AddCharacterMoney(char, rainReward)
                char.rp = min(maxMoney, max(0, int(char.rp) + baseRp + bonusRp))
                selectedCar = GetSelectedCar(char)
                ignoredUserExp, ignoredCarExp, usedRelax = GrantExpWithBonuses(
                    char,
                    selectedCar,
                    expGain,
                    expGain,
                    applyBonusTime=True,
                    applyRelax=True,
                )
                if usedRelax:
                    NotifyRelaxBonus(char.charId)

        db.Save()

        room.isRacing = False
        room.startTickMs = 0
        room.finishSequence = 0
        room.checkpointFirstMs.clear()
        for member in room.members.values():
            member.loadingDone = False
            member.checkpointIdx = 0
            member.checkpointTimeMs = 0
            member.finishTimeMs = None
            member.finishOrder = 0
            member.state = 2 if member.charId == room.hostCharId else 0

        self.Broadcast(room, BuildPcRaceResult(teamScores, entries))


raceHub = RaceRoomHub()


class RaceAgentSession:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.buffer = PacketBuffer()
        self.char: Optional[Character] = None
        self.inField = False
        self.initialSyncSent = False
        self.raceCharId = 0
        self.raceCharName = ""
        self.raceCharLevel = 1
        self.raceCarId = 0
        self.raceCarName = ""
        self.raceCarLevel = 1
        peer = writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if peer else "?"
        self.peerIpWire = IpToWireU32(peer[0]) if peer else IpToWireU32("127.0.0.1")
        self.peerPort = int(peer[1]) & 0xFFFF if peer else 2181

    def Send(self, data: bytes) -> None:
        if not self.writer.is_closing():
            self.writer.write(data)

    def ResolveCharacter(self, charId: int = 0) -> Optional[Character]:
        if charId:
            char = db.GetCharacter(charId)
            if char:
                self.char = char
                return char
        char = self.char or db.LatestCharacter()
        if char:
            self.char = char
        return char

    def SyncRaceIdentityFromChar(self, char: Optional[Character]) -> None:
        if not char:
            return
        self.char = char
        self.raceCharId = char.charId
        self.raceCharName = char.name
        self.raceCharLevel = char.level
        car = GetSelectedCar(char)
        if car:
            self.raceCarId = car.carId
            self.raceCarName = car.name
            self.raceCarLevel = car.level

    def LeaveCurrentRaceRoom(self, *, sendLeaveReply: bool = False, notifySelf: bool = True) -> None:
        if self.raceCharId > 0:
            raceHub.RemoveMember(
                self.raceCharId,
                reason=0,
                sendLeaveReply=sendLeaveReply,
                notifyRemoved=notifySelf,
            )

    async def SendLoginAgentReply(self, reason: str, agentKey: Optional[int] = None) -> bool:
        if self.writer.is_closing():
            return False
        if agentKey is None:
            agentKey = GetRaceAgentId()
        response = BuildPrLoginRaceAgent(success=True, agentKey=agentKey)
        self.Send(response)
        await self.writer.drain()
        logger.debug(
            "SENT PrLoginAgent reason=%s len=%d class=0x%08X status=0 agentKey=%d allowedCount=%d to %s",
            reason,
            len(response),
            Packet.PrLoginAgent,
            agentKey,
            len(raceAgentAllowedPackets),
            self.peer,
        )
        return True

    async def SendEnterFieldAccept(self, reason: str, enterKey: int) -> bool:
        if self.writer.is_closing():
            return False
        response = BuildPrEnterField(True, 0, 1)
        self.Send(response)
        await self.writer.drain()
        self.inField = True
        logger.debug(
            "SENT PrEnterField reason=%s len=%d class=0x%08X townIndex=0 townCount=1 fieldId=0x%X to %s",
            reason,
            len(response),
            Packet.PrEnterField,
            enterKey,
            self.peer,
        )
        return True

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
            logger.exception("RaceAgent session error (%s): %s", self.peer, err)
        finally:
            self.LeaveCurrentRaceRoom(notifySelf=False)
            db.FlushDirty()
            self.writer.close()

    async def HandlePacket(self, packetType: int, payload: bytes) -> None:
        name = GetPacketName(packetType)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "RECV %s class=0x%08X len=%d head=%s from %s",
                name,
                packetType,
                len(payload),
                payload[:32].hex(" "),
                self.peer,
            )

        if packetType == Packet.PqFirstPacket:
            self.OnFirstPacket()
        elif packetType == Packet.PqLoginAgent:
            await self.OnLoginAgent(payload)
        elif packetType == Packet.PqEnterField:
            await self.OnEnterField(payload)
        elif packetType == Packet.PqLeaveField:
            self.inField = False
            logger.debug("PqLeaveField from %s", self.peer)
        elif packetType == Packet.PqEnterRace:
            self.OnEnterRace(payload)
        elif packetType == Packet.PqGetRaceList:
            self.OnGetRaceList(payload)
        elif packetType == Packet.PqMakeRace:
            self.OnMakeRace(payload)
        elif packetType == Packet.PqJoinRace:
            self.OnJoinRace(payload)
        elif packetType == Packet.PqQuickJoinRace:
            self.OnQuickJoinRace(payload)
        elif packetType == Packet.PqLeaveRace:
            self.OnLeaveRace(payload)
        elif packetType == Packet.PqUpdateReady:
            self.OnUpdateReady(payload)
        elif packetType == Packet.PqUpdateMyTeam:
            self.OnUpdateMyTeam(payload)
        elif packetType == Packet.PqUpdateRaceTrack:
            self.OnUpdateRaceTrack(payload)
        elif packetType == Packet.PqRaceChangeSlot:
            self.OnRaceChangeSlot(payload)
        elif packetType == Packet.PqRaceKick:
            self.OnRaceKick(payload)
        elif packetType == Packet.PqRaceStart:
            self.OnRaceStart(payload)
        elif packetType == Packet.PqRaceLoadingDone:
            self.OnRaceLoadingDone()
        elif packetType == Packet.PqRaceCheckPoint:
            self.OnRaceCheckPoint(payload)
        elif packetType == Packet.PqRaceGoalIn:
            self.OnRaceGoalIn(payload)
        elif packetType == Packet.PcChatMsg:
            self.OnChatMsg(payload)
        elif packetType == Packet.PqTimeSync:
            self.OnTimeSync(payload)
        elif packetType == Packet.PqKeepAlive:
            pass
        else:
            logger.warning(
                "Unhandled agent packet class=0x%08X name=%s len=%d head=%s",
                packetType,
                name,
                len(payload),
                payload[:64].hex(" "),
            )

    def OnFirstPacket(self) -> None:
        response = BuildPrFirstPacket()
        self.Send(response)
        logger.debug("SENT PrFirstPacket len=%d to %s", len(response), self.peer)

    async def OnLoginAgent(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        requestKey = r.ReadU32()
        selectedCharId = r.ReadU32()
        responseAgentId = GetRaceAgentId()
        char = self.ResolveCharacter(selectedCharId)
        if char:
            self.SyncRaceIdentityFromChar(char)
        logger.debug(
            "PqLoginAgent from %s requestKey=%d selectedCharId=%d responseAgentId=%d",
            self.peer,
            requestKey,
            selectedCharId,
            responseAgentId,
        )
        if self.writer.is_closing():
            return
        await self.SendLoginAgentReply("clientPqLoginAgent", responseAgentId)

    async def OnEnterField(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        fieldId = r.ReadU32()
        mapId = (fieldId >> 16) & 0xFFFF
        char = self.ResolveCharacter()
        if char:
            self.SyncRaceIdentityFromChar(char)
        if mapId == 0 and self.raceCharId > 0:
            room = raceHub.GetRoomForChar(self.raceCharId)
            if room is not None and not room.isRacing:
                self.LeaveCurrentRaceRoom(notifySelf=False)
        await self.SendEnterFieldAccept("clientPqEnterField", fieldId or 1)
        if not self.initialSyncSent:
            self.initialSyncSent = True
            self.SendExpUpdate()
            self.SendInventoryUpdate()

    def SendExpUpdate(self) -> None:
        char = self.ResolveCharacter()
        try:
            from src.network.game_server import BuildPcUpdateExp

            response = BuildPcUpdateExp(char)
        except Exception as err:
            logger.exception("Failed to build PcUpdateExp for %s: %s", self.peer, err)
            return
        self.Send(response)

    def SendInventoryUpdate(self) -> None:
        char = self.ResolveCharacter()
        try:
            from src.network.game_server import BuildPcUpdateInventory

            ownerIds = []
            if char:
                ownerIds.append(char.charId)
                if char.selectedCarId and char.selectedCarId not in ownerIds:
                    ownerIds.append(char.selectedCarId)
                trunkOwnerId = GetCarTrunkOwnerId(char.selectedCarId)
                if trunkOwnerId and trunkOwnerId not in ownerIds:
                    ownerIds.append(trunkOwnerId)
            if not ownerIds:
                ownerIds = [0]

            for ownerId in ownerIds:
                self.Send(BuildPcUpdateInventory(char, ownerId))
        except Exception as err:
            logger.exception("Failed to build PcUpdateInventory for %s: %s", self.peer, err)

    def OnEnterRace(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        charId = r.ReadU32()
        carId = r.ReadU32()
        r.ReadU8()
        charName = r.ReadUtf16String()
        charLevel = r.ReadU16()
        carName = r.ReadUtf16String()
        carLevel = r.ReadU16()

        char = self.ResolveCharacter(charId)
        if char:
            self.SyncRaceIdentityFromChar(char)
        if charId:
            self.raceCharId = charId
        if carId:
            self.raceCarId = carId
        if charName:
            self.raceCharName = charName
        if charLevel:
            self.raceCharLevel = charLevel
        if carName:
            self.raceCarName = carName
        if carLevel:
            self.raceCarLevel = carLevel

        self.LeaveCurrentRaceRoom(notifySelf=False)
        self.Send(BuildPrEnterRace())
        logger.info(
            "PqEnterRace charId=%d name=%r carId=%d car=%r carLv=%d -> PrEnterRace (%d channels)",
            self.raceCharId,
            self.raceCharName,
            self.raceCarId,
            self.raceCarName,
            self.raceCarLevel,
            len(raceChannels),
        )

    def OnGetRaceList(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        channelIdx = r.ReadU32()
        waitingOnly = bool(r.ReadU8())
        page = r.ReadU32()
        rooms = raceHub.ListRooms(channelIdx, waitingOnly, page)
        self.Send(BuildPrGetRaceList(rooms))
        logger.debug(
            "PqGetRaceList channel=%d waitingOnly=%s page=%d -> %d rooms",
            channelIdx,
            waitingOnly,
            page,
            len(rooms),
        )

    def OnMakeRace(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        channelIdx = r.ReadU32()
        raceMode = r.ReadU8(1)
        title = r.ReadUtf16String()
        maxPlayers = r.ReadU8(raceMaxSlots)
        hasPassword = bool(r.ReadU8())
        password = r.ReadUtf16String() if hasPassword else ""

        if self.raceCharId <= 0:
            self.SyncRaceIdentityFromChar(self.ResolveCharacter())

        status, room = raceHub.CreateRoom(self, channelIdx, raceMode, title, maxPlayers, password)
        self.Send(BuildPrMakeRace(status))
        if status == 0 and room:
            self.Send(BuildPcInitRace(room))
            logger.info(
                "PqMakeRace roomId=%d channel=%d mode=%d title=%r max=%d host=%d",
                room.roomId,
                room.channelIdx,
                room.raceMode,
                room.title,
                room.OpenSlotCount(),
                room.hostCharId,
            )
        else:
            logger.info("PqMakeRace rejected status=%d channel=%d charId=%d", status, channelIdx, self.raceCharId)

    def OnJoinRace(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        channelIdx = r.ReadU32()
        roomId = r.ReadU32()
        password = r.ReadUtf16String()

        if self.raceCharId <= 0:
            self.SyncRaceIdentityFromChar(self.ResolveCharacter())

        status, room, member = raceHub.JoinRoom(self, channelIdx, roomId, password)
        self.Send(BuildPrJoinRace(roomId, status))
        if status == 0 and room and member:
            self.Send(BuildPcInitRace(room))
            raceHub.Broadcast(room, BuildPcAddRaceMember(member), excludeCharId=member.charId)
            logger.info("PqJoinRace roomId=%d charId=%d slot=%d", room.roomId, member.charId, member.slotIdx)
        else:
            logger.info("PqJoinRace rejected roomId=%d status=%d charId=%d", roomId, status, self.raceCharId)

    def OnQuickJoinRace(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        channelIdx = r.ReadU32()
        raceMode = r.ReadU8()

        if self.raceCharId <= 0:
            self.SyncRaceIdentityFromChar(self.ResolveCharacter())

        status, room, member = raceHub.QuickJoinRoom(self, channelIdx, raceMode)
        self.Send(BuildPrJoinRace(room.roomId if room else 0, status))
        if status == 0 and room and member:
            self.Send(BuildPcInitRace(room))
            raceHub.Broadcast(room, BuildPcAddRaceMember(member), excludeCharId=member.charId)
            logger.info("PqQuickJoinRace roomId=%d charId=%d slot=%d", room.roomId, member.charId, member.slotIdx)

    def OnLeaveRace(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        requestedRoomId = r.ReadU32()
        room = raceHub.GetRoomForChar(self.raceCharId)
        if room is not None:
            self.LeaveCurrentRaceRoom(sendLeaveReply=True, notifySelf=True)
            logger.info("PqLeaveRace roomId=%d charId=%d", room.roomId, self.raceCharId)
        else:
            self.Send(BuildPrLeaveRace(0))
            if requestedRoomId:
                self.Send(BuildPcTermRace(requestedRoomId, 0))

    def OnUpdateReady(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        readyFlag = r.ReadU8()
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or room.isRacing:
            return
        member = room.members.get(self.raceCharId)
        if not member or member.charId == room.hostCharId:
            return
        member.state = 1 if readyFlag else 0
        raceHub.Broadcast(room, BuildPcUpdateRaceMember(member.slotIdx, member.charId, member.state))

    def OnUpdateMyTeam(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        desiredTeam = r.ReadU8()
        teamCount = r.ReadU8(2) or 2
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or room.isRacing or room.raceMode != 2:
            return
        member = room.members.get(self.raceCharId)
        if not member:
            return
        targetParity = desiredTeam % teamCount
        if (member.slotIdx % teamCount) == targetParity:
            return
        newSlot = room.FindFreeSlot(targetParity)
        if newSlot is None:
            return
        member.slotIdx = newSlot
        raceHub.Broadcast(room, BuildPcUpdateRaceMember(member.slotIdx, member.charId, member.state))

    def OnUpdateRaceTrack(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        trackId = r.ReadU32()
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or room.isRacing or room.hostCharId != self.raceCharId:
            return
        if trackId not in raceTrackRewardRatio:
            return
        room.trackId = trackId
        raceHub.Broadcast(room, BuildPcRefreshRaceInfo(room))

    def OnRaceChangeSlot(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        slotIdx = r.ReadU8()
        isClosed = bool(r.ReadU8())
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or room.isRacing or room.hostCharId != self.raceCharId:
            return
        if not (0 <= slotIdx < raceMaxSlots):
            return
        if isClosed:
            if any(member.slotIdx == slotIdx for member in room.members.values()):
                return
            room.closedSlots.add(slotIdx)
        else:
            room.closedSlots.discard(slotIdx)
        raceHub.Broadcast(room, BuildPcRaceChangeSlot(slotIdx, isClosed))

    def OnRaceKick(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        targetCharId = r.ReadU32()
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or room.isRacing or room.hostCharId != self.raceCharId:
            return
        if targetCharId == self.raceCharId or targetCharId not in room.members:
            return
        raceHub.RemoveMember(targetCharId, reason=1, sendLeaveReply=False, notifyRemoved=True)

    def OnRaceStart(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        r.ReadU8()
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or room.isRacing or room.hostCharId != self.raceCharId:
            return

        if len(room.members) > 1:
            if any(member.charId != room.hostCharId and member.state != 1 for member in room.members.values()):
                self.Send(BuildPrRaceStart(2, 0))
                return
            if room.raceMode == 2:
                team0Count = sum(1 for member in room.members.values() if (member.slotIdx % 2) == 0)
                team1Count = sum(1 for member in room.members.values() if (member.slotIdx % 2) == 1)
                if team0Count != team1Count:
                    self.Send(BuildPrRaceStart(3, 0))
                    return

        room.isRacing = True
        room.startTickMs = 0
        room.finishSequence = 0
        room.checkpointFirstMs.clear()
        raceHub.CancelFinishTimer(room)
        for member in room.members.values():
            member.loadingDone = False
            member.checkpointIdx = 0
            member.checkpointTimeMs = 0
            member.finishTimeMs = None
            member.finishOrder = 0

        raceHub.Broadcast(room, BuildPrRaceStart(0, room.trackId))
        logger.info(
            "PqRaceStart roomId=%d trackId=%d racers=%d",
            room.roomId,
            room.trackId,
            len(room.members),
        )

    def OnRaceLoadingDone(self) -> None:
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or not room.isRacing:
            return
        member = room.members.get(self.raceCharId)
        if not member:
            return
        member.loadingDone = True
        raceHub.Broadcast(room, BuildPrRaceLoadingDone(member.charId))
        if all(entry.loadingDone for entry in room.members.values()) and room.startTickMs == 0:
            raceHub.StartRaceCountDown(room)
            logger.info("Race roomId=%d all loaded -> PcRaceStartCountDown tick=%d", room.roomId, room.startTickMs)

    def OnRaceCheckPoint(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        checkPointIdx = r.ReadU32()
        elapsedMs = r.ReadU32()
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or not room.isRacing:
            return
        member = room.members.get(self.raceCharId)
        if not member:
            return
        member.checkpointIdx = checkPointIdx
        member.checkpointTimeMs = elapsedMs
        firstMs = room.checkpointFirstMs.get(checkPointIdx)
        if firstMs is None or elapsedMs < firstMs:
            room.checkpointFirstMs[checkPointIdx] = elapsedMs
            firstMs = elapsedMs
        diffFromLeaderMs = max(0, elapsedMs - firstMs)
        self.Send(BuildPrRaceCheckPoint(elapsedMs, diffFromLeaderMs))
        rankedCharIds = raceHub.ComputeRankedCharIds(room)
        raceHub.Broadcast(room, BuildPcRaceUpdateTP(rankedCharIds, checkPointIdx))

    def OnRaceGoalIn(self, payload: bytes) -> None:
        r = PacketReader(payload)
        r.SkipPacketBase()
        elapsedMs = r.ReadU32()
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room or not room.isRacing:
            return
        member = room.members.get(self.raceCharId)
        if not member or member.finishTimeMs is not None:
            return

        room.finishSequence += 1
        member.finishOrder = room.finishSequence
        member.finishTimeMs = elapsedMs
        raceHub.Broadcast(room, BuildPrRaceGoalIn(member.charId, elapsedMs))
        logger.info("PqRaceGoalIn roomId=%d charId=%d elapsedMs=%d", room.roomId, member.charId, elapsedMs)

        if all(entry.finishTimeMs is not None for entry in room.members.values()):
            raceHub.FinalizeRace(room)
        elif room.finishSequence == 1:
            finishTickMs = (GetServerTickMs() + raceFinishCountDownMs) & 0x7FFFFFFF
            raceHub.Broadcast(room, BuildPcRaceFinishCountDown(finishTickMs))
            raceHub.ScheduleFinishTimer(room)

    def OnChatMsg(self, payload: bytes) -> None:
        parsed = ParsePcChatMsg(payload)
        if parsed is None:
            return
        msgType, senderName, targetName, message = parsed
        if not message:
            return
        room = raceHub.GetRoomForChar(self.raceCharId)
        if not room:
            return
        member = room.members.get(self.raceCharId)
        resolvedSender = senderName.strip() or (member.charName if member else self.raceCharName)
        raceHub.Broadcast(
            room,
            BuildPcChatMsg(msgType, resolvedSender, targetName, message),
            excludeCharId=self.raceCharId,
        )

    def OnTimeSync(self, payload: bytes) -> None:
        clientTime = ReadTimeSyncClientTime(payload)
        self.Send(BuildPrTimeSync(clientTime, GetServerTickMs()))


async def StartRaceAgent(host: str = "0.0.0.0", port: int = 2181):
    server = await asyncio.start_server(
        lambda reader, writer: RaceAgentSession(reader, writer).Run(),
        host,
        port,
    )
    logger.info("RaceAgent listening on %s:%d", host, port)
    return server
