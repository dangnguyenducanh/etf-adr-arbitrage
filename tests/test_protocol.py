import json

import pytest

from exchange import protocol as P


def sample(typ, fields):
    vals = dict(team="T", order_id=3, symbol="BOND", dir="BUY", price=999, size=2, t=4, ticks=2000,
                symbols=[{"symbol": "BOND", "position": 0}], error="E", buy=[[999, 1]], sell=[[1001, 1]])
    return {"type": typ, **{k: vals[k] for k in fields}}


@pytest.mark.parametrize("typ", sorted(P.CLIENT_FIELDS))
def test_client_message_round_trip(typ):
    m = sample(typ, P.CLIENT_FIELDS[typ])
    line = P.encode(m)
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert P.check_client(P.decode(line)) == m


@pytest.mark.parametrize("typ", sorted(P.SERVER_FIELDS))
def test_server_message_round_trip(typ):
    m = sample(typ, P.SERVER_FIELDS[typ])
    assert P.decode(P.encode(m)) == m


def test_encode_is_deterministic_and_compact():
    assert P.encode({"type": "ack", "order_id": 1}) == b'{"type":"ack","order_id":1}\n'


@pytest.mark.parametrize("line", [b"not json\n", b"[1,2]\n", b'{"no_type":1}\n', b'{"type":5}\n', b"\xff\xfe\n"])
def test_malformed_lines_raise(line):
    with pytest.raises(P.ProtocolError):
        P.decode(line)


def test_check_client_rejects_unusable_messages():
    for bad in ({"type": "bogus"}, {"type": "add"}, {"type": "cancel", "order_id": "7"},
                {"type": "add", "order_id": True}, {"type": "add", "order_id": -1}, {"type": "ready"},
                {"type": "ready", "t": "3"}):
        with pytest.raises(P.ProtocolError):
            P.check_client(bad)


def test_convert_delta_matches_basket():
    conv = {"unit": 10, "basket": {"BOND": 3, "AAA": 2, "BBB": 3, "CCC": 2}}
    assert P.convert_delta(conv, "ETF", "BUY", 20) == {"ETF": 20, "BOND": -6, "AAA": -4, "BBB": -6, "CCC": -4}
    assert P.convert_delta(conv, "ETF", "SELL", 10) == {"ETF": -10, "BOND": 3, "AAA": 2, "BBB": 3, "CCC": 2}
    assert P.convert_delta({"unit": 1, "basket": {"CS": 1}}, "ADR", "SELL", 4) == {"ADR": -4, "CS": 4}
    json.dumps(P.convert_delta(conv, "ETF", "BUY", 10))
