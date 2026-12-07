from __future__ import annotations

from src.packets.protocol import ComputeClassId


class Packet:
    # Handshake
    PcFirstAccept = ComputeClassId("PcFirstAccept")
    PqFirstPacket = ComputeClassId("PqFirstPacket")
    PrFirstPacket = ComputeClassId("PrFirstPacket")

    # Login / channel / agent
    PqLoginAgent = ComputeClassId("PqLoginAgent")
    PrLoginAgent = ComputeClassId("PrLoginAgent")
    PqUserLogin = ComputeClassId("PqUserLogin")
    PrUserLogin = ComputeClassId("PrUserLogin")
    PqEnterChannel = ComputeClassId("PqEnterChannel")
    PrEnterChannel = ComputeClassId("PrEnterChannel")
    PcGameAgentList = ComputeClassId("PcGameAgentList")

    # Character
    PqCheckExistCharacter = ComputeClassId("PqCheckExistCharacter")
    PrCheckExistCharacter = ComputeClassId("PrCheckExistCharacter")
    PqNewCharacter = ComputeClassId("PqNewCharacter")
    PrNewCharacter = ComputeClassId("PrNewCharacter")
    PqDelCharacter = ComputeClassId("PqDelCharacter")
    PrDelCharacter = ComputeClassId("PrDelCharacter")
    PqSelectCharacter = ComputeClassId("PqSelectCharacter")
    PrSelectCharacter = ComputeClassId("PrSelectCharacter")
    PqUpdateCharacterState = ComputeClassId("PqUpdateCharacterState")

    # Field / town
    PqEnterField = ComputeClassId("PqEnterField")
    PrEnterField = ComputeClassId("PrEnterField")
    PqLeaveField = ComputeClassId("PqLeaveField")
    PqMoveField = ComputeClassId("PqMoveField")
    PrMoveField = ComputeClassId("PrMoveField")
    PcPlayCarMove = ComputeClassId("PcPlayCarMove")
    PqSetLastTown = ComputeClassId("PqSetLastTown")
    PqUpdateMaxCombo = ComputeClassId("PqUpdateMaxCombo")
    PrUpdateMaxCombo = ComputeClassId("PrUpdateMaxCombo")
    PcAddLuckySpot = ComputeClassId("PcAddLuckySpot")
    PcDelLuckySpot = ComputeClassId("PcDelLuckySpot")
    GoqEatLuckySpot = ComputeClassId("GoqEatLuckySpot")
    GorEatLuckySpot = ComputeClassId("GorEatLuckySpot")

    # Car / inventory / shop
    PqBuyCar = ComputeClassId("PqBuyCar")
    PrBuyCar = ComputeClassId("PrBuyCar")
    PqGetCarInfo = ComputeClassId("PqGetCarInfo")
    PrGetCarInfo = ComputeClassId("PrGetCarInfo")
    PqGetCarList = ComputeClassId("PqGetCarList")
    PrGetCarList = ComputeClassId("PrGetCarList")
    PqSelectCar = ComputeClassId("PqSelectCar")
    PrSelectCar = ComputeClassId("PrSelectCar")
    PqGetInventory = ComputeClassId("PqGetInventory")
    PrGetInventory = ComputeClassId("PrGetInventory")
    PqBuyStock = ComputeClassId("PqBuyStock")
    PrBuyStock = ComputeClassId("PrBuyStock")
    PcBuyConfirm = ComputeClassId("PcBuyConfirm")
    PqDrawStorageItem = ComputeClassId("PqDrawStorageItem")
    PrDrawStorageItem = ComputeClassId("PrDrawStorageItem")
    PqSellInventoryItem = ComputeClassId("PqSellInventoryItem")
    PrSellInventoryItem = ComputeClassId("PrSellInventoryItem")
    PqDropInventoryItem = ComputeClassId("PqDropInventoryItem")
    PrDropInventoryItem = ComputeClassId("PrDropInventoryItem")
    PqMoveInventoryItem = ComputeClassId("PqMoveInventoryItem")
    PrMoveInventoryItem = ComputeClassId("PrMoveInventoryItem")
    PqEnchantItem = ComputeClassId("PqEnchantItem")
    PrEnchantItem = ComputeClassId("PrEnchantItem")

    # Race
    PqEnterRace = ComputeClassId("PqEnterRace")
    PrEnterRace = ComputeClassId("PrEnterRace")
    PqGetRaceList = ComputeClassId("PqGetRaceList")
    PrGetRaceList = ComputeClassId("PrGetRaceList")
    PqMakeRace = ComputeClassId("PqMakeRace")
    PrMakeRace = ComputeClassId("PrMakeRace")
    PqJoinRace = ComputeClassId("PqJoinRace")
    PrJoinRace = ComputeClassId("PrJoinRace")
    PqQuickJoinRace = ComputeClassId("PqQuickJoinRace")
    PqLeaveRace = ComputeClassId("PqLeaveRace")
    PrLeaveRace = ComputeClassId("PrLeaveRace")
    PcInitRace = ComputeClassId("PcInitRace")
    PcTermRace = ComputeClassId("PcTermRace")
    PcAddRaceMember = ComputeClassId("PcAddRaceMember")
    PcUpdateRaceMember = ComputeClassId("PcUpdateRaceMember")
    PcDelRaceMember = ComputeClassId("PcDelRaceMember")
    PqUpdateReady = ComputeClassId("PqUpdateReady")
    PqUpdateMyTeam = ComputeClassId("PqUpdateMyTeam")
    PqUpdateRaceTrack = ComputeClassId("PqUpdateRaceTrack")
    PqRaceChangeSlot = ComputeClassId("PqRaceChangeSlot")
    PcRaceChangeSlot = ComputeClassId("PcRaceChangeSlot")
    PqRaceKick = ComputeClassId("PqRaceKick")
    PcRefreshRaceInfo = ComputeClassId("PcRefreshRaceInfo")
    PqRaceStart = ComputeClassId("PqRaceStart")
    PrRaceStart = ComputeClassId("PrRaceStart")
    PqRaceLoadingDone = ComputeClassId("PqRaceLoadingDone")
    PrRaceLoadingDone = ComputeClassId("PrRaceLoadingDone")
    PcRaceStartCountDown = ComputeClassId("PcRaceStartCountDown")
    PqRaceCheckPoint = ComputeClassId("PqRaceCheckPoint")
    PrRaceCheckPoint = ComputeClassId("PrRaceCheckPoint")
    PcRaceUpdateTP = ComputeClassId("PcRaceUpdateTP")
    PqRaceGoalIn = ComputeClassId("PqRaceGoalIn")
    PrRaceGoalIn = ComputeClassId("PrRaceGoalIn")
    PcRaceFinishCountDown = ComputeClassId("PcRaceFinishCountDown")
    PcRaceResult = ComputeClassId("PcRaceResult")

    # Keep-alive / sync
    PqKeepAlive = ComputeClassId("PqKeepAlive")
    PqTimeSync = ComputeClassId("PqTimeSync")
    PrTimeSync = ComputeClassId("PrTimeSync")
    PqUdpEcho = ComputeClassId("PqUdpEcho")
    PrUdpEcho = ComputeClassId("PrUdpEcho")

    # Server push / object payloads
    PcUpdateMoney = ComputeClassId("PcUpdateMoney")
    PcUpdateExp = ComputeClassId("PcUpdateExp")
    PcUpdateCarExp = ComputeClassId("PcUpdateCarExp")
    PcUpdateBonusEvent = ComputeClassId("PcUpdateBonusEvent")
    PcMileageBonus = ComputeClassId("PcMileageBonus")
    PcUpdateInventory = ComputeClassId("PcUpdateInventory")
    PcUpdateSkill = ComputeClassId("PcUpdateSkill")
    PcUpdateQuestList = ComputeClassId("PcUpdateQuestList")
    QqAbandon = ComputeClassId("QqAbandon")
    QrAbandon = ComputeClassId("QrAbandon")
    PqCheatCode = ComputeClassId("PqCheatCode")
    PrCheatCode = ComputeClassId("PrCheatCode")
    PqUserStalk = ComputeClassId("PqUserStalk")
    PrUserStalk = ComputeClassId("PrUserStalk")
    PqStopUserStalk = ComputeClassId("PqStopUserStalk")
    PcStopUserStalk = ComputeClassId("PcStopUserStalk")
    CharacterInfo = ComputeClassId("CharacterInfo")
    CarInfo = ComputeClassId("CarInfo")
    Inventory = ComputeClassId("Inventory")
    QuestInfo = ComputeClassId("QuestInfo")

    # Traffic
    GopDelObjectVec = ComputeClassId("GopDelObjectVec")
    GopAICarMove = ComputeClassId("GopAICarMove")
    GopAICollide = ComputeClassId("GopAICollide")
    TeMoveInfo = ComputeClassId("TeMoveInfo")

    # DealClient
    PcAddDealClient = ComputeClassId("PcAddDealClient")
    PcDelDealClient = ComputeClassId("PcDelDealClient")
    PcUpdateDealClient = ComputeClassId("PcUpdateDealClient")
    PcUpdateDealItem = ComputeClassId("PcUpdateDealItem")
    PqTalkDealClient = ComputeClassId("PqTalkDealClient")
    PrTalkDealClient = ComputeClassId("PrTalkDealClient")
    PqGetDealItem = ComputeClassId("PqGetDealItem")
    PrGetDealItem = ComputeClassId("PrGetDealItem")
    PqDealBuyItem = ComputeClassId("PqDealBuyItem")
    PrDealBuyItem = ComputeClassId("PrDealBuyItem")
    PqDealSellItem = ComputeClassId("PqDealSellItem")
    PrDealSellItem = ComputeClassId("PrDealSellItem")
    PqDealPickItem = ComputeClassId("PqDealPickItem")
    PrDealPickItem = ComputeClassId("PrDealPickItem")
    PqGetDealQuest = ComputeClassId("PqGetDealQuest")
    PrGetDealQuest = ComputeClassId("PrGetDealQuest")

    # Chat / relay
    ChatMsg = ComputeClassId("ChatMsg")
    PcChatMsg = ComputeClassId("PcChatMsg")
    PcChatMsgGlobal = ComputeClassId("PcChatMsgGlobal")
    PqLeaveChannel = ComputeClassId("PqLeaveChannel")
    PqTcpRelay = ComputeClassId("PqTcpRelay")

    # Raynet
    PcFriendFirst = ComputeClassId("PcFriendFirst")
    PcFriendList = ComputeClassId("PcFriendList")
    PcFriendState = ComputeClassId("PcFriendState")
    PqMyStateChange = ComputeClassId("PqMyStateChange")
    PrMyStateChange = ComputeClassId("PrMyStateChange")
    PqAddFriend = ComputeClassId("PqAddFriend")
    PrAddFriend = ComputeClassId("PrAddFriend")
    PqDelFriend = ComputeClassId("PqDelFriend")
    PrDelFriend = ComputeClassId("PrDelFriend")
    PqAdmitAddFriend = ComputeClassId("PqAdmitAddFriend")
    PrAdmitAddFriend = ComputeClassId("PrAdmitAddFriend")
    PqBlockFriend = ComputeClassId("PqBlockFriend")
    PrBlockFriend = ComputeClassId("PrBlockFriend")
    PqOpenMsgSession = ComputeClassId("PqOpenMsgSession")
    PrOpenMsgSession = ComputeClassId("PrOpenMsgSession")
    PcOpenMsgSession = ComputeClassId("PcOpenMsgSession")
    PqCloseMsgSession = ComputeClassId("PqCloseMsgSession")
    PrCloseMsgSession = ComputeClassId("PrCloseMsgSession")
    PqInviteToMsgSession = ComputeClassId("PqInviteToMsgSession")
    PrInviteToMsgSession = ComputeClassId("PrInviteToMsgSession")
    PqChatMsgSession = ComputeClassId("PqChatMsgSession")
    PrChatMsgSession = ComputeClassId("PrChatMsgSession")
    PcChatMsgSession = ComputeClassId("PcChatMsgSession")
    PcUserEnterMsgSession = ComputeClassId("PcUserEnterMsgSession")
    PcUserLeaveMsgSession = ComputeClassId("PcUserLeaveMsgSession")
    PqUserChannelName = ComputeClassId("PqUserChannelName")
    PrUserChannelName = ComputeClassId("PrUserChannelName")
    PqUserKick = ComputeClassId("PqUserKick")
    PrUserKick = ComputeClassId("PrUserKick")


