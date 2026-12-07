import argparse
import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))


def SetupLogging(debug: bool = False) -> None:
    level = logging.DEBUG if debug else logging.INFO
    fmt = "%(asctime)s [%(name)-14s] %(levelname)-8s %(message)s"
    logging.basicConfig(level=level, format=fmt, datefmt="%H:%M:%S")


async def RunServers() -> None:
    from src.game.database import db
    from src.network.billing_bridge import StartBillingBridge, StopBillingBridge
    from src.network.chat_agent import StartChatAgent
    from src.network.game_server import StartGameServer
    from src.network.http_server import StartHttpServer
    from src.network.messenger_agent import StartMessengerAgent
    from src.network.race_agent import StartRaceAgent
    from src.network.traffic_agent import StartTrafficAgent, StopTrafficWorld
    from src.network.udp_server import StartUdpServer

    billingBridge = StartBillingBridge(httpPort=80)
    httpServer = await StartHttpServer("0.0.0.0", 80)
    gameServer = await StartGameServer("0.0.0.0", 2180)
    raceAgent = await StartRaceAgent("0.0.0.0", 2181)
    trafficAgent = await StartTrafficAgent("0.0.0.0", 2182)
    chatAgent = await StartChatAgent("0.0.0.0", 2183)
    messengerAgent = await StartMessengerAgent("0.0.0.0", 2184)
    udpGameTransport = await StartUdpServer("0.0.0.0", 2180, "game")
    udpRaceTransport = await StartUdpServer("0.0.0.0", 2181, "race")
    udpTrafficTransport = await StartUdpServer("0.0.0.0", 2182, "traffic")
    udpChatTransport = await StartUdpServer("0.0.0.0", 2183, "chat")
    udpMessengerTransport = await StartUdpServer("0.0.0.0", 2184, "messenger")
    logging.getLogger("UdpServer").info("UDP server listening on 0.0.0.0:2180, 2181, 2182, 2183, 2184")

    print("=" * 50)
    print("  Raycity \033[38;2;55;118;171mPython\033[0m 1.325 Emulator")
    print("=" * 50)

    try:
        async with httpServer, gameServer, raceAgent, trafficAgent, chatAgent, messengerAgent:
            await asyncio.gather(
                httpServer.serve_forever(),
                gameServer.serve_forever(),
                raceAgent.serve_forever(),
                trafficAgent.serve_forever(),
                chatAgent.serve_forever(),
                messengerAgent.serve_forever(),
            )
    finally:
        StopTrafficWorld()
        udpGameTransport.close()
        udpRaceTransport.close()
        udpTrafficTransport.close()
        udpChatTransport.close()
        udpMessengerTransport.close()
        if billingBridge:
            StopBillingBridge()
        db.FlushDirty()


def Main() -> None:
    parser = argparse.ArgumentParser(description="Raycity Python 1.325 Emulator")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    args = parser.parse_args()
    SetupLogging(args.debug)
    asyncio.run(RunServers())


if __name__ == "__main__":
    Main()
