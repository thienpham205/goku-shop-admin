"""Check a market deposit's TxID: on BNB Smart Chain for BEP20, in the operator's Binance Pay history for Binance ID."""

from datetime import datetime
import json
from urllib.request import Request, build_opener

from app.services.payments.binance import BinanceTopups, usdt_label, usdt_units
from app.services.payments.sepay_orders import VN_TIME
from app.services.supplier import NoRedirect

BSC_RPC = "https://bsc-dataseed.bnbchain.org"
USDT_BEP20 = "0x55d398326f99059ff775485246999027b3197955"
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
WEI_PER_UNIT = 10 ** 12  # BEP20 USDT has 18 decimals, usdt units 6
CONFIRMATIONS = 15
TONES = {"match": "success", "mismatch": "attention", "unknown": "progress"}


def verdict(result, message, facts=()):
    return {"result": result, "tone": TONES[result], "message": message, "facts": [list(fact) for fact in facts]}


def moment(seconds):
    return datetime.fromtimestamp(seconds, VN_TIME).strftime("%H:%M %d/%m/%Y")


def rpc(method, *params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}).encode()
    request = Request(BSC_RPC, body, {"Content-Type": "application/json", "Accept": "application/json"})
    with build_opener(NoRedirect()).open(request, timeout=8) as response:
        answer = json.load(response)
    if not isinstance(answer, dict) or "error" in answer:
        raise ValueError("BNB Smart Chain trả lỗi.")
    return answer.get("result")


def check_bep20(deposit, address):
    receipt = rpc("eth_getTransactionReceipt", deposit["txid"])
    if receipt is None:
        return verdict("unknown", "Chưa thấy giao dịch này trên BNB Smart Chain: sai mạng, sai TxID hoặc chưa được xác nhận.")
    if receipt["status"] != "0x1":
        return verdict("mismatch", "Giao dịch thất bại trên chuỗi.")
    received, senders = 0, set()
    for log in receipt["logs"]:
        topics = log["topics"]
        if (log["address"].lower() == USDT_BEP20 and len(topics) == 3 and topics[0] == TRANSFER
                and topics[2][-40:].lower() == address[2:].lower()):
            received += int(log["data"], 16)
            senders.add("0x" + topics[1][-40:])
    units = received // WEI_PER_UNIT
    confirmations = int(rpc("eth_blockNumber"), 16) - int(receipt["blockNumber"], 16) + 1
    block = rpc("eth_getBlockByNumber", receipt["blockNumber"], False)
    facts = [("Nhận được", usdt_label(units)), ("Người khai", usdt_label(deposit["usdt_units"])),
             ("Ví gửi", ", ".join(sorted(senders)) or "—"), ("Số xác nhận", str(confirmations)),
             ("Thời gian", moment(int(block["timestamp"], 16)))]
    if not received:
        return verdict("mismatch", f"Giao dịch không chuyển USDT BEP20 tới địa chỉ {address}.", facts[2:])
    if units < deposit["usdt_units"]:
        return verdict("mismatch", f"Chỉ nhận được {usdt_label(units)}, phí là {usdt_label(deposit['usdt_units'])}." if deposit["fee"]
                       else "Số USDT nhận được ít hơn số người dùng khai.", facts)
    # The address is public: an older transfer, maybe someone else's, must not pay a fee asked for today.
    if deposit["fee"] and int(block["timestamp"], 16) < deposit["created"] - 86400:
        return verdict("mismatch", "Giao dịch đã quá 24 giờ. Liên hệ quản trị viên nếu đây là tiền bạn vừa đóng phí.", facts)
    if confirmations < CONFIRMATIONS:
        return verdict("unknown", f"Đã nhận đủ nhưng mới có {confirmations} xác nhận, đợi thêm rồi kiểm tra lại.", facts)
    return verdict("match", "Khớp: USDT đã về địa chỉ nhận, đủ số tiền người dùng khai.", facts)


def check_binance(deposit, pay_id, key, secret):
    if not key or not secret:
        return verdict("unknown", "Chưa có khóa API Binance chỉ đọc: tự kiểm tra mã này trong lịch sử Binance Pay rồi duyệt.")
    response = BinanceTopups(key, secret, pay_id, False, 0).get(
        "/sapi/v1/pay/transactions", startTime=(deposit["created"] - 7 * 86400) * 1000, limit=100)
    rows = response.get("data") if isinstance(response, dict) and response.get("success") is True else None
    if not isinstance(rows, list):
        raise ValueError("Binance chưa trả lịch sử Binance Pay.")
    tx = next((row for row in rows if isinstance(row, dict) and str(row.get("transactionId")) == deposit["txid"]), None)
    if tx is None:
        return verdict("unknown", "Không thấy mã này trong lịch sử Binance Pay 7 ngày trước khi gửi yêu cầu.")
    units = usdt_units(tx.get("amount"))  # money sent out is negative and reads as None
    receiver = tx.get("receiverInfo") if isinstance(tx.get("receiverInfo"), dict) else {}
    payer = tx.get("payerInfo") if isinstance(tx.get("payerInfo"), dict) else {}
    facts = [("Nhận được", f"{tx.get('amount')} {tx.get('currency')}"), ("Người khai", usdt_label(deposit["usdt_units"])),
             ("Người gửi", str(payer.get("name") or payer.get("binanceId") or "—"))]
    if isinstance(tx.get("transactionTime"), int):
        facts.append(("Thời gian", moment(tx["transactionTime"] // 1000)))
    if tx.get("currency") != "USDT" or not units:
        return verdict("mismatch", "Mã này không phải USDT chuyển đến tài khoản của bạn.", facts)
    if pay_id and str(receiver.get("binanceId")) != pay_id:
        return verdict("mismatch", f"Người nhận không phải Binance ID {pay_id}.", facts)
    if units < deposit["usdt_units"]:
        return verdict("mismatch", "Số USDT nhận được ít hơn số người dùng khai.", facts)
    return verdict("match", "Khớp: USDT đã về Binance của bạn, đủ số tiền người dùng khai.", facts)


def check_deposit(deposit, settings, keys):
    if deposit["method"] == "bep20":
        if not settings["bep20"]:
            return verdict("unknown", "Chưa cấu hình địa chỉ BEP20 nhận tiền.")
        return check_bep20(deposit, settings["bep20"])
    return check_binance(deposit, settings["binance_pay"], *keys)
