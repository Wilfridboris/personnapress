# UX: YouTube Shorts in PersonPress

Author: Sally (UX). Date: 30 December 2026. Branch: `feat/youtube-shorts`.
Stories: 32-4 (Part A), 32-5 and 32-6 (Part B), listings and public pages (Part C).

This file extends the design kit (`ux-design-kit-names-statuses-2026-12-03.md`). The kit wins on anything not written here. Paths are relative to `frontend/` unless they start with `backend/`.

Words inside "quotes" are final copy. `{braces}` are values. Copy tables hold the exact words.

---

## 0. The design in one page

A person who posts for a client wants three things from this feature: the right channel, the right video, and no surprise about who can see it. Everything below serves those three.

1. **The channel is always named.** The card, the question after Google, and the post all say which channel. One Google account can hold several, so "YouTube connected" alone is not enough.
2. **Made for kids is one question, asked once, at the moment the channel arrives.** It opens as a dialog when the person returns from Google. Nothing is preselected. They can choose "Answer later"; the channel stays connected and each post asks until there is an answer.
3. **YouTube looks like every other destination.** Same card, same Media block, same ready line, same failure alert. The only new piece is a settings group for the things only YouTube has.
4. **Visibility is said again in the ready line.** It starts on Public, so the last sentence before publishing says so: "Ready: Short with a 0:24 video. It will be public."
5. **After the upload, the video exists on the channel.** That is different from Instagram. The failure lines never say "it was not posted" once YouTube holds the video, because a retry would post it twice.

No new colours, type, radius or motion. The one new visual is the YouTube mark in `PlatformIcon`.

### New and reused components

| Piece | Status | File |
|---|---|---|
| Connection card shell, status badge, details, confirm dialog | Reuse | `components/publishing/ConnectionCardShell.tsx`, `PlatformConnectionCard.tsx`, `ConfirmDialog` |
| `YouTubeAudienceDialog` (made for kids question) | New, built from `Modal`, `ChoiceGroup` cards, `Button`, `InlineAlert` | `components/publishing/YouTubeAudienceDialog.tsx` |
| Format line, Media block, picker, fit line | Reuse | `DestinationCardFormat.tsx`, `DestinationCardMedia.tsx`, `MediaPickerDialog.tsx`, `videoFit.tsx` |
| `YouTubePostFields` (title, description, visibility, made for kids, altered content) | New, built from `Field`, `ChoiceGroup`, and the checkbox row of `TrialReelControl.tsx` | `components/campaigns/YouTubePostFields.tsx` |
| Preview | Reuse, one new frame entry | `VideoFormatPreview.tsx`, `VideoPreviewPlayer.tsx` |
| Ready line, published line, failure alert, unknown result, progress list | Reuse, new copy only | `ReadyLine.tsx`, `PostFailureAlert.tsx`, `UnknownResult.tsx`, `VideoPublishStatus.tsx` |
| All YouTube copy, links and the review switch | New file, so the copy has one home | `lib/youtube.ts` |

### Data the screens need

| Field | Where | Meaning |
|---|---|---|
| `youtube_available: boolean` | connections response, next to `linkedin_org_posting_enabled` | The server has YouTube keys |
| `channel_title`, `channel_handle`, `channel_id` | YouTube connection item | Shown on the card, used for the channel link. `channel_handle` can be null |
| `made_for_kids: boolean or null` | YouTube connection item | The stored answer. Null means not answered |
| `youtube: { title, description, visibility, made_for_kids, altered_content }` | post format content | `made_for_kids` null means "use the channel's answer". `altered_content` is false by default |
| `retry_after` (time, optional) | failed publish result | When the daily limit resets, to show in the viewer's time |

---

## Part A. Connect a YouTube channel (Story 32-4)

### A1. Where the card sits

`PlatformConnectionsClient.tsx`, in `ALL_PLATFORMS`, after `threads` and before `wordpress`: last of the social accounts, before the blogs. Title "YouTube". Mark from `PlatformIcon` (section C1): brand colour when connected, mono otherwise, as the shell already does.

### A2. Card states

The badge uses the existing connection statuses. Do not add a status for "not available": the badge is "Not connected", which is true, and the line explains the rest.

| State | Badge | Lines | Action |
|---|---|---|---|
| Not available | Not connected | "Connecting YouTube is not available yet." | None. No link, because the start route would only fail |
| Not connected | Not connected | See A3 | "Connect YouTube" |
| Connected, answered | Connected | `{channel}` line, "Made for kids: No." or "Made for kids: Yes.", "Change" | Disconnect menu as today |
| Connected, not answered | Connected | `{channel}` line, "Made for kids: not answered. Each YouTube post will ask.", "Answer now" | Disconnect |
| Reconnect needed | Reconnect needed | `{channel}` line, one reason line, legal line. Do not say scheduled Shorts will wait: they fail at their time | "Reconnect YouTube" |
| Missing permission | Missing permission | `{channel}` line, "Not allowed yet: upload videos to YouTube. Reconnect YouTube to allow it.", tick box line, legal line | "Reconnect YouTube" |
| Connected, but keys were removed from the server | as its health says | `{channel}` line. If a reconnect is needed: "Reconnecting YouTube is not available right now." | Disconnect only |

`{channel}` line: "Acme Studio, @acmestudio". Without a handle: "Acme Studio". Add a `youtube` case to `connectionAccountLine`; do not prefix it with "YouTube", the heading says it.

