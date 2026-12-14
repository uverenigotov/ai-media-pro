# Google Business Profile — publishing standard for AI MEDIA PRO

Status: working checklist for the AI MEDIA PRO Publisher integration.
Scope: publishing to the ArmavirteleRemont Google Business Profile through Metricool.
Last updated: 2026-12-14.

This document separates provider limits from our recommended defaults. Do not treat recommendations as Google-mandated requirements. Re-check Metricool/Google documentation when APIs or provider rules change.

## 1. Publication types in Metricool

### Post → Publication
Use this as the normal format for a Google Business Profile update containing text. It can be used for text-only posts and, where supported by the Metricool composer, text with one attached image or video.

### Photo
This is a media/gallery upload flow, not the normal text publication. Do not choose it when the goal is a text post with a caption.

For video uploads to Google Business Profile, Metricool's documented flow may use the Photo/media type; confirm the current composer behavior before relying on this.

## 2. Text

- Maximum text length: 1,500 characters.
- 1,500 is a maximum, not a target or required length.
- Recommended AI MEDIA PRO working range: 1,000–1,300 characters.
- Count the complete caption, including spaces, line breaks, emoji, phone number, URL and hashtags.
- Leave a safety margin; avoid captions that are close to 1,500.
- Keep text readable, relevant to the business, accurate and free of excessive symbols or misleading claims.
- Use ordinary HTTPS URLs. Do not assume Markdown-formatted links will be accepted by every publisher/API.

## 3. Images

Provider/Google constraints previously checked for this workflow:
- Formats: JPG/JPEG or PNG.
- Maximum file size: 5 MB.
- Minimum dimensions: 250 × 250 px.
- A 720 × 720 px image was identified as a recommended baseline in the referenced guidance.

AI MEDIA PRO recommended production default (not a mandatory Google rule):
- Square JPG, 1080 × 1080 px.
- Keep file size comfortably below 5 MB.
- Use a clear, well-lit, realistic image relevant to the actual repair service.
- Avoid excessive filters, misleading imagery, watermarks and text-heavy artwork.
- Before sending, verify the actual file type, dimensions and byte size. Do not rely only on the filename extension.

## 4. Video

Previously checked constraints for this workflow:
- Formats: MP4, MOV or GIF.
- Maximum file size: 75 MB.
- Maximum duration: 30 seconds.
- Minimum resolution: 720 px.

AI MEDIA PRO recommended default:
- MP4, 720p or higher, no longer than 30 seconds, comfortably below 75 MB.
- Validate the actual media file before upload.

## 5. Links, phone and content policy

- Use a valid HTTPS destination that loads publicly.
- Use the business phone number already confirmed on the Google Business Profile. Current business phone supplied by the user: +79298501993.
- The business website supplied by the user: https://armavirteleremont.github.io/remontledtv/
- The business address supplied by the user: ул. Туапсинская 503. Confirm the full address and profile consistency before relying on it in automated posts.
- Keep content relevant to ArmavirteleRemont and compliant with Google Business Profile content policies.
- Hashtags may be included in the text, but keep them concise and within the character limit.
- Do not assume a phone number, URL or hashtag is the cause of an error without the detailed provider response.

## 6. Scheduling and status interpretation

- Schedule in the future; never send a past publication time.
- Use the brand's configured timezone. The Metricool records previously inspected for this profile used Europe/Moscow; verify brand settings rather than hardcoding if the integration can retrieve them.
- A few minutes between scheduling and publication is normal.
- Pending means the post is awaiting processing/publication; it does not prove that Google displays it.
- A Metricool PUBLISHED status alone is not independent proof that the post is publicly visible on Google.
- Verify success by opening the actual Google Business Profile / Google Maps post or its public post URL.
- Do not duplicate or resubmit a failed post until its error and current status have been checked, to avoid duplicate publications.

## 7. Troubleshooting INVALID_ARGUMENT

INVALID_ARGUMENT is a generic Google API error; it does not identify the invalid field by itself. Do not assume the caption length is the cause.

Check one variable at a time:
1. Confirm selected destination is the correct Google Business Profile.
2. Confirm Post → Publication is selected for a text update.
3. Check text length with a safety margin (prefer 1,000–1,300 characters).
4. Test text-only, then add media in a separate controlled test.
5. Validate image/video format, dimensions, duration and file size.
6. Confirm the media URL/file is accessible and successfully uploaded.
7. Test a plain HTTPS URL, then test without a URL if necessary.
8. Confirm phone number and profile details.
9. Confirm scheduled date/time is in the future and timezone is correct.
10. Capture the full Metricool error detail and correlate it with the Google API response.

Do not change text, image, URL and schedule simultaneously during diagnosis; otherwise the cause cannot be isolated.

## 8. Publisher preflight checklist

Before creating a Google Business Profile job, AI MEDIA PRO should validate:
- [ ] Correct brand and Google Business Profile destination.
- [ ] Correct publication type (Publication vs Photo/media).
- [ ] Caption length <= 1,500; warn above 1,300.
- [ ] URL uses HTTPS and is syntactically valid.
- [ ] Phone number is the approved business number.
- [ ] Image: JPG/PNG, <= 5 MB, dimensions >= 250 × 250 px; recommend 1080 × 1080 px.
- [ ] Video: supported format, <= 75 MB, <= 30 seconds, resolution >= 720 px.
- [ ] Scheduled time is future-dated and uses the brand timezone.
- [ ] After publishing, distinguish Pending, Published/Live and Failed; verify public visibility separately.

## 9. Integration principle

These checks belong in the existing AI MEDIA PRO Publisher / publishing workflow. Do not create a separate Streamlit application or duplicate the existing publishing subsystem. Preserve existing working modules and add validation incrementally. Do not introduce paid APIs or paid generation services without the user's separate approval.


## 3A. Visual standard for Google Business Profile images (AI MEDIA PRO)

User-approved house style for images accompanying Google Business Profile posts:

- Aim for 90–95% of the image area to show the actual photograph or service-related illustration.
- Keep text, logo and other graphic overlays to approximately 5–10% of the image area.
- Put the phone number in the post caption/text rather than making it large on the image.
- Do not turn the image into a dense advertising flyer or poster.
- Prefer a natural, clear photograph of the repair/service, with only a small logo and a short identifying phrase when needed.

Important distinction:
- This 90–95% / 5–10% split is an AI MEDIA PRO design standard chosen by the user for consistency and a conservative visual style.
- It is NOT stated here as a verified mandatory Google Business Profile rule. Do not reject an image solely because it exceeds this ratio; treat it as an internal design check.
- The percentage refers to visible text/logo/graphic overlays inside the image, not the separate text caption accompanying the Google post.

Publisher / creative preflight:
- [ ] Main photo or service illustration visually dominates (target 90–95%).
- [ ] Text/logo overlays are restrained (target 5–10%).
- [ ] Phone number is in the post text, not oversized on the image.
- [ ] Artwork does not look like a text-heavy flyer.
