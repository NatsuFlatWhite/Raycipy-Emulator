import asyncio
import json
import logging
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from src.game.database import db, maxCash


logger = logging.getLogger("HttpServer")

channels = [
    {"name": "일반-1", "ip": "127.0.0.1", "port": 2180},
]

qaChannels = [
    {"name": "QA-일반-1", "ip": "127.0.0.1", "port": 2180},
]

maxHeaderBytes = 16384
maxBodyBytes = 65536
billingTemplatePath = Path(__file__).resolve().with_name("billing_page.html")
cachedBillingTemplate: tuple[int, str] = (0, "")

corsHeaders = (
    "Access-Control-Allow-Origin: *\r\n"
    "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
    "Access-Control-Allow-Headers: Content-Type\r\n"
)


def BuildServerList(serverName: str, channelList: list[dict]) -> bytes:
    lines = [
        "<?xml version='1.0' encoding='UTF-16'?>",
        "<server>",
        f'\t<server name="{serverName}">',
    ]
    for channel in channelList:
        name = channel["name"]
        ip = channel["ip"]
        port = channel["port"]
        lines.append(f'\t\t<channel name="{name}" ip="{ip}" port="{port}">')
        lines.append(f"\t\t\t<ip>{ip}</ip>")
        lines.append(f"\t\t\t<port>{port}</port>")
        lines.append("\t\t</channel>")
    lines += ["\t</server>", "</server>"]
    xmlText = "\r\n".join(lines)
    return b"\xff\xfe" + xmlText.encode("utf-16-le")


def BuildHttpResponse(
    body: bytes,
    contentType: str = "text/xml; charset=utf-16",
    statusLine: str = "200 OK",
    withCors: bool = False,
) -> bytes:
    extra = corsHeaders if withCors else ""
    return (
        f"HTTP/1.0 {statusLine}\r\n"
        f"Content-Type: {contentType}\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Cache-Control: no-store\r\n"
        f"{extra}"
        "Connection: close\r\n"
        "\r\n"
    ).encode("ascii") + body


def BuildJsonResponse(payload: dict, statusLine: str = "200 OK") -> bytes:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return BuildHttpResponse(
        body,
        contentType="application/json; charset=utf-8",
        statusLine=statusLine,
        withCors=True,
    )


def ParsePositiveInt(rawValue) -> int:
    if isinstance(rawValue, bool):
        return 0
    if isinstance(rawValue, (int, float)):
        return int(rawValue)
    digits = "".join(ch for ch in str(rawValue or "") if ch.isdigit())
    if not digits:
        return 0
    try:
        return int(digits)
    except ValueError:
        return 0


def PickAccountDisplayName(account) -> str:
    if not account:
        return ""
    if account.characters:
        for char in account.characters:
            if char.charId == account.selectedCharId and char.name:
                return char.name
        if account.characters[0].name:
            return account.characters[0].name
    return account.username or ""


def ResolveTargetAccount(explicitAccountId: int = 0):
    if explicitAccountId > 0:
        account = db.GetAccount(explicitAccountId, forceReload=True)
        if account is not None:
            return account
    from src.network.billing_bridge import billingState

    activeAccountId = billingState.ResolveAccountId()
    if activeAccountId > 0:
        return db.GetAccount(activeAccountId, forceReload=True)
    return db.LatestAccount(forceReload=True)


def LoadBillingTemplate() -> str:
    global cachedBillingTemplate
    try:
        mtimeNs = billingTemplatePath.stat().st_mtime_ns
        if cachedBillingTemplate[1] and cachedBillingTemplate[0] == mtimeNs:
            return cachedBillingTemplate[1]
        text = billingTemplatePath.read_text(encoding="utf-8")
        cachedBillingTemplate = (mtimeNs, text)
        return text
    except OSError:
        logger.warning("Billing template missing at %s", billingTemplatePath)
        return (
            "<!DOCTYPE html><html lang=\"ko\"><head><meta charset=\"UTF-8\">"
            "<title>피망캐쉬 충전</title></head><body>"
            "<h3>피망캐쉬 충전</h3>"
            "<p>보유 캐쉬: __CASH_BALANCE_TEXT__ 원</p>"
            "<a href=\"http://pmang.window.close\">닫기</a></body></html>"
        )