Reason lines come from `reconnectReasonLine` unchanged: "The sign-in expired." / "PersonPress could not renew the sign-in." / "YouTube signed PersonPress out."

In `backend/app/services/connection_health.py`, permission names for YouTube: "upload videos to YouTube" and "see your YouTube channel".

### A3. Not connected

```
+--------------------------------------------------+
| [mark] YouTube                   [Not connected] |
|                                                  |
| Post Shorts to a YouTube channel.                |
| Google shows two boxes to tick. Tick both, so    |
| PersonPress can upload your Shorts and show      |
| which channel is connected.                      |
|                                                  |
| v Google may show a warning first                |
|                                                  |
| By connecting, you agree to the YouTube Terms of |
| Service. Our Privacy Policy says what we store.  |
|                                                  |
| [ Connect YouTube ]                              |
+--------------------------------------------------+
```

| Item | Copy |
|---|---|
| Purpose | "Post Shorts to a YouTube channel." |
| Tick boxes | "Google shows two boxes to tick. Tick both, so PersonPress can upload your Shorts and show which channel is connected." |
| Warning, disclosure label | "Google may show a warning first" |
| Warning, disclosure text | "Google is still reviewing PersonPress. Until that is done, Google may say it has not verified this app. To go on, choose Advanced, then the link to PersonPress. If you did not start from this page, close Google's page instead." |
| Legal line | "By connecting, you agree to the YouTube Terms of Service. Our Privacy Policy says what we store." |
| Button | "Connect YouTube" (`OAuthLinkButton`, no change) |

- "YouTube Terms of Service" links to `https://www.youtube.com/t/terms`. "Privacy Policy" links to `/privacy#youtube`. Both open in a new tab and add ", opens in a new tab" for screen readers, as other outside links in the card do. Style: the underlined text link already in `PlatformConnectionCard.tsx`, with its extended tap area.
- Lines are `text-sm text-graphite`; the legal line is `text-xs text-graphite`.
- The warning uses `Disclosure` (`components/ui/Disclosure.tsx`), closed. The label alone is enough for most people; the steps are there for the person who meets the page and comes back.
- **Easy to remove:** one constant in `lib/youtube.ts`, `YOUTUBE_REVIEW_PENDING = true`. When Google approves the app, set it to false (or delete the block). Nothing else depends on it.

### A4. The question after Google

**Decision: ask in a dialog on the Connections tab, straight after the return from Google.** The Meta Page picker already works this way: the callback lands on Connections with a parameter (`meta_picker=1`), the dialog opens, and the person then goes on to where they started. Asking before Google would ask about a channel we cannot name yet. Asking on the first post would hide a legal question inside a busy card.

Flow:

1. The callback saves the connection.
2. If `made_for_kids` is null, or the channel is not the one that was connected before, it redirects to the client's Connections tab with `youtube_setup=1` and the `return_to` values, built like `oauthPagePickerUrl` in `lib/oauthState.ts`.
3. Otherwise (a reconnect of the same channel with an answer) it goes straight back to the origin with the usual success toast. The question is not asked twice.
4. After "Save answer" or "Answer later", go on to the origin (Campaign, media step, or stay on the tab) and show the toast there.

```
+------------------------------------------------+
| Is this channel made for kids?             [x] |
|                                                |
| Connected: Acme Studio, @acmestudio            |
|                                                |
| YouTube needs an answer for every video. This  |
| answer is used for the Shorts you post to this |
| channel. You can change it on each post.       |
|                                                |
| Made for kids                                  |
| +--------------------------------------------+ |
| | ( ) No, not made for kids                  | |
| |     Children are not the main audience.    | |
| +--------------------------------------------+ |
| +--------------------------------------------+ |
| | ( ) Yes, made for kids                     | |
| |     Children are the main audience.        | |
| |     YouTube turns off some features, such  | |
| |     as comments.                           | |
| +--------------------------------------------+ |
|                                                |
| How to decide, on YouTube Help                 |
|                                                |
|                [ Answer later ] [ Save answer ]|
+------------------------------------------------+
```

| Item | Copy |
|---|---|
| Title | "Is this channel made for kids?" |
| Channel | "Connected: {channel}" |
| Channel changed on reconnect (replaces the line above) | "Connected to a different channel: {channel}. Scheduled Shorts will go there." |
| Body | "YouTube needs an answer for every video. This answer is used for the Shorts you post to this channel. You can change it on each post." |
| Group label | "Made for kids" |
| Option No | "No, not made for kids", hint "Children are not the main audience." |
| Option Yes | "Yes, made for kids", hint "Children are the main audience. YouTube turns off some features, such as comments." |
| Help link | "How to decide, on YouTube Help" to `https://support.google.com/youtube/answer/9528076` (check the address when building) |
| Secondary | "Answer later" |
| Primary | "Save answer", while saving "Saving answer" |
| Pressed with nothing chosen | "Choose No or Yes, or choose Answer later." |
| Save failed | "Could not save your answer. Try again." |

Behaviour:

- `Modal` size `md`, `ChoiceGroup` `layout="cards"`, `value={null}`. Neither option is highlighted, listed as recommended, or remembered from another client.
- "Save answer" is not disabled. Pressing it with nothing chosen shows the line in an `InlineAlert` danger under the group and moves focus to the first option. A disabled button would not say why.
- Escape, the close button and "Answer later" all do the same thing: keep the connection, leave the answer empty, go on to the origin.
- Closing the browser tab here also leaves a connected channel with no answer. Nothing is lost.
- Load failure: if the connections list cannot load, do not open the dialog. The card offers "Answer now" later.

