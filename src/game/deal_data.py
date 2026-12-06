from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


dealClientObjectType = 0x0B
defaultDealShopStock = 20
defaultDealZoneRadius = 9.0
defaultDealZoneSides = 8


@dataclass(slots=True, frozen=True)
class DealItemDef:
    itemId: int
    name: str
    basePrice: int
    earningPrice: int
    expBase: int
    expPerKm: int
    carExpBase: int
    carExpPerKm: int
    originX: float
    originY: float
    originZ: float
    maxStack: int


@dataclass(slots=True, frozen=True)
class DealShopDef:
    dealShopId: int
    name: str
    regionCode: int
    x: float
    y: float
    z: float
    sellItemIds: tuple[int, ...]


dealItemDefs: tuple[DealItemDef, ...] = (
    DealItemDef(3490, '껌', 1400, 10, 3, 5, 3, 6, 1198.0, 650.0, 17.45, 5),
    DealItemDef(3491, '과자', 1680, 12, 3, 5, 3, 6, -702.0, 1385.0, 53.33, 5),
    DealItemDef(3492, '커피', 2100, 14, 3, 5, 3, 7, -377.0, -2075.0, 16.45, 5),
    DealItemDef(3493, '음료수', 2175, 14, 3, 5, 3, 7, -2477.0, -2005.0, 27.42, 5),
    DealItemDef(3494, '감기약', 2400, 15, 3, 5, 3, 7, 1723.0, -640.0, 16.79, 5),
    DealItemDef(3495, '배탈약', 2720, 17, 3, 5, 3, 7, -57.0, 1570.0, 31.81, 5),
    DealItemDef(3496, '박꺼스', 3145, 18, 3, 6, 3, 7, -1812.0, 1675.0, 27.63, 5),
    DealItemDef(3497, '해열제', 3196, 18, 3, 6, 3, 7, -3287.0, -290.0, 18.8, 5),
    DealItemDef(3498, '햄버거', 3420, 19, 3, 6, 3, 8, -1232.0, -2210.0, 30.55, 5),
    DealItemDef(3499, '짜장', 3990, 21, 3, 6, 3, 8, -1137.0, 1250.0, 48.89, 5),
    DealItemDef(3500, '갈비', 3600, 20, 3, 6, 3, 8, -682.0, 150.0, 39.57, 5),
    DealItemDef(3501, '궁중요리', 4800, 24, 3, 7, 3, 9, 0.0, 0.0, 0.0, 5),
    DealItemDef(3502, '초코핸드폰', 6000, 24, 3, 8, 3, 11, -2077.0, -1420.0, 16.11, 5),
    DealItemDef(3503, '디지털카메라', 6750, 25, 3, 9, 3, 12, 1143.0, -1160.0, 11.51, 5),
    DealItemDef(3504, '노트북', 8320, 26, 3, 11, 3, 14, -1357.0, 2420.0, 20.73, 5),
    DealItemDef(3505, '사탕', 1540, 11, 3, 5, 3, 6, 338.0, 1655.0, 42.67, 5),
    DealItemDef(3506, '아이스크림', 1950, 13, 3, 5, 3, 7, -1207.0, -1095.0, 18.75, 5),
    DealItemDef(3507, '무좀약', 2560, 16, 3, 5, 3, 7, -172.0, -1250.0, 29.69, 5),
    DealItemDef(3508, '비타민', 3060, 18, 3, 6, 3, 7, -1322.0, 265.0, 39.42, 5),
    DealItemDef(3509, '피자', 4180, 22, 3, 6, 3, 8, 0.0, 0.0, 0.0, 5),
    DealItemDef(3510, '회', 4700, 23, 3, 7, 3, 9, 0.0, 0.0, 0.0, 5),
    DealItemDef(3511, 'mp3', 6240, 24, 3, 9, 3, 11, -2477.0, 840.0, 31.07, 5),
    DealItemDef(3512, '전자사전', 7905, 25, 3, 10, 3, 13, 813.0, 330.0, 18.5, 5),
    DealItemDef(3513, '캠코더', 8910, 27, 3, 11, 3, 14, 368.0, 2255.0, 25.98, 5),
)

