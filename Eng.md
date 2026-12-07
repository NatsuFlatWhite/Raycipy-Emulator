<p align="center">
  <a href="https://github.com/NatsuFlatWhite/Raycipy-Emulator">한국어</a>
  |
  <b>English</b>
</p>

# Raycipy-Emulator

A Python-based server emulator for running the Raycity v1.325 client, released on February 8, 2007.<br>
This is not a complete game server. It only implements some packets and is intended for **non-commercial purposes, mainly for exploring the game world and recreating nostalgic memories**.<br>
There are still many bugs, and many systems are not functional yet.

## Introduction

<p align="center">
  <img src="./Raycity_20260523_1408_001.png" alt="스크린샷" width="100%">
  <br>
  <sup>Dogok-dong village before the major redesign</sup>
</p>

v1.325 is a client version from about two months after the game's official service began.  
It contains many systems that are different from the later versions of the game, and it is the last version before the optimization patch that reduced field texture quality and overall details.

This emulator was created for people who want to revisit or experience Raycity from that early period.

Due to the age of the client, some compatibility issues may occur on modern Windows environments.  
One currently known issue is that enabling the engine sound may cause distorted or crackling audio.

## How to Run

[Download Client](https://drive.google.com/file/d/1ZnlqomkJ58C7djYhDAkFgFsNB7RA_zRK/view?usp=sharing)

Run the server through `main.py`, then launch the game with `Raycity.exe`.

At the login stage, enter any ID you want to use and connect to the server.  
An account will be created automatically.  
Created accounts are saved in `data/Raycity_db.json`.

## Features

- HTTP
  - Serves `serverlist.xml`
  - Serves the in-game Cash charge page and handles charge requests
- Game
  - Login handling
  - Character creation/deletion/selection
  - Vehicle purchase/list/info/selection
  - Inventory, equipment, trunk, and storage handling
  - Shop buying/selling, item movement, options, decal tuning, and Cash item purchases
  - Trading shop dialog and item trading
  - Field entry/movement, last town saving, combo, and character state updates
  - Field LuckyRain spawning and rewards
  - Bonus Time, Relax Bonus, and Distance Bonus systems
  - Agent list dispatch, TimeSync / KeepAlive
- Race Agent
  - Racing channels and room creation/joining/leaving
  - Solo/team modes, track/slot settings, ready and countdown
  - Checkpoints, rankings, and finish rewards with bonuses
- Traffic Agent
  - Traffic signals, lane changes, and nearby vehicle spawning/despawning
- Chat Agent
  - Chat channel join/leave
  - General/shout/whisper/notice chat and TCP relay
- Messenger Agent
  - Raynet friend add/accept/delete/block and presence sync
  - 1:1 and group chat rooms (open/invite/chat/leave)
- Billing
  - Replaces the launcher billing system for in-game Cash balance, purchase, and charge window support
- UDP
  - UDP Echo
  - Field entry-related responses
  - TimeSync
- DB
  - Default save path: `data/Raycity_db.json`
  - Stores account Cash, characters, vehicles, inventory, Cash storages, trading shops, friends, and more
