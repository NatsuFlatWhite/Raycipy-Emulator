from __future__ import annotations

import datetime
import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from src.game.item_data import CanRollOptions, GetItemMaxEndurance, RollItemOptions


defaultRp = 100
defaultCash = 1000000
defaultAccountState = 0
adminAccountState = 0xFF
defaultSkills: tuple[int, ...] = (2, 3, 5, 8, 9, 10)
maxCash = 0x7FFFFFFF
maxMoney = 0x7FFFFFFF
maxCharacterLevel = 60
maxCarLevel = 200
defaultCombo = 0
defaultMaxSp = 0
pcBangProfileFlag = 2
defaultPcBangProfile = pcBangProfileFlag
maxRelaxGauge = 5000
defaultInventorySlots = 30
defaultCarEquipSlots = 27
defaultTrunkSlots = 9
defaultFreeStorageSlots = 10
defaultCashStorageSlots = 30
carTrunkOwnerFlag = 0x10000000
storageOwnerFlag = 0x20000000
storageBaseInvType = 10
storageCount = 4
defaultCarFuel = 100
defaultItemEndurance = 10000
permanentExpireDays = 0xFFFF
permanentExpireMinutes = 0
smallDateEpoch = datetime.date(1900, 1, 1)


def ClampCharacterMoney(value: object, default: int = 0) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = int(default)
    return max(0, min(maxMoney, parsed))


def AddCharacterMoney(char: Optional[Character], delta: int) -> int:
    if char is None:
        return 0
    char.money = ClampCharacterMoney(int(char.money) + int(delta))
    return char.money


