# Epic 36: Scheduling, analytics for every format, and safer publishing

Intent (Boris, 2026-12-28): build items 1 to 9 of the agreed order, take the best decisions without asking, and stop when all nine are done and released. Orchestrated story by story on `feat/scheduling-and-analytics`, one release at the end.

## Standing decisions

- Every screen is designed with Sally (`bmad-agent-ux-designer`) and the `frontend-design:frontend-design` skill, loaded before any UI is written. After the build, Sally checks each changed screen again, on desktop and phone width, before the story is committed (Boris, 2026-12-28).
- "Directly" for an article means: created in Blog with no Campaign, then published or scheduled there. The first version covers the PersonPress Blog only.
- New direct articles start hidden. Statuses stay published or hidden; a scheduled article is a hidden article with a time. The word "draft" is not used for them.
- Nothing is posted to a real social account while building. Real-account checks stay with Boris.
- TikTok, YouTube, WordPress, Webflow and GitHub scheduling of direct articles are out of scope.

## Stories, in order

- 36-1 Direct articles: create in Blog without a Campaign, publish or schedule, own time per article; Change time and Unschedule on a Campaign also move or cancel its article; "Scheduled" in the Blog list and on the Calendar; survives a restart.
- 36-2 LinkedIn version: one setting for every LinkedIn call, moved off 202602 (ends 2027-02-15) to 202611 (ends 2027-11-16, the furthest there is), with a warning 60 days before it ends.
- 36-3 Account security: verifying an email no longer keeps a password chosen by somebody else; connecting GitHub proves the person can use the installation.
- 36-4 Safe restarts: a deploy does not cut off a scheduled publish, and jobs that a restart cut off end with a plain reason.
- 36-4b Monthly usage: Campaign, week plan and image counts start again each billing period (found while planning 36-4; today they never do).
- 36-5 Analytics for every format (stories 30-1 and 30-2): Reels, Carousels, Stories, videos, polls, threads and documents.
- 36-6 A separate time per platform in a Campaign.
- 36-7 Article scheduling for AI agents.
- 36-8 Trial Reels and video covers.
- 36-9 Delete a video 7 days after it was posted everywhere it was meant to go.
