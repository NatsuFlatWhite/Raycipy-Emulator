from __future__ import annotations

import asyncio
import itertools
import logging
import math
import random
import struct
import time
import zlib
from bisect import bisect_right
from dataclasses import dataclass
from operator import itemgetter
from pathlib import Path
from typing import Optional

from src.game.database import Character, db
from src.packets.packet_registry import ComputeClassId, GetPacketName, Packet
from src.packets.protocol import (
    BuildPacket,
    BuildPrEnterField,
    BuildPrFirstPacket,
    BuildPrLoginAgent,
    BuildPrTimeSync,
    GetServerTickMs,
    PacketBaseLen,
    PacketBuffer,
    ReadTimeSyncClientTime,
)


logger = logging.getLogger("TrafficAgent")

trafficAgentId = ((int(time.time()) + 1000) & 0x7FFFFFFF) or 2
trafficCarTypes = tuple(range(1, 19))
trafficObjectTypeAiCar = 3
nullWayId = 0xFFFFFFFF
nullIntersectionId = 0xFFFF

moveModeCruise = 1
moveModeBrake = 2
stateDriving = "driving"
stateBraking = "braking"
stateStopped = "stopped"

gridCellSize = 250.0
invGridCellSize = 1.0 / gridCellSize
worldCarTarget = 4200
worldMinSpacing = 20.0
aoiEnterRadius = 480.0
aoiLeaveRadius = 700.0
recycleSafeRadius = 680.0
maxTrackedCarsPerSession = 84
worldTickIntervalSec = 0.2
gridRebuildIntervalTicks = 2
clockLeadSec = 0.12

safeNoEvictRadius = 160.0
maxLookAheadMeters = 150.0
lookAheadTimeSec = 2.0
movingSpeedThresholdMps = 5.0
farBehindReleaseMeters = 220.0
behindEnterHysteresisMeters = 190.0
evictScoreHysteresis = 40.0
liveMotionMaxAgeSec = 6.0
liveExtrapolateMaxSec = 0.6
deadEndEscapeMinDist = 85.0
deadEndEscapeMaxDist = 180.0
corridorRecycleIntervalTicks = 2
corridorTargetCars = 18
stationaryTargetCars = 26
corridorSpawnMinDist = 340.0
corridorSpawnMaxDist = 640.0
corridorMaxLateral = 30.0
corridorFallbackLateral = 85.0
corridorMaxRecyclePerTick = 5
corridorDonorMinDist = 1400.0
corridorSpawnClearance = 24.0

signalGreenSec = 16.0
signalYellowSec = 2.0
signalAllRedSec = 1.0
signalHalfCycleSec = signalGreenSec + signalYellowSec + signalAllRedSec
signalCycleSec = signalHalfCycleSec * 2.0

queueSpacingMeters = 12.5
launchAccelMps2 = 3.8
comfortDecelMps2 = 2.8
yellowCommitDist = 18.0
laneChangeClearBack = 25.0
laneChangeClearFront = 45.0
laneChangeCooldownSec = 16.0
wayEntryLaneChangeChance = 0.25

gopCarStatusPacketId = ComputeClassId("GopCarStatus")
gopCarStatusStruct = struct.Struct("<QIfff16xfff")
rtwWayStruct = struct.Struct("<IIfffIIIHBH")
rtwPtStruct = struct.Struct("<fff")
moveNormalStruct = struct.Struct("<BQIQHBIfIfIIIIBH")
moveLaneChangeStruct = struct.Struct("<BQIQHBIfIfIIIIfBH")
delObjHeaderStruct = struct.Struct("<BQI")
sortByDistKey = itemgetter(0)


def ParseGopCarStatus(payload: bytes) -> Optional[tuple[int, float, float, float, float, float, float]]:
    if not payload:
        return None
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + gopCarStatusStruct.size:
        return None
    objectId, ignoredTimeMs, x, y, z, vx, vy, vz = gopCarStatusStruct.unpack_from(payload, baseLen)
    if not (
        math.isfinite(x)
        and math.isfinite(y)
        and math.isfinite(z)
        and math.isfinite(vx)
        and math.isfinite(vy)
        and math.isfinite(vz)
    ):
        return None
    if abs(x) < 0.01 and abs(y) < 0.01:
        return None
    if abs(x) >= 500000.0 or abs(y) >= 500000.0 or abs(z) >= 50000.0:
        return None
    if abs(vx) >= 300.0 or abs(vy) >= 300.0 or abs(vz) >= 300.0:
        return None
    return objectId, x, y, z, vx, vy, vz


def ParseGopAiCollide(payload: bytes) -> int:
    if not payload:
        return 0
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 8:
        return 0
    return struct.unpack_from("<Q", payload, baseLen)[0]


def HasContinuingNextWay(way: DriveWay) -> bool:
    if way.nextWayId == nullWayId:
        return False
    nextWay = wayMap.ways.get(way.nextWayId)
    return nextWay is not None and nextWay.length >= 25.0


def IsNearAnyPosition(x: float, y: float, positions: list[tuple[float, float]], radiusSq: float) -> bool:
    for px, py in positions:
        dx = x - px
        dy = y - py
        if dx * dx + dy * dy <= radiusSq:
            return True
    return False


def ScoreCarForSession(
    car: TrafficCar,
    px: float,
    py: float,
    hx: float,
    hy: float,
    isMoving: bool,
) -> float:
    rx = car.curX - px
    ry = car.curY - py
    dist = math.hypot(rx, ry)
    if not isMoving:
        return dist
    along = rx * hx + ry * hy
    lateral = abs(-rx * hy + ry * hx)
    if along >= -30.0:
        return dist + lateral * 3.0
    return dist * 2.4 + 250.0


def GetTrafficAgentId() -> int:
    return trafficAgentId


def GetSignalState(intersectionId: int, signalPhase: int, now: float) -> str:
    if intersectionId == nullIntersectionId:
        return "green"
    phaseTime = (now + intersectionId * 7.3) % signalCycleSec
    localTime = phaseTime if signalPhase == 0 else (phaseTime - signalHalfCycleSec) % signalCycleSec
    if localTime < signalGreenSec:
        return "green"
    if localTime < signalGreenSec + signalYellowSec:
        return "yellow"
    return "red"


def EstimateBrakeDuration(dist: float, curSpeed: float) -> float:
    if dist <= 0.2:
        return 0.5
    rawSec = (2.0 * dist) / max(2.5, curSpeed)
    return max(0.5, min(30.0, rawSec))


@dataclass(frozen=True, slots=True)
class DriveWay:
    wayId: int
    length: float
    speedMps: float
    stopLineDist: float
    stopLimit: float
    nextWayId: int
    adjLeftWayId: int
    adjRightWayId: int
    intersectionId: int
    signalPhase: int
    ptDists: tuple[float, ...]
    points: tuple[tuple[float, float, float], ...]

    def SamplePosition(self, dist: float) -> tuple[float, float]:
        pts = self.points
        dists = self.ptDists
        if dist <= dists[0]:
            return pts[0][1], pts[0][2]
        if dist >= dists[-1]:
            return pts[-1][1], pts[-1][2]
        high = bisect_right(dists, dist)
        low = high - 1
        d0, x0, y0 = pts[low]
        d1, x1, y1 = pts[high]
        span = d1 - d0
        if span <= 1e-4:
            return x0, y0
        t = (dist - d0) / span
        return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t

    def ProjectPoint(self, x: float, y: float) -> tuple[float, float]:
        pts = self.points
        bestDistSq = 1e18
        bestProjDist = pts[0][0]
        for idx in range(len(pts) - 1):
            d0, x0, y0 = pts[idx]
            d1, x1, y1 = pts[idx + 1]
            dx = x1 - x0
            dy = y1 - y0
            segLenSq = dx * dx + dy * dy
            if segLenSq <= 1e-6:
                t = 0.0
            else:
                t = max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / segLenSq))
            rx = x - (x0 + dx * t)
            ry = y - (y0 + dy * t)
            distSq = rx * rx + ry * ry
            if distSq < bestDistSq:
                bestDistSq = distSq
                bestProjDist = d0 + (d1 - d0) * t
        return bestProjDist, math.sqrt(bestDistSq)


