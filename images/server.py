"""Errands' images service: draw, one picture from a prompt.

The picture is made by a hosted image model, reached only through the
platform's gateway, never straight at the provider.  So every picture is a row
in the ledger under the person who asked (the gateway's `user` is their
email, from X-User-Email, which the chat fills), priced, and inside the
gateway key's budget.  The gateway key is this service's own, good only for
the image models.

What it holds to (Piper's plan, 2026-11-20):

- **Generate only.**  No editing, and no picture comes in: the tool takes
  words.  Editing is where a real person's photo arrives, and with it likeness
  and deepfakes.
- **One picture a call**, at one of three shapes.  The model can't ask for ten,
  or for a size that costs more.
- **A per-person ceiling an hour** (IMAGES_PER_HOUR), so a loop can't run up a
  bill in a turn.  The gateway's budget is the real limit; this is the brake.
- **The model's built-in content filter is the outer wall**, and a refused prompt is
  said to be refused, in words the model is told not to argue with.  Nothing
  here keeps the prompt, and nothing is logged that names a person or a prompt.

The picture comes back as MCP image content, so the chat draws it under the
tool call and saves it with the person's files.  The model is sent it on its
next call too, so it is shrunk first: a JPEG at IMAGES_RETURN_PX on its long
side, a few hundred KB instead of the provider's 2 MB PNG.
"""

import base64
import io
import os
import re
import threading
import time
from collections import defaultdict, deque

import httpx

GATEWAY = os.environ.get("IMAGES_GATEWAY_URL", "http://litellm:4000").rstrip("/")
KEY = os.environ.get("IMAGES_GATEWAY_KEY", "").strip()
MODEL = os.environ.get("IMAGES_MODEL", "MAI-Image-2.7-Flash").strip()
PER_HOUR = int(os.environ.get("IMAGES_PER_HOUR", "20"))
RETURN_PX = int(os.environ.get("IMAGES_RETURN_PX", "1024"))
TIMEOUT = float(os.environ.get("IMAGES_TIMEOUT", "120"))
PROMPT_MAX = 4000

# MAI's limits: each side at least 768, at most 1,056,768 pixels in all
# (LiteLLM's MAI transformation checks the same).
SHAPES = {
    "square": (1024, 1024),
    "wide": (1360, 768),
    "tall": (768, 1360),
}

INTENT = ("A few plain words, for the person watching, on what this call draws, "
          "such as \"Drawing a poster for the book sale\".")

DESCRIPTION = (
    "Draws one picture from a description, with a hosted image model, and shows it to the "
    "person under this call.  It takes words only: it can't edit a picture or start from "
    "one.  Pictures get words, numbers and small labels wrong, so a chart or a labelled "
    "diagram is not for this tool.  The prompt goes to the image service, so leave out "
    "names of people who aren't public figures and anything private.  One picture a call.")

SAY = {
    "who": "This server can't tell who's asking, so it can't draw for them.",
    "no-key": "Drawing isn't set up on this server.",
    "empty": "Say what to draw.",
    "long": f"That prompt is too long; keep it under {PROMPT_MAX} characters.",
    "shape": "shape is one of square, wide or tall.",
    "ceiling": ("That's {n} pictures in the last hour, the most this service draws for one "
                "person in an hour.  Try again later."),
    "refused": ("The image service refused this prompt under its content rules.  Tell the "
                "person it was refused.  Don't reword the prompt to get past the refusal."),
    "budget": "The drawing budget is spent, so no picture was made.  Tell the person.",
    "busy": "The image service is busy just now.  Try again in a minute.",
    "down": "The image service didn't answer.  Try again in a few minutes.",
}

_lock = threading.Lock()
_drawn: "defaultdict[str, deque]" = defaultdict(deque)
_last = {"at": None, "outcome": None, "seconds": None}


def owner_of(value):
    """The person the chat says it's asking for (X-User-Email), or None."""
    v = (value or "").strip().lower()
    return v if re.fullmatch(r"[^@\s/]{1,200}@[^@\s/]{1,200}", v) else None


def headers():
    """The request's headers (a function, so a test can stand in for the chat)."""
    from fastmcp.server.dependencies import get_http_headers
    return get_http_headers()


def offered():
    """The tools the asking deployment mounts (X-Errands-Tools), or None for all."""
    raw = (headers().get("x-errands-tools") or "").strip()
    return {t.strip() for t in raw.split(",") if t.strip()} if raw else None


def caller():
    who = owner_of(headers().get("x-user-email"))
    if not who:
        raise LookupError(SAY["who"])
    return who


def take_slot(owner, now=None):
    """Count a picture against this person's hour, or refuse."""
    now = time.time() if now is None else now
    with _lock:
        q = _drawn[owner]
        while q and q[0] < now - 3600:
            q.popleft()
        if len(q) >= PER_HOUR:
            raise LookupError(SAY["ceiling"].format(n=len(q)))
        q.append(now)


def give_back(owner):
    """A call that made no picture doesn't count."""
    with _lock:
        q = _drawn.get(owner)
        if q:
            q.pop()


def refused(status, body):
    """Is this the provider's content filter saying no?

    MAI on Foundry says `content_safety_violation` ("Input content violated
    mainline safety policies", seen 2026-12-02); the rest are LiteLLM's and
    Azure's words for the OpenAI image models."""
    if status not in (400, 403, 422):
        return False
    text = body.lower()
    return any(w in text for w in ("content_safety", "safety polic", "content_filter", "contentfilter",
                                   "content_policy", "content policy", "responsibleai", "moderation",
                                   "safety system"))


