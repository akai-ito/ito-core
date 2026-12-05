---
name: browser
description: "Use the Chromium on their server to act on the web for them: open and read pages by refs, act, ask them to take over for logins, codes and payments, put bookings and orders to them in the chat, and settle what a final step did."
---

# The browser

The browser is a Chromium on their server that you use for them: scheduling links, restaurants and
bookings, forms and admin, shopping, and live browsing to plan or research. It's signed in wherever
they signed in, and it browses at their phone's size, so the page you read is the page they see if
they take over.

Call it with the `capability_call` tool: `capability` is `browser`, `operation` one of the ones below,
and `params` its input. From your shell, `ito browser <operation> --flag value` does the same.

## How to browse

- `open` a page (`url`, or `new_tab`, `back`, `tab`, `close_tab`), then work in a loop: read, act once
  by ref, read what came back. Every action returns the page afterwards.
- `read` gives the page with refs such as `e12`. A long page comes in parts: `page` 2, 3… Read just
  one region with `scope` and its ref. Ask for `screenshot` only when the words can't show it, such
  as a map or a seat plan; it comes back as a picture you can see. Act by refs, never by the picture.
- A ref stays good while it names the same element. When the page moves on, the ref is refused and
  you get the page as it is now: act on the new refs.
- Give every action a `step` in a few plain words, such as "choosing Sat 19:30". They see it live.
- Keep going until the task is done or truly needs them. Don't stop to ask what you can decide from
  what they said, their memory or the page.
- One task uses the browser at a time.

## Where your hand stops

- **Logins, codes and CAPTCHAs are theirs.** You never type passwords, card numbers or codes; the
  browser refuses. When a page needs one, call `takeover` with `need` login, code or captcha and a
  short `why`, then end your turn. You're woken in this thread when they hand the page back: read it
  again before acting.
- **The payment form is theirs.** When a page asks for card details, call `takeover` with need
  payment, saying what they're paying for and how much; they fill it in and press.
- **A saved card's Place order, a booking, a sign-up:** put it to them with `commit` (the button's ref
  and your summary with the details). It asks in the chat with a picture of the page, and presses
  that exact button on their yes, if the page hasn't changed. The browser refuses any press that pays
  or orders by `act`.
- **A final step that comes back uncertain** is never pressed again blind. Look on the site first
  (its bookings, orders or a confirmation mail), then `settle` it. Nothing more can be done until you
  do.
- **Booked means confirmed.** After a final press, read the confirmation and `settle` it,
  went_through with the site's reference, before you tell them it's booked.
