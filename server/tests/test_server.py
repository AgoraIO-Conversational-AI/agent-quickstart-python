"""FastAPI route tests via TestClient + FakeAgent (no Agora cloud)."""
import base64
import struct
import zlib

import pytest


def _token_services(token):
    """Map AccessToken2 service type -> account (RTC = 1, RTM = 2, ConvoAI = 9)."""
    assert token.startswith("007")
    data = zlib.decompress(base64.b64decode(token[3:]))
    offset = 0

    def u16():
        nonlocal offset
        offset += 2
        return struct.unpack_from("<H", data, offset - 2)[0]

    def raw():
        nonlocal offset
        size = u16()
        offset += size
        return data[offset - size:offset]

    def text():
        return raw().decode()

    raw()  # signature (binary)
    raw()  # app ID
    offset += 12  # issued, expiry, salt
    services = {}
    for _ in range(u16()):
        service_type = u16()
        privileges = u16()
        offset += 6 * privileges  # uint16 key + uint32 expiry each
        if service_type == 1:
            text()  # channel
        services[service_type] = text() if service_type in (1, 2) else ""
    return services


def test_get_config_returns_envelope_and_token(client):
    response = client.get("/get_config")
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0
    assert body["msg"] == "success"
    data = body["data"]
    assert data["app_id"] == "0123456789abcdef0123456789abcdef"
    assert isinstance(data["token"], str) and len(data["token"]) > 0
    assert data["uid"] and data["uid"] != "0"
    assert data["channel_name"].startswith("ai-conversation-")
    assert data["agent_uid"]


def test_get_config_token_is_rtc_and_rtm_only(client):
    data = client.get("/get_config", params={"uid": 4321}).json()["data"]
    # The client token must not carry the ConvoAI service (9), which authenticates REST calls.
    assert _token_services(data["token"]) == {1: "4321", 2: "4321"}


def test_get_config_remaps_zero_uid_and_honors_channel(client):
    response = client.get("/get_config", params={"uid": 0, "channel": "test-channel"})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["uid"] != "0"
    assert data["channel_name"] == "test-channel"


def test_start_agent_calls_agent_and_returns_shape(client):
    response = client.post(
        "/startAgent",
        json={"channelName": "ch", "rtcUid": 111, "userUid": 222},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0
    assert body["data"] == {
        "agent_id": "fake-agent-111",
        "channel_name": "ch",
        "status": "started",
    }
    assert client.fake_agent.started == [("ch", 111, 222)]


def test_stop_agent(client):
    response = client.post("/stopAgent", json={"agentId": "fake-agent-111"})
    assert response.status_code == 200
    assert response.json()["code"] == 0
    assert client.fake_agent.stopped == ["fake-agent-111"]


def test_value_error_maps_to_400(client, server_module):
    class BadAgent:
        async def start(self, **kwargs):
            raise ValueError("bad input")

        async def stop(self, *args):
            pass

    server_module.agent = BadAgent()
    response = client.post(
        "/startAgent", json={"channelName": "c", "rtcUid": 1, "userUid": 2}
    )
    assert response.status_code == 400
    assert "bad input" in response.json()["detail"]


def test_runtime_error_maps_to_500(client, server_module):
    class BoomAgent:
        async def start(self, **kwargs):
            raise RuntimeError("explode")

        async def stop(self, *args):
            pass

    server_module.agent = BoomAgent()
    response = client.post(
        "/startAgent", json={"channelName": "c", "rtcUid": 1, "userUid": 2}
    )
    assert response.status_code == 500


def test_misconfigured_agent_returns_500(client, server_module):
    server_module.agent = None
    assert client.get("/get_config").status_code == 500
    assert (
        client.post(
            "/startAgent", json={"channelName": "c", "rtcUid": 1, "userUid": 2}
        ).status_code
        == 500
    )
    assert client.post("/stopAgent", json={"agentId": "x"}).status_code == 500


def test_get_config_rejects_uid_beyond_limit(client):
    response = client.get("/get_config", params={"uid": 2147483648})
    assert response.status_code == 400
    assert "2147483647" in response.json()["detail"]


def test_get_config_rejects_channel_beyond_64_bytes(client):
    assert client.get("/get_config", params={"channel": "c" * 65}).status_code == 400
    assert client.get("/get_config", params={"channel": "c" * 64}).status_code == 200


@pytest.mark.parametrize(
    "uids",
    [
        {"rtcUid": 2147483648, "userUid": 2},
        {"rtcUid": 1, "userUid": 2147483648},
        {"rtcUid": "2147483648", "userUid": 2},
        {"rtcUid": 1, "userUid": "99999999999999999999"},
    ],
)
def test_start_agent_rejects_uids_beyond_limit(client, server_module, uids):
    # The real service checks the limits before it contacts the API.
    server_module.agent = server_module.Agent()
    response = client.post("/startAgent", json={"channelName": "room", **uids})
    assert response.status_code == 400, response.text


def test_get_config_rejects_uid_beyond_64_bits(client):
    response = client.get("/get_config", params={"uid": "99999999999999999999"})
    assert response.status_code == 400
