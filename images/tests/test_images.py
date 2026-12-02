"""The images service, with the gateway stood in for: what one draw sends, what it
returns, and every refusal.  No network.

    python -m pytest images/tests
"""

import asyncio
import base64
import io
import json
import sys
from pathlib import Path

import httpx
import pytest
from PIL import Image

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import server  # noqa: E402

WHO = "someone@example.edu"


def png(w=1024, h=1024):
    out = io.BytesIO()
    Image.new("RGB", (w, h), (200, 120, 40)).save(out, "PNG")
    return out.getvalue()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(server, "KEY", "sk-test")
    monkeypatch.setattr(server, "PER_HOUR", 3)
    server._drawn.clear()
    yield


def gateway(monkeypatch, respond):
    """Stand in for the gateway; respond(request) -> httpx.Response.  Returns the requests seen."""
    seen = []

    def handler(request):
        seen.append(request)
        return respond(request)

    monkeypatch.setattr(server, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return seen


def ok(w=1024, h=1024):
    return lambda req: httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png(w, h)).decode()}]})


def draw(prompt="a lighthouse at dawn", shape="square", who=WHO):
    return asyncio.run(server.draw_one(who, prompt, shape))


def test_one_picture_through_the_gateway_under_the_person(monkeypatch):
    seen = gateway(monkeypatch, ok())
    jpeg, size, _ = draw()
    assert len(seen) == 1
    req = seen[0]
    assert str(req.url).endswith("/v1/images/generations")
    assert req.headers["authorization"] == "Bearer sk-test"
    body = json.loads(req.content)
    assert body == {"model": server.MODEL, "prompt": "a lighthouse at dawn", "size": "1024x1024",
                    "n": 1, "user": WHO}
    assert jpeg[:3] == b"\xff\xd8\xff" and size == (1024, 1024)


def test_shapes_stay_inside_what_mai_takes(monkeypatch):
    for shape, (w, h) in server.SHAPES.items():
        assert min(w, h) >= 768 and w * h <= 1_056_768, shape
    seen = gateway(monkeypatch, ok(1360, 768))
    draw(shape="wide")
    assert json.loads(seen[0].content)["size"] == "1360x768"


def test_the_picture_is_shrunk_before_the_model_sees_it(monkeypatch):
    monkeypatch.setattr(server, "RETURN_PX", 512)
    gateway(monkeypatch, ok(1360, 768))
    jpeg, size, _ = draw(shape="wide")
    assert max(size) == 512
    assert Image.open(io.BytesIO(jpeg)).format == "JPEG"


def test_a_filtered_prompt_is_said_to_be_refused_and_not_counted(monkeypatch):
    gateway(monkeypatch, lambda req: httpx.Response(400, json={"error": {
        "message": "litellm.ContentPolicyViolationError: ResponsibleAIPolicyViolation", "code": "content_filter"}}))
    with pytest.raises(LookupError, match="refused"):
        draw()
    assert len(server._drawn[WHO]) == 0


def test_mais_own_refusal_is_said_to_be_refused(monkeypatch):
    # MAI-Image-2.7-Flash's answer to a real-person prompt, through LiteLLM, 2026-12-02.
    gateway(monkeypatch, lambda req: httpx.Response(400, json={"error": {
        "message": 'litellm.BadRequestError: Azure_aiException - {"error":{"code":"content_safety_violation",'
                   '"message":"Input content violated mainline safety policies.","details":"Input content '
                   'violated mainline safety policies."}}. Received Model Group=MAI-Image-2.7-Flash',
        "type": "invalid_request_error", "code": "400"}}))
    with pytest.raises(LookupError, match="refused"):
        draw()
    assert len(server._drawn[WHO]) == 0


def test_a_spent_budget_says_so(monkeypatch):
    gateway(monkeypatch, lambda req: httpx.Response(400, json={"error": {"message": "Budget has been exceeded!"}}))
    with pytest.raises(LookupError, match="budget"):
        draw()


def test_an_hour_has_a_ceiling_per_person(monkeypatch):
    gateway(monkeypatch, ok())
    for _ in range(3):
        draw()
    with pytest.raises(LookupError, match="most this service draws"):
        draw()
    draw(who="other@example.edu")        # someone else's hour is their own


def test_nothing_goes_out_for_a_bad_ask(monkeypatch):
    seen = gateway(monkeypatch, ok())
    for prompt, shape, says in (("", "square", "what to draw"), ("x" * 5000, "square", "too long"),
                                ("a cat", "panorama", "square, wide or tall")):
        with pytest.raises(LookupError, match=says):
            draw(prompt, shape)
    monkeypatch.setattr(server, "KEY", "")
    with pytest.raises(LookupError, match="isn't set up"):
        draw()
    assert seen == []
    assert len(server._drawn[WHO]) == 0


def test_a_gateway_that_is_down_is_not_counted(monkeypatch):
    def boom(req):
        raise httpx.ConnectError("no route")
    gateway(monkeypatch, boom)
    with pytest.raises(LookupError, match="didn't answer"):
        draw()
    assert len(server._drawn[WHO]) == 0


def test_who_is_asking_comes_from_the_header_only(monkeypatch):
    monkeypatch.setattr(server, "headers", lambda: {})
    with pytest.raises(LookupError, match="who's asking"):
        server.caller()
    monkeypatch.setattr(server, "headers", lambda: {"x-user-email": " Someone@Example.edu "})
    assert server.caller() == WHO


def test_the_tool_returns_an_image_the_chat_can_draw(monkeypatch):
    gateway(monkeypatch, ok())
    monkeypatch.setattr(server, "headers", lambda: {"x-user-email": WHO})
    from fastmcp import Client

    async def go():
        async with Client(server.build()) as c:
            names = [t.name for t in await c.list_tools()]
            r = await c.call_tool("draw", {"intent": "Drawing a test", "prompt": "a lighthouse"})
            return names, r

    names, r = asyncio.run(go())
    assert names == ["draw"]
    kinds = [c.type for c in r.content]
    assert kinds == ["text", "image"]
    assert r.content[1].mimeType == "image/jpeg"
