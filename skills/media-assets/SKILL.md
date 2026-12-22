---
name: media-assets
description: "Inspect, organize, generate, or edit image, audio, and video assets for a project or agent workflow. Use when asked to create or resize media, prepare uploads, check formats and dimensions, manage asset folders, or handle attachments; triggers include สื่อ, รูปภาพ, วิดีโอ, เสียง, image assets, manipulate media. Keeps originals safe and outputs reproducible."
---

# Media & Assets

Use this skill for media handling tasks that need safe file operations and clear
output specifications.

## Step-by-Step Workflow

1. Clarify the target use (web page, chat attachment, video, icon, document),
   required format, dimensions, aspect ratio, duration, file-size limit, and
   whether transparency or sound is needed.
2. Locate the source files and check their actual format and size with a safe
   command or library before deciding on conversion. Never trust a file extension
   alone.
3. Preserve the original files. Write outputs to a clearly named path (or the
   project's assets folder for a skill) and keep originals intact unless the user
   explicitly asks to replace them.
4. Apply the smallest operation that meets the requirement: resize, crop,
   compress, transcode, convert, or generate. For generated media, follow the
   explicit user request and note that generation may take time or cost credits.
5. Validate output properties: dimensions, aspect ratio, format, duration,
   audio presence, file size, and visual/playback spot-check when practical.
   Check that generated or edited media does not include unintended text, private
   screenshots, or embedded metadata/secrets.
6. Record the command or tool settings used so the result can be reproduced.
   Report input path, output path, chosen settings, and any quality tradeoff.

## Guidelines / Rules

- Never upload private images, documents, or recordings to an external service
  without explicit user consent.
- Keep licenses and attribution requirements with the asset; never assume a
  random web image is reusable.
- Strip or avoid leaking location, device, and other metadata when sharing or
  publishing media.
- For this project's skill resources, place assets under `<skill>/assets/` and
  reference them by relative path; keep files under the 200 KB text-resource
  limit only for text assets, and use the proper media storage for binary files.
- Do not overwrite user files or existing assets without confirmation.
- If the requested media operation is not possible with available tools, explain
  the missing tool or format requirement instead of producing a broken file.

## Examples

Request: `ย่อรูปเป็น 512px สำหรับใช้บนเว็บ`

Result: inspect each source image, resize preserving aspect ratio into a new
output folder, keep originals, verify dimensions, and report total size savings.

## Gotchas / Edge Cases

- Animated images/video need special handling; a normal resize may drop frames or
  animations.
- EXIF orientation can make a resized image appear sideways; normalize orientation
  before resizing.
- Converting to lossy formats may increase file size if the source was already
  optimized; compare before/after.
- Some chat upload limits cap attachment size; check the actual limit before
  generating a large file.