class TrafficWayMap:
    def __init__(self, path: Optional[Path] = None):
        self.path = path or (Path(__file__).resolve().parents[1] / "game" / "traffic_ways.bin")
        self.ways: dict[int, DriveWay] = {}
        self.wayList: list[DriveWay] = []
        self.wayCumWeights: list[float] = []
        self.wayGrid: dict[tuple[int, int], list[DriveWay]] = {}
        self.loaded = False

    def Load(self) -> None:
        if self.loaded:
            return
        self.loaded = True
        self.ways.clear()
        self.wayList.clear()
        self.wayCumWeights.clear()
        self.wayGrid.clear()
        if not self.path.exists():
            logger.warning("Traffic way map missing: %s", self.path)
            return
        try:
            raw = zlib.decompress(self.path.read_bytes())
        except Exception as err:
            logger.exception("Failed to decompress %s: %s", self.path, err)
            return

        if len(raw) < 8 or raw[:4] != b"RTW3":
            logger.warning("Unexpected traffic_ways.bin header in %s", self.path)
            return

        count = struct.unpack_from("<I", raw, 4)[0]
        offset = 8
        rawLen = len(raw)
        unpackWay = rtwWayStruct.unpack_from
        unpackPt = rtwPtStruct.unpack_from
        waySize = rtwWayStruct.size
        wayWeights: list[float] = []
        wayGrid: dict[tuple[int, int], list[DriveWay]] = {}
        invCell = invGridCellSize
        floor = math.floor
        for ignoredStep in range(count):
            if offset + waySize > rawLen:
                break
            (
                wayId,
                ignoredRoadId,
                length,
                speedMps,
                stopLineDist,
                nextWayId,
                adjLeftWayId,
                adjRightWayId,
                intersectionId,
                signalPhase,
                ptCount,
            ) = unpackWay(raw, offset)
            offset += waySize
            ptsEnd = offset + ptCount * 12
            if ptsEnd > rawLen:
                break
            pts = tuple(unpackPt(raw, offset + pIdx * 12) for pIdx in range(ptCount))
            offset = ptsEnd
            if not pts:
                continue
            way = DriveWay(
                wayId=wayId,
                length=length,
                speedMps=speedMps,
                stopLineDist=stopLineDist,
                stopLimit=stopLineDist if stopLineDist > 0.0 else length,
                nextWayId=nextWayId,
                adjLeftWayId=adjLeftWayId,
                adjRightWayId=adjRightWayId,
                intersectionId=intersectionId,
                signalPhase=signalPhase,
                ptDists=tuple(p[0] for p in pts),
                points=pts,
            )
            self.ways[wayId] = way
            if length >= 50.0:
                self.wayList.append(way)
                wayWeights.append(length)
                midIdx = len(pts) // 2
                seenCells = {
                    (floor(pts[0][1] * invCell), floor(pts[0][2] * invCell)),
                    (floor(pts[midIdx][1] * invCell), floor(pts[midIdx][2] * invCell)),
                    (floor(pts[-1][1] * invCell), floor(pts[-1][2] * invCell)),
                }
                for cell in seenCells:
                    bucket = wayGrid.get(cell)
                    if bucket is None:
                        wayGrid[cell] = [way]
                    else:
                        bucket.append(way)
        self.wayCumWeights = list(itertools.accumulate(wayWeights))
        self.wayGrid = wayGrid

    def QueryWaysNear(self, x: float, y: float, radius: float) -> list[DriveWay]:
        if not self.wayGrid:
            return []
        cx = math.floor(x * invGridCellSize)
        cy = math.floor(y * invGridCellSize)
        span = max(1, math.ceil(radius * invGridCellSize))
        found: list[DriveWay] = []
        seenIds: set[int] = set()
        wayGrid = self.wayGrid
        for dx in range(-span, span + 1):
            gx = cx + dx
            for dy in range(-span, span + 1):
                bucket = wayGrid.get((gx, cy + dy))
                if bucket is None:
                    continue
                for way in bucket:
                    if way.wayId not in seenIds:
                        seenIds.add(way.wayId)
                        found.append(way)
        return found


wayMap = TrafficWayMap()


@dataclass(slots=True)
class TrafficCar:
    objectId: int
    carType: int
    wayId: int
    way: DriveWay
    startDist: float
    endDist: float
    roadSpeed: float
    startSpeed: float
    moveMode: int
    state: str
    moveStartAt: float
    moveEndAt: float
    segStartTickMs: int
    segEndTickMs: int
    curX: float
    curY: float
    resumeAt: float = 0.0
    laneFromWayId: int = nullWayId
    laneFromWay: Optional[DriveWay] = None
    laneChangeDist: float = 0.0
    laneTurnProjDist: float = 0.0
    laneRejoinDist: float = 0.0
    laneCurveLen: float = 0.0
    laneDistShift: float = 0.0
    laneChangeCooldownUntil: float = 0.0
    collided: bool = False

    def ClearLaneChange(self) -> None:
        self.laneFromWayId = nullWayId
        self.laneFromWay = None
        self.laneChangeDist = 0.0
        self.laneTurnProjDist = 0.0
        self.laneRejoinDist = 0.0
        self.laneCurveLen = 0.0
        self.laneDistShift = 0.0

    def WayDistToPathDist(self, wayDist: float) -> float:
        if self.laneFromWayId == nullWayId:
            return wayDist if wayDist > 0.0 else 0.0
        if wayDist >= self.laneRejoinDist:
            val = wayDist + self.laneDistShift
            return val if val > 0.0 else 0.0
        if wayDist <= self.laneTurnProjDist:
            val = self.laneChangeDist - (self.laneTurnProjDist - wayDist)
            return val if val > 0.0 else 0.0
        span = self.laneRejoinDist - self.laneTurnProjDist
        u = (wayDist - self.laneTurnProjDist) / (span if span > 1.0 else 1.0)
        val = self.laneChangeDist + u * self.laneCurveLen
        return val if val > 0.0 else 0.0

    def CurrentKinematics(self, now: float) -> tuple[float, float]:
        if self.state == stateStopped:
            return self.endDist, 0.0
        span = self.moveEndAt - self.moveStartAt
        if self.moveMode == moveModeBrake:
            totalDist = self.endDist - self.startDist
            if span <= 1e-4 or totalDist <= 1e-4 or now >= self.moveEndAt:
                return self.endDist, 0.0
            u = (now - self.moveStartAt) / span
            if u < 0.0:
                u = 0.0
            elif u > 1.0:
                u = 1.0
            dist = self.startDist + totalDist * (2.0 * u - u * u)
            speed = (2.0 * totalDist / span) * (1.0 - u)
            return dist, (speed if speed > 0.0 else 0.0)
        if now <= self.moveStartAt:
            return self.startDist, (self.startSpeed if span > 1e-4 else self.roadSpeed)
        if span > 1e-4 and now < self.moveEndAt:
            totalDist = self.endDist - self.startDist
            u = (now - self.moveStartAt) / span
            dv = self.roadSpeed - self.startSpeed
            dist = self.startDist + totalDist * u - 0.5 * dv * span * u * (1.0 - u)
            speed = (totalDist / span) + dv * (u - 0.5)
            return (dist if dist > self.startDist else self.startDist), (speed if speed > 0.0 else 0.0)
        return self.endDist + self.roadSpeed * (now - self.moveEndAt), self.roadSpeed

    def SampleWorldPos(self, wayDist: float) -> tuple[float, float]:
        fromWay = self.laneFromWay
        if fromWay is not None and wayDist < self.laneRejoinDist:
            if wayDist <= self.laneTurnProjDist:
                fromDist = self.laneChangeDist - (self.laneTurnProjDist - wayDist)
                return fromWay.SamplePosition(fromDist if fromDist > 0.0 else 0.0)
            span = self.laneRejoinDist - self.laneTurnProjDist
            u = (wayDist - self.laneTurnProjDist) / (span if span > 1.0 else 1.0)
            smoothU = u * u * (3.0 - 2.0 * u)
            fx, fy = fromWay.SamplePosition(self.laneChangeDist)
            tx, ty = self.way.SamplePosition(self.laneRejoinDist)
            return fx + (tx - fx) * smoothU, fy + (ty - fy) * smoothU
        return self.way.SamplePosition(wayDist)


trafficAgentAllowedPackets: tuple[int, ...] = (
    gopCarStatusPacketId,
    Packet.GopAICollide,
    Packet.PqEnterField,
    Packet.PqLeaveField,
)


def BuildPrLoginTrafficAgent(success: bool = True, agentKey: Optional[int] = None) -> bytes:
    return BuildPrLoginAgent(
        success,
        GetTrafficAgentId() if agentKey is None else agentKey,
        trafficAgentAllowedPackets,
    )