**If they leave without answering**

- The card says "Made for kids: not answered. Each YouTube post will ask." with "Answer now". It is a plain line, not an alert: nothing is broken, and channels with mixed content may prefer it this way.
- Each YouTube post shows the question with nothing chosen and is "Not ready" until it is answered (Part B).
- We do not open the dialog again on later visits.

**Changing it later.** "Change" or "Answer now" on the card (an underlined text button, `aria-expanded`, like "Change where it posts" for LinkedIn) opens the same two options inline in the card with "Save answer" and "Cancel". Under the options: "Shorts already on YouTube do not change. Posts where you chose an answer keep it." Changing it announces "Answer saved.".

```
| Acme Studio, @acmestudio                         |
| Made for kids: No.  Change                       |
| ------------------------------------------------ |
| Made for kids                                    |
| (x) No, not made for kids                        |
| ( ) Yes, made for kids                           |
| Shorts already on YouTube do not change. Posts   |
| where you chose an answer keep it.               |
| [ Save answer ]  [ Cancel ]                      |
```

### A5. Messages after Google

Success toasts, shown where the person ends up:

| Case | Copy |
|---|---|
| Connected | "YouTube connected." |
| Reconnected to the same channel | "YouTube connected." |

While the dialog is open no toast shows: its "Connected:" line already says it.

Errors stay on the Connections tab, as for every platform, in the existing error toast. Nothing is saved in these cases.

| Case | Copy |
|---|---|
| Person chose Cancel at Google | "YouTube was not connected, because the request was cancelled at Google." |
| Google account has no channel | "This Google account has no YouTube channel. Create one on YouTube, or connect again with another account." |
| The box to view the account was not ticked | "Google did not let PersonPress see your YouTube channel. Connect again and tick both boxes." |
| Neither box ticked | Same as the line above |
| Google sent no code | "Google did not finish the sign-in. Try connecting again." |
| Google sent no lasting access | "Google did not give PersonPress lasting access. Try connecting again." |
| YouTube did not answer when we read the channel | "PersonPress could not reach YouTube. Try connecting again." |
| Any other refusal | "Google refused the connection: {plain reason}. Try connecting again." using `plainProviderError` |
| Fallback | "YouTube connection failed. Try again." |
| Keys missing on the server | "Connecting YouTube is not available yet." |

**Only the upload box unticked** is different. We know the channel, so save it. The card shows "Missing permission" and the toast is a warning: "YouTube is connected, but PersonPress cannot upload yet. Reconnect and tick both boxes." Do not ask the made for kids question until this is fixed. If the box to view the account was not ticked, revoke the token at once: we hold access to a channel we cannot name, and must not keep it.

### A6. Disconnect

`ConfirmDialog`, tone danger, as today.

| Item | Copy |
|---|---|
| Title | "Disconnect YouTube?" |
| Line 1 | "Scheduled posts to YouTube will not go out." |
| Line 2 | "PersonPress gives up its access at Google at once, and deletes the access token, the channel name and your made for kids answer." |
| Line 3 | "Shorts already on YouTube stay there." |
| Line 4, only if another of this person's clients has YouTube connected | "If another client uses the same Google account, its YouTube connection may need reconnecting." |
| Confirm | "Disconnect YouTube", then "Disconnecting" |
| Cancel | "Cancel" |
| Failed | "Could not disconnect. Try again." |
| Our data is gone but Google did not confirm (warning toast, stays until closed) | "YouTube is disconnected here, but Google did not confirm. Remove PersonPress in your Google account too." with action "Open Google account" to `https://security.google.com/settings/security/permissions` |

Never keep our copy of the data because Google did not answer. `disconnectConsequences` needs a YouTube case; its shared second line is not enough here.

### A7. Focus and announcements

- Card focus order: heading is not focusable; disclosure, YouTube Terms of Service, Privacy Policy, Connect YouTube. Connected: Change, Disconnect.
- Dialog on open: focus goes to the first option. The group is one tab stop; arrows move, Enter or Space chooses. Order: options, help link, Answer later, Save answer, close button by its place in the panel. The dialog is described by the channel line, so a screen reader hears title, then channel.
- Dialog on close with no onward page: focus goes to the card title (`titleRef`), because no button opened it.
- Inline question on the card: opening moves focus to the group; Save or Cancel returns it to "Change".
- After Disconnect: focus to the card title, as today. Toasts announce through the toast region.

### A8. Files to change

`lib/types.ts` (platform unions, new fields), `lib/connectionCard.ts` (label, account line, disconnect lines), `lib/oauthState.ts` (`RETURN_PLATFORMS`, `MEDIA_RETURN_PLATFORMS`, `CONNECTED_PROVIDERS`, `CONNECTED_TOAST_NAMES`, setup return), `app/api/auth/youtube/route.ts` and `callback/route.ts` (new, modelled on `threads`), `PlatformConnectionsClient.tsx`, `PlatformConnectionCard.tsx` (`signInProvider` case, availability, lines), `components/ui/PlatformIcon.tsx`, privacy and terms (C5, must ship with Part A).

The provider key must be `youtube`. `/api/auth/google/*` is the PersonPress login and must stay separate.

Not in onboarding: `OnboardingPlatformStep.tsx` lists only text destinations. Leave YouTube out.

---

