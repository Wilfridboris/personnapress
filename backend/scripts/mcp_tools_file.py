"""Write the list of agent tools that the public guide shows.

Run from the backend/ directory:
    python -m scripts.mcp_tools_file            write both files
    python -m scripts.mcp_tools_file --check    only say whether they are up to date

Writes shared/fixtures/mcp-tools.json and the same file as frontend/lib/mcpTools.json.
The groups, their order and the sentence of each tool are in ``GROUPS`` below, and
nowhere else. Titles, levels and limits come from the backend's own code. A tool
without a sentence stops the script, and so does a sentence without a tool.

It reads no .env file and opens no database.
"""

import argparse
import json
import os
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parents[2]
FILES = (_REPO / "shared/fixtures/mcp-tools.json", _REPO / "frontend/lib/mcpTools.json")

#: (id, title, {tool: what it does, for a person who is not technical}), in the order of the page.
GROUPS: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("clients", "Know your Clients and their voice", {
        "list_clients": "Lists every Client in your account and how many your plan allows.",
        "get_client": (
            "Shows one Client: its brand voice, its connected platforms, what needs review and what goes out "
            "next."
        ),
        "create_client": "Adds a Client. With a website, PersonPress reads it and builds the brand voice.",
        "update_client": "Renames a Client or edits its brand voice.",
        "analyze_voice": (
            "Reads the Client's website and files again and builds a new brand voice, which replaces the current "
            "one."
        ),
        "submit_voice_questionnaire": (
            "Builds a brand voice from tone choices and sample texts, for a brand without a useful website. It "
            "replaces the current one."
        ),
        "preview_voice": "Writes a short sample in the brand voice so you can check it. Nothing is saved.",
    }),
    ("campaigns", "Write and edit Campaigns", {
        "create_campaign": (
            "Turns an idea into a Campaign: a blog article with social posts, or posts only. It waits for your "
            "review."
        ),
        "list_campaigns": "Lists Campaigns with their status and times.",
        "get_campaign": "Shows one Campaign in full, with each platform's post and whether it is ready to publish.",
        "update_campaign_text": (
            "Changes the blog or the text of a post. With Draft only, the Campaign has to need review and have no"
            " scheduled time. With Full access, a Campaign that was approved goes back to review."
        ),
        "update_campaign_image": (
            "Changes the featured image's description, or uses another image that is already in PersonPress."
        ),
        "regenerate_campaign_image": "Makes a new featured image. It counts toward your plan's images.",
        "reject_campaign": (
            "Rejects a Campaign that needs review, so it is not published. Rejecting one that is scheduled needs "
            "Full access and cancels its time."
        ),
        "restore_campaign": "Brings back a rejected post of a week plan, until the plan is approved.",
        "regenerate_campaign": (
            "Writes a rejected Campaign again as a new one, from the same notes. It counts toward your plan's "
            "Campaigns."
        ),
    }),
    ("formats", "Choose the format for each platform", {
        "set_post_format": "Chooses how a post is published, such as a thread, a poll, a carousel or a Reel.",
        "set_post_content": "Writes the posts of a thread, or a poll's question and options.",
        "set_platform_inclusion": "Leaves a connected platform out of a Campaign, or puts it back.",
        "regenerate_document": "Makes the PDF of a LinkedIn document post again.",
    }),
    ("media", "Use your own images and video", {
        "import_media_from_link": "Brings in one image or video from a public link that opens the file itself.",
        "start_image_upload": "Starts sending an image from the app, when the app can send files.",
        "confirm_image_upload": "Checks that the image arrived and is a real image file.",
        "start_video_upload": "Starts sending a video from the app, when the app can send files.",
        "confirm_video_upload": "Checks that the video arrived and is a real video file.",
        "plan_media_campaign": "Shows which platforms and formats your file fits, before anything is made.",
        "create_media_campaign": (
            "Makes a Campaign from your own media, with captions in the brand voice. It waits for your review."
        ),
        "write_media_post_text": (
            "Writes the post text that is still missing in a Campaign made from your media or a clip."
        ),
        "list_campaign_media": "Lists the images and videos in a Campaign and where each video fits.",
        "set_post_media": "Chooses which images or which video a post uses, its caption, its cover and whether a Reel is a trial.",
        "update_image_alt": "Writes the description of an image, for people who cannot see it.",
        "remove_campaign_media": "Deletes an image or a video from a Campaign for good.",
    }),
    ("clips", "Turn long recordings into clips", {
        "list_recordings": (
            "Lists a Client's long recordings and what each one needs next. Only you can open a new recording, in"
            " PersonPress on your computer. The video stays there."
        ),
        "transcribe_recording": "Turns the speech of a recording into text. It uses your plan's transcription minutes.",
        "get_transcript": "Reads what is said in a recording, with the times.",
        "suggest_clips": (
            "Finds the best moments of a recording and suggests them as short clips. Runs count toward your plan; "
            "the first few that find nothing are given back. Suggestions you did not keep or change are replaced."
        ),
        "list_clips": "Lists the clips of a recording and what each one still needs, such as your export.",
        "create_clip": "Makes a clip of 15 to 90 seconds from the part of a recording you want.",
        "edit_clip": "Changes a clip's start, end, title or hook. New times mean you export the clip again.",
        "set_clip_status": "Keeps or discards a clip, or brings a discarded one back. Nothing is deleted.",
        "set_clip_captions": (
            "Turns the words on the video on or off, and sets their look. You export the clip again after a "
            "change."
        ),
        "set_clip_pause_cleanup": (
            "Cuts the silent pauses out of a clip, or puts them back. You export the clip again after a change."
        ),
        "create_campaign_from_clip": (
            "Makes a Campaign from a clip, with the post text written for you. You export the clip first, in "
            "PersonPress on your computer. The Campaign waits for your review and counts toward your plan's "
            "Campaigns."
        ),
        "get_clipping_usage": (
            "Shows the transcription minutes and clip suggestion runs you have used and have left this month."
        ),
    }),
    ("weeks", "Plan a week", {
        "create_week_plan": (
            "Writes a week of posts for LinkedIn, X, Facebook and Instagram from one set of notes, each with a "
            "proposed day and time. It can add a blog."
        ),
        "list_week_plans": "Lists your week plans and their status.",
        "get_week_plan": "Shows a week plan with every post, its text and its proposed time.",
        "approve_week_plan": (
            "Approves a week plan and schedules its posts on your real accounts. A blog also goes on the blog "
            "PersonPress serves to your site. It tells you which posts could not be scheduled, and why."
        ),
    }),
    ("publishing", "Approve, schedule and publish", {
        "approve_campaign": (
            "Approves a Campaign, so it can be published. What still has a scheduled time goes out then."
        ),
        "publish_campaign": (
            "Publishes an approved Campaign to your real accounts right away. If it has a blog, that also goes on"
            " the blog PersonPress serves to your site, unless you leave it out."
        ),
        "schedule_campaign": (
            "Schedules an approved Campaign, all at one time or each platform at its own, and changes those times "
            "later. No waiting post is dropped unless the agent asks for it. One that was published before can get a "
            "time for the posts that are not out yet. If it has a blog, that also goes on the "
            "blog PersonPress serves to your site, unless you leave it out."
        ),
        "cancel_schedule": (
            "Cancels everything of a Campaign that is scheduled: its posts and its blog. When the blog has a time of "
            "its own, the agent has to confirm that it should stop too."
        ),
        "retry_publish": (
            "Tries one platform again after a post failed there, with at most three attempts. If PersonPress "
            "cannot tell whether the post went out, you look at your account first."
        ),
        "publish_blog": (
            "Publishes only the blog of an approved Campaign: to the blog PersonPress serves to your site, or to "
            "GitHub, as a pull request or straight into your repository. Straight into your repository also puts it on "
            "the blog PersonPress serves."
        ),
    }),
    ("articles", "Write, schedule and look after your articles", {
        "list_articles": "Lists a Client's articles, published and hidden.",
        "get_article": "Shows an article with its full text and the earlier versions of that text.",
        "update_article": (
            "Changes, shows or hides an article. A change to a published article goes out without a review. "
            "Copies already sent to WordPress, Webflow or GitHub do not change."
        ),
        "restore_article_revision": "Brings back an earlier version of an article's text.",
        "create_article": (
            "Saves an article the agent wrote in your Blog, without a Campaign. It stays hidden until it is published "
            "or scheduled."
        ),
        "publish_article": (
            "Puts a hidden article live on your site right away. It does not go to WordPress, Webflow or GitHub."
        ),
        "schedule_article": (
            "Gives a hidden article a time to go live, or moves it to another time. This also works for the blog of a "
            "Campaign, apart from its posts."
        ),
        "cancel_article_schedule": "Cancels the time of an article, so it stays hidden. Its text stays.",
    }),
    ("results", "See results and progress", {
        "get_analytics": (
            "Shows how published posts did. Results cover Facebook, Instagram, Threads and LinkedIn company "
            "pages, not personal profiles. X and YouTube posts show no numbers."
        ),
        "get_job": (
            "Checks whether something that takes time has finished: writing a Campaign, building a brand voice, "
            "bringing in a file, transcribing a recording, finding clips or publishing."
        ),
    }),
)