def BuildBillingChargePage(accountId: int = 0) -> bytes:
    account = ResolveTargetAccount(accountId)
    resolvedId = account.accountId if account else 0
    cashBalance = db.GetAccountCash(resolvedId) if resolvedId > 0 else 0

    rendered = (
        LoadBillingTemplate()
        .replace("__ACCOUNT_ID__", str(resolvedId))
        .replace("__CASH_BALANCE_NUM__", str(cashBalance))
        .replace("__CASH_BALANCE_TEXT__", f"{cashBalance:,}")
    )
    return BuildHttpResponse(rendered.encode("utf-8"), contentType="text/html; charset=utf-8", withCors=True)


def HandleBillingPageRequest(rawQuery: str) -> bytes:
    query = parse_qs(rawQuery, keep_blank_values=True)
    accountId = ParsePositiveInt(query.get("account", ["0"])[0])
    return BuildBillingChargePage(accountId)


def ParsePostPayload(bodyBytes: bytes, contentType: str) -> dict:
    rawText = bodyBytes.decode("utf-8", errors="replace").strip()
    if not rawText:
        return {}
    if "application/json" in contentType.lower() or rawText.startswith("{"):
        try:
            parsed = json.loads(rawText)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {}
    formData = parse_qs(rawText, keep_blank_values=True)
    return {key: values[0] if values else "" for key, values in formData.items()}


def HandleChargePost(bodyBytes: bytes, contentType: str, rawQuery: str) -> bytes:
    payload = ParsePostPayload(bodyBytes, contentType)
    query = parse_qs(rawQuery, keep_blank_values=True)

    amount = ParsePositiveInt(payload.get("amount", 0))
    if amount <= 0 or amount > maxCash:
        return BuildJsonResponse({"ok": False, "detail": "INVALID_AMOUNT"}, statusLine="400 Bad Request")

    rawAccountId = payload.get("accountId") or payload.get("account") or query.get("account", ["0"])[0]
    account = ResolveTargetAccount(ParsePositiveInt(rawAccountId))
    if account is None or account.accountId <= 0:
        return BuildJsonResponse({"ok": False, "detail": "CHARACTER_NOT_FOUND"}, statusLine="404 Not Found")

    displayName = PickAccountDisplayName(account)
    ok, beforeCash, afterCash = db.ChargeAccountCash(account.accountId, amount)
    if not ok:
        return BuildJsonResponse({"ok": False, "detail": "UPDATE_FAILED"}, statusLine="500 Internal Server Error")

    logger.info(
        "HTTP Cash charge accountId=%d char=%r amount=%d before=%d after=%d",
        account.accountId,
        displayName,
        amount,
        beforeCash,
        afterCash,
    )
    return BuildJsonResponse(
        {
            "ok": True,
            "accountId": account.accountId,
            "characterName": displayName,
            "charged": amount,
            "beforeCash": beforeCash,
            "afterCash": afterCash,
        },
        statusLine="200 OK",
    )


serverListResponse = BuildHttpResponse(BuildServerList("레이시티", channels))
qaServerListResponse = BuildHttpResponse(BuildServerList("레이시티 QA", qaChannels))
notFoundResponse = BuildHttpResponse(b"", contentType="text/plain", statusLine="404 Not Found", withCors=True)
badRequestResponse = BuildHttpResponse(b"", contentType="text/plain", statusLine="400 Bad Request", withCors=True)
noContentResponse = BuildHttpResponse(b"", contentType="text/plain", statusLine="204 No Content", withCors=True)