def BuildGopDelObjectVec(objectIds: list[int]) -> bytes:
    count = len(objectIds)
    body = delObjHeaderStruct.pack(0, 0, count) + struct.pack(f"<{count}Q", *objectIds)
    return BuildPacket(Packet.GopDelObjectVec, body)


def BuildGopAiCarMove(
    car: TrafficCar,
    startDist: float,
    endDist: float,
    startTimeMs: int,
    endTimeMs: int,
    nextWayId: int = nullWayId,
    mapId: int = 0,
) -> bytes:
    startWayId = car.laneFromWayId if car.laneFromWayId != nullWayId else car.wayId
    startPathDist = car.WayDistToPathDist(startDist)
    endPathDist = car.WayDistToPathDist(endDist)
    objId = car.objectId
    sMs = startTimeMs & 0xFFFFFFFF
    eMs = endTimeMs & 0xFFFFFFFF
    nextId = nextWayId & 0xFFFFFFFF
    mapShort = mapId & 0xFFFF
    if startWayId != car.wayId:
        body = moveLaneChangeStruct.pack(
            0,
            objId,
            Packet.TeMoveInfo,
            objId,
            car.carType,
            car.moveMode,
            sMs,
            startPathDist,
            eMs,
            endPathDist,
            startWayId,
            startWayId,
            car.wayId,
            nextId,
            car.laneChangeDist,
            0,
            mapShort,
        )
    else:
        body = moveNormalStruct.pack(
            0,
            objId,
            Packet.TeMoveInfo,
            objId,
            car.carType,
            car.moveMode,
            sMs,
            startPathDist,
            eMs,
            endPathDist,
            startWayId,
            startWayId,
            car.wayId,
            nextId,
            0,
            mapShort,
        )
    return BuildPacket(Packet.GopAICarMove, body)