@contextmanager
def _without_settings() -> Iterator[None]:
    """Import the app away from the .env file, with a database address that leads nowhere."""
    before = Path.cwd()
    os.environ["DATABASE_URL"] = "postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"
    sys.path.insert(0, str(before))  # an empty entry would follow the change of folder
    with tempfile.TemporaryDirectory() as empty:
        os.chdir(empty)
        try:
            yield
        finally:
            os.chdir(before)


def build() -> dict[str, Any]:
    """The content of the file, from ``GROUPS`` and the tool registry."""
    import app.mcp.tools  # noqa: F401, PLC0415  (fills TOOLS)
    from app.db.repositories.agent_tokens import MAX_ACTIVE_TOKENS  # noqa: PLC0415
    from app.mcp.auth import RATE_LIMIT_CALLS, USER_RATE_LIMIT_CALLS  # noqa: PLC0415
    from app.mcp.registry import TOOL_LEVELS, TOOLS  # noqa: PLC0415
    from app.routers.images import MAX_IMAGE_SIZE  # noqa: PLC0415
    from app.services.media_import import MAX_OPEN_PER_USER  # noqa: PLC0415
    from app.services.clipping_limits import CLIP_MAX_SECONDS, CLIP_MIN_SECONDS  # noqa: PLC0415

    listed = [name for _, _, sentences in GROUPS for name in sentences]
    missing = [name for name in TOOLS if name not in listed]
    gone = [name for name in listed if name not in TOOLS]
    repeated = sorted({name for name in listed if listed.count(name) > 1})
    if missing or gone or repeated:
        raise SystemExit(f"GROUPS needs a change. Without a sentence: {missing}. No such tool: {gone}. Twice: {repeated}.")
    return {
        "limits": {
            "callsPerMinute": RATE_LIMIT_CALLS,
            "accountCallsPerMinute": USER_RATE_LIMIT_CALLS,
            "openLinkImports": MAX_OPEN_PER_USER,
            "imageMb": MAX_IMAGE_SIZE // (1024 * 1024),
            "activeTokens": MAX_ACTIVE_TOKENS,
            "clipMinSeconds": int(CLIP_MIN_SECONDS),
            "clipMaxSeconds": int(CLIP_MAX_SECONDS),
        },
        "groups": [
            {
                "id": group_id,
                "title": title,
                "tools": [
                    {"name": name, "title": TOOLS[name].title, "level": TOOL_LEVELS[name], "sentence": sentence}
                    for name, sentence in sentences.items()
                ],
            }
            for group_id, title, sentences in GROUPS
        ],
    }


def text(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def out_of_date(wanted: str) -> list[Path]:
    return [path for path in FILES if not path.exists() or path.read_text(encoding="utf-8") != wanted]


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the list of agent tools that the public guide shows.")
    parser.add_argument("--check", action="store_true", help="only say whether both files are up to date")
    check = parser.parse_args().check
    with _without_settings():
        wanted = text(build())
    old = out_of_date(wanted)
    if check:
        if old:
            raise SystemExit(f"Out of date: {', '.join(p.name for p in old)}. Run python -m scripts.mcp_tools_file.")
        print("Both files are up to date.")
        return
    for path in old:
        path.write_text(wanted, encoding="utf-8", newline="\n")
    print(f"{sum(len(s) for _, _, s in GROUPS)} tools, {len(old)} files written.")


if __name__ == "__main__":
    main()
