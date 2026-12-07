from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from typing import Optional

from src.game.database import db
from src.game.item_data import GetCashStockBySaleId


logger = logging.getLogger("BillingBridge")

pmangWindowTitle = "D7CD782E-A5B6-471d-9564-72F87BA18BDF"
pmangWindowClass = "피망 - 대한민국 No.1 게임포털 피망!"

cmdQueryCash = "52401F44-E3B9-4bc9-A58F-89A477DF3726"
cmdBuyCash = "6487A280-3B1C-4e8f-9DA5-FDADD9978041"
cmdChargeCash = "690D6E17-6D6A-4f51-9F8A-F81339DAB686"

eventQueryCash = "4E7915B7-3786-4312-9CB7-BB0C8E346746"
eventBuyCash = "A79D448A-BD05-455d-9B3A-9E83F4826360"
eventChargeCash = "D5AA957D-79AB-41b9-9AB4-B304AC80428D"

wmDestroy = 0x0002
wmClose = 0x0010
wmCopyGlobalData = 0x0049
wmCopyData = 0x004A
msgfltAllow = 1
smtoAbortIfHung = 0x0002
eventModifyState = 0x0002
wsOverlapped = 0x00000000


def EncodeAnsiMessage(text: str) -> bytes:
    encoding = "mbcs" if sys.platform == "win32" else "utf-8"
    try:
        return text.encode(encoding, errors="replace") + b"\x00"
    except LookupError:
        return text.encode("ascii", errors="replace") + b"\x00"


def ParseBuyCashPayload(message: str) -> Optional[tuple[int, int, int]]:
    if not message.startswith(cmdBuyCash + "="):
        return None
    rawArgs = message.split("=", 1)[1].strip()
    parts = rawArgs.split("|")
    if len(parts) < 3:
        return None
    try:
        saleId = int(parts[0])
        accountId = int(parts[1])
        charId = int(parts[2])
    except ValueError:
        return None
    return saleId, accountId, charId


class BillingState:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.activeAccountId: int = 0
        self.hwndToAccountId: dict[int, int] = {}
        self.confirmedPurchases: list[tuple[int, int, int, float]] = []

    def SetActiveAccount(self, accountId: int) -> None:
        resolvedId = int(accountId or 0)
        if resolvedId <= 0:
            return
        with self.lock:
            self.activeAccountId = resolvedId

    def BindClientHwnd(self, clientHwnd: int, accountId: int) -> None:
        if clientHwnd and accountId > 0:
            with self.lock:
                self.hwndToAccountId[int(clientHwnd)] = int(accountId)

    def ResolveAccountId(self, clientHwnd: int = 0, explicitAccountId: int = 0, charId: int = 0) -> int:
        if explicitAccountId > 0:
            if db.GetAccount(explicitAccountId, forceReload=True) is not None:
                return int(explicitAccountId)
        if charId > 0:
            char = db.GetCharacter(charId)
            if char and char.accountId > 0:
                return int(char.accountId)
        with self.lock:
            if clientHwnd and int(clientHwnd) in self.hwndToAccountId:
                boundId = self.hwndToAccountId[int(clientHwnd)]
                if db.GetAccount(boundId, forceReload=True) is not None:
                    return boundId
            if self.activeAccountId > 0:
                if db.GetAccount(self.activeAccountId, forceReload=True) is not None:
                    return self.activeAccountId
        latest = db.LatestAccount(forceReload=True)
        return latest.accountId if latest else 0

    def RecordConfirmedPurchase(self, accountId: int, charId: int, stockId: int) -> None:
        now = time.monotonic()
        with self.lock:
            self.confirmedPurchases = [
                entry for entry in self.confirmedPurchases if (now - entry[3]) <= 120.0
            ]
            self.confirmedPurchases.append((int(accountId), int(charId), int(stockId), now))

    def ConsumeConfirmedPurchase(self, accountId: int, charId: int, stockId: int) -> bool:
        now = time.monotonic()
        with self.lock:
            self.confirmedPurchases = [
                entry for entry in self.confirmedPurchases if (now - entry[3]) <= 120.0
            ]
            for idx, (recAcc, recChar, recStock, ignoredTs) in enumerate(self.confirmedPurchases):
                if recStock == int(stockId) and (recAcc == int(accountId) or (charId and recChar == int(charId))):
                    self.confirmedPurchases.pop(idx)
                    return True
        return False

    def HandleQueryCash(self, clientHwnd: int = 0) -> tuple[str, int, int]:
        accountId = self.ResolveAccountId(clientHwnd=clientHwnd)
        balance = db.GetAccountCash(accountId) if accountId > 0 else 0
        return f"CASH={balance}", accountId, balance

    def HandleBuyCash(self, message: str, clientHwnd: int = 0) -> tuple[str, bool, int, int]:
        parsed = ParseBuyCashPayload(message)
        if parsed is None:
            return "RESULT=0|RETMSG=Invalid cash request.|CASH=0", False, 0, 0
        saleId, rawAccountId, charId = parsed
        accountId = self.ResolveAccountId(clientHwnd=clientHwnd, explicitAccountId=rawAccountId, charId=charId)
        if clientHwnd and accountId > 0:
            self.BindClientHwnd(clientHwnd, accountId)

        stock = GetCashStockBySaleId(saleId)
        if stock is None:
            balance = db.GetAccountCash(accountId) if accountId > 0 else 0
            return f"RESULT=0|RETMSG=Unknown cash stock.|CASH={balance}", False, accountId, balance

        if accountId <= 0:
            return "RESULT=0|RETMSG=Account not found.|CASH=0", False, 0, 0

        ok, remainingCash = db.SpendAccountCash(accountId, stock.price)
        if not ok:
            return f"RESULT=0|RETMSG=캐쉬가 부족합니다.|CASH={remainingCash}", False, accountId, remainingCash

        self.RecordConfirmedPurchase(accountId, charId, stock.stockId)
        return f"RESULT=1|RETMSG=|CASH={remainingCash}", True, accountId, remainingCash

    def BuildChargeUrl(self, clientHwnd: int = 0, httpPort: int = 80) -> tuple[str, int]:
        accountId = self.ResolveAccountId(clientHwnd=clientHwnd)
        hostPart = "127.0.0.1" if httpPort == 80 else f"127.0.0.1:{httpPort}"
        return f"http://{hostPart}/billing/charge?account={accountId}", accountId


