import threading
from unittest.mock import patch

import pytest

from app.api import ui as ui_api
from app.mcp import server as mcp_server
from app.mcp import ui_bridge


def window(reply=None, claims=None):
    """A publish that answers the way an app window does."""
    def publish(topic, type_, data):
        if type_ != "ui_command":
            return          # the activity banner
        assert topic == "status"

        def answer():
            first = ui_api.ui_claim(data["id"])
            second = ui_api.ui_claim(data["id"])
            if claims is not None:
                claims.append((first["yours"], second["yours"], data))
            ui_api.ui_reply(data["id"], ui_api.UiReply(**(reply or {})))
        threading.Thread(target=answer).start()
    return publish


def open_window(publish):
    return (patch.object(ui_bridge.manager, "has_subscribers", return_value=True),
            patch.object(ui_bridge.manager, "publish_threadsafe", publish))


def test_one_window_claims_and_answers():
    claims = []
    subscribers, publish = open_window(window({"result": {"controls": []}}, claims))
    with subscribers, publish:
        assert mcp_server.app_ui("live") == {"controls": []}
        mcp_server.app_ui_act("c1", value=False)
        mcp_server.app_ui_act(key="f")
    assert [c[:2] for c in claims] == [(True, False)] * 3
    sent = [{k: v for k, v in c[2].items() if k != "id"} for c in claims]
    assert sent == [{"action": "list", "search": "live"},
                    {"action": "act", "control": "c1", "value": False},
                    {"action": "key", "key": "f"}]


def test_errors_reach_the_caller():
    subscribers, publish = open_window(window({"error": "is disabled"}))
    with subscribers, publish, pytest.raises(Exception, match="is disabled"):
        mcp_server.app_ui_act("c1")
    for kwargs in ({}, {"control": "c1", "key": "f"}):
        with pytest.raises(Exception, match="either a control"):
            mcp_server.app_ui_act(**kwargs)


def test_no_window_or_no_answer():
    with patch.object(ui_bridge.manager, "has_subscribers", return_value=False), \
            pytest.raises(ValueError, match="No app window"):
        ui_bridge.ask({"action": "list"})
    subscribers, publish = open_window(lambda *args: None)
    with subscribers, publish, patch.object(ui_bridge, "TIMEOUT_S", 0.01), \
            pytest.raises(ValueError, match="did not answer"):
        ui_bridge.ask({"action": "list"})
    assert ui_api.ui_claim("gone") == {"yours": False}
    assert ui_api.ui_reply("gone", ui_api.UiReply()) == {"ok": False}