dealShopDefs: tuple[DealShopDef, ...] = (
    DealShopDef(1677, '중앙정형외과', 0, 276.16, 1226.37, 43.31, (3494, 3496, 3508)),
    DealShopDef(1748, '한마음마트(역삼1동)', 0, -196.88, 290.21, 22.58, (3505, 3490, 3491)),
    DealShopDef(2050, '토림촌', 0, 220.17, -553.9, 20.19, (3498, 3499, 3500)),
    DealShopDef(2513, '세븐일레븐', 0, -2459.6, -1575.93, 21.1, (3491, 3490, 3505)),
    DealShopDef(2523, '삼성 디지털프라자(서초2동)', 0, -2073.74, -1418.64, 16.09, (3502, 3503, 3504)),
    DealShopDef(2778, 'GS25', 0, -379.08, -2066.98, 16.32, (3490, 3491, 3505)),
    DealShopDef(2860, 'MizMedi 병원', 0, 959.48, -673.66, 17.9, (3508, 3496, 3494)),
    DealShopDef(3160, '형제수퍼', 0, 567.17, -280.28, 25.28, (3491, 3490, 3505)),
    DealShopDef(3799, 'ok마트', 0, -1002.52, -1469.54, 28.24, (3505, 3490, 3491)),
    DealShopDef(3870, 'SK 텔레콤', 0, -792.17, -912.66, 27.97, (3504, 3503, 3502)),
    DealShopDef(4319, '샤프 공식 대리점', 0, -753.13, 1624.86, 46.99, (3502, 3503, 3504)),
    DealShopDef(4574, 'Jazz PC', 0, -283.48, 1512.62, 32.5, (3504, 3503, 3502)),
    DealShopDef(5058, '동호숯불바베큐(역삼1동)', 0, -675.23, 155.28, 40.67, (3500, 3499, 3498)),
    DealShopDef(5456, '청학루', 0, -538.9, 2113.43, 30.03, (3498, 3499, 3500)),
    DealShopDef(6072, '파파이스(서초3동)', 0, -3077.4, -1582.85, 19.89, (3500, 3499, 3498)),
    DealShopDef(6353, '강남식품', 0, -2569.14, -141.87, 12.0, (3491, 3490, 3505)),
    DealShopDef(7564, '논현동 한성 칼국수 본점', 0, -1327.71, 1816.26, 27.3, (3498, 3499, 3500)),
    DealShopDef(7755, '어등', 0, -325.37, 2466.12, 31.73, (3500, 3499, 3498)),
    DealShopDef(8576, '스끼지', 0, -2495.97, 2072.85, 13.09, (3498, 3500, 3499)),
    DealShopDef(8695, 'Apple Center', 0, -2645.34, 1516.99, 23.55, (3502, 3503, 3504)),
    DealShopDef(9719, '한양약국(반포1동)', 0, -3276.32, -305.87, 19.77, (3494, 3496, 3508)),
    DealShopDef(10438, '차병원 생식의학 및 불임 유전체 연구센터', 0, -1343.49, 278.3, 39.04, (3508, 3494, 3496)),
    DealShopDef(10493, 'KTF(논현1동)', 0, -2467.58, 844.8, 31.09, (3504, 3503, 3502)),
    DealShopDef(10915, '한사랑비뇨기과', 0, -1626.55, 1017.69, 29.2, (3496, 3494, 3508)),
    DealShopDef(11454, '버거킹(역삼1동)', 0, -1305.36, -521.1, 31.5, (3498, 3499, 3500)),
    DealShopDef(11504, '맥 내과', 0, -1781.16, -718.22, 20.62, (3496, 3494, 3508)),
    DealShopDef(11749, '코아마트(역삼1동)', 0, -1206.9, -1099.47, 18.7, (3490, 3491, 3505)),
    DealShopDef(11972, '현대슈퍼', 0, -1626.74, -1685.2, 19.31, (3505, 3491, 3490)),
    DealShopDef(12865, '영동세브란스병원', 0, -170.76, -1257.68, 30.55, (3494, 3496, 3508)),
    DealShopDef(13285, '유내과', 0, 323.24, 144.05, 20.26, (3508, 3496, 3494)),
    DealShopDef(14245, '지영 온누리 약국', 0, 1715.62, -637.74, 16.8, (3494, 3496, 3508)),
    DealShopDef(14586, '베니건스(반포3동)', 0, -3761.88, 916.02, 12.05, (3498, 3500, 3499)),
    DealShopDef(14672, '도미노피자(잠원동)', 0, -2943.24, 1813.55, 12.91, (3499, 3500, 3498)),
    DealShopDef(15528, '호산 병원', 0, -1365.56, 2666.29, 18.8, (3496, 3494, 3508)),
    DealShopDef(15796, 'LG 텔레콤', 0, -556.77, 965.05, 55.26, (3502, 3504, 3503)),
    DealShopDef(16548, '클릭 PC방', 0, -2363.31, 475.16, 16.82, (3502, 3504, 3503)),
    DealShopDef(16705, '하이프라자', 0, 1158.23, -1153.19, 11.48, (3502, 3504, 3503)),
    DealShopDef(17122, '자연 미니 슈퍼', 0, -2472.24, -2011.33, 27.38, (3505, 3491, 3490)),
    DealShopDef(18059, '영빈관', 0, -1138.24, 1247.44, 48.9, (3498, 3500, 3499)),
    DealShopDef(18212, '김영민 내과', 0, 181.76, 860.92, 31.4, (3496, 3494, 3508)),
    DealShopDef(18687, 'LG25(삼성역 사거리)', 0, 1202.86, 659.05, 17.45, (3491, 3490, 3505)),
    DealShopDef(19310, '스스로 마트', 0, 40.78, -1828.97, 13.9, (3505, 3490, 3491)),
    DealShopDef(19340, 'KFC(양재역 사거리)', 0, -1225.32, -2212.85, 24.77, (3498, 3499, 3500)),
    DealShopDef(19377, 'PC방', 0, -1830.78, 2314.99, 19.78, (3502, 3504, 3503)),
    DealShopDef(19665, 'LG 전자 휘센', 0, 372.49, 2250.85, 25.99, (3503, 3504, 3502)),
    DealShopDef(19696, 'R.U.READY PC방', 0, 670.26, 1706.26, 28.2, (3502, 3504, 3503)),
    DealShopDef(19990, '안세 병원', 0, -1817.77, 1662.42, 27.95, (3496, 3494, 3508)),
    DealShopDef(20263, '새로나 슈퍼', 0, 786.82, 27.06, 28.52, (3491, 3490, 3505)),
    DealShopDef(22235, '종로세운상가', 0, -4764.56, 7317.33, 22.7, (3503, 3504, 3502)),
    DealShopDef(22820, '맥도날드(종로1,2,3,4가동)', 0, -5519.23, 7275.57, 25.66, (3500, 3498, 3499)),
    DealShopDef(24158, '만리장성(퇴계로5가)', 0, -4079.38, 6490.88, 29.57, (3499, 3498, 3500)),
    DealShopDef(25185, '황토군 토담면 오다리', 0, -5883.75, 6146.97, 37.61, (3500, 3498, 3499)),
    DealShopDef(25625, '한국HP공인서비스센터', 0, -5500.29, 6828.81, 26.86, (3502, 3504, 3503)),
    DealShopDef(26369, '숭례문 수입상가', 0, -6462.28, 6120.03, 37.24, (3503, 3504, 3502)),
    DealShopDef(28177, '시스템하우젠', 0, -3566.38, 5333.42, 44.19, (3502, 3503, 3504)),
    DealShopDef(28653, '주연테크 컴퓨터(옥수2동)', 0, -3348.19, 4005.16, 55.6, (3504, 3503, 3502)),
    DealShopDef(30456, '버들약국', 0, -4300.9, 3577.12, 47.63, (3496, 3494, 3508)),
    DealShopDef(31149, '두리마트', 0, -4459.08, 2679.84, 34.04, (3490, 3491, 3505)),
    DealShopDef(31355, '대한각', 0, -5087.53, 2924.62, 23.47, (3500, 3498, 3499)),
    DealShopDef(31628, '국일약국', 0, -5071.15, 3304.19, 50.7, (3496, 3494, 3508)),
    DealShopDef(31997, 'E할인마트', 0, -5447.44, 3912.03, 34.07, (3491, 3490, 3505)),
    DealShopDef(32029, '하늘을나는PC방', 0, -6374.39, 6664.0, 29.63, (3504, 3502, 3503)),
    DealShopDef(34298, '보령약국', 0, -4297.95, 7378.83, 21.17, (3494, 3496, 3508)),
    DealShopDef(35381, '가마고을(안국동사거리)', 0, -5802.12, 7857.33, 30.78, (3498, 3499, 3500)),
    DealShopDef(35475, '세종 온누리 약국', 0, -6400.48, 7433.42, 30.44, (3496, 3494, 3508)),
    DealShopDef(35829, '금강식품', 0, -5066.57, 6269.74, 37.15, (3490, 3491, 3505)),
    DealShopDef(36561, '월드마트(한남1동)', 0, -3657.38, 2918.94, 11.95, (3505, 3491, 3490)),
    DealShopDef(37100, '정화약국', 0, -6665.18, 4532.3, 18.74, (3494, 3496, 3508)),
    DealShopDef(37825, '풍년식당', 0, -6778.81, 5286.51, 26.46, (3498, 3499, 3500)),
    DealShopDef(38082, '안민약국', 0, -6329.73, 5072.26, 38.4, (3496, 3494, 3508)),
    DealShopDef(39416, '영일슈퍼', 0, -4146.89, 7008.7, 22.01, (3490, 3491, 3505)),
    DealShopDef(39970, '신성슈퍼', 0, -6131.41, 7188.03, 28.15, (3505, 3491, 3490)),
)