def EncodeSmallDateTime(dt: datetime.datetime) -> tuple[int, int]:
    days = max(0, min(0xFFFE, (dt.date() - smallDateEpoch).days))
    ticks = (dt.hour * 900) + (dt.minute * 15) + (dt.second // 4)
    return days, max(0, min(21599, ticks))


def DecodeSmallDateTime(days: int, ticks: int) -> Optional[datetime.datetime]:
    if days <= 0 or days >= permanentExpireDays:
        return None
    clampedTicks = max(0, min(21599, int(ticks)))
    hour = clampedTicks // 900
    rem = clampedTicks % 900
    minute = rem // 15
    second = (rem % 15) * 4
    baseDate = smallDateEpoch + datetime.timedelta(days=int(days))
    return datetime.datetime(baseDate.year, baseDate.month, baseDate.day, hour, minute, second)


def ComputeExpireSmallDateTime(durationDays: int, now: Optional[datetime.datetime] = None) -> tuple[int, int]:
    if durationDays <= 0:
        return permanentExpireDays, permanentExpireMinutes
    current = now or datetime.datetime.now()
    return EncodeSmallDateTime(current + datetime.timedelta(days=int(durationDays)))


def ExtendExpireSmallDateTime(
    currentDays: int,
    currentTicks: int,
    addDays: int,
    now: Optional[datetime.datetime] = None,
) -> tuple[int, int]:
    if addDays <= 0:
        return permanentExpireDays, permanentExpireMinutes
    current = now or datetime.datetime.now()
    existing = DecodeSmallDateTime(currentDays, currentTicks)
    anchor = existing if (existing is not None and existing > current) else current
    return EncodeSmallDateTime(anchor + datetime.timedelta(days=int(addDays)))


def IsSmallDateTimeActive(
    expireDays: int,
    expireTicks: int,
    now: Optional[datetime.datetime] = None,
) -> bool:
    if expireDays >= permanentExpireDays:
        return True
    if expireDays <= 0:
        return False
    expiry = DecodeSmallDateTime(expireDays, expireTicks)
    if expiry is None:
        return False
    return expiry > (now or datetime.datetime.now())


def GetCarTrunkOwnerId(carId: int) -> int:
    resolvedCarId = int(carId or 0)
    if resolvedCarId <= 0:
        return 0
    return carTrunkOwnerFlag | resolvedCarId


def GetCarIdFromTrunkOwner(ownerId: int) -> int:
    resolvedOwnerId = int(ownerId or 0)
    if resolvedOwnerId & carTrunkOwnerFlag:
        return resolvedOwnerId & ~carTrunkOwnerFlag
    return 0


def GetStorageOwnerId(charId: int, storageIndex: int) -> int:
    resolvedCharId = int(charId or 0)
    idx = int(storageIndex)
    if resolvedCharId <= 0 or not (0 <= idx < storageCount):
        return 0
    return storageOwnerFlag | ((idx & 0xF) << 20) | (resolvedCharId & 0xFFFFF)


def GetStorageIndexFromOwner(ownerId: int) -> Optional[tuple[int, int]]:
    resolvedOwnerId = int(ownerId or 0)
    if not (resolvedOwnerId & storageOwnerFlag):
        return None
    idx = (resolvedOwnerId >> 20) & 0xF
    charId = resolvedOwnerId & 0xFFFFF
    if 0 <= idx < storageCount and charId > 0:
        return idx, charId
    return None


@dataclass(slots=True)
class Car:
    carId: int
    modelId: int
    name: str
    level: int = 200
    carType: int = 0
    exp: int = 0
    fuel: int = defaultCarFuel
    maxFuel: int = defaultCarFuel
    mileage: int = 0


@dataclass(slots=True)
class InventoryItem:
    slot: int
    itemId: int
    count: int = 1
    ownerId: int = 0
    option1: int = 0
    option2: int = 0
    option3: int = 0
    endurance: int = 0
    maxEndurance: int = 0
    expireDays: int = permanentExpireDays
    expireTicks: int = permanentExpireMinutes


@dataclass(slots=True)
class FriendEntry:
    charId: int
    accountId: int = 0
    name: str = ""
    blocked: bool = False
    pending: bool = False
    groupId: int = 1
    groupName: str = ""


@dataclass(slots=True)
class QuestEntry:
    questId: int
    state: int = 0
    title: str = ""


@dataclass(slots=True)
class Character:
    charId: int
    accountId: int
    name: str
    combo: int = defaultCombo
    pcBangProfile: int = defaultPcBangProfile
    level: int = 60
    exp: int = 0
    relaxGauge: int = 0
    lastLogoutAt: int = 0
    money: int = 2147483647
    townId: int = 4097
    rp: int = defaultRp
    maxSp: int = defaultMaxSp
    inventorySlots: int = defaultInventorySlots
    cars: list[Car] = field(default_factory=list)
    inventory: list[InventoryItem] = field(default_factory=list)
    cashStorages: dict[int, tuple[int, int]] = field(default_factory=dict)
    dealClients: list[int] = field(default_factory=list)
    dealItems: list[int] = field(default_factory=list)
    skills: list[int] = field(default_factory=lambda: list(defaultSkills))
    activeQuests: list[QuestEntry] = field(default_factory=list)
    completedQuests: list[int] = field(default_factory=list)
    friends: list[FriendEntry] = field(default_factory=list)
    pendingFriendRequests: list[int] = field(default_factory=list)
    selectedCarId: int = 0
    totalMileage: int = 0
    lastX: float = 0.0
    lastY: float = 0.0
    lastZ: float = 0.0
    lastTown: int = 0

    def AddDefaultCar(self) -> None:
        car = Car(carId=1, modelId=29, name="무르시엘라고")
        self.cars.append(car)
        self.selectedCarId = car.carId


def GetSelectedCar(char: Optional[Character], carId: int = 0) -> Optional[Car]:
    if not char:
        return None
    if carId:
        for car in char.cars:
            if car.carId == carId:
                return car
    if char.selectedCarId:
        for car in char.cars:
            if car.carId == char.selectedCarId:
                return car
    return char.cars[-1] if char.cars else None


@dataclass(slots=True)
class Account:
    accountId: int
    username: str
    accountState: int = defaultAccountState
    cash: int = defaultCash
    characters: list[Character] = field(default_factory=list)
    selectedCharId: int = 0


class Database:
    def __init__(self, path: Optional[Path] = None):
        self.lock = threading.RLock()
        self.accountsByName: dict[str, Account] = {}
        self.accountsById: dict[int, Account] = {}
        self.charactersById: dict[int, Character] = {}
        self.nextAccountId = 1
        self.nextCharId = 1
        self.nextCarId = 100
        self.path = path or (Path(__file__).resolve().parents[2] / "data" / "Raycity_db.json")
        self.mtimeNs = 0
        self.lastStatAt = 0.0
        self.lastSaveAt = 0.0
        self.dirty = False
        self.Load()

    def CreateAccount(self, username: str, persist: bool = True) -> Account:
        with self.lock:
            account = Account(
                accountId=self.nextAccountId,
                username=username,
                accountState=defaultAccountState,
                cash=defaultCash,
            )
            self.nextAccountId += 1
            self.accountsByName[username.lower()] = account
            self.accountsById[account.accountId] = account
            if persist:
                self.Save()
            return account

    def Authenticate(self, username: str) -> Account:
        with self.lock:
            self.ReloadIfChanged(force=True)
            account = self.accountsByName.get(username.lower())
            if account:
                return account
            return self.CreateAccount(username)

    def GetAccount(self, accountId: int, *, forceReload: bool = False) -> Optional[Account]:
        with self.lock:
            self.ReloadIfChanged(force=forceReload)
            return self.accountsById.get(int(accountId or 0))

    def LatestAccount(self, *, forceReload: bool = False) -> Optional[Account]:
        with self.lock:
            self.ReloadIfChanged(force=forceReload)
            accounts = list(self.accountsById.values())
            if not accounts:
                return None
            for account in reversed(accounts):
                if account.selectedCharId:
                    return account
            return accounts[-1]

    def GetAccountCash(self, accountId: int) -> int:
        with self.lock:
            account = self.GetAccount(accountId, forceReload=True)
            if not account:
                return 0
            return max(0, min(maxCash, int(account.cash)))

    def AddAccountCash(self, accountId: int, delta: int) -> int:
        with self.lock:
            account = self.GetAccount(accountId, forceReload=True)
            if not account:
                return 0
            account.cash = max(0, min(maxCash, int(account.cash) + int(delta)))
            self.Save()
            return account.cash

    def ChargeAccountCash(self, accountId: int, amount: int) -> tuple[bool, int, int]:
        with self.lock:
            account = self.GetAccount(accountId, forceReload=True)
            if not account:
                return False, 0, 0
            beforeCash = max(0, min(maxCash, int(account.cash)))
            afterCash = max(0, min(maxCash, beforeCash + int(amount)))
            account.cash = afterCash
            self.Save()
            return True, beforeCash, afterCash

    def SpendAccountCash(self, accountId: int, amount: int) -> tuple[bool, int]:
        with self.lock:
            account = self.GetAccount(accountId, forceReload=True)
            if not account:
                return False, 0
            cost = max(0, int(amount))
            current = max(0, min(maxCash, int(account.cash)))
            if current < cost:
                return False, current
            account.cash = current - cost
            self.Save()
            return True, account.cash

    def NextCharIdHint(self) -> int:
        with self.lock:
            return self.nextCharId

    def CheckNameExists(self, name: str) -> bool:
        with self.lock:
            self.ReloadIfChanged()
            lowered = name.lower()
            return any(char.name.lower() == lowered for char in self.charactersById.values())

    def CreateCharacter(
        self,
        account: Account,
        name: str,
        combo: int,
        pcBangProfile: int = defaultPcBangProfile,
    ) -> Character:
        with self.lock:
            self.ReloadIfChanged()
            account = self.accountsById.get(account.accountId, account)
            char = Character(
                charId=self.nextCharId,
                accountId=account.accountId,
                name=name,
                combo=combo,
                pcBangProfile=max(0, min(0xFF, int(pcBangProfile))),
            )
            char.AddDefaultCar()
            char.cars[-1].carId = self.nextCarId
            char.selectedCarId = self.nextCarId
            self.nextCarId += 1
            self.nextCharId += 1
            account.characters.append(char)
            self.charactersById[char.charId] = char
            self.Save()
            return char

    def DeleteCharacter(self, account: Account, charId: int) -> bool:
        with self.lock:
            self.ReloadIfChanged()
            account = self.accountsById.get(account.accountId, account)
            char = self.charactersById.get(charId)
            if not char or char.accountId != account.accountId:
                return False
            account.characters = [entry for entry in account.characters if entry.charId != charId]
            if account.selectedCharId == charId:
                account.selectedCharId = account.characters[-1].charId if account.characters else 0
            del self.charactersById[charId]
            self.Save()
            return True

    def GetCharacter(self, charId: int) -> Optional[Character]:
        with self.lock:
            self.ReloadIfChanged()
            return self.charactersById.get(charId)

    def GetCharacterByName(self, name: str, *, forceReload: bool = False) -> Optional[Character]:
        with self.lock:
            self.ReloadIfChanged(force=forceReload)
            lowered = name.strip().lower()
            if not lowered:
                return None
            for char in self.charactersById.values():
                if char.name.strip().lower() == lowered:
                    return char
            return None

    def AddCar(
        self,
        char: Character,
        modelId: int,
        name: str,
        level: int = 1,
        paintItemId: int = 0,
    ) -> Car:
        with self.lock:
            liveChar = self.charactersById.get(char.charId, char)
            car = Car(
                carId=self.nextCarId,
                modelId=modelId,
                name=name,
                level=level if level > 0 else 1,
            )
            self.nextCarId += 1
            liveChar.cars.append(car)
            if paintItemId > 0:
                for slot in (24, 25, 26):
                    liveChar.inventory.append(
                        InventoryItem(
                            slot=slot,
                            itemId=paintItemId,
                            count=1,
                            ownerId=car.carId,
                            endurance=defaultItemEndurance,
                            maxEndurance=defaultItemEndurance,
                        )
                    )
            if not liveChar.selectedCarId:
                liveChar.selectedCarId = car.carId
            self.Save()
            return car

    def LatestCharacter(self) -> Optional[Character]:
        with self.lock:
            self.ReloadIfChanged()
            for account in self.accountsById.values():
                if account.selectedCharId:
                    char = self.charactersById.get(account.selectedCharId)
                    if char:
                        return char
                if account.characters:
                    return account.characters[-1]
            return None

    def Save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "next_account_id": self.nextAccountId,
                "next_char_id": self.nextCharId,
                "next_car_id": self.nextCarId,
                "accounts": [self.AccountToDict(acc) for acc in self.accountsById.values()],
            }
            encoded = json.dumps(data, ensure_ascii=False, indent=2)
            tmpPath = self.path.with_name(f"{self.path.name}.tmp")
            tmpPath.write_text(encoded, encoding="utf-8")
            os.replace(tmpPath, self.path)
            self.dirty = False
            self.lastSaveAt = time.monotonic()
            self.RememberMtime()

    def ScheduleSave(self, minIntervalSec: float = 5.0) -> None:
        with self.lock:
            now = time.monotonic()
            if (now - self.lastSaveAt) >= minIntervalSec:
                self.Save()
            else:
                self.dirty = True

    def FlushDirty(self) -> None:
        with self.lock:
            if self.dirty:
                self.Save()

    def ReloadIfChanged(self, force: bool = False) -> bool:
        with self.lock:
            now = time.monotonic()
            if not force and self.mtimeNs and (now - self.lastStatAt) < 1.0:
                return False
            self.lastStatAt = now
            try:
                mtimeNs = self.path.stat().st_mtime_ns
            except OSError:
                return False
            if self.mtimeNs and mtimeNs == self.mtimeNs:
                return False
            return self.Load()

    def Load(self) -> bool:
        with self.lock:
            if not self.path.exists():
                return False
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.accountsByName.clear()
                self.accountsById.clear()
                self.charactersById.clear()

                for rawAcc in data.get("accounts", []):
                    account = self.AccountFromDict(rawAcc)
                    self.accountsByName[account.username.lower()] = account
                    self.accountsById[account.accountId] = account
                    for char in account.characters:
                        self.charactersById[char.charId] = char

                self.nextAccountId = max(
                    int(data.get("next_account_id", 1)),
                    max(self.accountsById.keys(), default=0) + 1,
                )
                self.nextCharId = max(
                    int(data.get("next_char_id", 1)),
                    max(self.charactersById.keys(), default=0) + 1,
                )
                maxCarId = max(
                    (car.carId for char in self.charactersById.values() for car in char.cars),
                    default=0,
                )
                self.nextCarId = max(int(data.get("next_car_id", 100)), maxCarId + 1, 100)

                if self.EnsureDefaults():
                    self.Save()
                else:
                    self.RememberMtime()
                return True
            except Exception:
                self.accountsByName.clear()
                self.accountsById.clear()
                self.charactersById.clear()
                self.nextAccountId = 1
                self.nextCharId = 1
                self.nextCarId = 100
                return False

    def RememberMtime(self) -> None:
        self.lastStatAt = time.monotonic()
        try:
            self.mtimeNs = self.path.stat().st_mtime_ns
        except OSError:
            self.mtimeNs = 0

    def AccountToDict(self, account: Account) -> dict:
        return {
            "account_id": account.accountId,
            "username": account.username,
            "account_state": max(0, min(0xFFFF, int(account.accountState))),
            "cash": max(0, min(maxCash, int(account.cash))),
            "selected_char_id": account.selectedCharId,
            "characters": [self.CharacterToDict(char) for char in account.characters],
        }

    def CashStoragesToDict(self, cashStorages: dict[int, tuple[int, int]]) -> dict:
        encoded: dict[str, dict[str, int]] = {}
        for storageIndex in sorted(cashStorages):
            if 1 <= int(storageIndex) < storageCount:
                expireDays, expireTicks = cashStorages[storageIndex]
                encoded[str(int(storageIndex) + 1)] = {
                    "expire_days": int(expireDays),
                    "expire_ticks": int(expireTicks),
                }
        return encoded

    def CashStoragesFromDict(self, raw: object) -> dict[int, tuple[int, int]]:
        parsed: dict[int, tuple[int, int]] = {}
        if not isinstance(raw, dict):
            return parsed
        for rawKey, rawVal in raw.items():
            try:
                storageNum = int(rawKey)
            except (TypeError, ValueError):
                continue
            storageIndex = storageNum - 1
            if not (1 <= storageIndex < storageCount) or not isinstance(rawVal, dict):
                continue
            days = int(rawVal.get("expire_days", 0))
            ticks = int(rawVal.get("expire_ticks", 0))
            if days > 0:
                parsed[storageIndex] = (days, max(0, min(21599, ticks)))
        return parsed

    def CharacterToDict(self, char: Character) -> dict:
        return {
            "char_id": char.charId,
            "account_id": char.accountId,
            "name": char.name,
            "combo": char.combo,
            "pcbang_profile": max(0, min(0xFF, int(char.pcBangProfile))),
            "level": char.level,
            "exp": max(0, min(maxMoney, int(char.exp))),
            "relax_gauge": max(0, min(maxRelaxGauge, int(char.relaxGauge))),
            "last_logout_at": max(0, int(char.lastLogoutAt)),
            "money": ClampCharacterMoney(char.money),
            "town_id": char.townId,
            "rp": max(0, min(maxMoney, int(char.rp))),
            "max_sp": char.maxSp,
            "inventory_slots": char.inventorySlots,
            "selected_car_id": char.selectedCarId,
            "total_mileage": char.totalMileage,
            "last_x": char.lastX,
            "last_y": char.lastY,
            "last_z": char.lastZ,
            "last_town": char.lastTown,
            "cars": [self.CarToDict(car) for car in char.cars],
            "inventory": [self.InventoryItemToDict(item) for item in char.inventory],
            "cash_storages": self.CashStoragesToDict(char.cashStorages),
            "deal_clients": list(char.dealClients),
            "deal_items": list(char.dealItems),
            "skills": list(char.skills),
            "active_quests": [self.QuestEntryToDict(entry) for entry in char.activeQuests],
            "completed_quests": list(char.completedQuests),
            "friends": [self.FriendEntryToDict(entry) for entry in char.friends],
            "pending_friend_requests": list(char.pendingFriendRequests),
        }

    def QuestEntryToDict(self, entry: QuestEntry) -> dict:
        data = {
            "quest_id": int(entry.questId),
            "state": 1 if int(entry.state) else 0,
        }
        if entry.title:
            data["title"] = str(entry.title)
        return data

    def FriendEntryToDict(self, entry: FriendEntry) -> dict:
        return {
            "char_id": entry.charId,
            "account_id": entry.accountId,
            "name": entry.name,
            "blocked": bool(entry.blocked),
            "pending": bool(entry.pending),
            "group_id": entry.groupId,
            "group_name": entry.groupName,
        }

    def CarToDict(self, car: Car) -> dict:
        return {
            "car_id": car.carId,
            "model_id": car.modelId,
            "name": car.name,
            "level": car.level,
            "car_type": max(0, min(0xFF, int(car.carType))),
            "exp": car.exp,
            "fuel": car.fuel,
            "max_fuel": car.maxFuel,
            "mileage": car.mileage,
        }

    def InventoryItemToDict(self, item: InventoryItem) -> dict:
        entry = {
            "slot": item.slot,
            "item_id": item.itemId,
            "count": item.count,
            "owner_id": item.ownerId,
            "option1": item.option1,
            "option2": item.option2,
            "option3": item.option3,
            "endurance": item.endurance,
            "max_endurance": item.maxEndurance,
        }
        if item.expireDays != permanentExpireDays or item.expireTicks != permanentExpireMinutes:
            entry["expire_days"] = int(item.expireDays)
            entry["expire_ticks"] = int(item.expireTicks)
        return entry

    def AccountFromDict(self, data: dict) -> Account:
        rawCash = data.get("cash", defaultCash)
        try:
            cashValue = int(rawCash)
        except (TypeError, ValueError):
            cashValue = defaultCash
        rawAccountState = data.get("account_state", defaultAccountState)
        try:
            accountStateValue = int(rawAccountState)
        except (TypeError, ValueError):
            accountStateValue = defaultAccountState
        account = Account(
            accountId=int(data.get("account_id", 0)),
            username=str(data.get("username", "")),
            accountState=accountStateValue,
            cash=cashValue,
            selectedCharId=int(data.get("selected_char_id", 0)),
        )
        account.characters = [self.CharacterFromDict(raw) for raw in data.get("characters", [])]
        return account

    def CharacterFromDict(self, data: dict) -> Character:
        cars = [self.CarFromDict(raw) for raw in data.get("cars", [])]
        defaultTotalMileage = sum(car.mileage for car in cars)
        char = Character(
            charId=int(data.get("char_id", 0)),
            accountId=int(data.get("account_id", 0)),
            name=str(data.get("name", "")),
            combo=int(data.get("combo", defaultCombo)),
            pcBangProfile=int(data.get("pcbang_profile", defaultPcBangProfile)),
            level=int(data.get("level", 60)),
            exp=int(data.get("exp", 0)),
            relaxGauge=int(data.get("relax_gauge", 0)),
            lastLogoutAt=int(data.get("last_logout_at", 0)),
            money=int(data.get("money", 12345678)),
            townId=int(data.get("town_id", 4097)),
            rp=int(data.get("rp", defaultRp)),
            maxSp=int(data.get("max_sp", defaultMaxSp)),
            inventorySlots=int(data.get("inventory_slots", defaultInventorySlots)),
            selectedCarId=int(data.get("selected_car_id", 0)),
            totalMileage=int(data.get("total_mileage", defaultTotalMileage)),
            lastX=float(data.get("last_x", 0.0)),
            lastY=float(data.get("last_y", 0.0)),
            lastZ=float(data.get("last_z", 0.0)),
            lastTown=int(data.get("last_town", 0)),
        )
        char.cars = cars
        char.inventory = [self.InventoryItemFromDict(raw) for raw in data.get("inventory", [])]
        char.cashStorages = self.CashStoragesFromDict(data.get("cash_storages"))
        char.dealClients = [int(shopId) for shopId in data.get("deal_clients", [])]
        char.dealItems = [int(itemId) for itemId in data.get("deal_items", [])]
        if "skills" in data and isinstance(data.get("skills"), list):
            char.skills = [int(skillId) for skillId in data.get("skills", [])]
        else:
            char.skills = list(defaultSkills)
        char.activeQuests = [self.QuestEntryFromDict(raw) for raw in data.get("active_quests", [])]
        char.completedQuests = [int(questId) for questId in data.get("completed_quests", [])]
        char.friends = [self.FriendEntryFromDict(raw) for raw in data.get("friends", [])]
        char.pendingFriendRequests = [int(reqId) for reqId in data.get("pending_friend_requests", [])]
        return char

    def QuestEntryFromDict(self, data: dict) -> QuestEntry:
        return QuestEntry(
            questId=int(data.get("quest_id", 0)),
            state=1 if int(data.get("state", 0)) else 0,
            title=str(data.get("title", "")),
        )

    def FriendEntryFromDict(self, data: dict) -> FriendEntry:
        return FriendEntry(
            charId=int(data.get("char_id", 0)),
            accountId=int(data.get("account_id", 0)),
            name=str(data.get("name", "")),
            blocked=bool(data.get("blocked", False)),
            pending=bool(data.get("pending", False)),
            groupId=int(data.get("group_id", 1)) or 1,
            groupName=str(data.get("group_name", "")),
        )

    def InventoryItemFromDict(self, data: dict) -> InventoryItem:
        return InventoryItem(
            slot=int(data.get("slot", 0)),
            itemId=int(data.get("item_id", 0)),
            count=int(data.get("count", 1)),
            ownerId=int(data.get("owner_id", 0)),
            option1=int(data.get("option1", 0)),
            option2=int(data.get("option2", 0)),
            option3=int(data.get("option3", 0)),
            endurance=int(data.get("endurance", 0)),
            maxEndurance=int(data.get("max_endurance", 0)),
            expireDays=int(data.get("expire_days", permanentExpireDays)),
            expireTicks=int(data.get("expire_ticks", permanentExpireMinutes)),
        )

    def CarFromDict(self, data: dict) -> Car:
        return Car(
            carId=int(data.get("car_id", 0)),
            modelId=int(data.get("model_id", 1)),
            name=str(data.get("name", "")),
            level=int(data.get("level", 1)),
            carType=int(data.get("car_type", 0)),
            exp=int(data.get("exp", 0)),
            fuel=int(data.get("fuel", defaultCarFuel)),
            maxFuel=int(data.get("max_fuel", defaultCarFuel)),
            mileage=int(data.get("mileage", 0)),
        )

    def EnsureDefaults(self) -> bool:
        changed = False
        for account in self.accountsById.values():
            clampedAccountState = max(0, min(0xFFFF, int(account.accountState)))
            if account.accountState != clampedAccountState:
                account.accountState = clampedAccountState
                changed = True
            clampedCash = max(0, min(maxCash, int(account.cash)))
            if account.cash != clampedCash:
                account.cash = clampedCash
                changed = True
        for char in self.charactersById.values():
            clampedMoney = ClampCharacterMoney(char.money)
            if char.money != clampedMoney:
                char.money = clampedMoney
                changed = True
            clampedExp = max(0, min(maxMoney, int(char.exp)))
            if char.exp != clampedExp:
                char.exp = clampedExp
                changed = True
            clampedPcBang = max(0, min(0xFF, int(char.pcBangProfile)))
            if char.pcBangProfile != clampedPcBang:
                char.pcBangProfile = clampedPcBang
                changed = True
            clampedRelax = max(0, min(maxRelaxGauge, int(char.relaxGauge)))
            if char.relaxGauge != clampedRelax:
                char.relaxGauge = clampedRelax
                changed = True
            clampedLogout = max(0, int(char.lastLogoutAt))
            if char.lastLogoutAt != clampedLogout:
                char.lastLogoutAt = clampedLogout
                changed = True
            if char.rp <= 0:
                char.rp = defaultRp
                changed = True
            elif char.rp > maxMoney:
                char.rp = maxMoney
                changed = True
            if char.inventorySlots <= 0:
                char.inventorySlots = defaultInventorySlots
                changed = True
            for item in char.inventory:
                if not item.ownerId:
                    item.ownerId = char.charId
                    changed = True
                if item.itemId > 0:
                    maxEndurance = GetItemMaxEndurance(item.itemId, defaultItemEndurance)
                    if item.maxEndurance <= 0 or item.maxEndurance != maxEndurance:
                        item.maxEndurance = maxEndurance
                        changed = True
                    if item.endurance <= 0 or item.endurance > item.maxEndurance:
                        item.endurance = item.maxEndurance
                        changed = True
                    if CanRollOptions(item.itemId) and not (item.option1 or item.option2 or item.option3):
                        item.option1, item.option2, item.option3 = RollItemOptions(item.itemId)
                        changed = True
            for car in char.cars:
                clampedCarType = max(0, min(0xFF, int(car.carType)))
                if car.carType != clampedCarType:
                    car.carType = clampedCarType
                    changed = True
                if car.fuel <= 0:
                    car.fuel = defaultCarFuel
                    changed = True
                if car.maxFuel <= 0:
                    car.maxFuel = defaultCarFuel
                    changed = True
                if car.maxFuel < car.fuel:
                    car.maxFuel = car.fuel
                    changed = True
                if car.mileage < 0:
                    car.mileage = 0
                    changed = True
            uniqueClients = list(dict.fromkeys(int(shopId) for shopId in char.dealClients if int(shopId) > 0))
            if uniqueClients != char.dealClients:
                char.dealClients = uniqueClients
                changed = True
            uniqueItems = list(dict.fromkeys(int(itemId) for itemId in char.dealItems if int(itemId) > 0))
            if uniqueItems != char.dealItems:
                char.dealItems = uniqueItems
                changed = True
            uniqueSkills = list(
                dict.fromkeys(int(skillId) for skillId in char.skills if 1 <= int(skillId) <= 0xFFFF)
            )
            if uniqueSkills != char.skills:
                char.skills = uniqueSkills
                changed = True
            uniqueCompleted = list(
                dict.fromkeys(int(questId) for questId in char.completedQuests if int(questId) > 0)
            )
            if uniqueCompleted != char.completedQuests:
                char.completedQuests = uniqueCompleted
                changed = True
            completedSet = set(uniqueCompleted)
            normalizedActive: list[QuestEntry] = []
            seenActiveIds: set[int] = set()
            activeChanged = False
            for entry in char.activeQuests:
                questId = int(entry.questId)
                if questId <= 0 or questId in completedSet or questId in seenActiveIds:
                    activeChanged = True
                    continue
                seenActiveIds.add(questId)
                clampedState = 1 if int(entry.state) else 0
                if entry.questId != questId or entry.state != clampedState:
                    entry.questId = questId
                    entry.state = clampedState
                    activeChanged = True
                normalizedActive.append(entry)
            if activeChanged or len(normalizedActive) != len(char.activeQuests):
                char.activeQuests = normalizedActive
                changed = True
        return changed


db = Database()
