import asyncio
import logging
import struct
import time
from typing import Optional

from src.game.bonus_system import (
    AddCarExp,
    AddUserExp,
    ApplyOfflineRelaxGain,
    ApplyRainBonus,
    ComputeMileageBonusExp,
    GetCarExpProgress,
    GetUserExpProgress,
    GrantExpWithBonuses,
    MarkCharacterLogout,
    bonusTimeActive,
    bonusTimeExpRate,
    bonusTimeName,
    bonusTimeRainRate,
    maxCarLevel,
    maxCharacterLevel,
)
from src.game.database import (
    Account,
    AddCharacterMoney,
    Car,
    Character,
    ClampCharacterMoney,
    ComputeExpireSmallDateTime,
    ExtendExpireSmallDateTime,
    GetCarIdFromTrunkOwner,
    GetCarTrunkOwnerId,
    GetSelectedCar,
    GetStorageIndexFromOwner,
    GetStorageOwnerId,
    InventoryItem,
    IsSmallDateTimeActive,
    QuestEntry,
    adminAccountState,
    db,
    defaultCarEquipSlots,
    defaultCarFuel,
    defaultCashStorageSlots,
    defaultCombo,
    defaultFreeStorageSlots,
    defaultInventorySlots,
    defaultItemEndurance,
    defaultPcBangProfile,
    defaultRp,
    defaultSkills,
    defaultTrunkSlots,
    maxRelaxGauge,
    permanentExpireDays,
    permanentExpireMinutes,
    storageBaseInvType,
    storageCount,
)
from src.game.deal_data import (
    BuildDealShopSpline,
    ComputeDealBuyPrice,
    ComputeDealSellQuote,
    GetDealItemMaxStack,
    GetDealShop,
    IsDealItem,
    MakeDealClientObjectId,
    defaultDealShopStock,
)
from src.game.item_data import (
    CanRollOptions,
    CashStock,
    GetCashStockByStockId,
    GetItemMaxEndurance,
    GetItemSellPrice,
    IsDecalItem,
    RollItemOptions,
)
from src.game.luckyspot_data import (
    GetLuckySpotByObjectId,
    LuckySpotDef,
    QueryLuckySpotsInRadius,
    RollLuckySpotCoinType,
    RollLuckySpotReward,
    luckySpotAddChunkSize,
    luckySpotCoinRain,
    luckySpotDelChunkSize,
    luckySpotDespawnRadius,
    luckySpotRespawnSec,
    luckySpotSpawnRadius,
)
from src.network.billing_bridge import (
    ConsumeConfirmedCashPurchase,
    NotifyBillingActiveAccount,
)
from src.network.chat_agent import BuildPcChatMsg, NotifyRelaxBonus, ParsePcChatMsg, chatHub
from src.packets.packet_registry import GetPacketName, Packet
from src.packets.protocol import (
    BuildPacket,
    BuildPcFirstAccept,
    BuildPrEnterChannel,
    BuildPrEnterField,
    BuildPrFirstPacket,
    BuildPrTimeSync,
    GetServerTickMs,
    IpToWireU32,
    PacketBaseLen,
    PacketBuffer,
    PacketReader,
    PacketWriter,
    ReadBaseU32,
    ReadTimeSyncClientTime,
)


logger = logging.getLogger("GameServer")

fallbackMaxSp = 100

cheatCodeUserLevel = 0
cheatCodeCarLevel = 1
cheatCodeRain = 2
cheatCodeItem = 3
cheatCodeQuestDelete = 4
cheatCodeQuestComplete = 5
cheatCodeQuestStart = 6
cheatCodeQuestObjectiveComplete = 7
cheatCodeDealClient = 8
cheatCodeDealItem = 9
cheatCodeSkill = 10

stalkResultOk = 0
stalkResultNotFound = 1
stalkResultOffline = 2
stalkResultFailed = 3
stalkResultDiffRegion = 4

emptySelectCar = Car(carId=0, modelId=1, name="")
cachedRaceHub = None
cachedTrafficWorld = None
cachedUdpEnterKeyUpdater = None


def GetRaceHub():
    global cachedRaceHub
    if cachedRaceHub is None:
        from src.network.race_agent import raceHub

        cachedRaceHub = raceHub
    return cachedRaceHub


def GetTrafficWorld():
    global cachedTrafficWorld
    if cachedTrafficWorld is None:
        from src.network.traffic_agent import trafficWorld

        cachedTrafficWorld = trafficWorld
    return cachedTrafficWorld


def ArmUdpEnterKey(accountId: int, reason: str) -> None:
    global cachedUdpEnterKeyUpdater
    try:
        if cachedUdpEnterKeyUpdater is None:
            from src.network.udp_server import UpdateUdpEnterKey

            cachedUdpEnterKeyUpdater = UpdateUdpEnterKey
        cachedUdpEnterKeyUpdater(accountId, reason)
    except Exception:
        logger.debug("Could not arm UDP enter key reason=%s", reason, exc_info=True)

carModels = {
    "s35": (1, 5),
    "altoqq": (2, 5),
    "sparrow": (3, 1),
    "mato": (4, 1),
    "torino": (5, 5),
    "sonnet6": (6, 3),
    "angelo": (7, 6),
    "clio": (8, 1),
    "tusco": (9, 7),
    "spa": (10, 7),
    "versante3": (11, 2),
    "versante4": (12, 2),
    "sonnet5": (13, 3),
    "kalo": (14, 1),
    "lego": (15, 3),
    "uphima": (16, 3),
    "royal": (17, 3),
    "margio": (18, 4),
    "versante3s": (19, 2),
    "s5": (20, 3),
    "altoa6": (21, 3),
    "veloce9": (22, 6),
    "altoa8": (23, 4),
    "gabriel": (24, 6),
    "velocegt": (25, 6),
    "bzo": (26, 6),
    "romans": (27, 6),
    "grafico": (28, 5),
    "escarabajo": (29, 6),
    "mayer": (30, 4),
    "milano": (31, 6),
    "anx": (32, 6),
    "universal": (33, 4),
    "superior": (34, 6),
    "blizzard6": (35, 6),
    "neobee": (36, 1),
    "piedevile": (37, 6),
    "spatola": (38, 6),
    "c": (39, 2),
    "bonzes": (43, 4),
    "bnv3": (48, 2),
    "porter2": (58, 8),
    "toporter": (60, 8),
    "bus": (62, 8),
    "cc8": (64, 5),
    "inno8": (67, 3),
    "echo": (70, 4),
    "s3": (75, 2),
    "gx04": (86, 3),
    "je98": (87, 2),
    "jatcar": (1001, 6),
}
carModelById = {modelId: (name, grade) for name, (modelId, grade) in carModels.items()}


def IsNameChar(ch: str) -> bool:
    return ch.isalnum() or ch in "_-" or "\uac00" <= ch <= "\ud7a3"


def CleanCharacterName(text: str) -> str:
    text = text.split("\x00", 1)[0].strip()
    return "".join(ch for ch in text if IsNameChar(ch))


def DecodeNameCandidate(raw: bytes) -> str:
    return CleanCharacterName(raw.decode("cp949", errors="ignore"))


def ReadUtf16StringAt(payload: bytes, offset: int) -> tuple[str, int] | None:
    if len(payload) < offset + 4:
        return None
    length = struct.unpack_from("<I", payload, offset)[0]
    start = offset + 4
    end = start + length * 2
    if length > 32 or end > len(payload):
        return None
    text = CleanCharacterName(payload[start:end].decode("utf-16le", errors="ignore"))
    if not text:
        return None
    return text, end


def ExtractNameCandidate(payload: bytes) -> Optional[str]:
    for offset in (1, 0):
        decoded = ReadUtf16StringAt(payload, offset)
        if decoded:
            name = decoded[0]
            if 2 <= len(name) <= 16:
                return name

    for offset in (1, 0):
        if len(payload) >= offset + 32:
            name = DecodeNameCandidate(payload[offset:offset + 32])
            if 2 <= len(name) <= 16:
                return name

    best = ""
    for start in range(min(len(payload), 96)):
        end = payload.find(b"\x00", start, min(len(payload), start + 33))
        if end < 0:
            continue
        raw = payload[start:end]
        if len(raw) < 2:
            continue
        name = DecodeNameCandidate(raw)
        if 2 <= len(name) <= 16 and len(name) > len(best):
            best = name
    return best or None


def ReadGetCarInfoRequest(payload: bytes) -> tuple[int, int, int]:
    baseLen = PacketBaseLen(payload)
    charId = struct.unpack_from("<I", payload, baseLen)[0] if len(payload) >= baseLen + 4 else 0
    carId = struct.unpack_from("<I", payload, baseLen + 4)[0] if len(payload) >= baseLen + 8 else 0
    flag = payload[baseLen + 8] if len(payload) >= baseLen + 9 else 0
    return charId, carId, flag


def DecodeLoginField(
    raw: bytes,
    minLen: int = 2,
    *,
    allowBlank: bool = False,
) -> Optional[str]:
    raw = raw.rstrip(b"\x00")
    if not raw:
        return "" if allowBlank else None

    text = raw.decode("cp949", errors="ignore").split("\x00", 1)[0].strip()
    text = "".join(ch for ch in text if IsNameChar(ch) or ch in ".@")

    if not text and allowBlank:
        return ""
    if len(text) >= minLen and any(ch.isalnum() for ch in text):
        return text
    return None


def ReadLoginName(payload: bytes) -> Optional[str]:
    for offset in (1, 0):
        if len(payload) < offset + 4:
            continue
        length = struct.unpack_from("<I", payload, offset)[0]
        if 0 <= length <= 32 and len(payload) >= offset + 4 + length:
            start = offset + 4
            name = DecodeLoginField(
                payload[start:start + length],
                minLen=1,
                allowBlank=True,
            )
            if name is not None:
                return name
    return None


def ExtractLoginUsername(payload: bytes) -> str:
    name = ReadLoginName(payload)
    if name is not None:
        return name
    raw = payload[:32].ljust(32, b"\x00")
    name = DecodeLoginField(raw, minLen=1, allowBlank=True)
    return "" if name is None else name


def ResolveAccountCharacter(account: Account, charId: int = 0) -> Optional[Character]:
    if charId:
        char = db.GetCharacter(charId)
        if char and char.accountId == account.accountId:
            return char
    if account.selectedCharId:
        char = db.GetCharacter(account.selectedCharId)
        if char and char.accountId == account.accountId:
            return char
    return account.characters[-1] if account.characters else None


def FindAccountCharacterByName(account: Account, name: str) -> Optional[Character]:
    lowered = name.lower()
    for char in account.characters:
        if char.name.lower() == lowered:
            return char
    return None


def GetCarModelId(car: Car) -> int:
    if isinstance(car.modelId, int):
        return car.modelId
    return carModels.get(str(car.modelId).lower(), (1, 5))[0]


def GetCarGrade(car: Car) -> int:
    if isinstance(car.modelId, int):
        return carModelById.get(car.modelId, ("s35", 5))[1]
    return carModels.get(str(car.modelId).lower(), (1, 5))[1]


def GetCarModelName(car: Car) -> str:
    if isinstance(car.modelId, str):
        return car.modelId
    return carModelById.get(car.modelId, ("s35", 5))[0]