class TrafficWorld:
    def __init__(self):
        self.cars: dict[int, TrafficCar] = {}
        self.carGrid: dict[tuple[int, int], list[TrafficCar]] = {}
        self.sessions: set[TrafficAgentSession] = set()
        self.nextObjectSeq = 1
        self.tickCounter = 0
        self.initialized = False
        self.worldTask: Optional[asyncio.Task] = None
        self.pausedAt: Optional[float] = None

    def ShiftTimestamps(self, deltaSec: float) -> None:
        if deltaSec <= 0.0:
            return
        for car in self.cars.values():
            car.moveStartAt += deltaSec
            car.moveEndAt += deltaSec
            if car.resumeAt > 0.0:
                car.resumeAt += deltaSec
            if car.laneChangeCooldownUntil > 0.0:
                car.laneChangeCooldownUntil += deltaSec

    def ResumeIfPaused(self, now: float) -> None:
        if self.pausedAt is not None:
            self.ShiftTimestamps(now - self.pausedAt)
            self.pausedAt = None

    def AllocateObjectId(self) -> int:
        objId = (trafficObjectTypeAiCar << 48) | self.nextObjectSeq
        self.nextObjectSeq += 1
        return objId

    def RebuildCarGrid(self, now: float, distMap: Optional[dict[int, float]] = None) -> None:
        grid: dict[tuple[int, int], list[TrafficCar]] = {}
        invCell = invGridCellSize
        floor = math.floor
        for objId, car in self.cars.items():
            if car.state != stateStopped:
                curDist = distMap[objId] if (distMap is not None and objId in distMap) else car.CurrentKinematics(now)[0]
                x, y = car.SampleWorldPos(curDist)
                car.curX = x
                car.curY = y
            cell = (floor(car.curX * invCell), floor(car.curY * invCell))
            bucket = grid.get(cell)
            if bucket is None:
                grid[cell] = [car]
            else:
                bucket.append(car)
        self.carGrid = grid

    def QueryCarsNear(self, x: float, y: float, radius: float) -> list[TrafficCar]:
        cx = math.floor(x * invGridCellSize)
        cy = math.floor(y * invGridCellSize)
        span = max(1, math.ceil(radius * invGridCellSize))
        found: list[TrafficCar] = []
        radiusSq = radius * radius
        carGrid = self.carGrid
        worldCars = self.cars
        for dx in range(-span, span + 1):
            gx = cx + dx
            for dy in range(-span, span + 1):
                bucket = carGrid.get((gx, cy + dy))
                if bucket is None:
                    continue
                for car in bucket:
                    if car.objectId not in worldCars:
                        continue
                    rx = car.curX - x
                    ry = car.curY - y
                    if rx * rx + ry * ry <= radiusSq:
                        found.append(car)
        return found

    def StartCruise(
        self,
        car: TrafficCar,
        startDist: float,
        startSpeed: float,
        now: float,
        nowTickMs: int,
    ) -> None:
        way = car.way
        roadSpeed = way.speedMps
        car.roadSpeed = roadSpeed
        car.state = stateDriving
        car.moveMode = moveModeCruise

        if startSpeed < roadSpeed - 1.5 and way.length - startDist >= 4.0:
            v0 = startSpeed if startSpeed > 0.0 else 0.0
            rampSec = max(0.6, (roadSpeed - v0) / launchAccelMps2)
            rampDist = min(way.length - startDist, 0.5 * (v0 + roadSpeed) * rampSec)
            rampSec = max(0.5, (2.0 * rampDist) / max(3.0, v0 + roadSpeed))
            rampMs = max(500, int(rampSec * 1000.0))
            car.startDist = startDist
            car.endDist = startDist + rampDist
            car.startSpeed = v0
            car.moveStartAt = now
            car.moveEndAt = now + rampSec
            car.segStartTickMs = nowTickMs & 0xFFFFFFFF
            car.segEndTickMs = (nowTickMs + rampMs) & 0xFFFFFFFF
            car.curX, car.curY = car.SampleWorldPos(startDist)
            return

        leadSec = clockLeadSec if car.WayDistToPathDist(startDist) >= roadSpeed * clockLeadSec else 0.0
        leadDist = startDist - roadSpeed * leadSec
        tickMs = (nowTickMs - int(leadSec * 1000.0)) & 0xFFFFFFFF
        car.startDist = leadDist
        car.endDist = leadDist
        car.startSpeed = roadSpeed
        car.moveStartAt = now - leadSec
        car.moveEndAt = now - leadSec
        car.segStartTickMs = tickMs
        car.segEndTickMs = tickMs
        car.curX, car.curY = car.SampleWorldPos(startDist)

    def StartBrake(
        self,
        car: TrafficCar,
        startDist: float,
        stopDist: float,
        curSpeed: float,
        now: float,
        nowTickMs: int,
    ) -> None:
        way = car.way
        targetDist = max(startDist, min(way.length, stopDist))
        pathDelta = max(0.0, car.WayDistToPathDist(targetDist) - car.WayDistToPathDist(startDist))
        durationSec = EstimateBrakeDuration(pathDelta, curSpeed)
        durationMs = max(500, int(durationSec * 1000.0))
        car.roadSpeed = way.speedMps
        car.state = stateBraking if pathDelta > 0.2 else stateStopped
        car.moveMode = moveModeBrake
        car.startDist = startDist
        car.endDist = targetDist
        car.startSpeed = curSpeed if curSpeed > 0.0 else 0.0
        car.moveStartAt = now
        car.moveEndAt = now + durationSec
        car.segStartTickMs = nowTickMs & 0xFFFFFFFF
        car.segEndTickMs = (nowTickMs + durationMs) & 0xFFFFFFFF
        car.resumeAt = 0.0
        car.curX, car.curY = car.SampleWorldPos(targetDist if car.state == stateStopped else startDist)

    def IsLaneWindowClear(
        self,
        carsByWay: dict[int, list[tuple[float, float, TrafficCar]]],
        wayId: int,
        minDist: float,
        maxDist: float,
        ignoreObjId: int,
    ) -> bool:
        lane = carsByWay.get(wayId)
        if lane is None:
            return True
        for otherDist, ignoredOtherSpeed, otherCar in lane:
            if otherCar.objectId == ignoreObjId or otherCar.wayId != wayId:
                continue
            if minDist <= otherDist <= maxDist:
                return False
            if otherCar.state != stateDriving and minDist <= otherCar.endDist <= maxDist:
                return False
        return True

    def ApplyLaneChange(
        self,
        car: TrafficCar,
        fromWay: DriveWay,
        targetWay: DriveWay,
        laneChangeDist: float,
        turnProjDist: float,
        latDist: float,
        rejoinDist: float,
        startWayDist: float,
        launchSpeed: float,
        now: float,
        nowTickMs: int,
        carsByWay: dict[int, list[tuple[float, float, TrafficCar]]],
    ) -> bool:
        curveLen = math.hypot(rejoinDist - turnProjDist, latDist)
        car.wayId = targetWay.wayId
        car.way = targetWay
        car.laneFromWayId = fromWay.wayId
        car.laneFromWay = fromWay
        car.laneChangeDist = laneChangeDist
        car.laneTurnProjDist = turnProjDist
        car.laneRejoinDist = rejoinDist
        car.laneCurveLen = curveLen
        car.laneDistShift = (laneChangeDist + curveLen) - rejoinDist
        car.laneChangeCooldownUntil = now + laneChangeCooldownSec
        self.StartCruise(car, startWayDist, launchSpeed, now, nowTickMs)
        carsByWay.setdefault(targetWay.wayId, []).append((startWayDist, car.roadSpeed, car))
        return True

    def TryWayEntryLaneChange(
        self,
        car: TrafficCar,
        enterWay: DriveWay,
        startOffsetOnEnter: float,
        curSpeed: float,
        now: float,
        nowTickMs: int,
        carsByWay: dict[int, list[tuple[float, float, TrafficCar]]],
    ) -> bool:
        if now < car.laneChangeCooldownUntil or enterWay.stopLimit < 85.0:
            return False
        candidates = [wid for wid in (enterWay.adjLeftWayId, enterWay.adjRightWayId) if wid != nullWayId]
        if not candidates:
            return False
        if len(candidates) == 2 and random.random() < 0.5:
            candidates[0], candidates[1] = candidates[1], candidates[0]
        minChangeDist = max(14.0, startOffsetOnEnter + 10.0)
        maxChangeDist = min(55.0, enterWay.stopLimit - 60.0)
        if maxChangeDist < minChangeDist:
            return False
        ways = wayMap.ways
        for targetWayId in candidates:
            targetWay = ways.get(targetWayId)
            if targetWay is None or targetWay.stopLimit < 85.0:
                continue
            laneChangeDist = random.uniform(minChangeDist, maxChangeDist)
            tx, ty = enterWay.SamplePosition(laneChangeDist)
            turnProjDist, latDist = targetWay.ProjectPoint(tx, ty)
            if not (2.0 <= latDist <= 6.2) or turnProjDist < 4.0 or abs(turnProjDist - laneChangeDist) > 10.0:
                continue
            rejoinDist = turnProjDist + latDist * 10.0
            if rejoinDist > targetWay.stopLimit - 18.0:
                continue
            if not self.IsLaneWindowClear(carsByWay, enterWay.wayId, 0.0, laneChangeDist + 20.0, car.objectId):
                continue
            if not self.IsLaneWindowClear(
                carsByWay,
                targetWay.wayId,
                min(-5.0, turnProjDist - laneChangeClearBack),
                rejoinDist + laneChangeClearFront,
                car.objectId,
            ):
                continue
            startWayDist = (turnProjDist - laneChangeDist) + startOffsetOnEnter
            if self.ApplyLaneChange(
                car,
                enterWay,
                targetWay,
                laneChangeDist,
                turnProjDist,
                latDist,
                rejoinDist,
                startWayDist,
                curSpeed,
                now,
                nowTickMs,
                carsByWay,
            ):
                return True
        return False

    def TryMidWayLaneChange(
        self,
        car: TrafficCar,
        way: DriveWay,
        curDist: float,
        curSpeed: float,
        now: float,
        nowTickMs: int,
        carsByWay: dict[int, list[tuple[float, float, TrafficCar]]],
        *,
        requireValidNext: bool = False,
        ignoreCooldown: bool = False,
    ) -> bool:
        if car.laneFromWayId != nullWayId or (not ignoreCooldown and now < car.laneChangeCooldownUntil):
            return False
        if curDist < 10.0 or way.stopLimit - curDist < 85.0:
            return False
        candidates = [wid for wid in (way.adjLeftWayId, way.adjRightWayId) if wid != nullWayId]
        if not candidates:
            return False
        if len(candidates) == 2 and random.random() < 0.5:
            candidates[0], candidates[1] = candidates[1], candidates[0]
        laneChangeDist = curDist + 2.5
        tx, ty = way.SamplePosition(laneChangeDist)
        ways = wayMap.ways
        for targetWayId in candidates:
            targetWay = ways.get(targetWayId)
            if targetWay is None:
                continue
            if requireValidNext and not HasContinuingNextWay(targetWay):
                continue
            turnProjDist, latDist = targetWay.ProjectPoint(tx, ty)
            if not (2.0 <= latDist <= 6.2) or turnProjDist < 4.0:
                continue
            rejoinDist = turnProjDist + latDist * 10.0
            if rejoinDist > targetWay.stopLimit - 18.0:
                continue
            if not self.IsLaneWindowClear(
                carsByWay,
                targetWay.wayId,
                turnProjDist - laneChangeClearBack,
                rejoinDist + laneChangeClearFront,
                car.objectId,
            ):
                continue
            startWayDist = max(0.0, turnProjDist - 2.5)
            launchVel = 0.0 if curSpeed < targetWay.speedMps * 0.65 else targetWay.speedMps
            if self.ApplyLaneChange(
                car,
                way,
                targetWay,
                laneChangeDist,
                turnProjDist,
                latDist,
                rejoinDist,
                startWayDist,
                launchVel,
                now,
                nowTickMs,
                carsByWay,
            ):
                return True
        return False

    def ComputeStopTarget(
        self,
        curDist: float,
        curSpeed: float,
        signalStopDist: Optional[float],
        leadCar: Optional[TrafficCar],
        leadDist: float,
        leadEndDist: float,
    ) -> Optional[float]:
        brakeReach = max(48.0, (curSpeed * curSpeed) / (2.0 * comfortDecelMps2) + 18.0)
        bestTarget: Optional[float] = None
        if signalStopDist is not None:
            sigGap = signalStopDist - curDist
            if -0.5 <= sigGap <= brakeReach:
                bestTarget = signalStopDist
        if leadCar is not None and leadCar.state != stateDriving:
            queueTarget = leadEndDist - queueSpacingMeters
            if queueTarget - curDist <= brakeReach:
                if bestTarget is None or queueTarget < bestTarget:
                    bestTarget = queueTarget
            elif (leadDist - curDist) <= queueSpacingMeters + 8.0:
                shortTarget = max(curDist, leadDist - queueSpacingMeters)
                if bestTarget is None or shortTarget < bestTarget:
                    bestTarget = shortTarget
        return bestTarget

    def SpawnWorldCar(
        self,
        now: float,
        nowTickMs: int,
        avoidPositions: list[tuple[float, float]],
        occupiedCells: Optional[set[tuple[int, int]]] = None,
        preferStart: bool = False,
    ) -> Optional[TrafficCar]:
        if not wayMap.wayList:
            return None
        chosenWays = random.choices(wayMap.wayList, cum_weights=wayMap.wayCumWeights, k=24)
        safeSq = recycleSafeRadius * recycleSafeRadius
        for way in chosenWays:
            stopLimit = way.stopLimit
            maxStart = min(way.length - 35.0, stopLimit - 20.0) if stopLimit >= 40.0 else way.length - 35.0
            if maxStart <= 5.0:
                continue
            startDist = random.uniform(2.0, min(60.0, maxStart)) if preferStart else random.uniform(2.0, maxStart)
            sx, sy = way.SamplePosition(startDist)
            if avoidPositions and any((sx - px) * (sx - px) + (sy - py) * (sy - py) < safeSq for px, py in avoidPositions):
                continue
            if occupiedCells is not None:
                sCell = (math.floor(sx / worldMinSpacing), math.floor(sy / worldMinSpacing))
                if sCell in occupiedCells:
                    continue
                occupiedCells.add(sCell)
            elif self.QueryCarsNear(sx, sy, worldMinSpacing):
                continue
            car = TrafficCar(
                objectId=self.AllocateObjectId(),
                carType=random.choice(trafficCarTypes),
                wayId=way.wayId,
                way=way,
                startDist=startDist,
                endDist=startDist,
                roadSpeed=way.speedMps,
                startSpeed=way.speedMps,
                moveMode=moveModeCruise,
                state=stateDriving,
                moveStartAt=now,
                moveEndAt=now,
                segStartTickMs=nowTickMs,
                segEndTickMs=nowTickMs,
                curX=sx,
                curY=sy,
            )
            self.StartCruise(car, startDist, way.speedMps, now, nowTickMs)
            self.cars[car.objectId] = car
            return car
        return None

    def EnsureInitialized(self) -> None:
        if self.initialized:
            return
        self.initialized = True
        wayMap.Load()
        if not wayMap.wayList:
            return
        now = time.monotonic()
        nowTickMs = GetServerTickMs()
        occupiedCells: set[tuple[int, int]] = set()
        for ignoredIdx in range(worldCarTarget):
            self.SpawnWorldCar(now, nowTickMs, [], occupiedCells=occupiedCells, preferStart=False)
        self.RebuildCarGrid(now)

    def EnsureRunning(self) -> None:
        self.EnsureInitialized()
        if self.worldTask is None or self.worldTask.done():
            self.worldTask = asyncio.create_task(self.WorldLoop())

    def Stop(self) -> None:
        if self.worldTask is not None and not self.worldTask.done():
            self.worldTask.cancel()
        self.worldTask = None

    def ActivePlayerStates(self, now: Optional[float] = None) -> list[tuple[float, float, float, float]]:
        curNow = time.monotonic() if now is None else now
        states: list[tuple[float, float, float, float]] = []
        for session in list(self.sessions):
            if not session.inField:
                continue
            fieldId, pos, vel = session.ResolvePlayerMotion(curNow)
            if pos is not None and ((fieldId >> 16) & 0xFFFF) == 0:
                if abs(pos[0]) >= 0.01 or abs(pos[1]) >= 0.01:
                    states.append((pos[0], pos[1], vel[0], vel[1]))
        return states

    def MarkCarCollided(self, objectId: int) -> bool:
        car = self.cars.get(objectId)
        if car is None:
            return False
        car.collided = True
        return True

    def ReplenishPlayerCorridors(
        self,
        now: float,
        nowTickMs: int,
        playerStates: list[tuple[float, float, float, float]],
    ) -> int:
        if not playerStates or not wayMap.wayGrid:
            return 0
        playerPositions = [(px, py) for px, py, ignoredVx, ignoredVy in playerStates]
        trackedByAny: set[int] = set()
        for session in list(self.sessions):
            if session.trackedIds:
                trackedByAny.update(session.trackedIds)

        minSpawnSq = corridorSpawnMinDist * corridorSpawnMinDist
        donorMinSq = corridorDonorMinDist * corridorDonorMinDist
        donorIter = iter(list(self.cars.values()))

        def PickDonorCar() -> Optional[TrafficCar]:
            for candidate in donorIter:
                if candidate.objectId in trackedByAny or candidate.objectId not in self.cars:
                    continue
                if not IsNearAnyPosition(candidate.curX, candidate.curY, playerPositions, donorMinSq):
                    return candidate
            return None

        recycledTotal = 0
        for px, py, vx, vy in playerStates:
            speed = math.hypot(vx, vy)
            isMoving = speed >= movingSpeedThresholdMps
            if isMoving:
                invSpeed = 1.0 / speed
                hx = vx * invSpeed
                hy = vy * invSpeed
                nearCheck = self.QueryCarsNear(px + hx * 260.0, py + hy * 260.0, 290.0)
                curCount = 0
                for car in nearCheck:
                    rx = car.curX - px
                    ry = car.curY - py
                    along = rx * hx + ry * hy
                    if 20.0 <= along <= 520.0 and abs(-rx * hy + ry * hx) <= corridorMaxLateral:
                        curCount += 1
                needed = min(corridorMaxRecyclePerTick, corridorTargetCars - curCount)
                if needed <= 0:
                    continue
                candWays = wayMap.QueryWaysNear(px + hx * 490.0, py + hy * 490.0, 250.0)
            else:
                hx = 0.0
                hy = 0.0
                curCount = len(self.QueryCarsNear(px, py, 420.0))
                needed = min(corridorMaxRecyclePerTick, stationaryTargetCars - curCount)
                if needed <= 0:
                    continue
                candWays = wayMap.QueryWaysNear(px, py, 560.0)

            if not candWays:
                continue
            random.shuffle(candWays)
            latLimits = (corridorMaxLateral, corridorFallbackLateral) if isMoving else (1e9,)
            spawnedHere = 0
            for latLimit in latLimits:
                if spawnedHere >= needed:
                    break
                for way in candWays:
                    if spawnedHere >= needed:
                        break
                    stopLimit = way.stopLimit
                    maxStart = min(way.length - 35.0, stopLimit - 20.0) if stopLimit >= 40.0 else way.length - 35.0
                    if maxStart <= 5.0:
                        continue
                    chosenSpot: Optional[tuple[float, float, float]] = None
                    for frac in (0.15, 0.50, 0.85):
                        startDist = min(maxStart, max(2.0, maxStart * frac + random.uniform(-12.0, 12.0)))
                        sx, sy = way.SamplePosition(startDist)
                        if IsNearAnyPosition(sx, sy, playerPositions, minSpawnSq):
                            continue
                        if isMoving:
                            rx = sx - px
                            ry = sy - py
                            along = rx * hx + ry * hy
                            if not (corridorSpawnMinDist <= along <= corridorSpawnMaxDist):
                                continue
                            if abs(-rx * hy + ry * hx) > latLimit:
                                continue
                        else:
                            dist = math.hypot(sx - px, sy - py)
                            if not (corridorSpawnMinDist <= dist <= corridorSpawnMaxDist):
                                continue
                        if self.QueryCarsNear(sx, sy, corridorSpawnClearance):
                            continue
                        chosenSpot = (startDist, sx, sy)
                        break
                    if chosenSpot is None:
                        continue
                    donor = PickDonorCar()
                    if donor is None:
                        return recycledTotal
                    self.cars.pop(donor.objectId, None)
                    startDist, sx, sy = chosenSpot
                    newCar = TrafficCar(
                        objectId=self.AllocateObjectId(),
                        carType=random.choice(trafficCarTypes),
                        wayId=way.wayId,
                        way=way,
                        startDist=startDist,
                        endDist=startDist,
                        roadSpeed=way.speedMps,
                        startSpeed=way.speedMps,
                        moveMode=moveModeCruise,
                        state=stateDriving,
                        moveStartAt=now,
                        moveEndAt=now,
                        segStartTickMs=nowTickMs,
                        segEndTickMs=nowTickMs,
                        curX=sx,
                        curY=sy,
                    )
                    self.StartCruise(newCar, startDist, way.speedMps, now, nowTickMs)
                    self.cars[newCar.objectId] = newCar
                    cell = (math.floor(sx * invGridCellSize), math.floor(sy * invGridCellSize))
                    self.carGrid.setdefault(cell, []).append(newCar)
                    spawnedHere += 1
                    recycledTotal += 1
        return recycledTotal

    def UpdateLiveStatusFromUdp(
        self,
        objectId: int,
        x: float,
        y: float,
        z: float,
        vx: float,
        vy: float,
        now: Optional[float] = None,
    ) -> bool:
        active = [s for s in list(self.sessions) if s.inField and not s.writer.is_closing()]
        if not active:
            return False
        target: Optional[TrafficAgentSession] = None
        if objectId:
            for session in active:
                if session.carObjectId == objectId:
                    target = session
                    break
        if target is None and (objectId & 0xFFFFFFFF):
            lowCharId = objectId & 0xFFFFFFFF
            for session in active:
                if session.char is not None and session.char.charId == lowCharId:
                    target = session
                    break
        if target is None and len(active) == 1:
            sole = active[0]
            if sole.carObjectId == 0 or sole.carObjectId == objectId:
                target = sole
        if target is None:
            return False
        target.UpdateLiveMotion(objectId, x, y, z, vx, vy, now=now)
        return True

    def ClearLiveMotionForChar(self, charId: int) -> None:
        for session in list(self.sessions):
            if session.char is not None and session.char.charId == charId:
                session.ClearLiveMotion()

    def StepWorld(self, now: float, nowTickMs: int) -> tuple[list[int], list[TrafficCar]]:
        retiredIds: list[int] = []
        updatedCars: list[TrafficCar] = []
        carsByWay: dict[int, list[tuple[float, float, TrafficCar]]] = {}
        ways = wayMap.ways
        activePlayerStates = self.ActivePlayerStates(now)
        activePlayers = [(px, py) for px, py, ignoredVx, ignoredVy in activePlayerStates]
        safeNoEvictSq = safeNoEvictRadius * safeNoEvictRadius
        self.tickCounter += 1
        rebuildGridNow = (self.tickCounter % gridRebuildIntervalTicks) == 0
        distMap: Optional[dict[int, float]] = {} if rebuildGridNow else None

        for objId, car in self.cars.items():
            if car.collided:
                if not (activePlayers and IsNearAnyPosition(car.curX, car.curY, activePlayers, safeNoEvictSq)):
                    retiredIds.append(objId)
                continue
            if car.state == stateBraking and now >= car.moveEndAt - 0.03:
                car.state = stateStopped
                car.startDist = car.endDist
                car.startSpeed = 0.0
                car.resumeAt = 0.0
                car.curX, car.curY = car.SampleWorldPos(car.endDist)
            curDist, curSpeed = car.CurrentKinematics(now)
            if distMap is not None:
                distMap[objId] = curDist
            wid = car.wayId
            lane = carsByWay.get(wid)
            if lane is None:
                carsByWay[wid] = [(curDist, curSpeed, car)]
            else:
                lane.append((curDist, curSpeed, car))

        wayTailCar: dict[int, tuple[float, float, TrafficCar]] = {}
        for wid, laneCars in carsByWay.items():
            if len(laneCars) > 1:
                laneCars.sort(key=sortByDistKey, reverse=True)
            wayTailCar[wid] = laneCars[-1]

        sigCache: dict[int, str] = {}
        processedIds: set[int] = set()
        for wayId, laneCars in list(carsByWay.items()):
            way = ways[wayId]
            interId = way.intersectionId
            stopLineDist = way.stopLineDist
            waySigState = "green"
            if interId != nullIntersectionId and stopLineDist > 0.0:
                sigKey = (interId << 1) | way.signalPhase
                cached = sigCache.get(sigKey)
                if cached is None:
                    cached = GetSignalState(interId, way.signalPhase, now)
                    sigCache[sigKey] = cached
                waySigState = cached

            nextTailEntry = wayTailCar.get(way.nextWayId) if way.nextWayId != nullWayId else None
            for idx, (curDist, curSpeed, car) in enumerate(laneCars):
                objId = car.objectId
                if objId in processedIds or car.wayId != wayId:
                    continue
                processedIds.add(objId)

                leadCar: Optional[TrafficCar] = None
                leadDist = 0.0
                leadEndDist = 0.0
                leadSpeed = 0.0
                for prevIdx in range(idx - 1, -1, -1):
                    pDist, pSpeed, pCar = laneCars[prevIdx]
                    if pCar.wayId == wayId:
                        leadCar = pCar
                        leadDist = pDist
                        leadEndDist = pCar.endDist
                        leadSpeed = pSpeed
                        break
                if leadCar is None and nextTailEntry is not None and nextTailEntry[2].wayId == way.nextWayId and nextTailEntry[0] < 35.0:
                    leadCar = nextTailEntry[2]
                    leadDist = way.length + nextTailEntry[0]
                    leadEndDist = way.length + leadCar.endDist
                    leadSpeed = nextTailEntry[1]

                signalStopDist: Optional[float] = None
                if waySigState != "green":
                    beforeStop = curDist <= stopLineDist + 0.5 if car.state != stateDriving else curDist < stopLineDist - 0.3
                    if beforeStop:
                        if waySigState == "red" or (stopLineDist - curDist) >= yellowCommitDist:
                            signalStopDist = stopLineDist

                if car.state == stateStopped:
                    blockedBySignal = signalStopDist is not None and (signalStopDist - curDist) <= 8.0
                    blockedByLead = False
                    if leadCar is not None:
                        gap = leadDist - curDist
                        if leadCar.state != stateDriving and gap < queueSpacingMeters + 4.0:
                            blockedByLead = True
                        elif leadCar.state == stateDriving and gap < queueSpacingMeters + 1.5:
                            blockedByLead = True
                    if blockedBySignal or blockedByLead:
                        car.resumeAt = 0.0
                        continue
                    if signalStopDist is not None and 10.0 < (signalStopDist - curDist) <= 40.0:
                        creepTarget = signalStopDist
                        if leadCar is not None and leadCar.state != stateDriving:
                            creepTarget = min(creepTarget, leadEndDist - queueSpacingMeters)
                        if creepTarget > curDist + 3.0:
                            self.StartBrake(car, curDist, creepTarget, 6.0, now, nowTickMs)
                            updatedCars.append(car)
                        continue
                    if car.resumeAt <= 0.0:
                        isFront = leadCar is None or (leadDist - curDist) > 25.0
                        car.resumeAt = now + (random.uniform(0.05, 0.30) if isFront else random.uniform(0.25, 0.55))
                    if now >= car.resumeAt:
                        car.resumeAt = 0.0
                        if curDist >= way.length - 4.0 and (stopLineDist <= 0.0 or curDist >= stopLineDist + 0.5):
                            nextWay = ways.get(way.nextWayId) if way.nextWayId != nullWayId else None
                            if nextWay is None or nextWay.length < 25.0:
                                if activePlayers and IsNearAnyPosition(car.curX, car.curY, activePlayers, safeNoEvictSq):
                                    car.resumeAt = now + 1.0
                                else:
                                    retiredIds.append(objId)
                            elif self.IsLaneWindowClear(carsByWay, nextWay.wayId, -5.0, queueSpacingMeters, objId):
                                car.ClearLaneChange()
                                car.wayId = nextWay.wayId
                                car.way = nextWay
                                self.StartCruise(car, 0.0, 0.0, now, nowTickMs)
                                carsByWay.setdefault(nextWay.wayId, []).append((0.0, 0.0, car))
                                updatedCars.append(car)
                        else:
                            self.StartCruise(car, curDist, 0.0, now, nowTickMs)
                            updatedCars.append(car)
                    continue

                if car.state == stateBraking:
                    stopTarget = (
                        self.ComputeStopTarget(curDist, curSpeed, signalStopDist, leadCar, leadDist, leadEndDist)
                        if (signalStopDist is not None or (leadCar is not None and leadCar.state != stateDriving))
                        else None
                    )
                    if stopTarget is None:
                        self.StartCruise(car, curDist, curSpeed, now, nowTickMs)
                        updatedCars.append(car)
                    elif stopTarget < car.endDist - 2.5:
                        clampedTarget = max(curDist, stopTarget)
                        if leadCar is not None:
                            clampedTarget = min(clampedTarget, max(curDist, leadEndDist - 6.0))
                        self.StartBrake(car, curDist, clampedTarget, curSpeed, now, nowTickMs)
                        updatedCars.append(car)
                    continue

                if curDist >= way.length:
                    nextWay = ways.get(way.nextWayId) if way.nextWayId != nullWayId else None
                    if nextWay is None or nextWay.length < 25.0:
                        endX, endY = car.SampleWorldPos(way.length)
                        if activePlayers and IsNearAnyPosition(endX, endY, activePlayers, safeNoEvictSq):
                            self.StartBrake(car, way.length, way.length, 0.0, now, nowTickMs)
                            car.resumeAt = now + 1.0
                            updatedCars.append(car)
                        else:
                            retiredIds.append(objId)
                        continue
                    overshoot = min(curDist - way.length, nextWay.length * 0.25)
                    hasNextObstacle = not self.IsLaneWindowClear(carsByWay, nextWay.wayId, 0.0, 110.0, objId)
                    if (hasNextObstacle or random.random() < wayEntryLaneChangeChance) and self.TryWayEntryLaneChange(
                        car, nextWay, overshoot, curSpeed, now, nowTickMs, carsByWay
                    ):
                        updatedCars.append(car)
                        continue
                    car.ClearLaneChange()
                    car.wayId = nextWay.wayId
                    car.way = nextWay
                    self.StartCruise(car, overshoot, curSpeed, now, nowTickMs)
                    carsByWay.setdefault(nextWay.wayId, []).append((overshoot, curSpeed, car))
                    updatedCars.append(car)
                    continue

                distToStop = way.stopLimit - curDist
                if (
                    deadEndEscapeMinDist <= distToStop <= deadEndEscapeMaxDist
                    and not HasContinuingNextWay(way)
                    and self.TryMidWayLaneChange(
                        car,
                        way,
                        curDist,
                        curSpeed,
                        now,
                        nowTickMs,
                        carsByWay,
                        requireValidNext=True,
                        ignoreCooldown=True,
                    )
                ):
                    updatedCars.append(car)
                    continue

                if signalStopDist is not None or (leadCar is not None and leadCar.state != stateDriving):
                    stopTarget = self.ComputeStopTarget(
                        curDist, curSpeed, signalStopDist, leadCar, leadDist, leadEndDist
                    )
                    if stopTarget is not None:
                        canAvoidQueue = (
                            (signalStopDist is None or (signalStopDist - curDist) >= 90.0)
                            and leadCar is not None
                            and leadCar.state != stateDriving
                        )
                        if canAvoidQueue and self.TryMidWayLaneChange(
                            car, way, curDist, curSpeed, now, nowTickMs, carsByWay
                        ):
                            updatedCars.append(car)
                            continue
                        clampedTarget = max(curDist, stopTarget)
                        if leadCar is not None and leadCar.state != stateDriving:
                            clampedTarget = min(clampedTarget, max(curDist, leadEndDist - 6.0))
                        self.StartBrake(car, curDist, clampedTarget, curSpeed, now, nowTickMs)
                        updatedCars.append(car)
                        continue

                if leadCar is not None:
                    gap = leadDist - curDist
                    closingSpeed = curSpeed - leadSpeed
                    if gap < 36.0 and closingSpeed > 1.2:
                        if self.TryMidWayLaneChange(car, way, curDist, curSpeed, now, nowTickMs, carsByWay):
                            updatedCars.append(car)
                            continue
                    if gap < queueSpacingMeters and (closingSpeed > 0.3 or gap < 9.0):
                        brakeTarget = max(curDist, leadDist - queueSpacingMeters)
                        self.StartBrake(car, curDist, brakeTarget, curSpeed, now, nowTickMs)
                        updatedCars.append(car)
                        continue

        for objId in retiredIds:
            self.cars.pop(objId, None)

        if rebuildGridNow:
            self.RebuildCarGrid(now, distMap)

        deficit = worldCarTarget - len(self.cars)
        if deficit > 0:
            for ignoredSpawn in range(min(deficit, 32)):
                car = self.SpawnWorldCar(now, nowTickMs, activePlayers, preferStart=True)
                if car is not None:
                    cell = (math.floor(car.curX * invGridCellSize), math.floor(car.curY * invGridCellSize))
                    self.carGrid.setdefault(cell, []).append(car)

        if activePlayerStates and (self.tickCounter % corridorRecycleIntervalTicks) == 0:
            self.ReplenishPlayerCorridors(now, nowTickMs, activePlayerStates)

        return retiredIds, updatedCars

    async def WorldLoop(self) -> None:
        try:
            while True:
                activeSessions = [s for s in self.sessions if s.inField and not s.writer.is_closing()]
                if not activeSessions:
                    if self.pausedAt is None:
                        self.pausedAt = time.monotonic()
                    await asyncio.sleep(0.5)
                    continue
                await asyncio.sleep(worldTickIntervalSec)
                now = time.monotonic()
                self.ResumeIfPaused(now)
                nowTickMs = GetServerTickMs()
                retiredIds, updatedCars = self.StepWorld(now, nowTickMs)
                encodedMoves: dict[int, bytes] = {}
                for session in list(self.sessions):
                    if session.inField and not session.writer.is_closing():
                        await session.SyncFromWorld(now, nowTickMs, retiredIds, updatedCars, encodedMoves)
        except asyncio.CancelledError:
            pass
        except Exception as err:
            logger.exception("TrafficWorld loop error: %s", err)


