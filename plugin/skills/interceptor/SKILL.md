---
name: interceptor
description: "Real-browser and Mac app checks through the `interceptor` program: verify a deploy or UI change in the user's signed-in browser, debug a page, read or drive a native app. USE WHEN verify the deploy, is it live, check the page, screenshot it, debug this page, drive this app."
---

# Interceptor

`interceptor` drives the user's real, signed-in browser, plus native macOS apps, by reading accessibility trees and acting on element refs. It documents itself: `interceptor help <command>` gives one command's contract, and `interceptor manifest` lists every verb.

## Verifying a change

A claim that something is live or works needs evidence from the real page, not from reading code:

1. `interceptor open <url>`, then `interceptor read` to see what's actually there.
2. `interceptor verify --text "..."` (or `--url`, `--selector`) and report its passed or failed result as-is.
3. For a visual claim, `interceptor screenshot` and look at it before saying it looks right.
4. For a flow (sign-in, checkout, a form), act through it with `interceptor act <ref>` and verify the end state, not the first screen.

## Debugging

`interceptor inspect` for console errors and failed requests, and `interceptor net` for the network log.

## Mac apps

`interceptor macos open <app>`, then `macos read` and `macos act <ref>`. Background-first: it doesn't take focus unless asked.

## Limits

Never type a password, card number or one-time code: ask the user to sign in themselves. Don't solve CAPTCHAs. Close tabs you opened when you're done.