def ToPositiveInt(value, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return number if number > 0 else default


def ToNonNegativeInt(value, default: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return number if number >= 0 else default


def GetCharacterRp(char: Character) -> int:
    return ToNonNegativeInt(char.rp, defaultRp)


def GetInventorySlots(char: Character) -> int:
    return ToPositiveInt(char.inventorySlots, defaultInventorySlots)


def ResolveInventoryOwnerId(char: Character, ownerId: int = 0) -> int:
    return int(ownerId or char.charId or 0)


def IsCarEquipOwner(char: Character, ownerId: int) -> bool:
    targetId = int(ownerId or 0)
    return any(car.carId == targetId for car in char.cars)


def IsCarTrunkOwner(char: Character, ownerId: int) -> bool:
    trunkCarId = GetCarIdFromTrunkOwner(ownerId)
    return trunkCarId > 0 and any(car.carId == trunkCarId for car in char.cars)


def GetStorageInfo(char: Character, storageIndex: int) -> tuple[int, int, int, int, int]:
    idx = int(storageIndex)
    ownerId = GetStorageOwnerId(char.charId, idx)
    invType = storageBaseInvType + idx
    if idx == 0:
        if char.level >= 15:
            slotCount = defaultFreeStorageSlots
        elif char.level >= 10:
            slotCount = 5
        else:
            slotCount = 0
        return ownerId, invType, slotCount, 0, 0
    if 1 <= idx < storageCount:
        expiry = char.cashStorages.get(idx)
        if expiry and IsSmallDateTimeActive(expiry[0], expiry[1]):
            return ownerId, invType, defaultCashStorageSlots, expiry[0], expiry[1]
    return ownerId, invType, 0, 0, 0


def GetInventorySlotsForOwner(char: Character, ownerId: int = 0) -> int:
    resolvedId = ResolveInventoryOwnerId(char, ownerId)
    if resolvedId == char.charId:
        return GetInventorySlots(char)
    if IsCarEquipOwner(char, resolvedId):
        return defaultCarEquipSlots
    if IsCarTrunkOwner(char, resolvedId):
        return defaultTrunkSlots
    parsedStorage = GetStorageIndexFromOwner(resolvedId)
    if parsedStorage is not None and parsedStorage[1] == char.charId:
        return GetStorageInfo(char, parsedStorage[0])[2]
    return 0


def GetInventorySlotLimit(char: Character, ownerId: int = 0) -> int:
    resolvedId = ResolveInventoryOwnerId(char, ownerId)
    if resolvedId == char.charId or IsCarEquipOwner(char, resolvedId):
        return 0x100
    if IsCarTrunkOwner(char, resolvedId):
        return defaultTrunkSlots
    parsedStorage = GetStorageIndexFromOwner(resolvedId)
    if parsedStorage is not None and parsedStorage[1] == char.charId:
        return GetStorageInfo(char, parsedStorage[0])[2]
    return 0


def GetCarFuel(car: Car) -> tuple[int, int]:
    fuel = ToPositiveInt(car.fuel, defaultCarFuel)
    maxFuel = ToPositiveInt(car.maxFuel, defaultCarFuel)
    return fuel, max(maxFuel, fuel)


def GetInventoryItems(char: Character, ownerId: int = 0) -> list[InventoryItem]:
    resolvedId = ResolveInventoryOwnerId(char, ownerId)
    slotLimit = GetInventorySlotLimit(char, resolvedId)
    items: list[InventoryItem] = []
    for raw in char.inventory:
        try:
            slot = int(raw.slot)
            itemId = int(raw.itemId)
        except (TypeError, ValueError):
            continue
        itemOwnerId = int(raw.ownerId or char.charId)
        if itemOwnerId != resolvedId:
            continue
        if 0 <= slot < slotLimit and itemId > 0:
            maxEndurance = ToPositiveInt(raw.maxEndurance, GetItemMaxEndurance(itemId, defaultItemEndurance))
            endurance = ToPositiveInt(raw.endurance, maxEndurance)
            items.append(
                InventoryItem(
                    slot=slot,
                    itemId=itemId,
                    count=ToPositiveInt(raw.count, 1),
                    ownerId=resolvedId,
                    option1=ToNonNegativeInt(raw.option1, 0),
                    option2=ToNonNegativeInt(raw.option2, 0),
                    option3=ToNonNegativeInt(raw.option3, 0),
                    endurance=min(endurance, maxEndurance),
                    maxEndurance=maxEndurance,
                    expireDays=int(raw.expireDays),
                    expireTicks=int(raw.expireTicks),
                )
            )
    return sorted(items, key=lambda item: item.slot)


def FindFirstFreeSlot(char: Character, ownerId: int = 0) -> Optional[int]:
    resolvedId = ResolveInventoryOwnerId(char, ownerId)
    slotCount = GetInventorySlotsForOwner(char, resolvedId)
    if slotCount <= 0:
        return None
    used = {
        int(item.slot)
        for item in char.inventory
        if int(item.ownerId or char.charId) == resolvedId and int(item.itemId) > 0
    }
    for slot in range(slotCount):
        if slot not in used:
            return slot
    return None


def WriteU32Triplet(w: PacketWriter, a: int = 0, b: int = 0, c: int = 0) -> None:
    w.WriteU32(a)
    w.WriteU32(b)
    w.WriteU32(c)


def ResolveGameAgentIds() -> tuple[int, int, int, int]:
    from src.network.chat_agent import GetChatAgentId
    from src.network.messenger_agent import GetMessengerAgentId
    from src.network.race_agent import GetRaceAgentId
    from src.network.traffic_agent import GetTrafficAgentId

    return GetRaceAgentId(), GetTrafficAgentId(), GetChatAgentId(), GetMessengerAgentId()


def BuildPcGameAgentList(
    ip: str = "127.0.0.1",
    racePort: int = 2181,
    raceAgentId: Optional[int] = None,
    trafficPort: int = 2182,
    trafficAgentId: Optional[int] = None,
    chatPort: int = 2183,
    chatAgentId: Optional[int] = None,
    messengerPort: int = 2184,
    messengerAgentId: Optional[int] = None,
) -> bytes:
    if None in (raceAgentId, trafficAgentId, chatAgentId, messengerAgentId):
        defaultRaceId, defaultTrafficId, defaultChatId, defaultMessengerId = ResolveGameAgentIds()
        if raceAgentId is None:
            raceAgentId = defaultRaceId
        if trafficAgentId is None:
            trafficAgentId = defaultTrafficId
        if chatAgentId is None:
            chatAgentId = defaultChatId
        if messengerAgentId is None:
            messengerAgentId = defaultMessengerId
    wireIp = IpToWireU32(ip)
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(4)
    w.WriteUtf16String("race")
    w.WriteU32(raceAgentId)
    w.WriteU32(wireIp)
    w.WriteU16(racePort)
    w.WriteUtf16String("traffic")
    w.WriteU32(trafficAgentId)
    w.WriteU32(wireIp)
    w.WriteU16(trafficPort)
    w.WriteUtf16String("chat")
    w.WriteU32(chatAgentId)
    w.WriteU32(wireIp)
    w.WriteU16(chatPort)
    w.WriteUtf16String("messenger")
    w.WriteU32(messengerAgentId)
    w.WriteU32(wireIp)
    w.WriteU16(messengerPort)
    return BuildPacket(Packet.PcGameAgentList, w.ToBytes())


def BuildPrUserLogin(account: Optional[Account], success: bool) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(1 if success else 0)
    if success and account:
        w.WriteU32(account.accountId)
        w.WriteU16(max(0, min(0xFFFF, int(account.accountState))))
        w.WriteU32(account.accountId)
        w.WriteU32(0)
        w.WriteU32(0)
    else:
        w.WriteU32(1)
    return BuildPacket(Packet.PrUserLogin, w.ToBytes())


def BuildPrCheckExistCharacter(exists: bool) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(1 if exists else 0)
    return BuildPacket(Packet.PrCheckExistCharacter, w.ToBytes())


def BuildCharacterInfo(char: Character) -> bytes:
    rp = GetCharacterRp(char)
    spMax = ToPositiveInt(char.maxSp, fallbackMaxSp)
    reservedStat = ToNonNegativeInt(char.maxSp, 0)
    curLevelExp, nextLevelExp = GetUserExpProgress(char)
    relaxGauge = max(0, min(maxRelaxGauge, int(char.relaxGauge)))
    selectedCar = GetSelectedCar(char)
    selectedCarId = selectedCar.carId if selectedCar else char.selectedCarId
    w = PacketWriter()
    w.WriteU32(char.charId)
    w.WriteUtf16String(char.name)
    w.WriteU32(0)
    w.WriteU16(char.level)
    w.WriteU32(char.exp)
    w.WriteU32(curLevelExp)
    w.WriteU32(nextLevelExp)
    w.WriteU32(ClampCharacterMoney(char.money))
    w.WriteU64(max(0, char.totalMileage))
    w.WriteU16(spMax)
    w.WriteU16(char.combo)
    w.WriteU8(char.pcBangProfile & 0xFF)
    w.WriteU32(relaxGauge)
    w.WriteU32(selectedCarId)
    w.WriteU32(char.townId)
    w.WriteF32(char.lastX)
    w.WriteF32(char.lastY)
    w.WriteF32(char.lastZ)
    w.WriteU16(char.lastTown & 0xFFFF)
    w.WriteU32(0)
    w.WriteU32(rp)
    w.WriteU32(reservedStat)
    WriteU32Triplet(w)
    WriteU32Triplet(w)
    WriteU32Triplet(w)
    return struct.pack("<I", Packet.CharacterInfo) + w.ToBytes()


def BuildCharacterInfoVector(chars: list[Character]) -> bytes:
    w = PacketWriter()
    w.WriteU32(len(chars))
    for char in chars:
        w.WriteBytes(BuildCharacterInfo(char))
    return w.ToBytes()


def BuildCarInfo(car: Car) -> bytes:
    fuel, maxFuel = GetCarFuel(car)
    curCarLevelExp, nextCarLevelExp = GetCarExpProgress(car)
    w = PacketWriter()
    w.WriteU32(car.carId)
    w.WriteU16(GetCarModelId(car))
    w.WriteUtf16String(car.name or f"Car{car.carId}")
    w.WriteU8(car.carType & 0xFF)
    w.WriteU32(car.carId)
    w.WriteU16(car.level)
    w.WriteU32(car.exp)
    w.WriteU32(curCarLevelExp)
    w.WriteU32(nextCarLevelExp)
    w.WriteU64(ToNonNegativeInt(car.mileage, 0))
    w.WriteF32((fuel * 100.0) / maxFuel if maxFuel else 0.0)
    return struct.pack("<I", Packet.CarInfo) + w.ToBytes()


def WriteInventoryItem(w: PacketWriter, item: InventoryItem, stackIndex: int = 0) -> None:
    slotByte = int(item.slot) & 0xFF
    uniqueLow = ((stackIndex & 0xFFFF) << 8) | slotByte if stackIndex > 0 else slotByte
    uniqueId = ((int(item.itemId) & 0xFFFFFFFF) << 32) | uniqueLow
    options = (
        int(item.option1) & 0xFFFFFFFF,
        int(item.option2) & 0xFFFFFFFF,
        int(item.option3) & 0xFFFFFFFF,
    )
    wireCount = 1 if IsDealItem(item.itemId) else max(1, int(item.count))
    w.WriteU64(uniqueId)
    w.WriteU8(slotByte)
    w.WriteU64(wireCount & 0xFFFFFFFFFFFFFFFF)
    w.WriteU32(int(item.itemId) & 0xFFFFFFFF)
    w.WriteU8(1)
    expireDays = int(item.expireDays) & 0xFFFF
    expireTicks = int(item.expireTicks) & 0xFFFF
    if expireDays == 0:
        expireDays = permanentExpireDays
        expireTicks = permanentExpireMinutes
    w.WriteU16(expireDays)
    w.WriteU16(expireTicks)
    for opt in options:
        w.WriteU32(opt)
    maxEndurance = ToPositiveInt(item.maxEndurance, GetItemMaxEndurance(item.itemId, defaultItemEndurance))
    endurance = ToPositiveInt(item.endurance, maxEndurance)
    w.WriteU16(min(endurance, 0xFFFF))
    w.WriteU16(min(maxEndurance, 0xFFFF))


def BuildInventoryObject(
    ownerId: int,
    slotCount: int = defaultInventorySlots,
    items: Optional[list[InventoryItem]] = None,
    invType: int = 0,
    expireDays: int = 0,
    expireTicks: int = 0,
    allowZeroSlots: bool = False,
) -> bytes:
    visibleItems = list(items or [])
    highestSlot = max((item.slot for item in visibleItems), default=-1)
    if allowZeroSlots and int(slotCount or 0) <= 0 and not visibleItems:
        clampedSlots = 0
    else:
        clampedSlots = max(1, min(max(int(slotCount or defaultInventorySlots), highestSlot + 1), 0xFF))
    wireEntryCount = sum(
        min(max(1, int(item.count)), GetDealItemMaxStack(item.itemId)) if IsDealItem(item.itemId) else 1
        for item in visibleItems
    )
    w = PacketWriter()
    w.WriteU32(ownerId)
    w.WriteU8(invType & 0xFF)
    w.WriteU8(clampedSlots)
    w.WriteU32(wireEntryCount)
    for item in visibleItems:
        if IsDealItem(item.itemId):
            copies = min(max(1, int(item.count)), GetDealItemMaxStack(item.itemId))
            for stackIndex in range(copies):
                WriteInventoryItem(w, item, stackIndex)
        else:
            WriteInventoryItem(w, item)
    w.WriteU16(int(expireDays) & 0xFFFF)
    w.WriteU16(int(expireTicks) & 0xFFFF)
    return struct.pack("<I", Packet.Inventory) + w.ToBytes()


def BuildStorageInventory(char: Character, storageIndex: int) -> bytes:
    ownerId, invType, slotCount, expireDays, expireTicks = GetStorageInfo(char, storageIndex)
    items = GetInventoryItems(char, ownerId) if slotCount > 0 else []
    return BuildInventoryObject(
        ownerId,
        slotCount,
        items,
        invType=invType,
        expireDays=expireDays,
        expireTicks=expireTicks,
        allowZeroSlots=True,
    )


def BuildCarEquipInventory(car: Car, char: Optional[Character] = None) -> bytes:
    items = GetInventoryItems(char, car.carId) if (char and car.carId > 0) else []
    return BuildInventoryObject(car.carId, defaultCarEquipSlots, items)


def BuildCarTrunkInventory(car: Car, char: Optional[Character] = None) -> bytes:
    trunkOwnerId = GetCarTrunkOwnerId(car.carId)
    items = GetInventoryItems(char, trunkOwnerId) if (char and trunkOwnerId > 0) else []
    return BuildInventoryObject(trunkOwnerId, defaultTrunkSlots, items)


def BuildCarListItem(car: Car) -> bytes:
    fuel, maxFuel = GetCarFuel(car)
    w = PacketWriter()
    w.WriteU32(car.carId)
    w.WriteUtf16String(car.name or GetCarModelName(car))
    w.WriteU16(GetCarModelId(car))
    w.WriteU16(GetCarGrade(car))
    w.WriteU32(fuel)
    w.WriteU32(maxFuel)
    return w.ToBytes()


def BuildPrGetCarList(char: Optional[Character]) -> bytes:
    cars = char.cars if char else []
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(cars))
    for car in cars:
        w.WriteBytes(BuildCarListItem(car))
    return BuildPacket(Packet.PrGetCarList, w.ToBytes())


def BuildPrGetCarInfo(
    success: bool,
    car: Optional[Car] = None,
    char: Optional[Character] = None,
) -> bytes:
    targetCar = car if (success and car) else Car(carId=0, modelId=1, name="")
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteBytes(BuildCarInfo(targetCar))
    w.WriteBytes(BuildCarEquipInventory(targetCar, char if (success and car) else None))
    return BuildPacket(Packet.PrGetCarInfo, w.ToBytes())


def BuildPrSelectCar(
    success: bool,
    car: Optional[Car] = None,
    char: Optional[Character] = None,
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    if success and car:
        w.WriteBytes(BuildCarInfo(car))
        w.WriteBytes(BuildCarEquipInventory(car, char))
        w.WriteBytes(BuildCarTrunkInventory(car, char))
    else:
        w.WriteBytes(BuildCarInfo(emptySelectCar))
        w.WriteBytes(BuildCarEquipInventory(emptySelectCar))
        w.WriteBytes(BuildCarTrunkInventory(emptySelectCar))
    return BuildPacket(Packet.PrSelectCar, w.ToBytes())


def BuildInventoryPacket(packetId: int, char: Optional[Character], ownerId: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    if char:
        resolvedId = ResolveInventoryOwnerId(char, ownerId)
        parsedStorage = GetStorageIndexFromOwner(resolvedId)
        if parsedStorage is not None and parsedStorage[1] == char.charId:
            w.WriteBytes(BuildStorageInventory(char, parsedStorage[0]))
        else:
            slots = GetInventorySlotsForOwner(char, resolvedId) or GetInventorySlots(char)
            w.WriteBytes(BuildInventoryObject(resolvedId, slots, GetInventoryItems(char, resolvedId)))
    else:
        w.WriteBytes(BuildInventoryObject(ownerId, defaultInventorySlots))
    return BuildPacket(packetId, w.ToBytes())


def BuildPrGetInventory(char: Optional[Character], ownerId: int = 0) -> bytes:
    return BuildInventoryPacket(Packet.PrGetInventory, char, ownerId)


def BuildPcUpdateInventory(char: Optional[Character], ownerId: int = 0) -> bytes:
    return BuildInventoryPacket(Packet.PcUpdateInventory, char, ownerId)


def BuildPrBuyCar(status: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    return BuildPacket(Packet.PrBuyCar, w.ToBytes())


def BuildPrBuyStock(status: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(status & 0xFFFFFFFF)
    return BuildPacket(Packet.PrBuyStock, w.ToBytes())


def BuildPrSellInventoryItem(status: int = 0, earnedMoney: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteU32(earnedMoney & 0xFFFFFFFF)
    return BuildPacket(Packet.PrSellInventoryItem, w.ToBytes())


def BuildPrDropInventoryItem() -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    return BuildPacket(Packet.PrDropInventoryItem, w.ToBytes())


def BuildPrMoveInventoryItem(status: int = 0, detail: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(status & 0xFFFFFFFF)
    w.WriteU32(detail & 0xFFFFFFFF)
    return BuildPacket(Packet.PrMoveInventoryItem, w.ToBytes())


def BuildPrDrawStorageItem(success: bool = True, fee: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(1 if success else 0)
    w.WriteU32(max(0, int(fee)) & 0xFFFFFFFF)
    return BuildPacket(Packet.PrDrawStorageItem, w.ToBytes())


def BuildPrEnchantItem(mode: int = 1, success: bool = True) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(mode & 0xFF)
    w.WriteU8(1 if success else 0)
    return BuildPacket(Packet.PrEnchantItem, w.ToBytes())


def BuildPrUpdateMaxCombo(status: int = 0, combo: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(status & 0xFF)
    w.WriteU16(combo & 0xFFFF)
    return BuildPacket(Packet.PrUpdateMaxCombo, w.ToBytes())


def BuildPcUpdateMoney(char: Optional[Character]) -> bytes:
    money = ClampCharacterMoney(char.money if char else 0)
    rp = GetCharacterRp(char) if char else 0
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(money)
    w.WriteU32(rp)
    w.WriteU32(0)
    return BuildPacket(Packet.PcUpdateMoney, w.ToBytes())


def BuildPcUpdateExp(char: Optional[Character]) -> bytes:
    curLevelExp, nextLevelExp = GetUserExpProgress(char)
    relaxGauge = max(0, min(maxRelaxGauge, int(char.relaxGauge))) if char else 0
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU16(char.level if char else 1)
    w.WriteU32(char.exp if char else 0)
    WriteU32Triplet(w, relaxGauge, curLevelExp, nextLevelExp)
    return BuildPacket(Packet.PcUpdateExp, w.ToBytes())


def BuildPcUpdateCarExp(car: Optional[Car]) -> bytes:
    curCarLevelExp, nextCarLevelExp = GetCarExpProgress(car)
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU16(car.level if car else 1)
    w.WriteU32(car.exp if car else 0)
    w.WriteU32(curCarLevelExp)
    w.WriteU32(nextCarLevelExp)
    return BuildPacket(Packet.PcUpdateCarExp, w.ToBytes())


def BuildPcUpdateBonusEvent(
    isActive: bool = bonusTimeActive,
    eventName: str = bonusTimeName,
    expRate: float = bonusTimeExpRate,
    rainRate: float = bonusTimeRainRate,
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(1 if isActive else 0)
    w.WriteUtf16String(eventName)
    w.WriteF32(float(expRate) if isActive else 1.0)
    w.WriteF32(float(rainRate) if isActive else 1.0)
    return BuildPacket(Packet.PcUpdateBonusEvent, w.ToBytes())


def BuildPcMileageBonus(userExp: int, carExp: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(max(0, int(userExp)) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(carExp)) & 0xFFFFFFFF)
    return BuildPacket(Packet.PcMileageBonus, w.ToBytes())


def BuildPcUpdateSkill(char: Optional[Character] = None) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    skillIds = char.skills if char is not None else defaultSkills
    w.WriteU32(len(skillIds))
    for skillId in skillIds:
        w.WriteU16(int(skillId) & 0xFFFF)
    return BuildPacket(Packet.PcUpdateSkill, w.ToBytes())


def BuildQuestInfo(entry: QuestEntry) -> bytes:
    w = PacketWriter()
    w.WriteU32(int(entry.questId) & 0xFFFFFFFF)
    w.WriteUtf16String(entry.title or f"Quest #{entry.questId}")
    w.WriteU8(0)
    w.WriteUtf16String("")
    w.WriteUtf16String("")
    w.WriteUtf16String("")
    w.WriteU16(0)
    w.WriteU16(0)
    w.WriteU32(0)
    w.WriteU32(0)
    w.WriteU32(0)
    w.WriteU8(1 if entry.state else 0)
    w.WriteU32(0)
    return struct.pack("<I", Packet.QuestInfo) + w.ToBytes()


def BuildPcUpdateQuestList(char: Optional[Character]) -> bytes:
    activeQuests = char.activeQuests if char else []
    completedQuests = char.completedQuests if char else []
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(activeQuests))
    for entry in activeQuests:
        w.WriteBytes(BuildQuestInfo(entry))
    w.WriteU32(len(completedQuests))
    for questId in completedQuests:
        w.WriteU32(int(questId) & 0xFFFFFFFF)
    return BuildPacket(Packet.PcUpdateQuestList, w.ToBytes())


def BuildQrAbandon(questId: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(int(questId) & 0xFFFFFFFF)
    return BuildPacket(Packet.QrAbandon, w.ToBytes())


def ParsePqCheatCode(payload: bytes) -> Optional[tuple[int, int, int, int]]:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 14:
        return None
    code, param1, param2, param3 = struct.unpack_from("<HIII", payload, baseLen)
    return code, param1, param2, param3


def BuildPrCheatCode(result: int, message: str) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(int(result) & 0xFF)
    w.WriteUtf16String(message)
    return BuildPacket(Packet.PrCheatCode, w.ToBytes())


def ParsePqUserStalk(payload: bytes) -> str:
    r = PacketReader(payload)
    r.SkipPacketBase()
    return r.ReadUtf16String(64).strip()


def BuildPrUserStalk(
    result: int,
    targetName: str,
    targetCharId: int = 0,
    regionId: int = 0,
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(int(result) & 0xFF)
    w.WriteUtf16String(targetName)
    w.WriteU32(int(targetCharId) & 0xFFFFFFFF)
    w.WriteU16(int(regionId) & 0xFFFF)
    return BuildPacket(Packet.PrUserStalk, w.ToBytes())


def BuildPcStopUserStalk() -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    return BuildPacket(Packet.PcStopUserStalk, w.ToBytes())


def BuildPrNewCharacter(success: bool, char: Optional[Character] = None) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(0 if success else 1)
    if success and char:
        w.WriteBytes(BuildCharacterInfoVector([char]))
    else:
        w.WriteU32(0)
    return BuildPacket(Packet.PrNewCharacter, w.ToBytes())


def BuildPrCharacterList(chars: list[Character]) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(0)
    w.WriteBytes(BuildCharacterInfoVector(chars))
    return BuildPacket(Packet.PrNewCharacter, w.ToBytes())


def BuildPrDelCharacter(success: bool) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU8(0 if success else 1)
    w.WriteU32(0)
    return BuildPacket(Packet.PrDelCharacter, w.ToBytes())


def BuildPrSelectCharacter(success: bool, char: Optional[Character] = None) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    if success and char:
        car = GetSelectedCar(char) or Car(carId=char.selectedCarId or 0, modelId=29, name="escarabajo")
        targetChar = char
    else:
        targetChar = Character(charId=0, accountId=0, name="", selectedCarId=0)
        car = Car(carId=0, modelId=29, name="")

    w.WriteBytes(BuildCharacterInfo(targetChar))
    w.WriteBytes(BuildInventoryObject(targetChar.charId, GetInventorySlots(targetChar), GetInventoryItems(targetChar)))
    w.WriteBytes(BuildCarInfo(car))
    w.WriteBytes(BuildCarEquipInventory(car, targetChar if (success and char) else None))
    w.WriteBytes(BuildCarTrunkInventory(car, targetChar if (success and char) else None))
    if success and char:
        for storageIndex in range(storageCount):
            w.WriteU8(1)
            w.WriteBytes(BuildStorageInventory(targetChar, storageIndex))
    else:
        w.WriteBytes(b"\x00\x00\x00\x00")
    return BuildPacket(Packet.PrSelectCharacter, w.ToBytes())


def ParseBuyCar(payload: bytes) -> tuple[int, str, int, int]:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 6:
        return 0, "", 0, 1
    modelId = struct.unpack_from("<H", payload, baseLen)[0]
    nameLen = struct.unpack_from("<I", payload, baseLen + 2)[0]
    nameStart = baseLen + 6
    nameEnd = nameStart + nameLen * 2
    if nameLen > 64 or nameEnd > len(payload):
        return modelId, "", 0, 1
    carName = payload[nameStart:nameEnd].decode("utf-16le", errors="ignore").split("\x00", 1)[0].strip()
    offset = nameEnd + 1
    paintItemId = struct.unpack_from("<I", payload, offset + 4)[0] if offset + 8 <= len(payload) else 0
    firstCarLevel = struct.unpack_from("<H", payload, offset + 8)[0] if offset + 10 <= len(payload) else 1
    return modelId, carName, paintItemId, firstCarLevel or 1


def BuyCarForCharacter(
    char: Optional[Character],
    payload: bytes,
) -> tuple[int, int, str, int, Optional[Car]]:
    modelId, carName, paintItemId, firstCarLevel = ParseBuyCar(payload)
    if not char or modelId <= 0:
        return 3, modelId, carName, paintItemId, None

    if not carName:
        carName = carModelById.get(modelId, (f"Car{modelId}", 1))[0]

    loweredName = carName.lower()
    if any(existing.name.lower() == loweredName for existing in char.cars):
        return 1, modelId, carName, paintItemId, None
    if any(GetCarModelId(existing) == modelId for existing in char.cars):
        return 2, modelId, carName, paintItemId, None

    car = db.AddCar(char, modelId, carName, level=firstCarLevel, paintItemId=paintItemId)
    return 0, modelId, carName, paintItemId, car


def ParseBuyStock(payload: bytes) -> tuple[int, int, list[tuple[int, int]]]:
    offset = PacketBaseLen(payload)
    if len(payload) < offset + 12:
        return 0, 0, []
    stockId, ownerId, count = struct.unpack_from("<III", payload, offset)
    offset += 12
    entries: list[tuple[int, int]] = []
    maxItems = min(count, 64, (len(payload) - offset) // 8)
    for itemOffset in range(offset, offset + maxItems * 8, 8):
        low, high = struct.unpack_from("<II", payload, itemOffset)
        if low:
            entries.append((low, high & 0xFF))
        elif high:
            entries.append((high, -1))
    return stockId, ownerId, entries


def ParseBuyConfirm(payload: bytes) -> tuple[int, int]:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 5:
        return 1, 0
    failed = payload[baseLen]
    stockId = struct.unpack_from("<I", payload, baseLen + 1)[0]
    return failed, stockId


def ResolvePurchaseOwnerId(char: Character, ownerId: int) -> int:
    resolvedId = ResolveInventoryOwnerId(char, ownerId)
    if GetInventorySlotsForOwner(char, resolvedId) > 0:
        return resolvedId
    return char.charId


def ResolvePurchaseSlot(char: Character, ownerId: int, requestedSlot: int) -> Optional[int]:
    resolvedId = ResolvePurchaseOwnerId(char, ownerId)
    slotCount = GetInventorySlotsForOwner(char, resolvedId)
    if slotCount <= 0:
        return None
    if 0 <= requestedSlot < slotCount:
        occupied = any(
            int(item.slot) == requestedSlot and int(item.ownerId or char.charId) == resolvedId
            for item in char.inventory
        )
        if not occupied:
            return requestedSlot
    return FindFirstFreeSlot(char, resolvedId)


def DeliverCashStockForCharacter(
    char: Optional[Character],
    stock: CashStock,
    ownerId: int = 0,
    itemEntries: Optional[list[tuple[int, int]]] = None,
) -> tuple[bool, list[int]]:
    if not char:
        return False, []

    if stock.stockType == 301 and 1 <= stock.storageIndex < storageCount:
        currentDays, currentTicks = char.cashStorages.get(stock.storageIndex, (0, 0))
        newDays, newTicks = ExtendExpireSmallDateTime(currentDays, currentTicks, stock.durationDays)
        char.cashStorages[stock.storageIndex] = (newDays, newTicks)
        db.Save()
        return True, [GetStorageOwnerId(char.charId, stock.storageIndex)]

    targetOwnerId = ResolvePurchaseOwnerId(char, ownerId)
    requestedList = list(itemEntries or [])
    if not requestedList:
        requestedList = [(stock.itemId, -1)] * max(1, int(stock.amount))

    expireDays, expireTicks = ComputeExpireSmallDateTime(stock.durationDays)
    addedItems: list[InventoryItem] = []
    for rawItemId, requestedSlot in requestedList:
        itemId = rawItemId or stock.itemId
        if itemId <= 0:
            continue
        slot = ResolvePurchaseSlot(char, targetOwnerId, requestedSlot)
        if slot is None:
            for prev in addedItems:
                char.inventory.remove(prev)
            return False, []
        opt1, opt2, opt3 = RollItemOptions(itemId)
        maxEndurance = GetItemMaxEndurance(itemId, defaultItemEndurance)
        newItem = InventoryItem(
            slot=slot,
            itemId=itemId,
            count=1,
            ownerId=targetOwnerId,
            option1=opt1,
            option2=opt2,
            option3=opt3,
            endurance=maxEndurance,
            maxEndurance=maxEndurance,
            expireDays=expireDays,
            expireTicks=expireTicks,
        )
        char.inventory.append(newItem)
        addedItems.append(newItem)

    if not addedItems:
        return False, []
    db.Save()
    return True, [targetOwnerId]


def BuyStockForCharacter(char: Optional[Character], payload: bytes) -> tuple[int, int, int, list[int], int]:
    stockId, ownerId, entries = ParseBuyStock(payload)
    itemIds = [itemId for itemId, ignoredSlot in entries]
    if not char or not entries:
        return 1, stockId, ownerId, itemIds, char.charId if char else 0

    targetOwnerId = ResolvePurchaseOwnerId(char, ownerId)
    added = 0
    for itemId, requestedSlot in entries:
        slot = ResolvePurchaseSlot(char, targetOwnerId, requestedSlot)
        if slot is None:
            break
        opt1, opt2, opt3 = RollItemOptions(itemId)
        maxEndurance = GetItemMaxEndurance(itemId, defaultItemEndurance)
        char.inventory.append(
            InventoryItem(
                slot=slot,
                itemId=itemId,
                count=1,
                ownerId=targetOwnerId,
                option1=opt1,
                option2=opt2,
                option3=opt3,
                endurance=maxEndurance,
                maxEndurance=maxEndurance,
            )
        )
        added += 1

    if added:
        db.Save()
    status = 0 if added == len(entries) else 1
    return status, stockId, ownerId, itemIds, targetOwnerId


def ParseInventoryItemAction(payload: bytes) -> tuple[list[tuple[int, int]], int, int, int]:
    if not payload:
        return [], 0, 0, 0
    offset = 9 if payload[0] else 1
    if len(payload) < offset + 4:
        return [], 0, 0, 0
    pairCount = struct.unpack_from("<I", payload, offset)[0]
    offset += 4
    pairs: list[tuple[int, int]] = []
    if pairCount <= 64 and offset + pairCount * 8 <= len(payload):
        for pairOffset in range(offset, offset + pairCount * 8, 8):
            lowWord, itemId = struct.unpack_from("<II", payload, pairOffset)
            pairs.append((lowWord & 0xFF, itemId))
        offset += pairCount * 8
    ownerId = struct.unpack_from("<I", payload, offset)[0] if offset + 4 <= len(payload) else 0
    offset += 4
    slotIndex = payload[offset] if offset < len(payload) else 0
    offset += 1
    packetItemId = struct.unpack_from("<I", payload, offset)[0] if offset + 4 <= len(payload) else 0
    return pairs, ownerId, slotIndex, packetItemId


def RemoveInventoryItems(
    char: Character,
    pairs: list[tuple[int, int]],
    ownerId: int,
    slotIndex: int = 0,
    packetItemId: int = 0,
) -> tuple[list[int], list[tuple[int, int]]]:
    targets = pairs if pairs else ([(slotIndex, packetItemId)] if packetItemId > 0 else [])
    singleEntry = len(targets) == 1
    affectedOwners: list[int] = []
    removedItems: list[tuple[int, int]] = []
    for slot, itemId in targets:
        resolvedItemId = itemId or packetItemId
        target = next(
            (
                item
                for item in char.inventory
                if item.itemId == resolvedItemId
                and item.slot == slot
                and (not ownerId or (item.ownerId or char.charId) == ownerId)
            ),
            None,
        )
        if target is None:
            target = FindItemByUniquePair(char, slot, resolvedItemId)
        if target is None:
            continue

        itemOwnerId = target.ownerId or char.charId
        if itemOwnerId not in affectedOwners:
            affectedOwners.append(itemOwnerId)

        removeQty = max(1, int(target.count)) if (singleEntry and not IsDealItem(target.itemId)) else 1
        removedItems.append((target.itemId, removeQty))
        if target.count > removeQty:
            target.count -= removeQty
        else:
            char.inventory.remove(target)
    return affectedOwners, removedItems


def SellInventoryItemForCharacter(
    char: Optional[Character],
    payload: bytes,
) -> tuple[int, int, list[int]]:
    pairs, ownerId, slotIndex, packetItemId = ParseInventoryItemAction(payload)
    if not char or (not pairs and packetItemId <= 0):
        return 1, 0, []

    affectedOwners, removedItems = RemoveInventoryItems(char, pairs, ownerId, slotIndex, packetItemId)
    if not affectedOwners or not removedItems:
        return 1, 0, []

    earnedMoney = sum(GetItemSellPrice(itemId) * qty for itemId, qty in removedItems)
    if earnedMoney > 0:
        AddCharacterMoney(char, earnedMoney)
    db.Save()
    return 0, earnedMoney, affectedOwners


def DropInventoryItemForCharacter(
    char: Optional[Character],
    payload: bytes,
) -> tuple[int, list[int]]:
    pairs, ownerId, slotIndex, packetItemId = ParseInventoryItemAction(payload)
    if not char or (not pairs and packetItemId <= 0):
        return 1, []

    affectedOwners, removedItems = RemoveInventoryItems(char, pairs, ownerId, slotIndex, packetItemId)
    if not affectedOwners or not removedItems:
        return 1, []

    db.Save()
    return 0, affectedOwners


def ParseMoveInventoryItem(payload: bytes) -> dict[str, int]:
    if len(payload) >= 31:
        longItemId = struct.unpack_from("<I", payload, 9)[0]
        repeatedItemId = struct.unpack_from("<I", payload, 18)[0]
        if longItemId and longItemId == repeatedItemId:
            return {
                "sourceKey": struct.unpack_from("<I", payload, 1)[0],
                "sourceOwnerId": struct.unpack_from("<I", payload, 13)[0],
                "sourceSlot": struct.unpack_from("<I", payload, 5)[0] & 0xFF,
                "itemId": longItemId,
                "targetOwnerId": struct.unpack_from("<I", payload, 22)[0],
                "targetSlot": struct.unpack_from("<I", payload, 26)[0] & 0xFF,
                "detail": payload[30],
            }
    if len(payload) < 23:
        return {
            "sourceKey": 0,
            "sourceOwnerId": 0,
            "sourceSlot": 0,
            "itemId": 0,
            "targetOwnerId": 0,
            "targetSlot": 0,
            "detail": 0,
        }
    return {
        "sourceKey": struct.unpack_from("<I", payload, 1)[0],
        "sourceOwnerId": struct.unpack_from("<I", payload, 5)[0],
        "sourceSlot": payload[9],
        "itemId": struct.unpack_from("<I", payload, 10)[0],
        "targetOwnerId": struct.unpack_from("<I", payload, 14)[0],
        "targetSlot": payload[18],
        "detail": struct.unpack_from("<I", payload, 19)[0],
    }


def ApplyMoveInventoryItem(
    char: Optional[Character],
    payload: bytes,
) -> tuple[int, dict[str, int], bool]:
    move = ParseMoveInventoryItem(payload)
    if not char or not move["itemId"]:
        return 1, move, False

    sourceOwnerId = move["sourceOwnerId"] or char.charId
    targetOwnerId = move["targetOwnerId"] or char.charId
    item = next(
        (
            entry
            for entry in char.inventory
            if entry.itemId == move["itemId"]
            and entry.slot == move["sourceSlot"]
            and (entry.ownerId or char.charId) == sourceOwnerId
        ),
        None,
    )
    if item is None:
        item = next(
            (
                entry
                for entry in char.inventory
                if entry.itemId == move["itemId"]
                and (entry.ownerId or char.charId) == sourceOwnerId
            ),
            None,
        )
    if item is None:
        return 1, move, False

    targetSlotLimit = GetInventorySlotLimit(char, targetOwnerId)
    if targetSlotLimit <= 0 or not (0 <= move["targetSlot"] < targetSlotLimit):
        return 1, move, False

    occupied = next(
        (
            entry
            for entry in char.inventory
            if entry is not item
            and entry.slot == move["targetSlot"]
            and (entry.ownerId or char.charId) == targetOwnerId
        ),
        None,
    )
    if occupied is not None:
        return 1, move, False

    changed = False
    if (item.ownerId or char.charId) != targetOwnerId:
        item.ownerId = targetOwnerId
        changed = True
    if item.slot != move["targetSlot"]:
        item.slot = move["targetSlot"]
        changed = True

    if changed:
        db.Save()
    return 0, move, changed


def ParseEnchantItem(payload: bytes) -> tuple[int, list[int], list[tuple[int, int]]]:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 5:
        return 0, [], []
    mode = payload[baseLen]
    offset = baseLen + 1
    values32: list[int] = []
    pairs: list[tuple[int, int]] = []

    count32 = struct.unpack_from("<I", payload, offset)[0]
    offset += 4
    if count32 <= 64 and offset + count32 * 4 <= len(payload):
        values32 = list(struct.unpack_from(f"<{count32}I", payload, offset))
        offset += count32 * 4
    if offset + 4 <= len(payload):
        count64 = struct.unpack_from("<I", payload, offset)[0]
        offset += 4
        if count64 <= 64 and offset + count64 * 8 <= len(payload):
            for pairOffset in range(offset, offset + count64 * 8, 8):
                slot, itemId = struct.unpack_from("<II", payload, pairOffset)
                pairs.append((slot & 0xFF, itemId))
    return mode, values32, pairs


def FindItemByUniquePair(char: Character, slot: int, itemId: int) -> Optional[InventoryItem]:
    for item in char.inventory:
        if item.itemId == itemId and item.slot == slot:
            return item
    for item in char.inventory:
        if item.itemId == itemId:
            return item
    return None


def ApplyEnchantItem(
    char: Optional[Character],
    payload: bytes,
) -> tuple[bool, int, list[int]]:
    mode, values32, pairs = ParseEnchantItem(payload)
    if not char:
        return False, mode, []

    if mode == 1 and pairs:
        decalSlot, decalItemId = pairs[0]
        decalItem = FindItemByUniquePair(char, decalSlot, decalItemId)
        if decalItem is None and values32:
            targetSlot = 0x14 + values32[0]
            decalItem = next((item for item in char.inventory if item.slot == targetSlot and IsDecalItem(item.itemId)), None)
        if decalItem is None:
            return False, mode, []

        newOptions = [decalItem.option1, decalItem.option2, decalItem.option3]
        affectedOwners = [decalItem.ownerId or char.charId]
        for idx in range(3):
            pairSlot, pairItemId = pairs[1 + idx] if 1 + idx < len(pairs) else (0, 0)
            valPaintId = values32[1 + idx] if 1 + idx < len(values32) else 0
            paintId = pairItemId or valPaintId
            if paintId > 0:
                newOptions[idx] = paintId
                if pairItemId > 0:
                    consumed = FindItemByUniquePair(char, pairSlot, pairItemId)
                    if consumed and consumed is not decalItem:
                        owner = consumed.ownerId or char.charId
                        if owner not in affectedOwners:
                            affectedOwners.append(owner)
                        if consumed.count > 1:
                            consumed.count -= 1
                        else:
                            char.inventory.remove(consumed)

        decalItem.option1, decalItem.option2, decalItem.option3 = newOptions
        db.Save()
        return True, mode, affectedOwners

    matchedItems: list[InventoryItem] = []
    for slot, itemId in pairs:
        if itemId <= 0:
            continue
        found = FindItemByUniquePair(char, slot, itemId)
        if found and found not in matchedItems:
            matchedItems.append(found)

    targetItem = next((item for item in matchedItems if CanRollOptions(item.itemId)), None)
    if targetItem is None and values32:
        for val in values32:
            if CanRollOptions(val):
                targetItem = next((item for item in char.inventory if item.itemId == val), None)
                if targetItem:
                    break
    if targetItem is None:
        return False, mode, []

    targetItem.option1, targetItem.option2, targetItem.option3 = RollItemOptions(targetItem.itemId)
    maxEndurance = GetItemMaxEndurance(targetItem.itemId, defaultItemEndurance)
    targetItem.maxEndurance = maxEndurance
    targetItem.endurance = maxEndurance
    db.Save()
    return True, mode, [targetItem.ownerId or char.charId]


def ParseFieldPosition(payload: bytes) -> Optional[tuple[int, float, float, float, int]]:
    if not payload:
        return None
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 16:
        return None
    fieldId = struct.unpack_from("<I", payload, baseLen)[0]
    x, y, z = struct.unpack_from("<fff", payload, baseLen + 4)
    if abs(x) < 0.0001 and abs(y) < 0.0001 and abs(z) < 0.0001:
        return None
    warpFlag = payload[baseLen + 16] if len(payload) > baseLen + 16 else 0
    return fieldId, x, y, z, warpFlag


def BuildPrMoveField(status: int = 0, fieldId: int = 0) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(status)
    w.WriteU32(fieldId)
    return BuildPacket(Packet.PrMoveField, w.ToBytes())


persistentFieldMapIds = frozenset((0x0000, 0x1001, 0x1002, 0x1003))


def SaveCharacterPosition(
    char: Optional[Character],
    payload: bytes,
    *,
    saveNow: bool = False,
) -> Optional[tuple[int, float, float, float, int]]:
    position = ParseFieldPosition(payload)
    if not char or position is None:
        return position
    fieldId, x, y, z, ignoredWarpFlag = position
    mapId = (fieldId >> 16) & 0xFFFF
    raceHub = GetRaceHub()

    if mapId not in persistentFieldMapIds or raceHub.IsCharInRace(char.charId):
        return position
    prevMapId = (char.townId >> 16) & 0xFFFF
    if fieldId:
        char.townId = fieldId
    char.lastX, char.lastY, char.lastZ = x, y, z
    if saveNow or prevMapId != mapId:
        db.Save()
    else:
        db.ScheduleSave()
    return position


def ParsePlayCarMove(payload: bytes) -> int:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 8:
        return 0
    return struct.unpack_from("<Q", payload, baseLen)[0]


def ApplyPlayCarMove(char: Optional[Character], payload: bytes) -> tuple[int, int, int, int]:
    distanceDelta = ParsePlayCarMove(payload)
    if not char or distanceDelta <= 0 or distanceDelta > 100000:
        return distanceDelta, 0, 0, 0
    car = GetSelectedCar(char)
    oldMileage = car.mileage if car else char.totalMileage
    if car:
        car.mileage += distanceDelta
    char.totalMileage += distanceDelta
    newMileage = car.mileage if car else char.totalMileage
    baseUserExp, baseCarExp = ComputeMileageBonusExp(oldMileage, newMileage)
    grantedUserExp = 0
    grantedCarExp = 0
    if baseUserExp > 0 or baseCarExp > 0:
        grantedUserExp = AddUserExp(char, baseUserExp)
        grantedCarExp = AddCarExp(car, baseCarExp)
        db.Save()
    else:
        db.ScheduleSave()
    return distanceDelta, newMileage, grantedUserExp, grantedCarExp


def ParseSetLastTown(payload: bytes) -> int:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 2:
        return 0
    return struct.unpack_from("<H", payload, baseLen)[0]


def SaveCharacterLastTown(char: Optional[Character], payload: bytes) -> int:
    lastTown = ParseSetLastTown(payload)
    if char and lastTown:
        char.lastTown = lastTown
        db.Save()
    return lastTown


def ParseUpdateMaxCombo(payload: bytes) -> tuple[int, int]:
    baseLen = PacketBaseLen(payload)
    if len(payload) >= baseLen + 2:
        return 0, struct.unpack_from("<H", payload, baseLen)[0]
    return 1, 0


def ApplyUpdateMaxCombo(char: Optional[Character], payload: bytes) -> tuple[int, int, int]:
    requestStatus, combo = ParseUpdateMaxCombo(payload)
    if not char or requestStatus != 0:
        return 0, requestStatus, combo
    if combo > char.combo:
        char.combo = combo
        db.Save()
        return 1, requestStatus, char.combo
    return 0, requestStatus, char.combo


dealShopStocks: dict[tuple[int, int], int] = {}


def GetDealShopStock(dealShopId: int, itemId: int) -> int:
    key = (int(dealShopId), int(itemId))
    stock = dealShopStocks.get(key)
    if stock is None:
        stock = defaultDealShopStock
        dealShopStocks[key] = stock
    return stock


def SetDealShopStock(dealShopId: int, itemId: int, stock: int) -> int:
    clamped = max(0, min(defaultDealShopStock, int(stock)))
    dealShopStocks[(int(dealShopId), int(itemId))] = clamped
    return clamped


def BuildPcUpdateDealClient(dealShopIds: list[int]) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(dealShopIds))
    for dealShopId in dealShopIds:
        w.WriteU32(int(dealShopId) & 0xFFFFFFFF)
    return BuildPacket(Packet.PcUpdateDealClient, w.ToBytes())


def BuildPcUpdateDealItem(dealItemIds: list[int]) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(dealItemIds))
    for itemId in dealItemIds:
        w.WriteU32(int(itemId) & 0xFFFFFFFF)
    return BuildPacket(Packet.PcUpdateDealItem, w.ToBytes())


def BuildPcAddDealClient(dealShopIds: list[int]) -> bytes:
    shops = [shop for shopId in dealShopIds if (shop := GetDealShop(shopId)) is not None]
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(shops))
    for shop in shops:
        splinePoints = BuildDealShopSpline(shop)
        w.WriteU64(MakeDealClientObjectId(shop.dealShopId))
        w.WriteU32(shop.dealShopId)
        w.WriteF32(shop.x)
        w.WriteF32(shop.y)
        w.WriteF32(shop.z)
        w.WriteU32(len(splinePoints))
        for px, py, pz in splinePoints:
            w.WriteF32(px)
            w.WriteF32(py)
            w.WriteF32(pz)
        w.WriteU8(1)
        w.WriteU32(0)
    return BuildPacket(Packet.PcAddDealClient, w.ToBytes())


def BuildPcDelDealClient(dealShopIds: list[int]) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(len(dealShopIds))
    for dealShopId in dealShopIds:
        w.WriteU64(MakeDealClientObjectId(dealShopId))
    return BuildPacket(Packet.PcDelDealClient, w.ToBytes())


def BuildPcAddLuckySpotPackets(entries: list[tuple[LuckySpotDef, int]]) -> list[bytes]:
    packets: list[bytes] = []
    for idx in range(0, len(entries), luckySpotAddChunkSize):
        chunk = entries[idx : idx + luckySpotAddChunkSize]
        w = PacketWriter()
        w.WriteU8(0)
        w.WriteU32(len(chunk))
        for spot, coinType in chunk:
            w.WriteU64(spot.objectId)
            w.WriteF32(spot.x)
            w.WriteF32(spot.y)
            w.WriteF32(spot.heightOffset)
            w.WriteU8(coinType)
        packets.append(BuildPacket(Packet.PcAddLuckySpot, w.ToBytes()))
    return packets


def BuildPcDelLuckySpotPackets(objectIds: list[int]) -> list[bytes]:
    packets: list[bytes] = []
    for idx in range(0, len(objectIds), luckySpotDelChunkSize):
        chunk = objectIds[idx : idx + luckySpotDelChunkSize]
        w = PacketWriter()
        w.WriteU8(0)
        w.WriteU32(len(chunk))
        for objectId in chunk:
            w.WriteU64(objectId)
        packets.append(BuildPacket(Packet.PcDelLuckySpot, w.ToBytes()))
    return packets


def ParseGoqEatLuckySpot(payload: bytes) -> tuple[int, int]:
    if not payload:
        return 0, 0
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 9:
        return 0, 0
    objectId, grade = struct.unpack_from("<QB", payload, baseLen)
    return objectId, grade


def BuildGorEatLuckySpot(
    objectId: int,
    success: bool,
    coinType: int,
    scaleTier: int,
    amount: int,
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU64(objectId)
    w.WriteU8(1 if success else 0)
    w.WriteU8(int(coinType) & 0xFF)
    w.WriteU8(int(scaleTier) & 0xFF)
    w.WriteBytes(struct.pack("<i", int(amount)))
    return BuildPacket(Packet.GorEatLuckySpot, w.ToBytes())


def BuildPrTalkDealClient(
    dealShopId: int,
    shopName: str,
    greeting: str,
    canTrade: bool = True,
    hasQuest: bool = False,
    waitSeconds: int = 0,
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(int(dealShopId) & 0xFFFFFFFF)
    w.WriteUtf16String(shopName)
    w.WriteUtf16String("")
    w.WriteUtf16String(greeting)
    w.WriteU8(1 if canTrade else 0)
    w.WriteU8(1 if hasQuest else 0)
    w.WriteU32(max(0, int(waitSeconds)) & 0xFFFFFFFF)
    return BuildPacket(Packet.PrTalkDealClient, w.ToBytes())


def WriteDealItemEntry(
    w: PacketWriter,
    itemId: int,
    price: int,
    stockCount: int,
    extra: int = 0,
    flag: int = 0,
) -> None:
    w.WriteU32(int(itemId) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(price)) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(stockCount)) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(extra)) & 0xFFFFFFFF)
    w.WriteU8(int(flag) & 0xFF)


def BuildPrGetDealItem(
    dealShopId: int,
    sellEntries: list[tuple[int, int, int, int, int]],
    buyEntries: list[tuple[int, int, int, int, int]],
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(int(dealShopId) & 0xFFFFFFFF)
    w.WriteU32(len(sellEntries))
    for itemId, price, stockCount, extra, flag in sellEntries:
        WriteDealItemEntry(w, itemId, price, stockCount, extra, flag)
    w.WriteU32(len(buyEntries))
    for itemId, price, stockCount, extra, flag in buyEntries:
        WriteDealItemEntry(w, itemId, price, stockCount, extra, flag)
    return BuildPacket(Packet.PrGetDealItem, w.ToBytes())


def BuildPrDealBuyItem(
    status: int,
    itemId: int,
    paidCost: int,
    remainingStock: int,
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(int(status) & 0xFFFFFFFF)
    w.WriteU32(int(itemId) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(paidCost)) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(remainingStock)) & 0xFFFFFFFF)
    return BuildPacket(Packet.PrDealBuyItem, w.ToBytes())


def BuildPrDealSellItem(
    status: int,
    itemId: int,
    sellPrice: int,
    profit: int,
) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(int(status) & 0xFFFFFFFF)
    w.WriteU32(int(itemId) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(sellPrice)) & 0xFFFFFFFF)
    w.WriteU32(max(0, int(profit)) & 0xFFFFFFFF)
    w.WriteU32(0)
    return BuildPacket(Packet.PrDealSellItem, w.ToBytes())


def BuildPrDealPickItem(itemId: int, isPick: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(int(itemId) & 0xFFFFFFFF)
    w.WriteU8(int(isPick) & 0xFF)
    return BuildPacket(Packet.PrDealPickItem, w.ToBytes())


def BuildPrGetDealQuest(dealShopId: int) -> bytes:
    w = PacketWriter()
    w.WriteU8(0)
    w.WriteU32(int(dealShopId) & 0xFFFFFFFF)
    w.WriteU32(0)
    return BuildPacket(Packet.PrGetDealQuest, w.ToBytes())


def ParseGetDealItem(payload: bytes) -> tuple[int, list[int]]:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 8:
        return ReadBaseU32(payload), []
    dealShopId, count = struct.unpack_from("<II", payload, baseLen)
    itemsOffset = baseLen + 8
    maxCount = min(count, 128, (len(payload) - itemsOffset) // 4)
    itemIds = list(struct.unpack_from(f"<{maxCount}I", payload, itemsOffset)) if maxCount > 0 else []
    return dealShopId, itemIds


def ParseDealBuyItem(payload: bytes) -> tuple[int, int, int, int]:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 13:
        return 0, 0, 0, 0
    dealShopId, itemId, ownerId = struct.unpack_from("<III", payload, baseLen)
    slot = payload[baseLen + 12]
    return dealShopId, itemId, ownerId, slot


def ParseDealSellItem(payload: bytes) -> tuple[int, int, int, int, int]:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 21:
        return 0, 0, 0, 0, 0
    dealShopId, itemId, ownerId = struct.unpack_from("<III", payload, baseLen)
    slot = payload[baseLen + 12]
    uniqueId = struct.unpack_from("<Q", payload, baseLen + 13)[0]
    return dealShopId, itemId, ownerId, slot, uniqueId


def ParseDealPickItem(payload: bytes) -> tuple[int, int, int, int]:
    baseLen = PacketBaseLen(payload)
    if len(payload) < baseLen + 5:
        return 0, 0, 0, 0
    itemId = struct.unpack_from("<I", payload, baseLen)[0]
    isPick = payload[baseLen + 4]
    ownerId = struct.unpack_from("<I", payload, baseLen + 5)[0] if len(payload) >= baseLen + 9 else 0
    slot = payload[baseLen + 9] if len(payload) >= baseLen + 10 else 0
    return itemId, isPick, ownerId, slot


def BuildDealItemLists(
    char: Optional[Character],
    dealShopId: int,
    requestedItemIds: list[int],
) -> tuple[list[tuple[int, int, int, int, int]], list[tuple[int, int, int, int, int]]]:
    shop = GetDealShop(dealShopId)
    if not shop:
        return [], []

    sellEntries: list[tuple[int, int, int, int, int]] = []
    for itemId in shop.sellItemIds:
        price = ComputeDealBuyPrice(itemId)
        if price <= 0:
            continue
        stock = GetDealShopStock(shop.dealShopId, itemId)
        sellEntries.append((itemId, price, stock, price, 0))

    buyCandidateIds: list[int] = []
    for itemId in requestedItemIds:
        if IsDealItem(itemId) and itemId not in buyCandidateIds:
            buyCandidateIds.append(itemId)
    if char:
        for invItem in char.inventory:
            if IsDealItem(invItem.itemId) and invItem.itemId not in buyCandidateIds:
                buyCandidateIds.append(invItem.itemId)
    for itemId in shop.sellItemIds:
        if IsDealItem(itemId) and itemId not in buyCandidateIds:
            buyCandidateIds.append(itemId)

    buyEntries: list[tuple[int, int, int, int, int]] = []
    for itemId in buyCandidateIds:
        sellPrice, profit, ignoredCharExp, ignoredCarExp = ComputeDealSellQuote(shop, itemId)
        if sellPrice > 0:
            buyEntries.append((itemId, sellPrice, 0, profit, 0))
    return sellEntries, buyEntries


def BuyDealItemForCharacter(
    char: Optional[Character],
    payload: bytes,
) -> tuple[int, int, int, int, int, int]:
    dealShopId, itemId, ownerId, requestedSlot = ParseDealBuyItem(payload)
    shop = GetDealShop(dealShopId)
    if not char or not shop or itemId not in shop.sellItemIds or not IsDealItem(itemId):
        return 1, dealShopId, itemId, 0, 0, 0

    stock = GetDealShopStock(shop.dealShopId, itemId)
    price = ComputeDealBuyPrice(itemId)
    if stock <= 0 or price <= 0 or ClampCharacterMoney(char.money) < price:
        return 1, dealShopId, itemId, 0, stock, 0

    targetOwnerId = ResolveInventoryOwnerId(char, ownerId)
    slotCount = GetInventorySlotsForOwner(char, targetOwnerId)
    if slotCount <= 0:
        return 1, dealShopId, itemId, 0, stock, 0

    targetSlot = requestedSlot if 0 <= requestedSlot < slotCount else FindFirstFreeSlot(char, targetOwnerId)
    if targetSlot is None:
        return 1, dealShopId, itemId, 0, stock, 0

    maxStack = GetDealItemMaxStack(itemId)
    existing = next(
        (
            entry
            for entry in char.inventory
            if entry.slot == targetSlot and (entry.ownerId or char.charId) == targetOwnerId
        ),
        None,
    )
    if existing is not None:
        if existing.itemId != itemId or existing.count >= maxStack:
            return 1, dealShopId, itemId, 0, stock, 0
        existing.count += 1
    else:
        maxEndurance = GetItemMaxEndurance(itemId, defaultItemEndurance)
        char.inventory.append(
            InventoryItem(
                slot=targetSlot,
                itemId=itemId,
                count=1,
                ownerId=targetOwnerId,
                endurance=maxEndurance,
                maxEndurance=maxEndurance,
            )
        )

    AddCharacterMoney(char, -price)
    remainingStock = SetDealShopStock(shop.dealShopId, itemId, stock - 1)
    db.Save()
    return 0, dealShopId, itemId, price, remainingStock, targetOwnerId


def SellDealItemForCharacter(
    char: Optional[Character],
    payload: bytes,
) -> tuple[int, int, int, int, int, int, bool]:
    dealShopId, itemId, ownerId, slot, uniqueId = ParseDealSellItem(payload)
    shop = GetDealShop(dealShopId)
    if not char or not shop or not IsDealItem(itemId):
        return 1, dealShopId, itemId, 0, 0, 0, False

    targetOwnerId = ResolveInventoryOwnerId(char, ownerId)
    target = next(
        (
            entry
            for entry in char.inventory
            if entry.itemId == itemId
            and entry.slot == slot
            and (entry.ownerId or char.charId) == targetOwnerId
        ),
        None,
    )
    if target is None:
        fallbackSlot = uniqueId & 0xFF
        target = FindItemByUniquePair(char, fallbackSlot, itemId)
    if target is None:
        return 1, dealShopId, itemId, 0, 0, 0, False

    sellPrice, profit, charExp, carExp = ComputeDealSellQuote(shop, itemId)
    if sellPrice <= 0:
        return 1, dealShopId, itemId, 0, 0, 0, False

    basePrice = max(0, sellPrice - profit)
    bonusProfit = ApplyRainBonus(profit)
    finalSellPrice = basePrice + bonusProfit

    actualOwnerId = target.ownerId or char.charId
    if target.count > 1:
        target.count -= 1
    else:
        char.inventory.remove(target)

    AddCharacterMoney(char, finalSellPrice)
    selectedCar = GetSelectedCar(char)
    ignoredUserExp, ignoredCarExp, usedRelax = GrantExpWithBonuses(
        char,
        selectedCar,
        charExp,
        carExp,
        applyBonusTime=True,
        applyRelax=True,
    )
    if itemId in shop.sellItemIds:
        SetDealShopStock(shop.dealShopId, itemId, GetDealShopStock(shop.dealShopId, itemId) + 1)
    db.Save()
    return 0, dealShopId, itemId, finalSellPrice, bonusProfit, actualOwnerId, usedRelax


def AddCheatItemToCharacter(char: Character, itemId: int) -> bool:
    resolvedItemId = int(itemId)
    if resolvedItemId <= 0:
        return False
    targetOwnerId = char.charId
    if IsDealItem(resolvedItemId):
        maxStack = GetDealItemMaxStack(resolvedItemId)
        for existing in char.inventory:
            if (
                existing.itemId == resolvedItemId
                and (existing.ownerId or char.charId) == targetOwnerId
                and existing.count < maxStack
            ):
                existing.count += 1
                return True
    freeSlot = FindFirstFreeSlot(char, targetOwnerId)
    if freeSlot is None:
        return False
    maxEndurance = GetItemMaxEndurance(resolvedItemId, defaultItemEndurance)
    opt1, opt2, opt3 = RollItemOptions(resolvedItemId) if CanRollOptions(resolvedItemId) else (0, 0, 0)
    char.inventory.append(
        InventoryItem(
            slot=freeSlot,
            itemId=resolvedItemId,
            count=1,
            ownerId=targetOwnerId,
            option1=opt1,
            option2=opt2,
            option3=opt3,
            endurance=maxEndurance,
            maxEndurance=maxEndurance,
        )
    )
    return True


activeGameSessions: set["GameSession"] = set()


def FindOnlineGameSessionByCharId(charId: int) -> Optional["GameSession"]:
    if charId <= 0:
        return None
    for session in list(activeGameSessions):
        if session.writer.is_closing():
            continue
        if session.character and session.character.charId == charId:
            return session
    return None


class GameSession:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.buffer = PacketBuffer()
        self.account: Optional[Account] = None
        self.character: Optional[Character] = None
        self.pendingCharacterName: Optional[str] = None
        self.pendingCashBuy: Optional[tuple[CashStock, int, list[tuple[int, int]]]] = None
        self.gameAgentListSent = False
        self.bonusEventSent = False
        self.dealFieldSpawned = False
        self.currentFieldId = 0
        self.stalkingCharId = 0
        self.spawnedLuckySpots: dict[int, int] = {}
        self.luckySpotCooldowns: dict[int, float] = {}
        peer = writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if peer else "?"

    def Send(self, data: bytes) -> None:
        if self.writer.is_closing():
            raise ConnectionResetError(f"connection already closing for {self.peer}")
        self.writer.write(data)

    def ResolveActiveAccount(self, *, forceReload: bool = False) -> Optional[Account]:
        if not self.account:
            return None
        liveAccount = db.GetAccount(self.account.accountId, forceReload=forceReload)
        if liveAccount is not None:
            self.account = liveAccount
        return self.account

    def IsAdminSession(self) -> bool:
        account = self.ResolveActiveAccount(forceReload=True)
        return bool(account and int(account.accountState) == adminAccountState)

    def ResolveActiveCharacter(self) -> Optional[Character]:
        char = self.character
        account = self.ResolveActiveAccount()
        if account:
            preferredId = account.selectedCharId or (char.charId if char else 0)
            char = ResolveAccountCharacter(account, preferredId) or char
        if not char:
            char = db.LatestCharacter()
        if char:
            self.character = char
        return char

    def WriteSkillUpdate(self, reason: str, char: Optional[Character] = None) -> None:
        targetChar = char or self.character
        try:
            response = BuildPcUpdateSkill(targetChar)
            self.Send(response)
        except Exception as err:
            logger.exception("Failed to send PcUpdateSkill for %s: %s", self.peer, err)
            return
        logger.info(
            "SENT PcUpdateSkill on game socket reason=%s count=%d responseLen=%d to %s",
            reason,
            len(targetChar.skills) if targetChar is not None else len(defaultSkills),
            len(response),
            self.peer,
        )

    def SendQuestState(self, char: Optional[Character]) -> None:
        if not char or self.writer.is_closing():
            return
        try:
            self.Send(BuildPcUpdateQuestList(char))
        except (ConnectionResetError, BrokenPipeError):
            pass

    def WriteInventoryUpdate(self, reason: str, char: Optional[Character] = None) -> None:
        char = char or self.character or db.LatestCharacter()
        if char:
            self.character = char

        ownerIds: list[int] = []
        if char:
            ownerIds.append(char.charId)
            selectedCar = GetSelectedCar(char)
            selectedCarId = selectedCar.carId if selectedCar else char.selectedCarId
            if selectedCarId and selectedCarId not in ownerIds:
                ownerIds.append(selectedCarId)
            trunkOwnerId = GetCarTrunkOwnerId(selectedCarId)
            if trunkOwnerId and trunkOwnerId not in ownerIds:
                ownerIds.append(trunkOwnerId)
        if not ownerIds:
            ownerIds = [0]

        try:
            totalLen = 0
            for ownerId in ownerIds:
                response = BuildPcUpdateInventory(char, ownerId)
                self.Send(response)
                totalLen += len(response)
        except Exception as err:
            logger.exception("Failed to send PcUpdateInventory for %s: %s", self.peer, err)
            return

        logger.info(
            "SENT PcUpdateInventory on game socket reason=%s selectedId=%s owners=%s totalLen=%d to %s",
            reason,
            char.charId if char else None,
            ownerIds,
            totalLen,
            self.peer,
        )

    def SendGameAgentList(self, reason: str) -> bool:
        if self.gameAgentListSent:
            return False
        if self.writer.is_closing():
            logger.info("SKIP PcGameAgentList reason=%s: connection closing for %s", reason, self.peer)
            return False
        raceAgentId, trafficId, chatId, messengerId = ResolveGameAgentIds()
        agentList = BuildPcGameAgentList(
            raceAgentId=raceAgentId,
            trafficAgentId=trafficId,
            chatAgentId=chatId,
            messengerAgentId=messengerId,
        )
        try:
            self.Send(agentList)
        except (ConnectionResetError, BrokenPipeError):
            logger.info("SKIP PcGameAgentList reason=%s: connection lost for %s", reason, self.peer)
            return False
        self.gameAgentListSent = True
        logger.info(
            "SENT PcGameAgentList reason=%s len=%d race=%d(127.0.0.1:2181) traffic=%d(127.0.0.1:2182) chat=%d(127.0.0.1:2183) messenger=%d(127.0.0.1:2184) to %s",
            reason,
            len(agentList),
            raceAgentId,
            trafficId,
            chatId,
            messengerId,
            self.peer,
        )
        return True

    def SendBonusEventState(self, reason: str) -> bool:
        if not bonusTimeActive or self.bonusEventSent or self.writer.is_closing():
            return False
        self.Send(BuildPcUpdateBonusEvent())
        self.bonusEventSent = True
        logger.info(
            "SENT PcUpdateBonusEvent reason=%s expRate=%.2f rainRate=%.2f to %s",
            reason,
            bonusTimeExpRate,
            bonusTimeRainRate,
            self.peer,
        )
        return True

    def SendDealState(self, char: Optional[Character], *, spawnWorld: bool = False) -> None:
        if not char or self.writer.is_closing():
            return
        try:
            self.Send(BuildPcUpdateDealClient(char.dealClients))
            self.Send(BuildPcUpdateDealItem(char.dealItems))
            if spawnWorld and char.dealClients:
                self.Send(BuildPcAddDealClient(char.dealClients))
                self.dealFieldSpawned = True
        except (ConnectionResetError, BrokenPipeError):
            pass

    def ClearLuckySpots(self, *, sendDelete: bool = False) -> None:
        if not self.spawnedLuckySpots:
            return
        objectIds = list(self.spawnedLuckySpots)
        self.spawnedLuckySpots.clear()
        if not sendDelete or self.writer.is_closing():
            return
        try:
            for pkt in BuildPcDelLuckySpotPackets(objectIds):
                self.Send(pkt)
        except (ConnectionResetError, BrokenPipeError):
            pass

    def SyncLuckySpots(self, x: float, y: float, *, inSeoulTown: bool) -> None:
        if self.writer.is_closing():
            return
        if not inSeoulTown:
            self.ClearLuckySpots(sendDelete=True)
            return

        now = time.monotonic()
        if self.luckySpotCooldowns:
            expiredIds = [oid for oid, readyAt in self.luckySpotCooldowns.items() if now >= readyAt]
            for oid in expiredIds:
                del self.luckySpotCooldowns[oid]

        despawnSq = luckySpotDespawnRadius * luckySpotDespawnRadius
        toDelete: list[int] = []
        for oid in list(self.spawnedLuckySpots):
            spot = GetLuckySpotByObjectId(oid)
            if spot is None:
                self.spawnedLuckySpots.pop(oid, None)
                toDelete.append(oid)
                continue
            dx = spot.x - x
            dy = spot.y - y
            if dx * dx + dy * dy > despawnSq:
                self.spawnedLuckySpots.pop(oid, None)
                toDelete.append(oid)

        nearbySpots = QueryLuckySpotsInRadius(x, y, luckySpotSpawnRadius)
        toAdd: list[tuple[LuckySpotDef, int]] = []
        for spot in nearbySpots:
            oid = spot.objectId
            if oid in self.spawnedLuckySpots or oid in self.luckySpotCooldowns:
                continue
            coinType = RollLuckySpotCoinType()
            self.spawnedLuckySpots[oid] = coinType
            toAdd.append((spot, coinType))

        try:
            if toDelete:
                for pkt in BuildPcDelLuckySpotPackets(toDelete):
                    self.Send(pkt)
            if toAdd:
                for pkt in BuildPcAddLuckySpotPackets(toAdd):
                    self.Send(pkt)
        except (ConnectionResetError, BrokenPipeError):
            pass

    def SendSelectCharacterReply(self, rawCharId: int, char: Character) -> None:
        try:
            self.spawnedLuckySpots.clear()
            self.luckySpotCooldowns.clear()
            response = BuildPrSelectCharacter(True, char)
            self.Send(response)
            logger.info(
                "PqSelectCharacter rawId=%d selectedId=%d name=%r responseLen=%d from %s",
                rawCharId,
                char.charId,
                char.name,
                len(response),
                self.peer,
            )
            self.WriteSkillUpdate("selectCharacter", char)
            self.WriteInventoryUpdate("selectCharacter", char)
            self.SendDealState(char, spawnWorld=False)
            self.SendQuestState(char)
            self.bonusEventSent = False
            self.SendBonusEventState("selectCharacter")
            if self.writer.is_closing():
                return
            if self.account:
                ArmUdpEnterKey(self.account.accountId, "selectCharacter")
            self.SendGameAgentList("selectCharacter")
        except (ConnectionResetError, BrokenPipeError):
            logger.info("Select character response aborted: connection lost for %s", self.peer)

    def SendNewCharacterReply(self, success: bool, char: Optional[Character], reason: str) -> None:
        try:
            response = BuildPrNewCharacter(success, char)
            self.Send(response)
            logger.info(
                "SENT PrNewCharacter len=%d class=0x%08X success=%s charId=%s reason=%s to %s",
                len(response),
                Packet.PrNewCharacter,
                success,
                char.charId if char else None,
                reason,
                self.peer,
            )
        except (ConnectionResetError, BrokenPipeError):
            logger.info("New character response aborted: connection lost for %s", self.peer)

    def SendExistingCharacterList(self) -> None:
        try:
            if not self.account or not self.account.characters:
                return
            response = BuildPrCharacterList(self.account.characters)
            self.Send(response)
            selectedChar = ResolveAccountCharacter(self.account)
            selectedCar = GetSelectedCar(selectedChar) if selectedChar else None
            logger.info(
                "SENT existing character list len=%d count=%d selected=%s carId=%s model=%s grade=%s to %s",
                len(response),
                len(self.account.characters),
                self.account.selectedCharId,
                selectedCar.carId if selectedCar else None,
                GetCarModelId(selectedCar) if selectedCar else None,
                GetCarGrade(selectedCar) if selectedCar else None,
                self.peer,
            )
        except (ConnectionResetError, BrokenPipeError):
            logger.info("Existing character list aborted: connection lost for %s", self.peer)

    async def Run(self) -> None:
        logger.info("Client connected: %s", self.peer)
        activeGameSessions.add(self)
        try:
            firstAccept = BuildPcFirstAccept()
            self.Send(firstAccept)
            await self.writer.drain()
            logger.info(
                "SENT PcFirstAccept len=%d class=0x%08X to %s",
                len(firstAccept),
                Packet.PcFirstAccept,
                self.peer,
            )
            while True:
                data = await asyncio.wait_for(self.reader.read(4096), timeout=300.0)
                if not data:
                    break
                self.buffer.Feed(data)
                for packetType, payload in self.buffer.ReadPackets():
                    self.HandlePacket(packetType, payload)
                await self.writer.drain()
        except asyncio.TimeoutError:
            logger.info("Client timeout: %s", self.peer)
        except ConnectionResetError:
            pass
        except Exception as err:
            logger.exception("Session error (%s): %s", self.peer, err)
        finally:
            activeGameSessions.discard(self)
            self.stalkingCharId = 0
            if self.character:
                disconnectedCharId = self.character.charId
                for other in list(activeGameSessions):
                    if other.stalkingCharId == disconnectedCharId:
                        other.stalkingCharId = 0
                        try:
                            other.Send(BuildPcStopUserStalk())
                        except (ConnectionResetError, BrokenPipeError):
                            pass
                MarkCharacterLogout(self.character)
                db.Save()
            logger.info("Client disconnected: %s", self.peer)
            self.writer.close()

    def HandlePacket(self, packetType: int, payload: bytes) -> None:
        name = GetPacketName(packetType)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "RECV %s class=0x%08X bodyLen=%d head=%s from %s",
                name,
                packetType,
                len(payload),
                payload[:32].hex(" "),
                self.peer,
            )

        if packetType == Packet.PqFirstPacket:
            self.OnFirstPacket(payload)
        elif packetType == Packet.PqUserLogin:
            self.OnUserLogin(payload)
        elif packetType == Packet.PqCheckExistCharacter:
            self.OnCheckExistCharacter(payload)
        elif packetType == Packet.PqNewCharacter:
            self.OnNewCharacter(payload)
        elif packetType == Packet.PqDelCharacter:
            self.OnDeleteCharacter(payload)
        elif packetType == Packet.PqSelectCharacter:
            self.OnSelectCharacter(payload)
        elif packetType == Packet.PqGetCarList:
            self.OnGetCarList(payload)
        elif packetType == Packet.PqGetCarInfo:
            self.OnGetCarInfo(payload)
        elif packetType == Packet.PqSelectCar:
            self.OnSelectCar(payload)
        elif packetType == Packet.PqBuyCar:
            self.OnBuyCar(payload)
        elif packetType == Packet.PqGetInventory:
            self.OnGetInventory(payload)
        elif packetType == Packet.PqBuyStock:
            self.OnBuyStock(payload)
        elif packetType == Packet.PcBuyConfirm:
            self.OnBuyConfirm(payload)
        elif packetType == Packet.PqSellInventoryItem:
            self.OnSellInventoryItem(payload)
        elif packetType == Packet.PqDropInventoryItem:
            self.OnDropInventoryItem(payload)
        elif packetType == Packet.PqMoveInventoryItem:
            self.OnMoveInventoryItem(payload)
        elif packetType == Packet.PqDrawStorageItem:
            self.OnDrawStorageItem(payload)
        elif packetType == Packet.PqEnchantItem:
            self.OnEnchantItem(payload)
        elif packetType == Packet.PqMoveField:
            self.OnMoveField(payload)
        elif packetType == Packet.PcPlayCarMove:
            self.OnPlayCarMove(payload)
        elif packetType == Packet.PqSetLastTown:
            self.OnSetLastTown(payload)
        elif packetType == Packet.PqUpdateMaxCombo:
            self.OnUpdateMaxCombo(payload)
        elif packetType == Packet.PqEnterField:
            self.OnEnterField(payload)
        elif packetType == Packet.PqLeaveField:
            self.dealFieldSpawned = False
            self.currentFieldId = 0
            self.ClearLuckySpots(sendDelete=False)
            logger.info("PqLeaveField on game socket from %s", self.peer)
        elif packetType == Packet.GoqEatLuckySpot:
            self.OnEatLuckySpot(payload)
        elif packetType == Packet.PqTalkDealClient:
            self.OnTalkDealClient(payload)
        elif packetType == Packet.PqGetDealItem:
            self.OnGetDealItem(payload)
        elif packetType == Packet.PqDealBuyItem:
            self.OnDealBuyItem(payload)
        elif packetType == Packet.PqDealSellItem:
            self.OnDealSellItem(payload)
        elif packetType == Packet.PqDealPickItem:
            self.OnDealPickItem(payload)
        elif packetType == Packet.PqGetDealQuest:
            self.OnGetDealQuest(payload)
        elif packetType == Packet.QqAbandon:
            self.OnAbandonQuest(payload)
        elif packetType == Packet.PqCheatCode:
            self.OnCheatCode(payload)
        elif packetType == Packet.PqUserStalk:
            self.OnUserStalk(payload)
        elif packetType == Packet.PqStopUserStalk:
            self.OnStopUserStalk()
        elif packetType == Packet.PqEnterChannel:
            self.OnEnterChannel(payload)
        elif packetType == Packet.PcChatMsg:
            self.OnChatMsg(payload)
        elif packetType == Packet.PqTimeSync:
            self.OnTimeSync(payload)
        elif packetType == Packet.PqUpdateCharacterState:
            self.OnUpdateCharacterState()
        elif packetType == Packet.PqKeepAlive:
            pass
        else:
            logger.warning(
                "Unhandled packet class=0x%08X name=%s len=%d head=%s",
                packetType,
                name,
                len(payload),
                payload[:64].hex(" "),
            )

    def OnFirstPacket(self, payload: bytes) -> None:
        if len(payload) >= 5:
            baseFlag = payload[0]
            field20 = struct.unpack_from("<I", payload, 1)[0]
            logger.info(
                "PqFirstPacket from %s bodyLen=%d base=%d field20=0x%08X/%d",
                self.peer,
                len(payload),
                baseFlag,
                field20,
                field20,
            )
        else:
            logger.info("PqFirstPacket from %s bodyLen=%d", self.peer, len(payload))
        response = BuildPrFirstPacket()
        self.Send(response)
        logger.info(
            "SENT PrFirstPacket len=%d class=0x%08X status=0 version=0x052D to %s",
            len(response),
            Packet.PrFirstPacket,
            self.peer,
        )

    def OnUserLogin(self, payload: bytes) -> None:
        if len(payload) < 32:
            logger.warning("Malformed PqUserLogin from %s", self.peer)
            self.Send(BuildPrUserLogin(None, False))
            return
        username = ExtractLoginUsername(payload)
        logger.info("PqUserLogin user=%r from %s", username, self.peer)
        self.account = db.Authenticate(username)
        response = BuildPrUserLogin(self.account, self.account is not None)
        self.Send(response)
        logger.info(
            "SENT PrUserLogin len=%d class=0x%08X success=%s accountId=%s accountState=%s to %s",
            len(response),
            Packet.PrUserLogin,
            self.account is not None,
            self.account.accountId if self.account else None,
            self.account.accountState if self.account else None,
            self.peer,
        )
        if self.account:
            NotifyBillingActiveAccount(self.account.accountId)
            ArmUdpEnterKey(self.account.accountId, "prUserLogin")

        if self.account and self.account.characters:
            self.SendExistingCharacterList()

    def OnCheckExistCharacter(self, payload: bytes) -> None:
        name = ExtractNameCandidate(payload) or f"Player{db.NextCharIdHint()}"
        self.pendingCharacterName = name
        exists = db.CheckNameExists(name)
        logger.info(
            "PqCheckExistCharacter name=%r exists=%s bodyLen=%d head=%s",
            name,
            exists,
            len(payload),
            payload[:48].hex(" "),
        )
        self.Send(BuildPrCheckExistCharacter(exists))

    def OnNewCharacter(self, payload: bytes) -> None:
        account = self.ResolveActiveAccount()
        if not account:
            self.SendNewCharacterReply(False, None, "noAccount")
            return
        name = self.pendingCharacterName or ExtractNameCandidate(payload) or f"Player{db.NextCharIdHint()}"
        logger.info(
            "PqNewCharacter name=%r bodyLen=%d head=%s",
            name,
            len(payload),
            payload[:64].hex(" "),
        )
        if db.CheckNameExists(name):
            existing = FindAccountCharacterByName(account, name)
            if existing:
                account.selectedCharId = existing.charId
                self.character = existing
                db.Save()
                self.SendNewCharacterReply(True, existing, "duplicateSameAccount")
            else:
                self.SendNewCharacterReply(False, None, "duplicateName")
            return

        char = db.CreateCharacter(account, name, defaultCombo, defaultPcBangProfile)
        account.selectedCharId = char.charId
        self.character = char
        self.pendingCharacterName = None
        self.SendNewCharacterReply(True, char, "created")

    def OnDeleteCharacter(self, payload: bytes) -> None:
        account = self.ResolveActiveAccount()
        if not account:
            self.Send(BuildPrDelCharacter(False))
            return
        charId = ReadBaseU32(payload)
        success = db.DeleteCharacter(account, charId)
        self.Send(BuildPrDelCharacter(success))

    def OnSelectCharacter(self, payload: bytes) -> None:
        account = self.ResolveActiveAccount()
        if not account:
            self.Send(BuildPrSelectCharacter(False))
            return
        charId = ReadBaseU32(payload)
        char = ResolveAccountCharacter(account, charId)
        if char:
            account.selectedCharId = char.charId
            self.character = char
            gainedRelax = ApplyOfflineRelaxGain(char)
            if gainedRelax > 0:
                logger.info(
                    "Applied offline relax gain charId=%d gained=%d relaxGauge=%d",
                    char.charId,
                    gainedRelax,
                    char.relaxGauge,
                )
            NotifyBillingActiveAccount(account.accountId)
            db.Save()
            self.SendSelectCharacterReply(charId, char)
        else:
            self.Send(BuildPrSelectCharacter(False))
            logger.info(
                "PqSelectCharacter rawId=%d failed: no character for account=%d",
                charId,
                account.accountId,
            )

    def OnGetCarList(self, payload: bytes) -> None:
        account = self.ResolveActiveAccount()
        if not account:
            self.Send(BuildPrGetCarList(None))
            return
        charId = ReadBaseU32(payload)
        char = ResolveAccountCharacter(account, charId)
        if char:
            self.character = char
        response = BuildPrGetCarList(char)
        self.Send(response)
        logger.info(
            "PqGetCarList charId=%d cars=%d responseLen=%d to %s",
            charId,
            len(char.cars) if char else 0,
            len(response),
            self.peer,
        )

    def OnGetCarInfo(self, payload: bytes) -> None:
        account = self.ResolveActiveAccount()
        if not account:
            self.Send(BuildPrGetCarInfo(False))
            return
        charId, requestedCarId, flag = ReadGetCarInfoRequest(payload)
        char = ResolveAccountCharacter(account, charId)
        car = GetSelectedCar(char, requestedCarId) if char else None
        if char and car:
            self.character = char
        response = BuildPrGetCarInfo(car is not None, car, char)
        self.Send(response)
        logger.info(
            "PqGetCarInfo charId=%d requestedCarId=%d flag=%d selectedCarId=%s model=%s grade=%s responseLen=%d to %s",
            charId,
            requestedCarId,
            flag,
            car.carId if car else None,
            GetCarModelId(car) if car else None,
            GetCarGrade(car) if car else None,
            len(response),
            self.peer,
        )

    def OnSelectCar(self, payload: bytes) -> None:
        account = self.ResolveActiveAccount()
        if not account:
            self.Send(BuildPrSelectCar(False))
            return

        requestedCarId = ReadBaseU32(payload)
        char = ResolveAccountCharacter(account, 0)
        car = GetSelectedCar(char, requestedCarId) if char else None

        if char and car:
            self.character = char
            char.selectedCarId = car.carId
            db.Save()
            response = BuildPrSelectCar(True, car, char)
            self.Send(response)
            logger.info(
                "PqSelectCar requestedCarId=%d selectedCarId=%d model=%d grade=%d responseLen=%d to %s",
                requestedCarId,
                car.carId,
                GetCarModelId(car),
                GetCarGrade(car),
                len(response),
                self.peer,
            )
        else:
            response = BuildPrSelectCar(False)
            self.Send(response)
            logger.warning(
                "PqSelectCar requestedCarId=%d failed: no car for account=%s responseLen=%d to %s",
                requestedCarId,
                account.accountId,
                len(response),
                self.peer,
            )

    def OnBuyCar(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        status, modelId, carName, paintItemId, car = BuyCarForCharacter(char, payload)
        ack = BuildPrBuyCar(status)
        self.Send(ack)
        if status == 0 and char and car:
            self.Send(BuildPcUpdateInventory(char, car.carId))
            self.Send(BuildPcUpdateMoney(char))
        logger.info(
            "PqBuyCar modelId=%d name=%r paint=%d status=%d carId=%s selectedId=%s to %s",
            modelId,
            carName,
            paintItemId,
            status,
            car.carId if car else None,
            char.charId if char else None,
            self.peer,
        )

    def OnGetInventory(self, payload: bytes) -> None:
        account = self.ResolveActiveAccount()
        if not account:
            self.Send(BuildPrGetInventory(None))
            return
        ownerId = ReadBaseU32(payload)
        char = ResolveAccountCharacter(account, ownerId)
        if char:
            self.character = char
        response = BuildPrGetInventory(char, ownerId)
        self.Send(response)
        logger.info(
            "PqGetInventory ownerId=%d selectedId=%s slots=%d responseLen=%d to %s",
            ownerId,
            char.charId if char else None,
            GetInventorySlotsForOwner(char, ownerId) if char else defaultInventorySlots,
            len(response),
            self.peer,
        )

    def OnBuyStock(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        stockId, ownerId, entries = ParseBuyStock(payload)
        cashStock = GetCashStockByStockId(stockId)
        if cashStock is not None:
            if not char:
                self.pendingCashBuy = None
                self.Send(BuildPrBuyStock(1))
                return
            self.pendingCashBuy = (cashStock, ownerId, entries)
            logger.info(
                "PqBuyStock cash pending stockId=%d saleId=%d name=%r price=%d selectedId=%d from %s",
                cashStock.stockId,
                cashStock.saleId,
                cashStock.name,
                cashStock.price,
                char.charId,
                self.peer,
            )
            return

        status, stockId, ownerId, itemIds, targetOwnerId = BuyStockForCharacter(char, payload)
        ack = BuildPrBuyStock(status)
        self.Send(ack)
        updateLen = 0
        if status == 0 and char:
            inv = BuildPcUpdateInventory(char, targetOwnerId)
            money = BuildPcUpdateMoney(char)
            self.Send(inv)
            self.Send(money)
            updateLen = len(inv) + len(money)
        logger.info(
            "PqBuyStock stockId=%d owner=%d items=%s status=%d selectedId=%s ackLen=%d updateLen=%d to %s",
            stockId,
            ownerId,
            itemIds,
            status,
            char.charId if char else None,
            len(ack),
            updateLen,
            self.peer,
        )

    def OnBuyConfirm(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        failed, confirmStockId = ParseBuyConfirm(payload)
        pending = self.pendingCashBuy
        self.pendingCashBuy = None

        stock = pending[0] if pending else GetCashStockByStockId(confirmStockId)
        ownerId = pending[1] if pending else 0
        entries = pending[2] if pending else []

        if failed != 0 or not char or stock is None:
            ack = BuildPrBuyStock(1)
            self.Send(ack)
            logger.info(
                "PcBuyConfirm failed=%d stockId=%s confirmStockId=%d selectedId=%s -> PrBuyStock(1) to %s",
                failed,
                stock.stockId if stock else None,
                confirmStockId,
                char.charId if char else None,
                self.peer,
            )
            return

        accountId = self.account.accountId if self.account else char.accountId
        confirmed = ConsumeConfirmedCashPurchase(accountId, char.charId, stock.stockId)
        if not confirmed:
            spentOk, ignoredCash = db.SpendAccountCash(accountId, stock.price)
            if not spentOk:
                self.Send(BuildPrBuyStock(1))
                logger.info(
                    "PcBuyConfirm insufficient cash accountId=%d stockId=%d price=%d to %s",
                    accountId,
                    stock.stockId,
                    stock.price,
                    self.peer,
                )
                return

        delivered, updatedOwners = DeliverCashStockForCharacter(char, stock, ownerId, entries)
        if not delivered:
            db.AddAccountCash(accountId, stock.price)
            self.Send(BuildPrBuyStock(1))
            logger.warning(
                "PcBuyConfirm delivery failed, refunded cash=%d accountId=%d stockId=%d to %s",
                stock.price,
                accountId,
                stock.stockId,
                self.peer,
            )
            return

        ack = BuildPrBuyStock(0)
        self.Send(ack)
        updateLen = 0
        for updOwnerId in updatedOwners:
            inv = BuildPcUpdateInventory(char, updOwnerId)
            self.Send(inv)
            updateLen += len(inv)
        money = BuildPcUpdateMoney(char)
        self.Send(money)
        updateLen += len(money)
        logger.info(
            "PcBuyConfirm delivered stockId=%d name=%r accountId=%d cashLeft=%d owners=%s updateLen=%d to %s",
            stock.stockId,
            stock.name,
            accountId,
            db.GetAccountCash(accountId),
            updatedOwners,
            updateLen,
            self.peer,
        )

    def OnSellInventoryItem(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        status, earnedMoney, ownerIds = SellInventoryItemForCharacter(char, payload)
        ack = BuildPrSellInventoryItem(status, earnedMoney if status == 0 else 0)
        self.Send(ack)
        updateLen = 0
        if status == 0 and char:
            for ownerId in ownerIds:
                inv = BuildPcUpdateInventory(char, ownerId)
                self.Send(inv)
                updateLen += len(inv)
            money = BuildPcUpdateMoney(char)
            self.Send(money)
            updateLen += len(money)
        logger.info(
            "PqSellInventoryItem status=%d earnedMoney=%d owners=%s selectedId=%s ackLen=%d updateLen=%d to %s",
            status,
            earnedMoney,
            ownerIds,
            char.charId if char else None,
            len(ack),
            updateLen,
            self.peer,
        )

    def OnDropInventoryItem(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        status, ownerIds = DropInventoryItemForCharacter(char, payload)
        ack = BuildPrDropInventoryItem()
        self.Send(ack)
        updateLen = 0
        if status == 0 and char:
            for ownerId in ownerIds:
                inv = BuildPcUpdateInventory(char, ownerId)
                self.Send(inv)
                updateLen += len(inv)
        logger.info(
            "PqDropInventoryItem status=%d owners=%s selectedId=%s ackLen=%d updateLen=%d to %s",
            status,
            ownerIds,
            char.charId if char else None,
            len(ack),
            updateLen,
            self.peer,
        )

    def SendInventoryMoveResult(
        self,
        ack: bytes,
        char: Optional[Character],
        move: dict[str, int],
        changed: bool,
    ) -> int:
        self.Send(ack)
        updateLen = 0
        if changed and char:
            ownerIds: list[int] = []
            for ownerId in (
                move["sourceOwnerId"] or char.charId,
                move["targetOwnerId"] or char.charId,
            ):
                if ownerId not in ownerIds:
                    ownerIds.append(ownerId)
            for ownerId in ownerIds:
                inv = BuildPcUpdateInventory(char, ownerId)
                self.Send(inv)
                updateLen += len(inv)
        return updateLen

    def OnMoveInventoryItem(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        status, move, changed = ApplyMoveInventoryItem(char, payload)
        ack = BuildPrMoveInventoryItem(status)
        updateLen = self.SendInventoryMoveResult(ack, char, move, changed)
        logger.info(
            "PqMoveInventoryItem status=%d changed=%s move=%s selectedId=%s ackLen=%d updateLen=%d to %s",
            status,
            changed,
            move,
            char.charId if char else None,
            len(ack),
            updateLen,
            self.peer,
        )

    def OnDrawStorageItem(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        status, move, changed = ApplyMoveInventoryItem(char, payload)
        ack = BuildPrDrawStorageItem(status == 0, 0)
        updateLen = self.SendInventoryMoveResult(ack, char, move, changed)
        logger.info(
            "PqDrawStorageItem status=%d changed=%s move=%s selectedId=%s ackLen=%d updateLen=%d to %s",
            status,
            changed,
            move,
            char.charId if char else None,
            len(ack),
            updateLen,
            self.peer,
        )

    def OnEnchantItem(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        success, mode, ownerIds = ApplyEnchantItem(char, payload)
        ack = BuildPrEnchantItem(mode, success)
        self.Send(ack)
        if success and char:
            for ownerId in ownerIds:
                self.Send(BuildPcUpdateInventory(char, ownerId))
        logger.info(
            "PqEnchantItem mode=%d success=%s owners=%s selectedId=%s to %s",
            mode,
            success,
            ownerIds,
            char.charId if char else None,
            self.peer,
        )

    def OnMoveField(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        position = SaveCharacterPosition(char, payload)
        if position is not None:
            fieldId, x, y, z, warpFlag = position
            self.currentFieldId = fieldId
            mapId = (fieldId >> 16) & 0xFFFF
            raceHub = GetRaceHub()

            inSeoulTown = mapId == 0 and not (char and raceHub.IsCharInRace(char.charId))
            if inSeoulTown and not self.dealFieldSpawned and char and char.dealClients:
                self.SendDealState(char, spawnWorld=True)
            self.SyncLuckySpots(x, y, inSeoulTown=inSeoulTown)
            if warpFlag:
                if char:
                    GetTrafficWorld().ClearLiveMotionForChar(char.charId)
                self.Send(BuildPrMoveField(0, fieldId))
            logger.debug(
                "PqMoveField selectedId=%s fieldId=0x%X x=%.3f y=%.3f z=%.3f warp=%d from %s",
                char.charId if char else None,
                fieldId,
                x,
                y,
                z,
                warpFlag,
                self.peer,
            )

    def OnPlayCarMove(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        distanceDelta, totalMileage, bonusUserExp, bonusCarExp = ApplyPlayCarMove(char, payload)
        if char and (bonusUserExp > 0 or bonusCarExp > 0):
            selectedCar = GetSelectedCar(char)
            self.Send(BuildPcUpdateExp(char))
            if selectedCar:
                self.Send(BuildPcUpdateCarExp(selectedCar))
            self.Send(BuildPcMileageBonus(bonusUserExp, bonusCarExp))
            logger.info(
                "PcMileageBonus charId=%d mileage=%dm userExp=%d carExp=%d to %s",
                char.charId,
                totalMileage,
                bonusUserExp,
                bonusCarExp,
                self.peer,
            )
        logger.debug(
            "PcPlayCarMove selectedId=%s delta=%d mileage=%d from %s",
            char.charId if char else None,
            distanceDelta,
            totalMileage,
            self.peer,
        )

    def OnSetLastTown(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        townId = SaveCharacterLastTown(char, payload)
        logger.info(
            "PqSetLastTown selectedId=%s townId=%d from %s",
            char.charId if char else None,
            townId,
            self.peer,
        )

    def OnUpdateMaxCombo(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        status, requestStatus, combo = ApplyUpdateMaxCombo(char, payload)
        response = BuildPrUpdateMaxCombo(status, combo)
        self.Send(response)
        logger.info(
            "PqUpdateMaxCombo requestStatus=%d status=%d combo=%d selectedId=%s responseLen=%d to %s",
            requestStatus,
            status,
            combo,
            char.charId if char else None,
            len(response),
            self.peer,
        )

    def OnEnterField(self, payload: bytes) -> None:
        fieldId = ReadBaseU32(payload)
        self.currentFieldId = fieldId
        response = BuildPrEnterField(True, 0, 1)
        self.Send(response)
        self.SendGameAgentList("enterField")
        self.SendBonusEventState("enterField")
        char = self.ResolveActiveCharacter()
        SaveCharacterPosition(char, payload, saveNow=True)
        mapId = (fieldId >> 16) & 0xFFFF
        raceHub = GetRaceHub()

        inSeoulTown = mapId == 0 and not (char and raceHub.IsCharInRace(char.charId))
        self.ClearLuckySpots(sendDelete=False)
        if inSeoulTown:
            self.SendDealState(char, spawnWorld=True)
            if char and (abs(char.lastX) >= 0.01 or abs(char.lastY) >= 0.01):
                spawnX, spawnY = char.lastX, char.lastY
            else:
                spawnX, spawnY = 1090.0, 620.0
            self.SyncLuckySpots(spawnX, spawnY, inSeoulTown=True)
        logger.info(
            "PqEnterField on game socket fieldId=0x%X mapId=0x%X responseLen=%d to %s",
            fieldId,
            mapId,
            len(response),
            self.peer,
        )

    def OnEatLuckySpot(self, payload: bytes) -> None:
        objectId, grade = ParseGoqEatLuckySpot(payload)
        char = self.ResolveActiveCharacter()
        spot = GetLuckySpotByObjectId(objectId)
        spawnedCoinType = self.spawnedLuckySpots.get(objectId)
        now = time.monotonic()
        readyAt = self.luckySpotCooldowns.get(objectId, 0.0)
        if not char or spot is None or spawnedCoinType is None or now < readyAt:
            self.Send(BuildGorEatLuckySpot(objectId, False, 0, 0, 0))
            return

        self.spawnedLuckySpots.pop(objectId, None)
        self.luckySpotCooldowns[objectId] = now + luckySpotRespawnSec

        coinType, scaleTier, amount = RollLuckySpotReward(spawnedCoinType, grade)
        if coinType == luckySpotCoinRain:
            amount = ApplyRainBonus(amount)
            AddCharacterMoney(char, amount)
            db.ScheduleSave()
            self.Send(BuildGorEatLuckySpot(objectId, True, coinType, scaleTier, amount))
            self.Send(BuildPcUpdateMoney(char))
        else:
            self.Send(BuildGorEatLuckySpot(objectId, True, coinType, scaleTier, amount))
        logger.debug(
            "GoqEatLuckySpot spotId=%d height=%.2f grade=%d coinType=%d tier=%d amount=%d charId=%d to %s",
            spot.spotId,
            spot.heightOffset,
            grade,
            coinType,
            scaleTier,
            amount,
            char.charId,
            self.peer,
        )

    def OnUpdateCharacterState(self) -> None:
        char = self.ResolveActiveCharacter()
        if not char:
            return
        liveChar = db.GetCharacter(char.charId) or char
        self.character = liveChar
        self.Send(BuildPcUpdateMoney(liveChar))
        self.Send(BuildPcUpdateExp(liveChar))
        selectedCar = GetSelectedCar(liveChar)
        if selectedCar:
            self.Send(BuildPcUpdateCarExp(selectedCar))
        logger.debug(
            "PqUpdateCharacterState synced charId=%d money=%d exp=%d rp=%d to %s",
            liveChar.charId,
            liveChar.money,
            liveChar.exp,
            liveChar.rp,
            self.peer,
        )

    def OnTalkDealClient(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        dealShopId = ReadBaseU32(payload)
        shop = GetDealShop(dealShopId)
        canTrade = bool(char and shop and dealShopId in char.dealClients)
        shopName = shop.name if shop else f"DealShop {dealShopId}"
        greeting = f"{shopName}에 오신 것을 환영합니다." if canTrade else "현재 거래할 수 없는 거래처입니다."
        self.Send(BuildPrTalkDealClient(dealShopId, shopName, greeting, canTrade=canTrade, hasQuest=False))
        logger.info(
            "PqTalkDealClient shopId=%d name=%r canTrade=%s selectedId=%s to %s",
            dealShopId,
            shopName,
            canTrade,
            char.charId if char else None,
            self.peer,
        )

    def OnGetDealItem(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        dealShopId, requestedItemIds = ParseGetDealItem(payload)
        sellEntries, buyEntries = BuildDealItemLists(char, dealShopId, requestedItemIds)
        self.Send(BuildPrGetDealItem(dealShopId, sellEntries, buyEntries))
        logger.info(
            "PqGetDealItem shopId=%d sellCount=%d buyCount=%d selectedId=%s to %s",
            dealShopId,
            len(sellEntries),
            len(buyEntries),
            char.charId if char else None,
            self.peer,
        )

    def OnDealBuyItem(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        status, dealShopId, itemId, paidCost, remainingStock, ownerId = BuyDealItemForCharacter(char, payload)
        if status == 0 and char:
            self.Send(BuildPcUpdateInventory(char, ownerId))
            self.Send(BuildPcUpdateMoney(char))
        self.Send(BuildPrDealBuyItem(status, itemId, paidCost, remainingStock))
        logger.info(
            "PqDealBuyItem shopId=%d itemId=%d status=%d cost=%d stock=%d ownerId=%d selectedId=%s to %s",
            dealShopId,
            itemId,
            status,
            paidCost,
            remainingStock,
            ownerId,
            char.charId if char else None,
            self.peer,
        )

    def OnDealSellItem(self, payload: bytes) -> None:
        char = self.ResolveActiveCharacter()
        status, dealShopId, itemId, sellPrice, profit, ownerId, usedRelax = SellDealItemForCharacter(char, payload)
        if status == 0 and char:
            selectedCar = GetSelectedCar(char)
            self.Send(BuildPcUpdateInventory(char, ownerId))
            self.Send(BuildPcUpdateMoney(char))
            self.Send(BuildPcUpdateExp(char))
            if selectedCar:
                self.Send(BuildPcUpdateCarExp(selectedCar))
            if usedRelax:
                NotifyRelaxBonus(char.charId)
        self.Send(BuildPrDealSellItem(status, itemId, sellPrice, profit))
        logger.info(
            "PqDealSellItem shopId=%d itemId=%d status=%d price=%d profit=%d ownerId=%d selectedId=%s to %s",
            dealShopId,
            itemId,
            status,
            sellPrice,
            profit,
            ownerId,
            char.charId if char else None,
            self.peer,
        )

    def OnDealPickItem(self, payload: bytes) -> None:
        itemId, isPick, ignoredOwnerId, ignoredSlot = ParseDealPickItem(payload)
        self.Send(BuildPrDealPickItem(itemId, isPick))

    def OnGetDealQuest(self, payload: bytes) -> None:
        dealShopId = ReadBaseU32(payload)
        self.Send(BuildPrGetDealQuest(dealShopId))

    def OnAbandonQuest(self, payload: bytes) -> None:
        questId = ReadBaseU32(payload)
        char = self.ResolveActiveCharacter()
        if char and questId > 0:
            before = len(char.activeQuests)
            char.activeQuests = [entry for entry in char.activeQuests if entry.questId != questId]
            if len(char.activeQuests) != before:
                db.Save()
        self.Send(BuildQrAbandon(questId))
        logger.info(
            "QqAbandon questId=%d selectedId=%s to %s",
            questId,
            char.charId if char else None,
            self.peer,
        )

    def OnCheatCode(self, payload: bytes) -> None:
        parsed = ParsePqCheatCode(payload)
        if parsed is None:
            self.Send(BuildPrCheatCode(1, "Invalid cheat packet."))
            return
        code, param1, param2, param3 = parsed
        if not self.IsAdminSession():
            self.Send(BuildPrCheatCode(1, "Permission denied. (AccountState=255 required)"))
            logger.warning(
                "Rejected PqCheatCode code=%d param1=%d param2=%d from non-admin %s",
                code,
                param1,
                param2,
                self.peer,
            )
            return
        char = self.ResolveActiveCharacter()
        if not char:
            self.Send(BuildPrCheatCode(1, "No active character."))
            return

        if code == cheatCodeUserLevel:
            if param1 <= 0:
                self.Send(BuildPrCheatCode(1, "Invalid user level."))
                return
            char.level = max(1, min(maxCharacterLevel, int(param1)))
            char.exp = 0
            db.Save()
            self.Send(BuildPcUpdateExp(char))
            self.Send(BuildPrCheatCode(0, f"UserLevel -> {char.level}"))
        elif code == cheatCodeCarLevel:
            car = GetSelectedCar(char)
            if not car:
                self.Send(BuildPrCheatCode(1, "No selected car."))
                return
            if param1 <= 0:
                self.Send(BuildPrCheatCode(1, "Invalid car level."))
                return
            car.level = max(1, min(maxCarLevel, int(param1)))
            car.exp = 0
            db.Save()
            self.Send(BuildPcUpdateCarExp(car))
            self.Send(BuildPrCheatCode(0, f"CarLevel -> {car.level}"))
        elif code == cheatCodeRain:
            delta = struct.unpack("<i", struct.pack("<I", param1 & 0xFFFFFFFF))[0]
            AddCharacterMoney(char, delta)
            db.Save()
            self.Send(BuildPcUpdateMoney(char))
            signText = f"+ {delta}" if delta >= 0 else f"- {abs(delta)}"
            self.Send(BuildPrCheatCode(0, f"Rain {signText} -> {char.money}"))
        elif code == cheatCodeItem:
            itemId = int(param1)
            if itemId <= 0:
                self.Send(BuildPrCheatCode(1, f"Can't find the item [{itemId}]."))
                return
            if not AddCheatItemToCharacter(char, itemId):
                self.Send(BuildPrCheatCode(1, f"Inventory is full. Failed to create item [{itemId}]."))
                return
            db.Save()
            self.Send(BuildPcUpdateInventory(char, char.charId))
            self.Send(BuildPrCheatCode(0, f"Item [{itemId}] is added."))
        elif code == cheatCodeQuestDelete:
            questId = int(param1)
            if questId <= 0:
                self.Send(BuildPrCheatCode(1, "Can't find the quest."))
                return
            beforeActive = len(char.activeQuests)
            beforeCompleted = len(char.completedQuests)
            char.activeQuests = [entry for entry in char.activeQuests if entry.questId != questId]
            char.completedQuests = [qid for qid in char.completedQuests if qid != questId]
            if len(char.activeQuests) == beforeActive and len(char.completedQuests) == beforeCompleted:
                self.Send(BuildPrCheatCode(1, f"Can't find the quest [{questId}]."))
                return
            db.Save()
            self.Send(BuildPcUpdateQuestList(char))
            self.Send(BuildPrCheatCode(0, f"Quest [{questId}] is deleted."))
        elif code == cheatCodeQuestComplete:
            questId = int(param1)
            if questId <= 0:
                self.Send(BuildPrCheatCode(1, "Can't find the quest."))
                return
            char.activeQuests = [entry for entry in char.activeQuests if entry.questId != questId]
            if questId not in char.completedQuests:
                char.completedQuests.append(questId)
            db.Save()
            self.Send(BuildPcUpdateQuestList(char))
            self.Send(BuildPrCheatCode(0, f"Quest [{questId}] is completed."))
        elif code == cheatCodeQuestStart:
            questId = int(param1)
            if questId <= 0:
                self.Send(BuildPrCheatCode(1, "Can't find the quest."))
                return
            char.completedQuests = [qid for qid in char.completedQuests if qid != questId]
            existingQuest = next((entry for entry in char.activeQuests if entry.questId == questId), None)
            if existingQuest is not None:
                existingQuest.state = 0
            else:
                char.activeQuests.append(QuestEntry(questId=questId, state=0, title=f"Quest #{questId}"))
            db.Save()
            self.Send(BuildPcUpdateQuestList(char))
            self.Send(BuildPrCheatCode(0, f"Quest [{questId}] is started."))
        elif code == cheatCodeQuestObjectiveComplete:
            questId = int(param1)
            existingQuest = next((entry for entry in char.activeQuests if entry.questId == questId), None)
            if existingQuest is None:
                self.Send(BuildPrCheatCode(1, f"Can't find the quest [{questId}]."))
                return
            existingQuest.state = 1
            db.Save()
            self.Send(BuildPcUpdateQuestList(char))
            self.Send(BuildPrCheatCode(0, "Current Sequence Completed."))
        elif code == cheatCodeDealClient:
            shopId = int(param1)
            isDelete = param2 != 0
            if isDelete:
                if shopId not in char.dealClients:
                    self.Send(BuildPrCheatCode(1, f"DealClient [{shopId}] not found."))
                    return
                char.dealClients = [sid for sid in char.dealClients if sid != shopId]
                db.Save()
                self.Send(BuildPcUpdateDealClient(char.dealClients))
                if self.dealFieldSpawned:
                    self.Send(BuildPcDelDealClient([shopId]))
                self.Send(BuildPrCheatCode(0, f"DealClient [{shopId}] removed."))
            else:
                shop = GetDealShop(shopId)
                if shop is None:
                    self.Send(BuildPrCheatCode(1, f"Invalid DealClient [{shopId}]."))
                    return
                if shopId not in char.dealClients:
                    char.dealClients.append(shopId)
                    db.Save()
                self.Send(BuildPcUpdateDealClient(char.dealClients))
                if self.dealFieldSpawned:
                    self.Send(BuildPcAddDealClient([shopId]))
                self.Send(BuildPrCheatCode(0, f"DealClient [{shopId}] ({shop.name}) added."))
        elif code == cheatCodeDealItem:
            itemId = int(param1)
            isDelete = param2 != 0
            if isDelete:
                if itemId not in char.dealItems:
                    self.Send(BuildPrCheatCode(1, f"DealItem [{itemId}] not found."))
                    return
                char.dealItems = [iid for iid in char.dealItems if iid != itemId]
                db.Save()
                self.Send(BuildPcUpdateDealItem(char.dealItems))
                self.Send(BuildPrCheatCode(0, f"DealItem [{itemId}] removed."))
            else:
                if not IsDealItem(itemId):
                    self.Send(BuildPrCheatCode(1, f"Invalid DealItem [{itemId}]."))
                    return
                if itemId not in char.dealItems:
                    char.dealItems.append(itemId)
                    db.Save()
                self.Send(BuildPcUpdateDealItem(char.dealItems))
                self.Send(BuildPrCheatCode(0, f"DealItem [{itemId}] added."))
        elif code == cheatCodeSkill:
            skillId = int(param1)
            if not (1 <= skillId <= 0xFFFF):
                self.Send(BuildPrCheatCode(1, f"Invalid skill [{skillId}]."))
                return
            if skillId not in char.skills:
                char.skills.append(skillId)
                db.Save()
            self.WriteSkillUpdate("cheatCode", char)
            self.Send(BuildPrCheatCode(0, f"Skill [{skillId}] added."))
        else:
            self.Send(BuildPrCheatCode(1, f"Unknown cheat code [{code}]."))

        logger.info(
            "PqCheatCode code=%d param1=%d param2=%d param3=%d charId=%d to %s",
            code,
            param1,
            param2,
            param3,
            char.charId,
            self.peer,
        )

    def OnUserStalk(self, payload: bytes) -> None:
        targetName = ParsePqUserStalk(payload)
        if not self.IsAdminSession():
            self.Send(BuildPrUserStalk(stalkResultFailed, targetName))
            return
        if not targetName:
            self.Send(BuildPrUserStalk(stalkResultNotFound, targetName))
            return
        targetChar = db.GetCharacterByName(targetName, forceReload=True)
        if targetChar is None:
            self.Send(BuildPrUserStalk(stalkResultNotFound, targetName))
            return
        targetSession = FindOnlineGameSessionByCharId(targetChar.charId)
        if targetSession is None:
            self.Send(BuildPrUserStalk(stalkResultOffline, targetChar.name))
            return
        if targetSession is self:
            self.Send(BuildPrUserStalk(stalkResultFailed, targetChar.name))
            return
        selfRegion = (self.currentFieldId >> 16) & 0xFFFF
        targetRegion = (targetSession.currentFieldId >> 16) & 0xFFFF
        if self.currentFieldId and targetSession.currentFieldId and selfRegion != targetRegion:
            self.Send(BuildPrUserStalk(stalkResultDiffRegion, targetChar.name, targetChar.charId, targetRegion))
            return
        self.stalkingCharId = targetChar.charId
        self.Send(BuildPrUserStalk(stalkResultOk, targetChar.name, targetChar.charId, targetRegion))
        logger.info(
            "PqUserStalk target=%r targetCharId=%d region=%d from %s",
            targetChar.name,
            targetChar.charId,
            targetRegion,
            self.peer,
        )

    def OnStopUserStalk(self) -> None:
        self.stalkingCharId = 0
        logger.info("PqStopUserStalk from %s", self.peer)

    def OnChatMsg(self, payload: bytes) -> None:
        parsed = ParsePcChatMsg(payload)
        if parsed is None:
            return
        msgType, senderName, targetName, message = parsed
        if not message:
            return
        char = self.ResolveActiveCharacter()
        resolvedSender = senderName.strip() or (char.name if char else "")
        senderSession = chatHub.FindByCharId(char.charId) if char else None
        channelId = senderSession.channelId if senderSession and senderSession.channelId > 0 else 1
        chatHub.BroadcastChannel(
            channelId,
            BuildPcChatMsg(msgType, resolvedSender, targetName, message),
            excludeSession=senderSession,
        )

    def OnTimeSync(self, payload: bytes) -> None:
        clientTime = ReadTimeSyncClientTime(payload)
        self.Send(BuildPrTimeSync(clientTime, GetServerTickMs()))

    def OnEnterChannel(self, payload: bytes) -> None:
        logger.info(
            "PqEnterChannel bodyLen=%d head=%s from %s",
            len(payload),
            payload[:32].hex(" "),
            self.peer,
        )
        self.Send(BuildPrEnterChannel(True, channelId=1))
        self.SendGameAgentList("enterChannel")
        self.SendBonusEventState("enterChannel")


async def StartGameServer(host: str = "0.0.0.0", port: int = 2180):
    server = await asyncio.start_server(
        lambda reader, writer: GameSession(reader, writer).Run(),
        host,
        port,
    )
    logger.info("GameServer listening on %s:%d", host, port)
    return server