## Part B. Post a Short from a Campaign (Stories 32-5, 32-6)

### B1. The card while it can change

```
+--------------------------------------------------+
| [mark] YouTube                    [Needs review] |
| Acme Studio, @acmestudio                    [...]|
|--------------------------------------------------|
| Format: Short                                    |
| A vertical or square video, up to 3 minutes.     |
|                                                  |
| Media                      [ Choose from media ] |
| +----+  launch-teaser.mp4   0:24                 |
| | 9: |  Fits this Short.                         |
| | 16 |  Remove from post                         |
| +----+                                           |
|                                                  |
| Title                                            |
| Three pricing mistakes we made                   |
| ------------------------------------------------ |
| 30 / 100                                         |
|                                                  |
| Description                                      |
| We raised our prices twice in one year...        |
| ------------------------------------------------ |
| Optional. PersonPress adds nothing to it.        |
|                                                  |
| Visibility                                       |
| [ Public ][ Unlisted ][ Private ]                |
| Anyone on YouTube can find and watch it.         |
|                                                  |
| Made for kids                                    |
| [ No ][ Yes ]                                    |
| From your answer for this channel.               |
|                                                  |
| [ ] Altered or synthetic content                 |
|     Tick this if the video shows something that  |
|     looks real but was changed or made with AI.  |
|                                                  |
| v Preview                                        |
|--------------------------------------------------|
| Ready: Short with a 0:24 video. It will be       |
| public.                                          |
+--------------------------------------------------+
```

Order follows the work: what it is, the video, the words, who sees it, what YouTube must be told.

**Format.** One format only. `DestinationCardFormat.tsx` already shows plain text when there is one choice, so "Format: Short" is a line of text and not a radio group with one option. No change needed. Hint: "A vertical or square video, up to 3 minutes."

**Media.** `DestinationCardMedia` unchanged. Picker title "Choose media for YouTube Short", instruction "Choose one video.", buttons "Upload new" and "Save media". Images are not offered. No cover control: YouTube is not in `COVER_PAIRS`. Do not mention covers. The upload cap of 50 MB keeps its existing message.

Fit lines: "Fits this Short." or "Does not fit this Short." followed by the reason:

| Reason | Copy |
|---|---|
| Too long | "The video is {m:ss}. A Short can be up to 3:00." |
| Wider than tall | "The video is wider than it is tall. A Short must be vertical or square." |
| Square (fits, no warning) | none |

If `backend/app/services/video_constraints.py` already builds a sentence for a reason, use its sentence. Its `YOUTUBE_SHORT` entry must be completed (containers, codecs, dimensions), otherwise the format stays blocked.

**Title.** `Field` label "Title (required)" through its `required` prop, id `youtube-short-title`. A growing textarea of one row (`SHORT_TEXTAREA_CLASS` in `PostTextFields.tsx`, to be exported), so 100 characters stay readable at 375px. Enter does nothing; pasted line breaks become spaces. Counter "30 / 100", counted in code points like `countChars`.

**Description.** `Field` label "Description", id `youtube-short-description`, `POST_TEXTAREA_CLASS`. Hint "Optional. PersonPress adds nothing to it." That line is a promise YouTube's rules require: no hashtag, link or signature may be added after approval.

The YouTube limit is 5,000 bytes, and nobody counts in bytes. So:

- Show no counter below 4,500 bytes.
- From 4,500 bytes, show "Almost at YouTube's limit." in the counter's place.
- Over 5,000 bytes, show the error "The description is too long for YouTube. Shorten it to save."
- Count with `new TextEncoder().encode(text).length`. Do not pass bytes to the `Field` counter: it would say "characters over", which is false for accented or non-Latin text. Render the near-limit line through `hint`.

**What the fields start with.** Title: the clip's title when the Campaign came from a clip, else the Campaign title, cut at the last whole word within 100 characters, with `<` and `>` removed. Description: the drafted post text when the server writes one, else empty. The labels here are "Title" and "Description", not "Post text", because YouTube has both and shows them under those names.

**Visibility.** `ChoiceGroup` segmented, starts on Public. One line under it changes with the choice:

| Option | Line |
|---|---|
| "Public" | "Anyone on YouTube can find and watch it." |
| "Unlisted" | "Only people with the link can watch it." |
| "Private" | "Only you and people you invite on YouTube can watch it." |

**Made for kids.** `ChoiceGroup` segmented, options "No" and "Yes", label "Made for kids".

| Case | Selected | Line |
|---|---|---|
| Channel answered, post not changed | the channel's answer | "From your answer for this channel." |
| Changed on this post | the post's answer | "Changed for this post." |
| Channel not answered, post not answered | none | "YouTube needs an answer. Choose Yes if children are the main audience." |
| Channel not answered, post answered | the post's answer | "For this post only." |

Choosing on a post never changes the channel's answer.

**Altered or synthetic content.** The checkbox row from `TrialReelControl.tsx`, off by default, never turned on by PersonPress even when AI images or clips were used. Label "Altered or synthetic content". Hint "Tick this if the video shows something that looks real but was changed or made with AI. YouTube may show a label."

