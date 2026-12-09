"""Line-delimited JSON protocol (ETC's JSON protocol plus two lock-step extensions).

One JSON object per line, '\\n' terminated. This is the only exchange module the bot may import.

Lock-step extensions (SPEC 3.3): the server ends each tick's market data with {"type":"tick","t":N},
and the bot ends its turn with {"type":"ready","t":N}. They make every session reproducible from its
seed, whatever the host load.
"""
import json

BUY, SELL = "BUY", "SELL"

# Required fields per message type. A round-trip test walks both tables.
CLIENT_FIELDS = {
    "hello": ("team",),
    "add": ("order_id", "symbol", "dir", "price", "size"),
    "cancel": ("order_id",),
    "convert": ("order_id", "symbol", "dir", "size"),
    "ready": ("t",),
}
SERVER_FIELDS = {
    "hello": ("symbols", "ticks"),
    "open": ("symbols",),
    "close": ("symbols",),
    "error": ("error",),
    "book": ("symbol", "buy", "sell"),
    "trade": ("symbol", "price", "size"),
    "ack": ("order_id",),
    "reject": ("order_id", "error"),
    "fill": ("order_id", "symbol", "dir", "price", "size"),
    "out": ("order_id",),
    "tick": ("t",),
}
ORDER_TYPES = ("add", "cancel", "convert")


def convert_delta(conv, symbol, direction, size):
    """Position change of a convert. Shared by exchange and bot so both apply the same rule.

    BUY means receive `symbol` (the ADR/ETF) and give the basket; SELL is the reverse.
    Example: ETF BUY 20 -> {ETF:+20, BOND:-6, AAA:-4, BBB:-6, CCC:-4}.
    """
    sign = 1 if direction == BUY else -1
    units = size // conv["unit"]
    delta = {symbol: sign * size}
    for leg, w in conv["basket"].items():
        delta[leg] = delta.get(leg, 0) - sign * w * units
    return delta


class ProtocolError(ValueError):
    """A line the exchange cannot act on. The server answers it with an `error` message."""


def encode(msg):
    # Compact separators keep lines short; dict insertion order keeps the bytes deterministic,
    # which the SHA-256 event-log check relies on.
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode()


def decode(line):
    try:
        msg = json.loads(line)
    except (ValueError, UnicodeDecodeError) as e:
        raise ProtocolError(f"MALFORMED_JSON: {e}") from None
    if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
        raise ProtocolError("MALFORMED_MESSAGE: expected an object with a string 'type'")
    return msg


def check_client(msg):
    """Shape checks the exchange does before the engine sees a client message.

    Only what makes a message unanswerable is checked here (unknown type, no usable order id).
    Field values (symbol, price, size, dir) are the engine's job, because they get a `reject`
    that names the order id instead of a bare `error`.
    """
    typ = msg["type"]
    if typ not in CLIENT_FIELDS:
        raise ProtocolError(f"UNKNOWN_TYPE: {typ}")
    if typ in ORDER_TYPES:
        oid = msg.get("order_id")
        # bool is a subclass of int in Python; True is not an order id.
        if not isinstance(oid, int) or isinstance(oid, bool) or oid < 0:
            raise ProtocolError("MISSING_ORDER_ID")
    if typ == "ready" and (not isinstance(msg.get("t"), int) or isinstance(msg.get("t"), bool)):
        raise ProtocolError("BAD_READY")
    return msg
