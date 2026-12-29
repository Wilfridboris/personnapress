"""What the server offers: levels, routes, hints and copy."""
import re

import pytest

from app.mcp.caller import API_PREFIX, ApiCaller, Route, _build_path
from app.mcp.registry import TOOL_LEVELS, TOOLS, ToolSpec
from app.mcp.server import INSTRUCTIONS, AgentServer, AgentTool
from app.mcp.tools._types import USE_IMAGE
from app.services.platform_limits import MEDIA_COUNT_RANGES
from tests.mcp.real_app import app

FULL_TOOLS = {
    "approve_week_plan", "approve_campaign", "publish_campaign", "schedule_campaign", "cancel_schedule",
    "retry_publish", "publish_blog", "update_article", "restore_article_revision", "publish_article", "schedule_article",
    "cancel_article_schedule",
}
PUBLIC_TOOLS = FULL_TOOLS - {"cancel_schedule", "cancel_article_schedule"}

# What agents never get, by the route behind it.
FORBIDDEN = re.compile(
    r"^(DELETE /clients/\{client_id\}$|\S+ /auth|\S+ /account|\S+ /subscriptions|\S+ /billing|\S+ /webhooks|\S+ .*/revoice"
    r"|(POST|PUT|PATCH|DELETE) .*/connections|\S+ .*/delivery-tokens|\S+ .*oauth"
    # A recording is opened, deleted, framed and exported by the person alone. Its video stays on their computer.
    r"|(POST|PUT|PATCH|DELETE) /clients/\{client_id\}/recordings(/\{recording_id\})?$"
    r"|(POST|PUT|PATCH|DELETE) .*/recordings/.*/(audio|export|crop)\b)"
)


def _app_routes() -> set[tuple[str, str]]:
    """Method and path shape, with the parameter names taken out."""
    # The OpenAPI document lists what the app really serves, included routers too.
    return {
        (method.upper(), re.sub(r"\{\w+\}", "{}", path))
        for path, methods in app.openapi()["paths"].items() for method in methods
    }


def test_every_tool_has_a_level_and_every_level_a_tool():
    assert set(TOOLS) == set(TOOL_LEVELS)
    assert set(TOOL_LEVELS.values()) <= {"draft", "full"}
    assert {name for name, level in TOOL_LEVELS.items() if level == "full"} == FULL_TOOLS
    # Every tool costs an agent room in its context. A new one has to be worth raising this.
    assert len(TOOLS) <= 64


def test_a_tool_without_a_level_cannot_be_built():
    async def forgotten(api):
        """Do something."""

    spec = ToolSpec(fn=forgotten, title="Forgotten", routes=frozenset(), annotations=TOOLS["get_job"].annotations)
    with pytest.raises(RuntimeError, match="no access level"):
        AgentTool.build(spec, app)


def test_every_route_a_tool_calls_exists():
    served = _app_routes()
    for name, spec in TOOLS.items():
        assert spec.routes, name
        for route in spec.routes:
            shape = (route.method, API_PREFIX + re.sub(r"\{\w+\}", "{}", route.path))
            assert shape in served, f"{name}: {route.method} {route.path}"


def test_no_tool_reaches_what_only_the_person_may_do():
    for name, spec in TOOLS.items():
        for route in spec.routes:
            assert not FORBIDDEN.search(f"{route.method} {route.path}"), f"{name}: {route}"


def test_public_tools_say_so_and_carry_the_hints():
    for name, spec in TOOLS.items():
        hints, text = spec.annotations, spec.fn.__doc__
        assert ("PUBLIC" in text) == (name in PUBLIC_TOOLS), name
        if name in PUBLIC_TOOLS:
            assert hints.destructive_hint and hints.open_world_hint and not hints.read_only_hint, name
            assert "agree" in text or name == "retry_publish", name
        if all(r.method == "GET" for r in spec.routes):
            assert hints.read_only_hint, name
        if hints.read_only_hint:
            assert TOOL_LEVELS[name] == "draft" and not hints.destructive_hint, name


def test_the_descriptions_and_instructions_read_well():
    assert len(INSTRUCTIONS.split()) < 480
    server = AgentServer(app).server
    tools = {t.name: t for t in server._tool_manager.list_tools()}
    assert len(tools) == len(TOOLS)
    texts = [INSTRUCTIONS]
    for name, built in tools.items():
        assert built.description and len(built.description) < 900, name
        assert ("Needs Full access." in built.description) or name not in FULL_TOOLS, name
        texts += [built.description, built.title, str(built.parameters)]
    for text in texts:
        assert "—" not in text and "–" not in text and "--" not in text
        assert "PersonnaPress" not in text


def test_a_title_says_what_the_tool_does_for_the_person_who_reads_it():
    """The person sees the titles in their AI app and on our website, and an agent's work waits for review."""
    titles = {name: spec.title for name, spec in TOOLS.items()}
    assert titles["create_media_campaign"] == "Make a Campaign from your own media"
    assert len(set(titles.values())) == len(titles)
    for name, title in titles.items():
        assert "the person" not in title.lower(), name
        assert not re.match(r"(Post|Publish)\b", title) or name in PUBLIC_TOOLS, name


def test_posting_again_anyway_is_described_as_the_persons_own_request():
    built = AgentTool.build(TOOLS["retry_publish"], app)
    field = built.parameters["properties"]["post_again_anyway"]
    assert field["default"] is False
    assert "Leave false" in field["description"] and "person themselves asks" in field["description"]


def test_the_advice_about_images_fits_every_platform():
    """Which formats take one image and which need more, as the platform limits have it."""
    enough, more = USE_IMAGE.split("carousel", 1)
    post_media = TOOLS["set_post_media"].fn.__doc__
    for (platform, name), counts in MEDIA_COUNT_RANGES.items():
        label = f"{name} on {platform}" if name == "multi_image" else name
        assert (label in enough) == (counts.min_items == 1), label
        assert (label in f"carousel{more}") == (counts.min_items == 2), label
    assert "story takes one image or one video, carousel takes two or more" in " ".join(post_media.split())
    assert "one or more on x and two or more on linkedin" in " ".join(post_media.split())


@pytest.mark.parametrize("value", ["../users", "1/../../account", "", "x", None])
def test_a_path_takes_only_ids_and_known_platforms(value):
    from app.mcp.caller import ApiError

    with pytest.raises(ApiError):
        _build_path("/campaigns/{campaign_id}", {"campaign_id": value})
    if value != "x":
        with pytest.raises(ApiError):
            _build_path("/p/{platform}", {"platform": value})
    with pytest.raises(ApiError):
        _build_path("/r/{revision_number}", {"revision_number": value})


async def test_a_tool_cannot_call_a_route_it_did_not_declare():
    api = ApiCaller(app=app, user_id="u", routes=frozenset({Route("GET", "/clients")}))
    with pytest.raises(RuntimeError, match="not declared"):
        await api.delete("/clients")