class HttpServerProtocol(asyncio.Protocol):
    def __init__(self):
        self.buffer = bytearray()
        self.transport = None
        self.handled = False
        self.headerEnd = -1
        self.contentLength = 0
        self.headersText = ""

    def connection_made(self, transport):
        self.transport = transport
        peer = transport.get_extra_info("peername")
        logger.debug("HTTP connection from %s", peer)

    def data_received(self, data: bytes):
        if self.handled:
            return
        self.buffer.extend(data)

        if self.headerEnd < 0:
            idxCrLf = self.buffer.find(b"\r\n\r\n")
            idxLf = self.buffer.find(b"\n\n")
            if idxCrLf >= 0 and (idxLf < 0 or idxCrLf <= idxLf):
                sepIdx, sepLen = idxCrLf, 4
            elif idxLf >= 0:
                sepIdx, sepLen = idxLf, 2
            else:
                if len(self.buffer) > maxHeaderBytes:
                    self.FailBadRequest()
                return

            if sepIdx > maxHeaderBytes:
                self.FailBadRequest()
                return

            self.headersText = bytes(self.buffer[:sepIdx]).decode("utf-8", errors="replace")
            self.headerEnd = sepIdx + sepLen
            contentLength = self.ExtractContentLength(self.headersText)
            if contentLength < 0 or contentLength > maxBodyBytes:
                self.FailBadRequest()
                return
            self.contentLength = contentLength

        if len(self.buffer) >= self.headerEnd + self.contentLength:
            bodyBytes = bytes(self.buffer[self.headerEnd : self.headerEnd + self.contentLength])
            self.HandleRequest(self.headersText, bodyBytes)

    def FailBadRequest(self) -> None:
        self.handled = True
        if self.transport is not None:
            self.transport.write(badRequestResponse)
            self.transport.close()

    def ExtractHeader(self, headersText: str, targetName: str) -> str:
        lowerTarget = targetName.lower()
        for line in headersText.splitlines()[1:]:
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            if key.strip().lower() == lowerTarget:
                return val.strip()
        return ""

    def ExtractContentLength(self, headersText: str) -> int:
        raw = self.ExtractHeader(headersText, "content-length")
        if not raw:
            return 0
        try:
            return int(raw)
        except ValueError:
            return -1

    def HandleRequest(self, headerPart: str, bodyBytes: bytes) -> None:
        self.handled = True
        try:
            firstLine = headerPart.splitlines()[0] if headerPart else ""
            parts = firstLine.split(" ")
            if len(parts) < 2:
                self.transport.write(badRequestResponse)
                return
            method = parts[0].upper()
            path = parts[1]
            logger.info("HTTP %s %s", method, path)

            parsed = urlsplit(path)
            requestPath = parsed.path.lower()
            contentType = self.ExtractHeader(headerPart, "content-type")

            if method == "OPTIONS":
                response = noContentResponse
            elif method == "POST" and requestPath in ("/billing/charge", "/charge"):
                response = HandleChargePost(bodyBytes, contentType, parsed.query)
            elif requestPath == "/serverlist.xml":
                response = serverListResponse
            elif requestPath == "/qa/serverlist.xml":
                response = qaServerListResponse
            elif requestPath in ("/billing/charge", "/billing", "/charge"):
                response = HandleBillingPageRequest(parsed.query)
            elif requestPath in ("/favicon.ico", "/pmang.ico"):
                response = noContentResponse
            else:
                response = notFoundResponse

            self.transport.write(response)
        except Exception as err:
            logger.exception("HTTP handler error: %s", err)
        finally:
            self.transport.close()

    def connection_lost(self, exc):
        pass


async def StartHttpServer(host: str = "0.0.0.0", port: int = 80):
    loop = asyncio.get_running_loop()
    server = await loop.create_server(HttpServerProtocol, host, port)
    logger.info("HTTP server listening on %s:%d", host, port)
    return server