trafficWorld = TrafficWorld()
cachedRaceHub = None


def GetRaceHub():
    global cachedRaceHub
    if cachedRaceHub is None:
        from src.network.race_agent import raceHub

        cachedRaceHub = raceHub
    return cachedRaceHub


def StopTrafficWorld() -> None:
    trafficWorld.Stop()


def ParseEnterField(payload: bytes) -> tuple[int, Optional[tuple[float, float, float]]]:
    if not payload:
        return 0, None
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 4:
        return 0, None
    fieldId = struct.unpack_from("<I", payload, baseLen)[0]
    if len(payload) >= baseLen + 16:
        x, y, z = struct.unpack_from("<fff", payload, baseLen + 4)
        if abs(x) >= 0.01 or abs(y) >= 0.01 or abs(z) >= 0.01:
            return fieldId, (x, y, z)
    return fieldId, None


class TrafficAgentSession:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.buffer = PacketBuffer()
        self.char: Optional[Character] = None
        self.inField = False
        self.fieldId = 0
        self.enterPos: Optional[tuple[float, float, float]] = None
        self.carObjectId = 0
        self.livePos: Optional[tuple[float, float, float]] = None
        self.liveVel: tuple[float, float] = (0.0, 0.0)
        self.liveUpdatedAt = 0.0
        self.trackedIds: set[int] = set()
        peer = writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if peer else "?"

    def Send(self, data: bytes) -> None:
        if not self.writer.is_closing():
            self.writer.write(data)

    def ClearLiveMotion(self) -> None:
        self.livePos = None
        self.liveVel = (0.0, 0.0)
        self.liveUpdatedAt = 0.0

    def UpdateLiveMotion(
        self,
        objectId: int,
        x: float,
        y: float,
        z: float,
        vx: float,
        vy: float,
        now: Optional[float] = None,
    ) -> None:
        if not self.inField:
            return
        if objectId:
            self.carObjectId = objectId
        self.livePos = (x, y, z)
        self.liveVel = (vx, vy)
        self.liveUpdatedAt = time.monotonic() if now is None else now

    def ResolvePlayerState(self) -> tuple[int, Optional[tuple[float, float, float]]]:
        char = self.char or db.LatestCharacter()
        if char:
            self.char = char
        activeFieldId = self.fieldId if self.fieldId else (char.townId if char else 0)
        charInSeoul = bool(char and ((char.townId >> 16) & 0xFFFF) == 0)
        if charInSeoul and (abs(char.lastX) >= 0.01 or abs(char.lastY) >= 0.01):
            return activeFieldId, (char.lastX, char.lastY, char.lastZ)
        if self.enterPos is not None:
            return activeFieldId, self.enterPos
        if char and (abs(char.lastX) >= 0.01 or abs(char.lastY) >= 0.01):
            return activeFieldId, (char.lastX, char.lastY, char.lastZ)
        return activeFieldId, None

    def ResolvePlayerMotion(
        self,
        now: float,
    ) -> tuple[int, Optional[tuple[float, float, float]], tuple[float, float]]:
        activeFieldId, fallbackPos = self.ResolvePlayerState()
        if self.livePos is not None and self.liveUpdatedAt > 0.0:
            age = now - self.liveUpdatedAt
            if -1.0 <= age <= liveMotionMaxAgeSec:
                dt = max(0.0, min(liveExtrapolateMaxSec, age))
                vx, vy = self.liveVel
                lx, ly, lz = self.livePos
                return activeFieldId, (lx + vx * dt, ly + vy * dt, lz), (vx, vy)
        return activeFieldId, fallbackPos, (0.0, 0.0)

    def BuildLiveMovePacket(self, car: TrafficCar, now: float, nowTickMs: int, mapId: int) -> bytes:
        way = car.way
        if car.state == stateStopped:
            endTickMs = (nowTickMs + 500) & 0xFFFFFFFF
            return BuildGopAiCarMove(car, car.endDist, car.endDist, nowTickMs, endTickMs, way.nextWayId, mapId)
        curDist, curSpeed = car.CurrentKinematics(now)
        if car.state == stateBraking:
            remainingSec = max(0.5, car.moveEndAt - now)
            endTickMs = (nowTickMs + int(remainingSec * 1000.0)) & 0xFFFFFFFF
            return BuildGopAiCarMove(car, curDist, car.endDist, nowTickMs, endTickMs, way.nextWayId, mapId)
        if curSpeed < way.speedMps * 0.5 and car.moveEndAt > now + 0.5:
            remainingSec = car.moveEndAt - now
            endTickMs = (nowTickMs + int(remainingSec * 1000.0)) & 0xFFFFFFFF
            return BuildGopAiCarMove(car, curDist, car.endDist, nowTickMs, endTickMs, way.nextWayId, mapId)
        leadSec = clockLeadSec if car.WayDistToPathDist(curDist) >= way.speedMps * clockLeadSec else 0.0
        leadDist = curDist - way.speedMps * leadSec
        tickMs = (nowTickMs - int(leadSec * 1000.0)) & 0xFFFFFFFF
        return BuildGopAiCarMove(car, leadDist, leadDist, tickMs, tickMs, way.nextWayId, mapId)

    async def SyncFromWorld(
        self,
        now: float,
        nowTickMs: int,
        retiredIds: list[int],
        updatedCars: list[TrafficCar],
        encodedMoves: Optional[dict[int, bytes]] = None,
    ) -> None:
        fieldId, playerPos, playerVel = self.ResolvePlayerMotion(now)
        if playerPos is None or (abs(playerPos[0]) < 0.01 and abs(playerPos[1]) < 0.01):
            return
        px, py = playerPos[0], playerPos[1]
        mapId = (fieldId >> 16) & 0xFFFF
        raceHub = GetRaceHub()

        inRace = bool(self.char and raceHub.IsCharInRace(self.char.charId))
        if mapId != 0 or inRace:
            self.ClearLiveMotion()
            if self.trackedIds:
                self.Send(BuildGopDelObjectVec(list(self.trackedIds)))
                self.trackedIds.clear()
                await self.writer.drain()
            return

        vx, vy = playerVel
        speed = math.hypot(vx, vy)
        isMoving = speed >= movingSpeedThresholdMps
        if isMoving:
            invSpeed = 1.0 / speed
            hx = vx * invSpeed
            hy = vy * invSpeed
            lookAhead = min(maxLookAheadMeters, speed * lookAheadTimeSec)
            qx = px + hx * lookAhead
            qy = py + hy * lookAhead
        else:
            hx = 0.0
            hy = 0.0
            qx = px
            qy = py

        tracked = self.trackedIds
        removedIds: list[int] = []
        if retiredIds:
            for objId in retiredIds:
                if objId in tracked:
                    tracked.remove(objId)
                    removedIds.append(objId)

        leaveSq = aoiLeaveRadius * aoiLeaveRadius
        safeNoEvictSq = safeNoEvictRadius * safeNoEvictRadius
        worldCars = trafficWorld.cars
        evictable: list[tuple[float, int]] = []
        for objId in list(tracked):
            car = worldCars.get(objId)
            if car is None:
                tracked.remove(objId)
                removedIds.append(objId)
                continue
            rx = car.curX - px
            ry = car.curY - py
            distSq = rx * rx + ry * ry
            if distSq > leaveSq:
                tracked.remove(objId)
                removedIds.append(objId)
                continue
            if isMoving and distSq > safeNoEvictSq and (rx * hx + ry * hy) < -farBehindReleaseMeters:
                tracked.remove(objId)
                removedIds.append(objId)
                continue
            if distSq > safeNoEvictSq:
                evictable.append((ScoreCarForSession(car, px, py, hx, hy, isMoving), objId))

        nearbyCars = trafficWorld.QueryCarsNear(qx, qy, aoiEnterRadius)
        scoredNew: list[tuple[float, TrafficCar]] = []
        for car in nearbyCars:
            if car.objectId in tracked:
                continue
            if isMoving:
                along = (car.curX - px) * hx + (car.curY - py) * hy
                if along < -behindEnterHysteresisMeters:
                    continue
            scoredNew.append((ScoreCarForSession(car, px, py, hx, hy, isMoving), car))
        if scoredNew:
            scoredNew.sort(key=sortByDistKey)

        remainingSlots = maxTrackedCarsPerSession - len(tracked)
        if scoredNew and len(scoredNew) > remainingSlots and evictable:
            evictable.sort(key=sortByDistKey, reverse=True)
            evictIdx = 0
            evictLen = len(evictable)
            while remainingSlots < len(scoredNew) and evictIdx < evictLen:
                worstScore, worstObjId = evictable[evictIdx]
                nextNewScore = scoredNew[remainingSlots][0] if remainingSlots >= 0 else scoredNew[0][0]
                if worstScore <= nextNewScore + evictScoreHysteresis:
                    break
                tracked.discard(worstObjId)
                removedIds.append(worstObjId)
                remainingSlots += 1
                evictIdx += 1

        wroteData = False
        if removedIds:
            self.Send(BuildGopDelObjectVec(removedIds))
            wroteData = True

        for car in updatedCars:
            objId = car.objectId
            if objId in tracked:
                movePkt = encodedMoves.get(objId) if encodedMoves is not None else None
                if movePkt is None:
                    movePkt = BuildGopAiCarMove(
                        car,
                        car.startDist,
                        car.endDist,
                        car.segStartTickMs,
                        car.segEndTickMs,
                        car.way.nextWayId,
                        mapId,
                    )
                    if encodedMoves is not None:
                        encodedMoves[objId] = movePkt
                self.Send(movePkt)
                wroteData = True

        if remainingSlots > 0 and scoredNew:
            for ignoredScore, car in scoredNew[:remainingSlots]:
                self.Send(self.BuildLiveMovePacket(car, now, nowTickMs, mapId))
                tracked.add(car.objectId)
            wroteData = True

        if wroteData and not self.writer.is_closing():
            await self.writer.drain()

    async def Run(self) -> None:
        trafficWorld.sessions.add(self)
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
            logger.exception("TrafficAgent session error (%s): %s", self.peer, err)
        finally:
            self.inField = False
            self.fieldId = 0
            self.enterPos = None
            self.carObjectId = 0
            self.ClearLiveMotion()
            self.trackedIds.clear()
            trafficWorld.sessions.discard(self)
            self.writer.close()

    async def HandlePacket(self, packetType: int, payload: bytes) -> None:
        name = GetPacketName(packetType)
        logger.debug("RECV %s class=0x%08X len=%d from %s", name, packetType, len(payload), self.peer)

        if packetType == Packet.PqFirstPacket:
            self.Send(BuildPrFirstPacket())
        elif packetType == Packet.PqLoginAgent:
            baseLen = 9 if payload and payload[0] else 1
            if len(payload) >= baseLen + 8:
                selectedCharId = struct.unpack_from("<I", payload, baseLen + 4)[0]
                if selectedCharId:
                    self.char = db.GetCharacter(selectedCharId) or self.char
            self.Send(BuildPrLoginTrafficAgent(True, GetTrafficAgentId()))
        elif packetType == Packet.PqEnterField:
            fieldId, enterPos = ParseEnterField(payload)
            self.fieldId = fieldId
            self.enterPos = enterPos
            self.char = self.char or db.LatestCharacter()
            self.ClearLiveMotion()
            self.trackedIds.clear()
            self.Send(BuildPrEnterField(True, 0, 1))
            mapId = (fieldId >> 16) & 0xFFFF
            raceHub = GetRaceHub()

            inRace = bool(self.char and raceHub.IsCharInRace(self.char.charId))
            self.inField = mapId == 0 and not inRace
            if self.inField:
                trafficWorld.EnsureRunning()
                now = time.monotonic()
                trafficWorld.ResumeIfPaused(now)
                await self.SyncFromWorld(now, GetServerTickMs(), [], [])
        elif packetType == Packet.PqLeaveField:
            self.inField = False
            self.fieldId = 0
            self.enterPos = None
            self.carObjectId = 0
            self.ClearLiveMotion()
            self.trackedIds.clear()
        elif packetType == gopCarStatusPacketId:
            parsed = ParseGopCarStatus(payload)
            if parsed is not None:
                objectId, x, y, z, vx, vy, ignoredVz = parsed
                self.UpdateLiveMotion(objectId, x, y, z, vx, vy)
        elif packetType == Packet.PqTimeSync:
            clientTime = ReadTimeSyncClientTime(payload)
            self.Send(BuildPrTimeSync(clientTime, GetServerTickMs()))
        elif packetType == Packet.GopAICollide:
            collidedId = ParseGopAiCollide(payload)
            if collidedId:
                trafficWorld.MarkCarCollided(collidedId)
        elif packetType == Packet.PqKeepAlive:
            pass
        else:
            logger.debug("Unhandled traffic packet class=0x%08X name=%s len=%d", packetType, name, len(payload))


async def StartTrafficAgent(host: str = "0.0.0.0", port: int = 2182):
    trafficWorld.EnsureRunning()
    server = await asyncio.start_server(
        lambda reader, writer: TrafficAgentSession(reader, writer).Run(),
        host,
        port,
    )
    logger.info("TrafficAgent listening on %s:%d", host, port)
    return server