dealItemsById: dict[int, DealItemDef] = {item.itemId: item for item in dealItemDefs}
dealShopsById: dict[int, DealShopDef] = {shop.dealShopId: shop for shop in dealShopDefs}


def GetDealShop(dealShopId: int) -> Optional[DealShopDef]:
    return dealShopsById.get(int(dealShopId))


def IsDealItem(itemId: int) -> bool:
    return int(itemId) in dealItemsById


def GetDealItemMaxStack(itemId: int) -> int:
    item = dealItemsById.get(int(itemId))
    return item.maxStack if item else 1


def MakeDealClientObjectId(dealShopId: int) -> int:
    return (dealClientObjectType << 56) | (int(dealShopId) & 0xFFFFFFFF)


def ComputeDealDistanceKm(shop: DealShopDef, item: DealItemDef) -> float:
    return math.hypot(shop.x - item.originX, shop.y - item.originY) / 1000.0


def ComputeDealBuyPrice(shop: DealShopDef, itemId: int) -> int:
    item = dealItemsById.get(int(itemId))
    if not item:
        return 0
    return max(1, item.basePrice)


def ComputeDealSellQuote(shop: DealShopDef, itemId: int) -> tuple[int, int, int, int]:
    item = dealItemsById.get(int(itemId))
    if not item:
        return 0, 0, 0, 0
    distKm = ComputeDealDistanceKm(shop, item)
    distanceBonus = int(round(distKm * item.earningPrice * 10.0))
    if item.itemId in shop.sellItemIds:
        profit = max(item.earningPrice, distanceBonus // 4)
    else:
        profit = max(item.earningPrice * 5, distanceBonus)
    sellPrice = item.basePrice + profit
    charExp = max(item.expBase, int(round(item.expBase + distKm * item.expPerKm)))
    carExp = max(item.carExpBase, int(round(item.carExpBase + distKm * item.carExpPerKm)))
    return sellPrice, profit, charExp, carExp


def BuildDealShopSpline(
    shop: DealShopDef,
    radius: float = defaultDealZoneRadius,
    sides: int = defaultDealZoneSides,
) -> tuple[tuple[float, float, float], ...]:
    step = (math.pi * 2.0) / max(3, sides)
    return tuple(
        (
            shop.x + math.cos(index * step) * radius,
            shop.y + math.sin(index * step) * radius,
            shop.z,
        )
        for index in range(max(3, sides))
    )