if sys.platform == "win32":
    from ctypes import wintypes

    lresultType = ctypes.c_ssize_t
    wparamType = ctypes.c_size_t
    lparamType = ctypes.c_ssize_t
    wndProcType = ctypes.WINFUNCTYPE(lresultType, wintypes.HWND, wintypes.UINT, wparamType, lparamType)

    class CopyDataStruct(ctypes.Structure):
        _fields_ = [
            ("dwData", ctypes.c_size_t),
            ("cbData", wintypes.DWORD),
            ("lpData", ctypes.c_void_p),
        ]

    class WndClassExW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", wndProcType),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wparamType, lparamType]
    user32.DefWindowProcW.restype = lresultType
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WndClassExW)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.UnregisterClassW.restype = wintypes.BOOL
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wparamType, lparamType]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wparamType, lparamType]
    user32.SendMessageW.restype = lresultType
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wparamType,
        lparamType,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = lresultType
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = lresultType
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    if hasattr(user32, "ChangeWindowMessageFilterEx"):
        user32.ChangeWindowMessageFilterEx.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        user32.ChangeWindowMessageFilterEx.restype = wintypes.BOOL

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL


class WindowsBillingBridge:
    def __init__(
        self,
        state: Optional[BillingState] = None,
        windowTitle: str = pmangWindowTitle,
        httpPort: int = 80,
    ) -> None:
        self.state = state or BillingState()
        self.windowTitle = windowTitle
        self.httpPort = int(httpPort)
        self.hwnd: int = 0
        self.hInstance: int = 0
        self.className: str = f"{pmangWindowClass}_{id(self)}"
        self.wndProcRef = None
        self.thread: Optional[threading.Thread] = None
        self.readyEvent = threading.Event()
        self.stopping = False

    def Start(self) -> bool:
        if sys.platform != "win32":
            logger.info("Billing bridge skipped on non-Windows platform")
            return False
        if self.thread and self.thread.is_alive():
            return self.hwnd != 0
        self.stopping = False
        self.readyEvent.clear()
        self.thread = threading.Thread(target=self.RunMessageLoop, name="BillingBridge", daemon=True)
        self.thread.start()
        self.readyEvent.wait(timeout=3.0)
        return self.hwnd != 0

    def Stop(self) -> None:
        self.stopping = True
        if sys.platform == "win32" and self.hwnd:
            try:
                user32.PostMessageW(self.hwnd, wmClose, 0, 0)
            except Exception:
                pass
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=2.0)
        self.thread = None
        self.hwnd = 0

    def RunMessageLoop(self) -> None:
        self.hInstance = int(kernel32.GetModuleHandleW(None) or 0)
        self.wndProcRef = wndProcType(self.WndProc)

        wndClass = WndClassExW()
        wndClass.cbSize = ctypes.sizeof(WndClassExW)
        wndClass.style = 0
        wndClass.lpfnWndProc = self.wndProcRef
        wndClass.cbClsExtra = 0
        wndClass.cbWndExtra = 0
        wndClass.hInstance = self.hInstance
        wndClass.hIcon = 0
        wndClass.hCursor = 0
        wndClass.hbrBackground = 0
        wndClass.lpszMenuName = None
        wndClass.lpszClassName = self.className
        wndClass.hIconSm = 0

        atom = user32.RegisterClassExW(ctypes.byref(wndClass))
        if not atom:
            logger.warning("BillingBridge RegisterClassExW failed")
            self.readyEvent.set()
            return

        existingHwnd = int(user32.FindWindowW(None, self.windowTitle) or 0)
        if existingHwnd:
            existingPid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(existingHwnd, ctypes.byref(existingPid))
            logger.warning(
                "BillingBridge duplicate window already exists hwnd=0x%X pid=%d title=%s (close old server/launcher first)",
                existingHwnd,
                int(existingPid.value),
                self.windowTitle,
            )

        hwnd = user32.CreateWindowExW(
            0,
            self.className,
            self.windowTitle,
            wsOverlapped,
            0,
            0,
            0,
            0,
            0,
            0,
            self.hInstance,
            None,
        )
        if not hwnd:
            logger.warning("BillingBridge CreateWindowExW failed err=%d", int(ctypes.get_last_error()))
            user32.UnregisterClassW(self.className, self.hInstance)
            self.readyEvent.set()
            return

        self.hwnd = int(hwnd)
        if hasattr(user32, "ChangeWindowMessageFilterEx"):
            user32.ChangeWindowMessageFilterEx(self.hwnd, wmCopyGlobalData, msgfltAllow, None)
            user32.ChangeWindowMessageFilterEx(self.hwnd, wmCopyData, msgfltAllow, None)

        if logger.isEnabledFor(logging.DEBUG):
            resolvedHwnd = int(user32.FindWindowW(None, self.windowTitle) or 0)
            logger.debug(
                "BillingBridge ready hwnd=0x%X findWindow=0x%X match=%s",
                self.hwnd,
                resolvedHwnd,
                resolvedHwnd == self.hwnd,
            )
        self.readyEvent.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        self.hwnd = 0
        user32.UnregisterClassW(self.className, self.hInstance)

    def WndProc(self, hwnd: int, message: int, wParam: int, lParam: int) -> int:
        try:
            if message == wmCopyData:
                return self.OnCopyData(int(wParam), int(lParam))
            if message == wmClose:
                user32.DestroyWindow(hwnd)
                return 0
            if message == wmDestroy:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            return 0
        return int(user32.DefWindowProcW(hwnd, message, wParam, lParam))

    def OnCopyData(self, senderHwnd: int, lParam: int) -> int:
        if not lParam:
            return 0
        cds = ctypes.cast(lParam, ctypes.POINTER(CopyDataStruct)).contents
        if not cds.lpData or cds.cbData <= 0:
            return 0
        rawBytes = ctypes.string_at(cds.lpData, min(int(cds.cbData), 4096))
        rawBytes = rawBytes.split(b"\x00", 1)[0]
        text = rawBytes.decode("mbcs", errors="replace").strip()

        if text == cmdQueryCash:
            threading.Thread(
                target=self.DispatchQueryCash,
                args=(senderHwnd,),
                daemon=True,
            ).start()
            return int(self.hwnd)

        if text.startswith(cmdBuyCash + "="):
            threading.Thread(
                target=self.DispatchBuyCash,
                args=(senderHwnd, text),
                daemon=True,
            ).start()
            return int(self.hwnd)

        if text == cmdChargeCash:
            threading.Thread(
                target=self.DispatchChargeCash,
                args=(senderHwnd,),
                daemon=True,
            ).start()
            return int(self.hwnd)

        return 0

    def WaitForClientEvent(self, eventName: str, timeoutSec: float = 1.0) -> int:
        deadline = time.monotonic() + timeoutSec
        while time.monotonic() < deadline and not self.stopping:
            handle = kernel32.OpenEventW(eventModifyState, False, eventName)
            if handle:
                ctypes.set_last_error(0)
                return int(handle)
            time.sleep(0.005)
        ctypes.set_last_error(0)
        return 0

    def SignalClientEvent(self, handle: int, eventName: str) -> None:
        target = handle or int(kernel32.OpenEventW(eventModifyState, False, eventName) or 0)
        if target:
            kernel32.SetEvent(target)
            kernel32.CloseHandle(target)

    def SendCopyDataToClient(self, clientHwnd: int, payloadText: str, *, blocking: bool = False) -> bool:
        if not clientHwnd or not self.hwnd:
            return False
        if not user32.IsWindow(clientHwnd):
            logger.warning("BillingBridge target client hwnd=0x%X is not a valid window", clientHwnd)
            return False
        encoded = EncodeAnsiMessage(payloadText)
        buf = ctypes.create_string_buffer(encoded, len(encoded))
        cds = CopyDataStruct()
        cds.dwData = 0
        cds.cbData = len(encoded)
        cds.lpData = ctypes.cast(buf, ctypes.c_void_p)
        if blocking:
            ctypes.set_last_error(0)
            result = user32.SendMessageW(clientHwnd, wmCopyData, self.hwnd, ctypes.addressof(cds))
            if not result:
                lastErr = int(ctypes.get_last_error())
                if lastErr:
                    logger.warning(
                        "BillingBridge SendMessageW(WM_COPYDATA) failed err=%d hwnd=0x%X (check UAC elevation match)",
                        lastErr,
                        clientHwnd,
                    )
                    return False
            return True
        outResult = ctypes.c_size_t(0)
        ctypes.set_last_error(0)
        ok = user32.SendMessageTimeoutW(
            clientHwnd,
            wmCopyData,
            self.hwnd,
            ctypes.addressof(cds),
            smtoAbortIfHung,
            5000,
            ctypes.byref(outResult),
        )
        if not ok:
            logger.warning(
                "BillingBridge SendMessageTimeoutW(WM_COPYDATA) failed err=%d hwnd=0x%X (check UAC elevation match)",
                int(ctypes.get_last_error()),
                clientHwnd,
            )
        return bool(ok)

    def DispatchQueryCash(self, clientHwnd: int) -> None:
        handle = 0
        signaled = False
        try:
            handle = self.WaitForClientEvent(eventQueryCash)
            time.sleep(0.015)
            reply, accountId, balance = self.state.HandleQueryCash(clientHwnd=clientHwnd)
            sent = self.SendCopyDataToClient(clientHwnd, reply)
            self.SignalClientEvent(handle, eventQueryCash)
            signaled = True
            logger.info(
                "BillingBridge QueryCash accountId=%d cash=%d sent=%s to hwnd=0x%X",
                accountId,
                balance,
                sent,
                clientHwnd,
            )
        except Exception:
            logger.exception("BillingBridge DispatchQueryCash failed hwnd=0x%X", clientHwnd)
        finally:
            if not signaled:
                self.SignalClientEvent(handle, eventQueryCash)

    def DispatchBuyCash(self, clientHwnd: int, message: str) -> None:
        handle = 0
        signaled = False
        try:
            handle = self.WaitForClientEvent(eventBuyCash)
            time.sleep(0.015)
            reply, ok, accountId, balance = self.state.HandleBuyCash(message, clientHwnd=clientHwnd)
            sent = self.SendCopyDataToClient(clientHwnd, reply)
            self.SignalClientEvent(handle, eventBuyCash)
            signaled = True
            logger.info(
                "BillingBridge BuyCash ok=%s accountId=%d cash=%d sent=%s msg=%r",
                ok,
                accountId,
                balance,
                sent,
                message,
            )
        except Exception:
            logger.exception("BillingBridge DispatchBuyCash failed hwnd=0x%X msg=%r", clientHwnd, message)
        finally:
            if not signaled:
                self.SignalClientEvent(handle, eventBuyCash)

    def DispatchChargeCash(self, clientHwnd: int) -> None:
        handle = 0
        signaled = False
        try:
            handle = self.WaitForClientEvent(eventChargeCash)
            time.sleep(0.03)
            url, accountId = self.state.BuildChargeUrl(clientHwnd=clientHwnd, httpPort=self.httpPort)
            logger.info("BillingBridge ChargeCash accountId=%d url=%s hwnd=0x%X", accountId, url, clientHwnd)
            sent = self.SendCopyDataToClient(clientHwnd, url, blocking=True)
            self.SignalClientEvent(handle, eventChargeCash)
            signaled = True
            logger.info("BillingBridge ChargeCash done accountId=%d sent=%s hwnd=0x%X", accountId, sent, clientHwnd)
        except Exception:
            logger.exception("BillingBridge DispatchChargeCash failed hwnd=0x%X", clientHwnd)
        finally:
            if not signaled:
                self.SignalClientEvent(handle, eventChargeCash)


billingState = BillingState()
billingBridge = WindowsBillingBridge(billingState)


def NotifyBillingActiveAccount(accountId: int) -> None:
    billingState.SetActiveAccount(accountId)


def ConsumeConfirmedCashPurchase(accountId: int, charId: int, stockId: int) -> bool:
    return billingState.ConsumeConfirmedPurchase(accountId, charId, stockId)


def StartBillingBridge(httpPort: int = 80) -> WindowsBillingBridge:
    billingBridge.httpPort = int(httpPort)
    billingBridge.Start()
    return billingBridge


def StopBillingBridge() -> None:
    billingBridge.Stop()
