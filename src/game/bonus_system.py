from __future__ import annotations

import time
from typing import Optional

from src.game.database import Car, Character, maxMoney, maxRelaxGauge


bonusTimeActive = True
bonusTimeName = "상시 보너스 타임"
bonusTimeExpRate = 1.5
bonusTimeRainRate = 1.5

relaxBonusExpRate = 1.4
relaxMinOfflineMinutes = 60
relaxGaugePerMinute = 3

mileageMetersPerKm = 1000
mileageShortStepKm = 10
mileageShortStepExp = 10
mileageLongStepKm = 1000
mileageLongStepExp = 100

maxCharacterLevel = 999
maxCarLevel = 999


def GetUserNextLevelExp(level: int) -> int:
    resolvedLevel = max(1, min(maxCharacterLevel, int(level or 1)))
    return max(100, resolvedLevel * 200)


def GetCarNextLevelExp(level: int) -> int:
    resolvedLevel = max(1, min(maxCarLevel, int(level or 1)))
    return max(100, resolvedLevel * 50)


def GetUserExpProgress(char: Optional[Character]) -> tuple[int, int]:
    if not char:
        return 0, GetUserNextLevelExp(1)
    nextExp = GetUserNextLevelExp(char.level)
    curExp = max(0, min(nextExp, int(char.exp)))
    return curExp, nextExp


def GetCarExpProgress(car: Optional[Car]) -> tuple[int, int]:
    if not car:
        return 0, GetCarNextLevelExp(1)
    nextExp = GetCarNextLevelExp(car.level)
    curExp = max(0, min(nextExp, int(car.exp)))
    return curExp, nextExp


def AddUserExp(char: Optional[Character], amount: int) -> int:
    if not char or amount <= 0:
        return 0
    gained = int(amount)
    level = max(1, min(maxCharacterLevel, int(char.level or 1)))
    exp = max(0, int(char.exp)) + gained
    while level < maxCharacterLevel:
        nextExp = GetUserNextLevelExp(level)
        if exp < nextExp:
            break
        exp -= nextExp
        level += 1
    char.level = level
    char.exp = max(0, min(maxMoney, exp))
    return gained


def AddCarExp(car: Optional[Car], amount: int) -> int:
    if not car or amount <= 0:
        return 0
    gained = int(amount)
    level = max(1, min(maxCarLevel, int(car.level or 1)))
    exp = max(0, int(car.exp)) + gained
    while level < maxCarLevel:
        nextExp = GetCarNextLevelExp(level)
        if exp < nextExp:
            break
        exp -= nextExp
        level += 1
    car.level = level
    car.exp = max(0, min(maxMoney, exp))
    return gained


def ApplyRainBonus(baseRain: int, *, applyBonusTime: bool = True) -> int:
    amount = max(0, int(baseRain))
    if amount <= 0:
        return 0
    rate = bonusTimeRainRate if (applyBonusTime and bonusTimeActive) else 1.0
    return max(1, min(maxMoney, int(amount * rate + 0.5)))


def ApplyOfflineRelaxGain(char: Optional[Character], nowTimestamp: Optional[int] = None) -> int:
    if not char:
        return 0
    nowSec = int(nowTimestamp if nowTimestamp is not None else time.time())
    lastLogout = max(0, int(char.lastLogoutAt))
    gained = 0
    if lastLogout > 0 and nowSec > lastLogout:
        offlineMinutes = (nowSec - lastLogout) // 60
        if offlineMinutes > relaxMinOfflineMinutes:
            before = max(0, min(maxRelaxGauge, int(char.relaxGauge)))
            after = min(maxRelaxGauge, before + offlineMinutes * relaxGaugePerMinute)
            char.relaxGauge = after
            gained = max(0, after - before)
    char.lastLogoutAt = 0
    return gained


def MarkCharacterLogout(char: Optional[Character], nowTimestamp: Optional[int] = None) -> None:
    if not char:
        return
    char.lastLogoutAt = max(0, int(nowTimestamp if nowTimestamp is not None else time.time()))


def GrantExpWithBonuses(
    char: Optional[Character],
    car: Optional[Car],
    baseUserExp: int,
    baseCarExp: int,
    *,
    applyBonusTime: bool = True,
    applyRelax: bool = True,
) -> tuple[int, int, bool]:
    if not char:
        return 0, 0, False
    rawUser = max(0, int(baseUserExp))
    rawCar = max(0, int(baseCarExp))
    if rawUser <= 0 and rawCar <= 0:
        return 0, 0, False

    bonusRate = bonusTimeExpRate if (applyBonusTime and bonusTimeActive) else 1.0
    currentRelax = max(0, min(maxRelaxGauge, int(char.relaxGauge)))
    usedRelax = bool(applyRelax and currentRelax > 0)
    relaxRate = relaxBonusExpRate if usedRelax else 1.0
    totalRate = bonusRate * relaxRate

    finalUserExp = max(1, int(rawUser * totalRate + 0.5)) if rawUser > 0 else 0
    finalCarExp = max(1, int(rawCar * totalRate + 0.5)) if (car is not None and rawCar > 0) else 0

    if finalUserExp > 0:
        AddUserExp(char, finalUserExp)
    if car is not None and finalCarExp > 0:
        AddCarExp(car, finalCarExp)

    if usedRelax:
        consumed = finalUserExp if finalUserExp > 0 else finalCarExp
        char.relaxGauge = max(0, currentRelax - consumed)

    return finalUserExp, finalCarExp, usedRelax


def ComputeMileageBonusExp(oldMileageMeters: int, newMileageMeters: int) -> tuple[int, int]:
    oldM = max(0, int(oldMileageMeters))
    newM = max(0, int(newMileageMeters))
    if newM <= oldM:
        return 0, 0
    oldKm = oldM // mileageMetersPerKm
    newKm = newM // mileageMetersPerKm
    userExp = 0
    carExp = 0

    oldShort = oldKm // mileageShortStepKm
    newShort = newKm // mileageShortStepKm
    if newShort > oldShort:
        deltaShort = newShort - oldShort
        userExp += deltaShort * mileageShortStepExp
        carExp += deltaShort * mileageShortStepExp

    oldLong = oldKm // mileageLongStepKm
    newLong = newKm // mileageLongStepKm
    if newLong > oldLong:
        deltaLong = newLong - oldLong
        userExp += deltaLong * mileageLongStepExp
        carExp += deltaLong * mileageLongStepExp

    return userExp, carExp