clientPacketNames = (
    "GoAICar",
    "GoCitizen",
    "GoDealClient",
    "GoLuckySpot",
    "GoMovCar",
    "GoMovDrivenCar",
    "GoNpc",
    "GoNpcAction",
    "GoNpcActionDeliver",
    "GoNpcActionTalk",
    "GoNpcActionTaxi",
    "GoObstacle",
    "GoPacketLump",
    "GoPerson",
    "GoPlayCar",
    "GoStaticCar",
    "GoUserCar",
    "GopAICarMove",
    "GopAICollide",
    "GopCarStatus",
    "GopDelObject",
    "GopDelObjectVec",
    "GopNewObject",
    "GopObsPosition",
    "GopQueryObject",
    "GoqEatLuckySpot",
    "GorEatLuckySpot",
    "PcAddContestRaceMember",
    "PcAddDealClient",
    "PcAddLuckySpot",
    "PcAddMember",
    "PcAddNpc",
    "PcAddPeer",
    "PcAddRaceMember",
    "PcBuyConfirm",
    "PcChatMsg",
    "PcChatMsgGlobal",
    "PcChatMsgSession",
    "PcContestRaceFinish",
    "PcContestRacePassCheckPoint",
    "PcContestRacePassCheckPointIncorrect",
    "PcContestRacePassCheckPointResult",
    "PcDealClientContract",
    "PcDealItemContract",
    "PcDealPickItemClear",
    "PcDelContestRaceMember",
    "PcDelDealClient",
    "PcDelLuckySpot",
    "PcDelMember",
    "PcDelNpc",
    "PcDelPeer",
    "PcDelRaceMember",
    "PcDuelRaceFinishCountDown",
    "PcDuelRaceGiveUp",
    "PcDuelRaceLoadingDone",
    "PcDuelRaceNewRecord",
    "PcDuelRaceNoticeGiveUp",
    "PcDuelRacePassCheckPoint",
    "PcDuelRacePassCheckPointIncorrect",
    "PcDuelRaceReward",
    "PcDuelRaceStartCountDown",
    "PcExpiredItem",
    "PcFirstAccept",
    "PcFriendFirst",
    "PcFriendList",
    "PcFriendState",
    "PcGameAgentList",
    "PcInitContestRace",
    "PcInitDuelRace",
    "PcInitParty",
    "PcInitRace",
    "PcJoinPartyError",
    "PcMileageBonus",
    "PcNotifyDealEvent",
    "PcNotifyEndContestRaceEvent",
    "PcNotifyStartContestRaceEvent",
    "PcOpenMsgSession",
    "PcPartyUserInput",
    "PcPlayCarMove",
    "PcRaceChangeSlot",
    "PcRaceFinishCountDown",
    "PcRaceHackSuspect",
    "PcRaceResult",
    "PcRaceStartCountDown",
    "PcRaceUpdateTP",
    "PcRefreshRaceInfo",
    "PcSetBingoCardList",
    "PcStartContestRace",
    "PcStopUserStalk",
    "PcTermParty",
    "PcTermRace",
    "PcTrade",
    "PcTradeClose",
    "PcTradeConfirmState",
    "PcTradeInventoryChange",
    "PcTradeMoney",
    "PcTradeOpen",
    "PcUpdateBonusEvent",
    "PcUpdateCarExp",
    "PcUpdateDealClient",
    "PcUpdateDealItem",
    "PcUpdateEndurance",
    "PcUpdateExp",
    "PcUpdateInventory",
    "PcUpdateMail",
    "PcUpdateMoney",
    "PcUpdateNpc",
    "PcUpdateOverralRaceResult",
    "PcUpdatePartyInfo",
    "PcUpdatePartyMember",
    "PcUpdatePeer",
    "PcUpdateQuestList",
    "PcUpdateRaceMember",
    "PcUpdateSkill",
    "PcUserEnterMsgSession",
    "PcUserLeaveMsgSession",
    "PqAddFriend",
    "PqAdmitAddFriend",
    "PqBlockFriend",
    "PqBuyCar",
    "PqBuyStock",
    "PqChangePartyBoss",
    "PqChargeFuel",
    "PqChatMsgSession",
    "PqCheatCode",
    "PqCheckExistCharacter",
    "PqClientInfo",
    "PqCloseMsgSession",
    "PqContestRaceMemberUpdate",
    "PqDealBuyItem",
    "PqDealPickItem",
    "PqDealSellItem",
    "PqDelCharacter",
    "PqDelFriend",
    "PqDeleteBingoCard",
    "PqDrawStorageItem",
    "PqDropInventoryItem",
    "PqEnchantItem",
    "PqEnterChannel",
    "PqEnterField",
    "PqEnterRace",
    "PqFee",
    "PqFillBingoCell",
    "PqFirstPacket",
    "PqGetAttachItem",
    "PqGetBingoCardCellInfo",
    "PqGetCarInfo",
    "PqGetCarList",
    "PqGetDealItem",
    "PqGetDealQuest",
    "PqGetInventory",
    "PqGetRaceList",
    "PqHackSuspect",
    "PqInviteConfirmDuelRace",
    "PqInviteDuelRace",
    "PqInviteParty",
    "PqInvitePartyConfirm",
    "PqInviteToMsgSession",
    "PqJoinContestRace",
    "PqJoinRace",
    "PqKeepAlive",
    "PqKickParty",
    "PqLeaveChannel",
    "PqLeaveContestRace",
    "PqLeaveField",
    "PqLeaveParty",
    "PqLeaveRace",
    "PqLoginAgent",
    "PqMakeDuelRace",
    "PqMakeParty",
    "PqMakeRace",
    "PqMoveAttachItem",
    "PqMoveField",
    "PqMoveInventoryItem",
    "PqMyStateChange",
    "PqNewCharacter",
    "PqOnUpdatePartyMember",
    "PqOpenMsgSession",
    "PqQuickJoinRace",
    "PqRaceChangeSlot",
    "PqRaceCheckPoint",
    "PqRaceGoalIn",
    "PqRaceKick",
    "PqRaceLoadingDone",
    "PqRaceStart",
    "PqRelayClientInfo",
    "PqRepairEndurance",
    "PqRewardBingoCard",
    "PqSelectCar",
    "PqSelectCharacter",
    "PqSellInventoryItem",
    "PqSendMail",
    "PqSetLastTown",
    "PqSetMailState",
    "PqStopUserStalk",
    "PqTalkDealClient",
    "PqTcpRelay",
    "PqTimeSync",
    "PqTrade",
    "PqTradeClose",
    "PqTradeConfirmState",
    "PqTradeMoney",
    "PqTradeMoveToTradeInventory",
    "PqUdpEcho",
    "PqUdpPeerEcho",
    "PqUdpRelay",
    "PqUpdateCharacterState",
    "PqUpdateExpiredInventory",
    "PqUpdateMaxCombo",
    "PqUpdateMyTeam",
    "PqUpdateRaceTrack",
    "PqUpdateReady",
    "PqUseBingoCardItem",
    "PqUseEventApplyItem",
    "PqUseQuestStartItem",
    "PqUserChannelName",
    "PqUserKick",
    "PqUserLogin",
    "PqUserStalk",
    "PrAddFriend",
    "PrAdmitAddFriend",
    "PrBlockFriend",
    "PrBuyCar",
    "PrBuyStock",
    "PrChargeFuel",
    "PrChatMsgSession",
    "PrCheatCode",
    "PrCheckExistCharacter",
    "PrClientInfo",
    "PrCloseMsgSession",
    "PrContestRaceMemberUpdate",
    "PrDealBuyItem",
    "PrDealPickItem",
    "PrDealSellItem",
    "PrDelCharacter",
    "PrDelFriend",
    "PrDeleteBingoCard",
    "PrDrawStorageItem",
    "PrDropInventoryItem",
    "PrEnchantItem",
    "PrEnterChannel",
    "PrEnterField",
    "PrEnterRace",
    "PrFee",
    "PrFillBingoCell",
    "PrFirstPacket",
    "PrGetAttachItem",
    "PrGetBingoCardCellInfo",
    "PrGetCarInfo",
    "PrGetCarList",
    "PrGetDealItem",
    "PrGetDealQuest",
    "PrGetInventory",
    "PrGetRaceList",
    "PrInviteConfirmDuelRace",
    "PrInviteDuelRace",
    "PrInviteParty",
    "PrInvitePartyConfirm",
    "PrInviteToMsgSession",
    "PrJoinContestRaceFail",
    "PrJoinRace",
    "PrKickParty",
    "PrLeaveContestRace",
    "PrLeaveParty",
    "PrLeaveRace",
    "PrLoginAgent",
    "PrMakeDuelRaceFail",
    "PrMakeParty",
    "PrMakeRace",
    "PrMoveAttachItem",
    "PrMoveField",
    "PrMoveInventoryItem",
    "PrMyStateChange",
    "PrNewCharacter",
    "PrOpenMsgSession",
    "PrRaceCheckPoint",
    "PrRaceGoalIn",
    "PrRaceLoadingDone",
    "PrRaceStart",
    "PrRelayClientInfo",
    "PrRepairEndurance",
    "PrRewardBingoCard",
    "PrSelectCar",
    "PrSelectCharacter",
    "PrSellInventoryItem",
    "PrSendMail",
    "PrSetMailState",
    "PrTalkDealClient",
    "PrTimeSync",
    "PrTrade",
    "PrUdpEcho",
    "PrUdpPeerEcho",
    "PrUdpRelay",
    "PrUpdateMaxCombo",
    "PrUseBingoCardItem",
    "PrUseEventApplyItem",
    "PrUseQuestStartItem",
    "PrUserChannelName",
    "PrUserKick",
    "PrUserLogin",
    "PrUserStalk",
)

packetNameById = {ComputeClassId(name): name for name in clientPacketNames}
packetNameById.update({
    value: name
    for name, value in vars(Packet).items()
    if not name.startswith("_") and isinstance(value, int)
})

packetIds = frozenset(packetNameById)


def GetPacketName(packetId: int | None) -> str:
    if packetId is None:
        return "unknown"
    masked = int(packetId) & 0xFFFFFFFF
    return packetNameById.get(masked, f"unknown_0x{masked:08X}")