**Preview.** A `Disclosure` labelled "Preview", closed, last in the body. Other editable cards have no preview; here it earns its place because title and video are written apart. It holds the player and the text blocks of `VideoFormatPreview` without the readiness block (the card's foot already has it). See B3. Hidden until a video is chosen.

**Saving.** Title and description save on their own like post text (800 ms, and at once on blur), id `post-text-youtube`. A field with an error is not saved; the last good value stays on the server. Visibility, made for kids and the checkbox save at once like the choices in `DestinationCardMedia`. While one saves, the group is `aria-disabled` but keeps focus. If a save fails: "Could not save the change. Try again." in an `InlineAlert` danger under that control, and the control goes back to its saved value.

**Editing an approved Campaign** sends it back to Needs review, as for every other post. Title, description, visibility, made for kids and altered content all count as edits.

### B2. Field errors and ready lines

Field errors:

| Case | Copy |
|---|---|
| Title empty, after leaving the field | "Add a title." |
| Title over 100 | "{n} characters over the limit. Shorten it to save." |
| Title with `<` or `>` | "YouTube does not allow < or > in a title. Remove them to save." |
| Description too long | "The description is too long for YouTube. Shorten it to save." |
| Description with `<` or `>` | "YouTube does not allow < or > in a description. Remove them to save." |

Do not strip signs silently from what a person typed.

Ready line at the foot of the card and on the publish bar chip. The backend writes the clauses after "Not ready:" so the card, chip and Publish now agree.

| Case | Copy |
|---|---|
| Ready | "Ready: Short with a {m:ss} video. It will be public." / "It will be unlisted." / "It will be private." |
| No video | "Not ready: choose a video." |
| Video does not fit | "Not ready: the video does not fit a Short." |
| No title | "Not ready: add a title." |
| No made for kids answer | "Not ready: say if this video is made for kids." |
| Several | "Not ready: choose a video; add a title; say if this video is made for kids." |
| Video still being checked | "Waiting for the video to finish processing." (unchanged) |
| Video deleted after 7 days | existing `NOT_READY_VIDEO_DELETED` |
| Channel not connected | "Connect YouTube to post there." (existing pattern) |
| Not connected and not available | "Connecting YouTube is not available yet." with no link |
| Reconnect needed or upload not allowed | "Not ready: reconnect YouTube in Connections." |

"YouTube is not connected" links go to the Connections tab and return to this Campaign through the existing `campaign` return key.

### B3. Preview

```
  +-----------+
  |           |
  |   video   |   9:16 frame, max 15rem wide
  |  [play]   |   square video: letterboxed on ink
  |           |
  +-----------+
  Title
  Three pricing mistakes we made
  Description
  We raised our prices twice in one year...
  Public. Not made for kids.
```

- `videoFrameFor` in `VideoPreviewPlayer.tsx` returns `vertical` for `short`. `object-contain` already handles a square video.
- The player never plays on its own, and has its normal controls. No YouTube interface is drawn around it: we would be guessing how YouTube looks, and copying its interface is not allowed.
- Title above description, using the existing text block. Empty description: leave the block out.
- Last line joins the choices: "Public. Not made for kids." and, when ticked, "Marked as altered or synthetic."

### B4. While it publishes

`VideoPublishStatus` and the card foot, with `aria-live="polite"` as today:

| Phase | Copy |
|---|---|
| Upload | "YouTube: sending the video, {n} percent sent." |
| Processing | "YouTube: processing the video. Next check at {time}." with ", {n} percent done" when known |
| Done | "YouTube: video published." |

Announce the change of phase, not each percent. The badge is "Publishing" with the dashed border the kit gives moving things. No spinner beyond the existing one, which stops under reduced motion.

### B5. When it goes wrong

`PostFailureAlert`: title and "Retry YouTube" unchanged, with these reasons. The rule that matters: **before YouTube has the video, a retry is safe. After it has the video, a retry makes a second one.**

Before YouTube has the video (offer "Retry YouTube"):

| Case | Reason text |
|---|---|
| Upload broke off | "The upload to YouTube stopped before it finished, so nothing was posted. Try publishing again." |
| YouTube not reachable | "PersonPress could not reach YouTube. Try publishing again." |
| Shared daily limit reached | "PersonPress has reached YouTube's upload limit for today, so this Short was not sent. Retry after {time}." Without a time: "Retry tomorrow." |
| The channel's own limit | "YouTube says this channel has uploaded too many videos for now, so this Short was not sent. Retry tomorrow." |
| Title refused | "YouTube refused the title. Change it, then publish again." |
| Description refused | "YouTube refused the description. Change it, then publish again." |
| Other refusal | "YouTube refused this Short: {plain reason}. Check it, then publish again." |
| Sign-in ended | "Reconnect YouTube in Connections, then publish again." |
| Upload not allowed | "PersonPress is not allowed to upload to this channel. Reconnect YouTube in Connections and tick both boxes, then publish again." |
| No channel any more | "This Google account has no YouTube channel now. Reconnect YouTube in Connections, then publish again." |
| Not connected at publish time | existing sentence: "YouTube was not connected any more, so this post was not sent. Connect YouTube, then retry." |

- **Daily limit.** The reason contains "was not sent", which `PostFailureAlert` already treats as an attempt that does not count, so no "Attempt 1 of 3" shows. The server must not count it either: three limit days must not lock the post. While `retry_after` is in the future, keep "Retry YouTube" visible and pressable; pressing it early fails with the same sentence. Do not retry on its own. The person may no longer want the Short out a day late.
- `{time}` is in the client's timezone, in the format the page already uses for schedule times.

After YouTube has the video (never offer a plain retry):

| Case | What the card shows |
|---|---|
| Still processing when we stop checking | Treat as published. Published line, then "YouTube is still processing it, so it may take a while to appear." with "View live" |
| YouTube could not process it | Failed: "YouTube received the video but could not process it. Delete it in YouTube Studio, then choose another video here." with link "Open YouTube Studio" (`https://studio.youtube.com`) |
| YouTube took it down (duplicate, copyright, terms, length) | Failed: "YouTube received the Short and then removed it: {reason}. Check it in YouTube Studio." with the same link |
| No answer, nobody knows | Existing `UnknownResultAlert`: "It is live" and "Post again anyway", with "Open {channel} on YouTube" from `lib/accountLink.ts` |

Plain words for `{reason}`: duplicate "it is a copy of another video", copyright or claim "a copyright claim", inappropriate or termsOfUse "it breaks YouTube's rules", length "it is too long", anything else "YouTube gave no reason".

After a processing failure, a retry becomes possible again only when the video on the post has changed.

`accountLink`: `https://www.youtube.com/channel/{channel_id}`. The id never changes; a handle can.

### B6. Published

```
| [mark] YouTube                       [Published] |
| Acme Studio, @acmestudio                         |
| Format: Short                                    |
| (preview, title, description)                    |
| Unlisted. Not made for kids.                     |
|--------------------------------------------------|
| Published 4 Jan 2027, 9:00.  View live           |
| Only people with the link can watch it.          |
```

- "View live" opens `https://www.youtube.com/shorts/{video_id}` in a new tab.
- Public: nothing more. Unlisted: "Only people with the link can watch it." Private: "Only you and people you invite on YouTube can watch it. The link asks you to sign in."
- These say what was chosen when it was posted. PersonPress does not read later changes made on YouTube, so never write "is public now".
- The visibility cannot be changed from PersonPress after publishing. Do not show a control for it.

### B7. Focus and announcements

Order in the card: menu, Choose from media, Remove from post, Title, Description, Visibility (one stop), Made for kids (one stop), Altered or synthetic content, Preview, then its player.

| Event | Announced (polite) |
|---|---|
| Visibility saved | "Visibility saved: Unlisted." |
| Made for kids saved | "Made for kids saved: No." |
| Checkbox saved | "Altered or synthetic content on." / "Altered or synthetic content off." |
| Ready line changes | the new ready line, by the footer's `role="status"` |
| Field error | through `FieldError`, linked with `aria-describedby` |
| Video chosen or removed | as `DestinationCardMedia` does today |

Accessible names of the groups get `labelSuffix="for YouTube"`, so they are clear in a list of controls.

### B8. Small screens, touch, motion

- 375px: the card is one column. Segmented groups keep one row; "Public", "Unlisted", "Private" fit at the current size. Should text zoom to 200 percent, the row wraps, never clips.
- Every button, option, checkbox row and text link has a 44px target on touch (`min-h-11`, or the extended tap area already used on links).
- Dialog actions stack at the bottom through the existing `data-modal-actions` bar.
- No new motion. Disclosure and dialog already use `motion-safe`.
- Meaning is never in colour alone: "Fits" and "Does not fit", "Ready" and "Not ready" are words.

### B9. Files to change

`lib/types.ts` (`PostFormat` and `SINGLE_VIDEO_POST_FORMATS` add `short`), `lib/formatHint.ts` ("Short" and its hint), `lib/publishReadiness.ts` (platform name, `FORMAT_NAMES`), `lib/mediaPick.ts` ("A Short", `usesMedia`), `lib/readyLine.ts`, `lib/postDrafts.ts` (title, description), `lib/platformLimits.ts` (title limit and byte helper), `lib/destinationCard.ts`, `lib/accountLink.ts`, `SocialPostEditors.tsx`, `DestinationCardBody.tsx`, `VideoFormatPreview.tsx`, `VideoPreviewPlayer.tsx`, `VideoPublishStatus.tsx`, `ApprovalGateClient.tsx` and `approval-panel.tsx` (labels).

Agents (MCP) get the same rules: title required, made for kids required when the channel has no answer, no preselected answer. An agent that leaves it out gets "Say if this video is made for kids." and must ask its person.

---

## Part C. Everywhere else a platform is listed

### C1. The YouTube mark in `PlatformIcon`

Lucide has no YouTube icon in the installed version, and a drawn lookalike is not allowed. Add a `youtube` branch to `components/ui/PlatformIcon.tsx` like the other brand marks.

- Take the path and the red from YouTube's own icon file (linked from the YouTube API branding guidelines). Do not redraw it. The red is expected to be `#FF0033`; older files use `#FF0000`. Use the value in the file.
- Shape: the wide rounded tile with the play triangle. Two paths: the tile, and the triangle.
- `color="brand"`: red tile, white triangle. `color="mono"`: tile in `currentColor`, triangle cut out (`fill-rule="evenodd"`), so it works on paper and on ink. YouTube supplies black, grey and white icons; ours land on ink, graphite and paper. Never use the highlighter, danger or success colour on it.
- **Minimum size.** YouTube asks for an icon at least 12px tall. The tile is wider than tall, so in our 14px box it would be about 10px tall. For this branch add `min-h-[18px] min-w-[18px]`, which gives about 12.6px. Chips grow by 4px at most.
- Clear space: at least the width of the triangle, about 5px at 18px. Existing `gap-1.5` is enough; do not use a smaller gap beside it.
- `aria-hidden`, as the others. The name "YouTube" is always in text next to it.

### C2. Lists and filters

| Place | Change |
|---|---|
| `components/media/ChooseWhereStep.tsx` | Row "YouTube, Short". Connected line "YouTube is connected.". Not connected: joins "Connect {names} to post there.". Not available: leave the row out. Images or text only: row disabled with "A Short needs a video." Several videos chosen: "A Short takes one video." |
| `components/clipping/export/ClipCampaignAction.tsx` | Follows the server list. Clip too wide: "This clip is wider than it is tall. A Short must be vertical or square." YouTube is not ticked for the person. Reason for text only: "YouTube cannot post text alone." |
| `lib/calendarEntries.ts` | `youtube` after `threads` in `CALENDAR_PLATFORMS`. Entry label "YouTube Short" |
| `lib/contentList.ts` | `youtube` after `threads` in `FILTER_PLATFORMS`. "Short" arrives in the format filter by itself through `FORMAT_LABELS`; place it after "Reel" |
| `components/campaigns/PublishBar.tsx` | Chip "YouTube Short" with the mark. No code beyond the names |
| `lib/mediaTray.ts` | Item use line reads "YouTube Short" through the shared names |
| Schedule picker | Own time for YouTube works like the other platforms: "YouTube" |
| `components/campaigns/SocialPostEditors.tsx`, add a platform | "YouTube" is offered only when a video is in the Campaign or can be added, and when it is available |
| `components/analytics/PostMetricsTable.tsx`, `lib/postMetrics.ts` | No numbers in this release. Post note: "PersonPress does not show numbers for YouTube posts yet." List note: "X and YouTube posts are not in this list. PersonPress does not show their numbers yet." YouTube is not in the platform filter |
| Plan My Week | No change. It writes text posts, and a Short needs a video. Do not list YouTube there |
| Onboarding | No change |

Order everywhere: X, LinkedIn, Instagram, Facebook, Threads, YouTube, then blogs. Where a list already has another order, YouTube goes straight after Threads.

### C3. Public pages

**Change these only on the day people can really connect a channel**, in the same release that turns the keys on. Until then the pages would promise something the card refuses. Put them in one commit.

| File | New text |
|---|---|
| `components/marketing/home/PlatformsStrip.tsx` | Add `{ platform: "youtube", label: "YouTube", formats: "Shorts" }` after Threads. Ten items leave two empty cells in three columns, so remove `lg:grid-cols-3` and keep two columns from `sm` up |
| `components/marketing/plans.data.ts` 74 | "Publishing to WordPress, Webflow, GitHub Pages, LinkedIn, X, Instagram, Facebook, Threads and YouTube" |
| `components/marketing/home/home.data.ts` 55 | "PersonPress publishes to WordPress, Webflow, GitHub Pages, LinkedIn, X, Instagram, Facebook, Threads and YouTube, and serves your posts through a headless blog API. " and, at the end of the answer, "YouTube covers Shorts." |
| `app/(public)/ai-video-clip-maker/page.tsx` 82 | "Publishing to YouTube Shorts, Instagram and Facebook Reels and Stories, X, LinkedIn and Threads" |
| same, 105 | "Clips publish through the Campaigns you already use: YouTube Shorts, Instagram Reels and Stories, Facebook Reels and Stories, X video posts, LinkedIn video posts and Threads video posts, on the accounts you have connected." The rest stays |
| same, `PLATFORMS` 192 | Add "YouTube Shorts" first |
| `app/(public)/social-media-content-planner/page.tsx` 69 to 75 | Add `{ platform: "YouTube", formats: ["Shorts"] }` |
| same, 138 and 358 | "Reels, Stories, Shorts, video, documents and Threads posts" in place of "Reels, Stories, video, documents and Threads posts" |
| same, 147 | "Plan My Week writes for LinkedIn, X, Facebook and Instagram, and Campaigns can also publish to Threads and YouTube Shorts, with one account per network for each client. TikTok and Pinterest are not supported." **The current text says YouTube is not supported, which becomes false.** |
| `app/llms.txt/route.ts` 21 | "...LinkedIn, X, Facebook, Instagram, Threads and YouTube" |
| same, 37 | "...then published as YouTube Shorts, Instagram and Facebook Reels and Stories, X, LinkedIn and Threads video posts..." |
| `components/marketing/mcp/mcp.data.ts` 66 | "X shares no numbers." becomes "X and YouTube posts show no numbers." |

Leave these as they are: `Hero.tsx`, `OneIdeaEveryFormat.tsx`, `ToolStackComparison.tsx`, `home.data.ts` 41 and 86, `app/page.tsx` 69 and `llms.txt` 29. They say PersonPress writes posts for each network from an idea. A Short is not written from an idea, so adding YouTube there would be untrue. The analytics lines also stay.

Say "publishes to YouTube Shorts" or "works with YouTube". Never join the names ("PersonPress for YouTube" as a product name) and never place the YouTube mark beside our logo.

### C4. Help in the app

No separate help page. The card copy carries it.

### C5. Privacy and terms (ship with Part A, before anyone connects)

Google's reviewer reads these pages, so they must be live before the review, even while the card says "not available yet". Update both effective dates to the release date.

**Privacy, section 1**, new item in the platform list after Threads:

> **YouTube**: encrypted OAuth 2.0 access and refresh tokens, your channel's name, handle and ID, and your answer about whether the channel is made for kids

**Privacy, section 2**, add YouTube after Threads in the list of platforms we publish to.

**Privacy, section 3**, new item:

> **YouTube (Google)**: publishing integration via YouTube API Services

**Privacy, new section 6 "YouTube and Google User Data"**, `id="youtube"`, after the Meta section. Later sections move up by one number; check for text that refers to them by number.

> PersonPress uses YouTube API Services to upload Shorts to the YouTube channel you connect. When you use this feature, the Google Privacy Policy also applies.
>
> - We ask for two permissions: to upload videos, and to view your YouTube account. We use the first only to post the videos you choose, and the second only to show which channel is connected.
> - We send YouTube the video, title, description and settings of each Short you publish. We store the address of the published Short so you can open it.
> - We do not read your comments, subscribers, watch history or other videos.
> - We do not sell this data, use it for advertising, or use it to train AI models. PersonPress's use of information received from Google APIs follows the Google API Services User Data Policy, including the Limited Use requirements.
> - When you disconnect YouTube, we give up our access at Google at once and delete the tokens, channel details and your made for kids answer. You can also remove access yourself on your Google security settings page. If you do, we delete this data within 30 days.
>
> Questions about this data: support@personnapress.com.

Links: "Google Privacy Policy" to `http://www.google.com/policies/privacy`; "Google security settings page" to `https://security.google.com/settings/security/permissions`; "Google API Services User Data Policy" to `https://developers.google.com/terms/api-services-user-data-policy`.

The last bullet is a promise the server must keep: notice a revoked sign-in and delete the data, and refresh the stored channel name at least every 30 days. If that is not built in 32-4, do not publish the sentence.

**Terms, section 1**: "...Facebook Pages, Instagram, Threads, YouTube, X (Twitter), LinkedIn, WordPress, WordPress.com, GitHub Pages, and Webflow."

**Terms, section 3**: add "YouTube" to the list of connected platforms' terms.

**Terms, section 7**, new last paragraph:

> PersonPress uses YouTube API Services. By connecting a YouTube channel or publishing to YouTube through PersonPress, you agree to be bound by the YouTube Terms of Service.

"YouTube Terms of Service" links to `https://www.youtube.com/t/terms`.

---

## D. Where the code and this design meet badly

1. **Every platform is assumed to have a feed post.** `SocialPostEditors.tsx` (`FEED_FIELDS`, `FEED_FALLBACKS`, `shown`) and `DestinationCardBody.tsx` (`!state || format === "feed"`) fall back to a Campaign text column. YouTube has none. For YouTube, a missing state must show the loading or error line, never a "Post text" field.
2. **The `Field` counter counts characters**, and the description limit is in bytes. B1 avoids the counter. Google's own pages disagree (one says 5,000 bytes, another 5,000 characters); bytes is the safe one.
3. **A processing timeout means something else on YouTube.** The shared sentences say "so it was not posted. Try publishing again." For YouTube the video is already on the channel, and a retry posts it twice. YouTube needs its own handling (B5).
4. **Three attempts, then locked.** The daily limit must not use one up.
5. **Preview only exists in read-only cards**, and `videoFrameFor` does not know `short`.
6. **Two lists of format names** (`formatHint.ts` and `publishReadiness.ts`). Both need "Short".
7. **The connections response has no availability field**, and an unconfigured start route returns raw JSON. The card must not link to it.
8. **The epic says "upload permission only".** This design needs the read permission too, to name the channel. Already decided; the epic text is out of date.

## E. Checked facts and open points

Checked on Google's developer pages on 30 December 2026:

- Since 2 November 2026, uploads from apps that Google has not audited are no longer forced to Private. Public and Unlisted work without an audit. Older articles say otherwise. No "your Short may be private" warning is needed.
- Uploads have their own limit: 100 a day for the whole PersonPress app, shared by all customers. Asking for more needs an audit.
- A person must be able to set title, description and visibility, and nothing may be added to a description after they submit it.
- Data must be deleted within 7 days of a disconnect, and stored channel data refreshed or deleted after 30 days.

Not settled, for the developer or the owner:

1. **One Google account, several clients.** As far as I know, revoking access at Google ends it for every channel that account connected through PersonPress, and possibly for Google login if it shares the same Google project credentials. Test this with two clients before release. The line in A6 covers the people; if login is affected, use separate credentials for YouTube.
2. **Google's test mode.** While the Google app is in "Testing", sign-ins are believed to end after 7 days and only listed testers can connect. If so, do not open the card to customers in that mode; set the app to "In production" first.
3. **Exact words on Google's pages** (the tick boxes, "Advanced"). Check them on the first real connection and adjust A3.
4. **The YouTube mark.** YouTube's guidelines say its logo should link to YouTube or to a YouTube part of the app. Our small marks sit beside the platform name like every other network's. I judge this normal use, but the reviewer has the last word.
5. **When the daily limit resets.** Believed to be midnight Pacific time. Use the server's value for `{time}`, else "Retry tomorrow."
6. **YouTube decides what is a Short.** We check shape and length; YouTube gives no setting for it. The published line says "Published", not "Published as a Short".

## F. Done when

- A person can connect, see the channel name, answer or skip the question, and arrive back where they started, using only a keyboard.
- With no keys on the server, the card shows one calm line and no button, and YouTube is absent from "choose where".
- No option of the made for kids question is selected before the person chooses, in the dialog, the card or an unanswered post.
- The ready line names the visibility.
- A Short that YouTube already holds can never be posted again with one press.
- At 375px nothing scrolls sideways, and every target is 44px.
- The privacy and terms pages are live before the first connection.