def shrink(png_bytes, px=None):
    """The provider's PNG as a JPEG no larger than px (IMAGES_RETURN_PX) on its long side."""
    px = px or RETURN_PX
    from PIL import Image
    with Image.open(io.BytesIO(png_bytes)) as im:
        im = im.convert("RGB")
        if max(im.size) > px:
            im.thumbnail((px, px), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85, optimize=True, progressive=True)
        return out.getvalue(), im.size


def _client():
    """To the gateway, and nowhere else."""
    return httpx.AsyncClient(timeout=TIMEOUT, trust_env=False, follow_redirects=False)


async def draw_one(owner, prompt, shape):
    """(jpeg bytes, (w, h), seconds) for one picture, or LookupError with words for the model."""
    if not KEY:
        raise LookupError(SAY["no-key"])
    p = " ".join(str(prompt or "").split())
    if not p:
        raise LookupError(SAY["empty"])
    if len(p) > PROMPT_MAX:
        raise LookupError(SAY["long"])
    shape = (shape or "square").strip().lower()
    if shape not in SHAPES:
        raise LookupError(SAY["shape"])
    w, h = SHAPES[shape]
    take_slot(owner)
    made = False
    t0 = time.time()
    try:
        async with _client() as c:
            r = await c.post(f"{GATEWAY}/v1/images/generations",
                             headers={"Authorization": f"Bearer {KEY}"},
                             json={"model": MODEL, "prompt": p, "size": f"{w}x{h}", "n": 1,
                                   "user": owner})
        if r.status_code != 200:
            body = r.text[:4000]
            if refused(r.status_code, body):
                _last.update(at=time.time(), outcome="refused", seconds=None)
                raise LookupError(SAY["refused"])
            if r.status_code in (400, 401, 403) and "budget" in body.lower():
                raise LookupError(SAY["budget"])
            if r.status_code == 429:
                raise LookupError(SAY["busy"])
            _last.update(at=time.time(), outcome=f"http {r.status_code}", seconds=None)
            raise LookupError(SAY["down"])
        data = (r.json().get("data") or [{}])[0]
        b64 = data.get("b64_json")
        if not b64:
            raise LookupError(SAY["down"])
        jpeg, size = shrink(base64.b64decode(b64))
        made = True
        secs = round(time.time() - t0, 1)
        _last.update(at=time.time(), outcome="drawn", seconds=secs)
        return jpeg, size, secs
    except httpx.HTTPError:
        _last.update(at=time.time(), outcome="unreachable", seconds=None)
        raise LookupError(SAY["down"]) from None
    finally:
        if not made:
            give_back(owner)


def build():
    from typing import Annotated, Literal

    from fastmcp import FastMCP
    from fastmcp.exceptions import ToolError
    from fastmcp.server.middleware import Middleware
    from fastmcp.tools.tool import ToolResult
    from mcp.types import ImageContent, TextContent
    from pydantic import Field
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    class Mounted(Middleware):
        """Only the tools the deployment mounts: listed, and callable."""

        async def on_list_tools(self, context, call_next):
            tools = await call_next(context)
            want = offered()
            return tools if want is None else [t for t in tools if t.name in want]

        async def on_call_tool(self, context, call_next):
            want = offered()
            if want is not None and context.message.name not in want:
                raise ToolError(f"{context.message.name} isn't offered here.")
            return await call_next(context)

    mcp = FastMCP("errands-images", mask_error_details=True)
    mcp.add_middleware(Mounted())

    @mcp.tool(description=DESCRIPTION,
              annotations={"readOnlyHint": True, "destructiveHint": False,
                           "idempotentHint": False, "openWorldHint": True})
    async def draw(
        intent: Annotated[str, Field(description=INTENT)] = "",
        *,
        prompt: Annotated[str, Field(description=(
            "What the picture shows: the subject, the setting, the style and the colors.  No "
            "names of private people, and nothing private about the person asking."))],
        shape: Annotated[Literal["square", "wide", "tall"], Field(description=(
            "square, wide (landscape, for a slide or a banner) or tall (portrait, for a "
            "flyer or a phone)."))] = "square",
    ) -> ToolResult:
        try:
            jpeg, _, secs = await draw_one(caller(), prompt, shape)
        except LookupError as e:
            raise ToolError(str(e)) from None
        w, h = SHAPES.get((shape or "square").strip().lower(), SHAPES["square"])
        note = (f"Drew one {shape} picture ({w}x{h}) with {MODEL} in {secs:g} s.  It is shown to "
                "the person under this call and saved with their files.  You see it only in "
                "this turn.")
        return ToolResult(content=[
            TextContent(type="text", text=note),
            ImageContent(type="image", mimeType="image/jpeg", data=base64.b64encode(jpeg).decode()),
        ])

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request: Request) -> JSONResponse:
        """Never a prompt or a person: the model, whether a key is set, and
        how the last draw went."""
        ok = bool(KEY)
        at = _last["at"]
        return JSONResponse({
            "status": "ok" if ok else "no-key", "model": MODEL, "per_hour": PER_HOUR,
            "last_draw": (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)) if at else None),
            "last_outcome": _last["outcome"], "last_seconds": _last["seconds"],
        }, status_code=200 if ok else 503)

    return mcp


if __name__ == "__main__":
    build().run(transport="http", host="0.0.0.0", port=8080)
