# Guarantees

What the server and the protocol promise. Each promise is worded so that an integration test can
check it through the real API, and the [golden transcripts](transcripts) show them at work, one
scenario each. What only an app does (pacing text, scrolling, laying out Markdown) appears only
where the protocol has to make it possible, marked *App*.

## Across the protocol

| | Guarantee | Scenarios |
| --- | --- | --- |
| G1 | **Acknowledged means durable.** The server confirms a command only once its effect is on disk. A crash after the confirmation loses nothing. | 3, 12, 14 |
| G2 | **Exactly once.** Each message carries a key the app chooses before sending. Sending it again, any number of times, has the effect of sending it once. The duplicate check happens inside the same transaction that accepts the message. | 2, 3, 10, 12, 15, 29 |
| G3 | **One order.** Everything in the conversation has one position, the same for every app. Messages take effect in the order the server accepted them, and an app's messages are accepted in the order it sent them. | 7, 9, 10, 12 |
| G4 | **Exact resume.** Every event carries a cursor. Reconnecting with the last cursor the app applied delivers every later event once: nothing missing, nothing repeated, including reply text streamed in the meantime. | 2, 11, 13 |
| G5 | **An honest reset.** When the server can't continue from a cursor (too old, restored from a backup, a different server), it says so and sends a fresh snapshot. It never resumes from the wrong place. Ids are never reused, even after a restore. | 14 |
| G6 | **Turns outlive connections.** A turn runs to its end whether or not any app is connected. Only Stop, a failure or a restart ends it early, never silence, however long: Kumo may show nothing for minutes, such as while it writes a long document in one tool call, and the person decides when it has gone on too long. | 13, 85 |
| G7 | **Text only grows.** Reply text streams as appended pieces and is never revised. A finished message's text is exactly what was streamed, and a stopped message keeps everything it had streamed. A message is never half taken back: when the model's stream drops and the model writes an unfinished message again from the start, the unfinished one ends `discarded`, whole, and leaves the conversation. | 5, 7, 8, 11, 85 |
| G8 | **Every turn ends, with a reason.** Completed, stopped, interrupted by a restart, or failed with a typed error. Nothing is left "still writing", and live status never outlives its turn. A turn that fails or is cut off before writing a reply still leaves one, empty and carrying the reason, so the conversation itself shows what happened. | 4, 6, 14, 15 |
| G9 | **Stop jumps every queue.** Stop is a command of its own, addressed to one turn, safe to repeat, and handled ahead of everything else on both sides: never behind a send, a steer or a reconnect. It is confirmed only once the agent has really stopped. | 7, 55 |
| G10 | **Plain words, typed errors.** Every status label and step title is plain words written by the server, safe to show as it is. Specifics (commands, paths, queries, URLs, tool names, output) travel in typed fields, exactly as the agent used them, and the app decides what to show. Errors carry a stable code, a plain sentence and a technical detail. | 4, 15, 16, 17, 37, 42, 43, 44, 49, 85 |
| G11 | **The token stays secret.** It travels only over HTTPS (loopback excepted, for development), is never logged and is never sent back. | 1, 31 |
| G12 | **Versioned and tolerant.** The server states its protocol version before asking for the token. Both sides ignore what they don't recognise. A major mismatch says which side to update. | 1 |
| G13 | **Several apps, one conversation.** Several devices can be connected at once. Every app receives every event, and a send or a Stop from either applies to the one shared conversation. | 2, 30, 41 |
| G14 | **The agent's steps are kept.** Every step the agent takes (thinking, a search, a command, an edit, a tool, a plan) streams as it happens and is stored in the conversation, in order with the messages, so it comes back in snapshots, in history and on every app. Every step ends with an outcome; a step still running when its turn ends, ends with the turn. | 4, 7, 9, 15, 16, 17, 34, 35, 36 |
| G15 | **Every message notifies.** The server pushes to every registered device when a reply finishes, when a turn fails, when the agent asks you something and when Kumo posts a message: at once, whatever the hour and whether or not Ito is open, and never for progress or notes. The phone's Focus decides what makes a sound; only a post Kumo marks urgent is time-sensitive, to break through it. | 18, 21, 26, 58, 89 |
| G16 | **The agent's asks wait for you.** Asking ends its turn, and the ask waits as long as it takes, through the app closing, the phone going offline and the server restarting. Your next message answers it, whichever way you write it, and only you can cancel it. Nothing happens on the agent's side until you answer. | 19, 20, 21, 22, 23 |
| G18 | **Notifications are private.** The text of every notification is encrypted on the server with a key the device made, so Apple's push service carries only ciphertext. | 18, 21, 26 |
| G19 | **Attachments stay as you sent them.** A photo or file is uploaded once, under an id the app chooses, so a retry never makes a second copy. Its bytes never change, every app can fetch them, and the agent works on its own copy, so nothing it does changes what you sent. | 27, 28, 29, 30 |
| G20 | **Pairing never shows the token.** The QR code carries a short-lived code that works once, never a token. Each paired device gets a token of its own, and the server keeps only its hash. | 31 |
| G21 | **A capability's secrets stay on the server.** A secret setup value goes to the server once and never comes back in any answer, only whether one is set. One that connects through its provider goes from the provider to the server, and the app only shows the code to approve. Each capability receives only its own values. Switching one off takes effect at once, and one that isn't working says why. | 32, 33 |
| G22 | **Memory stays out of the log.** Memory steps name the pages Ari used or changed, never their content, so nothing in the event log, a snapshot or history repeats what a page says. What a change changed is fetched from memory itself, when someone asks. | 34, 35, 36, 57, 94 |
| G23 | **Your voice stays yours.** A spoken message keeps its recording on your server until you delete the call's audio, and the agent only ever gets the words. Deleting the audio keeps the words and tells every app. | 38, 40, 41 |
| G24 | **Talk only when the server can talk.** The server says whether it can hold a call, meaning it can listen and speak with your names loaded, and when it can't, why in a line to show. It says so on the event stream as soon as that changes. There's no worse fallback: while the voice isn't ready, the app doesn't offer Talk. | 43, 44, 49 |
| G25 | **The server hears your turns.** Each turn you finish becomes one spoken message, posted by the server with its recording, and shown live as you speak. If you carry on before Ari begins to answer, your words join that message. Muting ends a turn you're in the middle of, as said so far. Nothing you say while muted is heard. | 38, 45, 48, 51, 56, 61 |
| G26 | **Ari's voice gives way to yours.** Ari speaks only what comes before a line holding `---`, a sentence at a time with its caption, and stops when you talk over it: your own voice, for more than half a second. Its echo never counts, and while it speaks nothing else becomes a turn. On a call, asks are said aloud with their choices. Silence while it works is covered by the phone's tone; Ari says what it's doing only after a long quiet, once. | 38, 45, 50, 51 |
| G27 | **A call survives a blip, and ends with a reason.** A dropped stream can reconnect within 20 seconds and carry on; past that, or when the voice fails, the call ends with a plain reason and everything said is kept. | 46, 47, 49 |
| G28 | **An app asks before it acts.** When an app's action, or a capability's such as filing a report, needs your approval, it waits inside the running turn where it was asked, the main chat or a side thread's conversation, which carries on once you answer. An approval that would send your pictures out shows them. Your next message answers it: Allow, or a plain yes, lets it run; anything else doesn't, and your words reach the agent. Stop cancels it. | 17, 53, 54, 55 |
| G29 | **Threads keep subjects apart.** A side thread is a conversation of its own beside the main chat, with its own turns: a message in one never steers or waits behind another, and turns in different threads run at once. Kumo starts one by moving the message that began it, which keeps its id and position; you start one by replying to a message in the main chat (it stays there, with the thread under it) or from Threads. Every message says which thread it's in, every turn and ask too, and every notification about one names it. A thread shows in the main chat as one line, moving to the end only when Kumo comes back to it with something new, which waits as its news until you've seen it. Done is quiet and replying reopens it. Earlier messages stay in the main chat as they were. | 58, 88, 89 |
| G31 | **Pictures come from your server.** A picture in a reply is one Ari found on the web and kept on your server as an attachment, with where it came from and who to credit; the app never contacts the site, and the picture stays. | 60, 90, 91 |
| G32 | **Things in motion change a part at a time.** Ari starts a thing whole, once, then changes it by item id, citing the version it read: a stale or misshapen change is refused, nothing empties it, and every change keeps Ari's note and where in the conversation it happened. Your ticks, and your choices for a trip's places, are your own and every app hears them. Ari keeps the thing up with them at once, as an ordinary change with its note and no chat message, and hears of them with your next message. Ari can't start or change a trip without a cover, a photo for every place and every stop at its place, or any thing with a title over 28 characters. A role is in the career pipeline once, in one stage. Finishing a thing says how it ended, apart from ending it, so a goal missed or let go never shows as achieved, and a copy, a test or small admin never shows at all. Forgetting a thing asks you first. | 62, 63, 64 |
| G33 | **The Desk is home.** Kumo's line and mood, the weather around you, Kumo's plans, what's coming up, what's waiting on you, how much Kumo handled today and when it last read your mail come whole in the snapshot and in every change, so an app never pieces it together. | 65, 74, 78, 79, 84, 92 |
| G34 | **Waiting on you stays until it's done, or can't help.** A card waits until it's settled, shows when the box is acting on your answer, and leaves when that's done. One that only matters until a moment (its `until`), or an invite whose event is over, leaves by itself then, noted in Done. | 65, 67 |
| G35 | **Every mail is read, and only work becomes work.** A quick model judges each new mail by its consequences, not its tone; only mail with work to do starts a short-lived work thread, and the conversation hears only what Kumo chooses to tell you. | 66 |
| G36 | **Kumo never sends what you'd write.** Replies to people are drafts in your Drafts folder and cards on the Desk; you send them from Mail. | 66 |
| G37 | **The calendar goes through the box.** Events, holds and invite answers are written to iCloud by the box, so they land while your phone sleeps; an invite is held on Kumo's calendar until you answer. | 67 |
| G39 | **Getting started reads before it asks.** Kumo reads your recent mail and calendar first, every app sees how far it has got, and its few questions come as ordinary messages in the conversation. What it believes about you waits for your word, and getting started ends when you say so. | 69, 70 |
| G40 | **Problems show until they're fixed.** Something wrong on the server that needs you (notifications it can't send, a mail or calendar account that keeps failing, a capability that needs setting up, Kumo's model not answering its work in the background, or pausing it at a usage limit) is listed with how to fix it, live on every app, and clears on its own once fixed. A blip that sorts itself out never shows. | 71, 81, 86 |
| G43 | **"That was wrong" is taken in.** On anything Kumo did, it undoes what it can and keeps what to do differently as evidence on the learning track it belongs to, which steps back, and Done says so; never as a new line on How to help you, where only what lasts goes, distilled from the tracks. Saying it again only adds your words. | 73, 82 |
| G44 | **Kumo's picture of your day is on its own calendar.** Its plan for your day and its guesses at the rest are written to Kumo's calendar, never yours, and show in Coming up as they land. A guess is marked as one, with why; once you've answered it, it's yours rather than a guess, and Kumo's next guesses learn from it. | 74 |
| G48 | **Kumo speaks in messages.** What its work in the background has to tell you, such as a mail that changes your plans, comes as Kumo's own message in the conversation: one per thing, as it happens, never batched, rewritten or stood in for by a template. A card on the Desk makes no sound of its own. | 65, 66 |
| G49 | **Kumo's plans are concrete, quiet and yours.** A wake-up has a concrete time Kumo worked out, a short title of its own, what Kumo will do and why, how it repeats and when a repeat ends (after a number of times, or on a day), who made it and where it came from. Setting one only adds it to Kumo's plans on the Desk, with no message and no notification. The app lists them, moves them, skips a repeating one's next time and cancels them, and the Desk follows. | 78, 79 |
| G50 | **Kumo looks before it speaks.** When a wake-up comes due, Kumo looks first, then messages you if that's useful, moves it if things changed, or drops it if it's moot, and Done says which. A repeating one comes back by itself at its time where you are, until its end, and Kumo knows when a time is its last. | 78, 80 |
| G51 | **Kumo wakes on what happens.** A change on your own calendars, such as an event moving or being cancelled or an invite arriving, wakes Kumo to look and decide, as a new mail does. It hears of each change once, even across a restart, never of its own changes, and keeps its wake-ups current with them. | 80 |
| G52 | **Nothing robotic stands in.** When Kumo's model can't act, nothing is sent in its place: what was due waits, the problem shows once it lasts, and Kumo catches up when its model answers. | 81 |
| G53 | **Kumo learns one area at a time, in the open.** Kumo opens a track for any area it's getting to know you in or learning to do well. Each has a stage (Learning, Spot checks, Trusted) and the evidence it stands on. Kumo moves it by judgement and reads it as context; a correction always steps it back, and "That was wrong" on a call in a track is one. Kumo's work shows every track. | 82 |
| G54 | **Kumo goes where you go.** The phone says its time zone and, roughly, where it is; the box keeps only the latest, rounded to about 10 km. Kumo lives by that time zone: a repeating wake-up comes back at its time there, and moving zones wakes Kumo to move what should follow you. | 83 |
| G55 | **The weather around you, never invented.** With a rough place, the Desk carries the temperature, the conditions and today's sunset there, read on the box and refreshed about every half hour. Without a place, or without a recent reading, there's no weather at all. | 83 |
| G56 | **A line and a face, by judgement.** Kumo may put a short line at the top of the Desk with its mood, and changes them when the moment changes. Neither ever notifies. | 84 |
| G57 | **Paused at a usage limit, then caught up once.** When the model provider's usage limit is reached, Kumo's background work pauses until the limit resets, with nothing retried meanwhile, and the pause shows at once as a problem that says when it ends. Once the limit resets, or a turn in the chat goes through, Kumo catches up once on what it missed, each wake-up and kind of work counted once, and tells you in one message. Background work with nobody watching that shows no sign of life for 15 minutes is stopped and tried once more. | 86 |
| G58 | **Chapters and what Kumo learnt come from memory.** A chapter is a page Kumo writes and keeps on its own shelf: a story with the day it began, the day it ended once it's over, and the day Kumo noticed it, which the server stamps; what it drew on is counted by the server, never said by Kumo. A line Kumo learnt about you comes only with a change that taught it, never with one that tidies or fixes records, is kept in the Thread with that change, and leaves the Library when Kumo takes it back or forgets its page. | 87 |
| G59 | **Pages Kumo makes stay current, and your ticks are yours.** A rich, lasting answer can come as a page Kumo made: a card in the reply that opens it, and a place on the Made shelf. Kumo makes a page whole, with pictures it kept and blocks the app draws, then changes it only from the version it read, with a note that says what changed; a change never notifies. Your ticks carry when you ticked, every app hears them, and a change that drops an item lets its tick go. Forgetting a page asks you first. | 91 |
| G60 | **Kumo dreams once a day, reliably.** At the dream time you set, 04:00 until you choose another, on your local clock wherever you are, Kumo looks back over everything since its last dream and puts it in order: memory, its blocks and wake-ups for tomorrow, and the journal. One dream runs at a time, and every app can follow its steps as it goes, quietly. The night's dream runs once every day; Dream now starts an extra one at once and never takes its place, and each dream reads everything since the one before. A dream the server was off for runs as soon as it's back, and one the model couldn't do is tried again until the next is due. A dream never notifies: Kumo messages you only when something from the night is worth it. | 92, 93 |
| G61 | **A dream leaves a record you can take back.** Each dream ends with a record of what it planned, tidied, noticed and saved for you, every line pointing at what it changed. Every change is one entry in Kumo's work, marked with its dream and kept out of what Kumo handled today, whose undo puts the page, the wake-up or the block back as it was before the dream, while it hasn't changed since. The record is new until you've seen it. The journal a dream writes is your own diary in the first person, from the notes Kumo kept during the day and the day itself, with what you mentioned later put in the day it happened. | 92, 93, 94 |
| G62 | **One day, joined up.** Every turn, in the main chat or a thread, and every piece of Kumo's background work has today so far in mind: what was said in the other conversations since 04:00 where you are, each thread named, the newest first, with what Kumo did and what's still to come today. The server writes it from what it holds, with no model call, within a bounded size, and a turn leaves out its own conversation, which it has already. Kumo keeps one plan from it: what you say anywhere moves its blocks, guesses and wake-ups without being asked again, and a wake-up for something already planned is moved, never doubled, so Kumo checks in once. | 95, 96 |
| G63 | **Understanding you is quiet, and an answer is enough.** What Kumo would like you to explain is a question on one of its learning tracks, saying what it already understands, the missing piece and why it would help, with honest options to tap. A question has no due date and is never overdue, never waits on the Desk and never notifies; Kumo doesn't ask what it's already asking, or what you answered lately. You answer with taps, your own words or your voice, or say none fit or not sure, and Not now leaves it open. An answer becomes evidence on its track and Kumo files what it learned in the background, with no follow-up; a question answered elsewhere is settled, with where. | 97, 105 |
| G64 | **A share lands where it belongs.** What you share from the share sheet, a link, text, photos and files and a note, is on the server's disk before it answers, once per id the app chose: sharing again never makes a second. The server reads a link's page for its title and summary, where it can, and the app never contacts the site. Kumo puts the share in the open side thread it clearly belongs to, or else a new thread it names, where it becomes your message under the share's id; the main chat never holds it. That thread's own turn answers it, with what Kumo made of it and what it did, and the reply notifies like any other. | 98 |
| G66 | **Full access is yours to give, and shows while it lasts.** Kumo runs in Codex's sandbox, writing only in its workspace, until you turn on full access with a command of its own that says it's meant; nothing else turns it on. From the next turn or piece of work that starts, in the chat, in the background and in the night's dream alike, Kumo runs without the sandbox and is told so; turning it off puts the sandbox back from the next one. A turn already running keeps what it started with. Every app hears each change and the snapshot carries it while it's on, so the chat can show it, and Kumo's work notes each change. | 100 |
| G67 | **Where you've been is yours, taken once and kept until you forget it.** The phone uploads its points and visits in batches under ids it chose, and seeds the past from where photos were taken; a batch sent again answers as it did, a point or photo the box already has is skipped, and a visit sent again with its departure closes the one the box has. Photo locations are kept as seeded, never as live data. Everything stays on your box, forever, until you forget a day, a range or all of it, which takes what came from it too: the places it made, their questions, the heat and the trips. | 101, 104 |
| G68 | **Comings and goings are events, judged quietly.** Arriving at a place and leaving it wake Kumo as a mail does, once the moment settles, with what came close together seen at once and at most every 15 minutes. Jitter makes no flurry: leaving a place and coming back within 15 minutes is no event, nor is a stop under 10 minutes, a point, a significant change, a photo seed or a visit that arrives an hour late. Kumo mostly stays silent, keeping notes for the dream, and messages you only when something matters now. | 102 |
| G69 | **Your map, honestly lit, and named with you.** Visits within about 75 m gather into places, ranked by true hours; home is where you sleep, and stretches mostly 50 km or more from it are trips, with their countries and cities. Each day's hours are kept by geohash cell, home included, so any range is a cheap sum; a day away counts as 14 hours, and a cell glows on a saturating curve, full at 10 hours for a week, 40 for a month and 500 for a year. Each cell's glow sits at the time-weighted spot of the time in it, and each trip has the bounds of where you went, never the way there and back. A day's thread gives each stop and the moves between with minutes and metres; a brief stop at a station or between two stretches at a vehicle's pace is part of the move, and a move has a mode only when it's sure, walking or flying. Every place has a title, never "unnamed": its name, home, Apple's name or street, or where it is, such as "A spot in Lisbon". The phone's nearest point of interest is kept as a guess to confirm, never a name. A place Kumo can't name becomes a quiet place question with where, when and how long, and Kumo's guesses, the phone's first; your answer names it. The dream names a place only when what you wrote, your calendar or your mail makes it plain, never one you named, and asks when it's only likely. A place known only from photos is listed once it has an hour or photos on two days, and counts in the heat, the days and the trips all along. | 101, 103, 104, 110, 111 |
| G70 | **Your people, linked only when it's sure or you say so.** A People page is linked to a card in your iCloud Contacts on its own only on sure evidence: an email or a phone number in common with one card, or a full name only one card has. When two cards could fit, or there's only a first name to go on, Kumo asks in Understanding you which card it is, with at most three candidates described only by what Contacts knows, never your mail; your answer links the page, or Kumo stops suggesting those cards. Linking changes the page, never Contacts. People lists everyone by circle in the order you keep, and their last seen, time together and what's coming up come from evidence: events with them, journal days and day notes that mention them, the chat, their card's birthday and Kumo's wake-ups, never from tracking them. | 105, 106 |
| G71 | **Kumo's lines in Life are kept, and never made up.** The answer to a search, a range's line and its weeks' lines, a place's line, and the short Portrait, How to help you and tastes are written once on the quick model from what was found or what memory holds, kept with a hash of everything they were written from, and given again as they were until that changes, with no new call to the model. A line Kumo hasn't written, can't write now or doesn't finish within a few seconds is absent, never stood in for; what was found still comes, and the next ask finds a line that finished late. | 107, 108, 109 |
| G72 | **Going on is one list, beside time.** Things in motion and the pages on the projects and goals shelves are one list of threads in three groups, Matters, Projects and Goals, and a page that names a thing in motion (`motion:<id>`), or has its title, is one thread with it, never two. A thread's marks are its real changes, and it says Kumo is working on it only while a turn or background work that touched it with a tool is still running. | 109 |

## How Kumo decides to speak

There are no fixed times and no rules about when Kumo speaks: no morning line, no quiet hours, no
cap on sounds, no check-in timers. Kumo decides, from four building blocks, and these guarantees
are what the server holds it to.

- **It messages you** (G48, G15). A message is the only way Kumo speaks. Every message notifies;
  your phone's Focus decides the sound, and only an urgent message breaks through it.
- **It sets itself wake-ups** (G49, G50, G54, G62). Each is a concrete time Kumo worked out and
  keeps current, with a short title, what it will do and why; what comes round is one repeating
  wake-up. Setting one is quiet, and when one comes due Kumo looks first, at today so far too.
- **It wakes on what happens** (G35, G51, G54). A new mail, a change on your calendars and a move
  to another time zone each reach Kumo's judgement, never a fixed rule.
- **It acts and records** (G34, G36, G37, G43, G44, G53, G56). Cards, its own calendar blocks,
  memory and its Desk line, with every action in Kumo's work and an undo where there can be one.
  What it's learning about you is in the open, as tracks.

When Kumo's model can't act, nothing stands in for it (G52); at a usage limit it pauses, then
catches up once (G57).

Once a day, while you sleep, Kumo dreams (G60, G61): it looks back over the whole day and puts
everything in order, and leaves a record you can take back. During the day it only keeps notes for
the dream.

## Scenario by scenario

### 1 · [First connection](transcripts/01-first-connection.jsonl)

- The server answers an unauthenticated version check with the protocol versions it speaks, so the
  app can tell *unreachable*, *wrong version* and *token rejected* apart. (G12)
- A wrong token gets its own typed rejection, and repeated wrong tokens are slowed down.
- Once the token is accepted, the server reports its name, its version and the agent's name.
- The token is accepted only over HTTPS or loopback, never logged, never echoed. (G11) *App:*
  keychain, masked display.

### 2 · [Open Ari](transcripts/02-open-ari.jsonl)

- Catching up is incremental: the app sends its cursor and receives only what is new. A good cursor
  never forces a reload. (G4)
- Message ids are stable, and the app can always match its own messages, so merging never shows a
  message twice. (G2)
- Nothing in the protocol has to happen before the app shows its cached history.

### 3 · [Send](transcripts/03-send.jsonl)

- The app chooses the message's id before sending, so the message can be shown and saved on the
  phone first. (G2)
- The server confirms as soon as the message is on disk, before the agent is involved: the send path
  never waits on the model. (G1)
- Sending the same message again returns the same confirmation and changes nothing. (G2)

### 4 · [The agent stirs](transcripts/04-the-agent-stirs.jsonl)

- When a message starts a turn, the server announces the turn at once, with its id (so Stop works
  immediately), without waiting for the model.
- Live status has a coarse kind (thinking, working, writing…) for the agent's presence and a label
  in plain words; while a step runs, the label is that step's title. (G10)
- Each step the agent takes streams as it happens: `step.started` with a present-tense title,
  `step.updated` as more is known, `step.ended` with its outcome, duration and past-tense title.
  Its specifics (the search query, the command, the files) travel in typed fields. (G10, G14)
- Status and steps belong to a turn: they change as the work changes and end with the turn.
  Nothing about the turn arrives after its end. (G8)

### 5 · [The reply streams](transcripts/05-the-reply-streams.jsonl)

- Reply text arrives as appended pieces, each with its position in the message, and is never
  revised. (G7)
- The text is GitHub-flavoured Markdown, sent as written, so the app can format it as it arrives.
- The server forwards text promptly and leaves pacing to the app. *App:* a steady reading pace,
  even when the network delivers text in bursts.

### 6 · [You scroll up mid-reply](transcripts/06-you-scroll-up-mid-reply.jsonl)

- A reply's start and end are explicit events, so the app can show that the agent is still writing,
  and that it finished, without guessing from silence.

### 7 · [Stop](transcripts/07-stop.jsonl)

- Stop jumps every queue. (G9)
- The stopped message keeps everything it had streamed and is marked stopped, so every app,
  snapshot and history page agrees. (G7)
- Once the server has the Stop, no more text for that turn is sent.
- The server confirms the stop only after the agent has stopped. If the agent doesn't stop in time,
  the server forces it.
- A message sent while a turn is stopping waits, and starts the next turn. (G3)
- A Stop while a step runs ends the step too, as stopped. A step that didn't complete keeps its
  present-tense title. (G14)

### 8 · [Copy and share](transcripts/08-copy-and-share.jsonl)

- Message text is the Markdown source, complete and clean (no labels or timestamps mixed in) and
  available while it is still streaming.

### 9 · [Scrolling back](transcripts/09-scrolling-back.jsonl)

- History pages backwards from any message, in a stable order, and each page says whether there is
  more. A page boundary is a message, not a count, so pages don't shift as new messages arrive.
  (G3)
- Every message carries the time the server accepted or started it. *App:* a date at the start of
  each day.
- The whole conversation stays available.

### 10 · [Send while it's busy](transcripts/10-send-while-it-s-busy.jsonl)

- The app sends every message the same way; the server decides whether it joins the running turn
  or waits as Next.
- The app learns which: read into the running turn, waiting as Next, or starting a new turn.
- The agent reads new input at its next step, between model calls, so a reply it was already
  writing finishes first and the adjustment follows as a new reply.
- A message never overtakes one sent before it. (G3)
- Each message reaches the agent exactly once, even when joining the turn fails or its outcome is
  unknown. (G2)

### 11 · [Signal drops mid-reply](transcripts/11-signal-drops-mid-reply.jsonl)

- Reply text goes into the durable event log as it streams, so resuming replays exactly the words
  missed. (G4, G7)
- If the reply finished while you were away, the replay includes its end, so the rest appears at
  once.
- The stream carries a heartbeat, so a dead connection is noticed within seconds.
- Resuming is a normal path, never an error.

### 12 · [Send while offline](transcripts/12-send-while-offline.jsonl)

- Waiting messages are sent one at a time, in order, each confirmed before the next. (G3)
- Retrying is safe even after the app was closed and opened again: the message's id is the retry
  key. (G1, G2)

### 13 · [Ari is closed mid-reply](transcripts/13-ari-is-closed-mid-reply.jsonl)

- Turns outlive connections. (G6)
- On return, the app resumes from its cursor: the finished reply, or the reply so far and then
  live. (G4)

### 14 · [The server restarts, or is restored](transcripts/14-the-server-restarts-or-is-restored.jsonl)

- Restart: on startup the server ends any turn that was cut off. Its text is kept and marked
  interrupted, and apps learn it through the normal replay. A turn cut off before it wrote a reply
  leaves an empty reply marked interrupted. (G8)
- Restore: a cursor the server doesn't know triggers an explicit reset and a fresh snapshot, so the
  app shows exactly what the server has, and no copies. (G5)

### 15 · [Something fails](transcripts/15-something-fails.jsonl)

- A failed turn ends with a typed error: a stable code, a plain sentence ("The model service isn't
  responding right now") and the technical detail. (G10)
- Your message and any text already written are kept.
- A turn fails only when the engine says it did, here once its retries of the model's stream ran
  out; never for being quiet (see 85).
- Try again is a command keyed by the failed turn: it starts one new attempt and never sends your
  message twice.
- A turn that fails before writing a reply still leaves one: empty, carrying the error. The failure
  stays in the conversation, in a snapshot, in history and on every app, with its Try again. (G8)

### 16 · [Working through a task](transcripts/16-working-through-a-task.jsonl)

- Each step has a plain title written by the server and its specifics in typed fields: a command's
  line, folder, actions, exit code and output; a file change's files and line counts; a tool's
  capability, operation and arguments; a wait's length. (G10, G14)
- A command that runs is completed whatever its exit code: a search that finds nothing exits 1 and
  is still completed. Failed means a step couldn't run, or a tool reported an error. (G14)
- A plan is a step that stays open while the agent works through it. Each update carries every
  item's state, and the plan ends with the turn. (G14)

### 17 · [Reporting what you noticed](transcripts/17-reporting-a-gap.jsonl)

- A report is a `tool` step titled by what it does ("Reporting it to Ito", then "Reported it to
  Ito"), and its `url` links the issue it opened or the comment it added. (G10, G14)
- Nothing is filed before you agree: the report waits inside the turn as an approval whose
  `preview` is the draft and whose `attachments` are the screenshots it would make public. (G28)
- A follow-up adds to the issue it belongs to rather than opening another.

### 18 · [A reply while you're away](transcripts/18-a-reply-while-you-re-away.jsonl)

- With the conversation off screen, a finished reply arrives as a notification: its first line with
  Markdown stripped, and the reply's id so a tap opens Ari there. A failed turn arrives as "Couldn't
  finish: " and the error's message. (G15)
- The notification's text travels encrypted with the device's own key. (G18)
- The failure comes as loud as the reply did: nothing is held back or made quieter on the server.
  (G15)

### 19 · [Ari asks before acting](transcripts/19-ari-asks-before-acting.jsonl)

- An ask is part of the conversation, with its position: a question, its options and whether a typed
  answer fits. Asking ends the turn. (G16)
- Tapping an option sends its label as an ordinary message naming the ask; `message.accepted` comes
  first, then `ask.ended`, and the message starts the next turn. (G16) *App:* the settled line,
  worded from the question.

### 20 · [An approval](transcripts/20-an-approval.jsonl)

- An approval shows a `preview` of exactly what would happen, and marks the one option that acts.
  Nothing happens until you agree. (G16)

### 21 · [An ask while you're away](transcripts/21-an-ask-while-you-re-away.jsonl)

- An ask made while you're away is a notification carrying its options and whether a typed answer
  fits, so you can answer from the notification. That answer is an ordinary send. (G15, G16, G18)
- The reply that follows notifies too. (G15)

### 22 · [Waiting](transcripts/22-waiting.jsonl)

- An ask waits through the app closing and the server restarting. Cancelling it, which is what Stop
  does while an ask waits, ends it as `cancelled`, and it stays in the conversation. (G16)

### 23 · [Your own way, then Stop](transcripts/23-your-own-way-then-stop.jsonl)

- A message that doesn't name the ask still answers it: the server marks it `answers`. (G16)
- If the agent asks something new before you answer, the earlier ask ends as `cancelled`; at most
  one ask waits. (G16)

### 26 · [Turning on notifications](transcripts/26-turning-on-notifications.jsonl)

- The app registers the device with its push token, its APNs environment and a notification key it
  made, and from then on every reply reaches it. (G15, G18) *App:* when to offer notifications, and
  whether to show a banner for a reply in the conversation already on screen.

### 27 · [Send a photo](transcripts/27-send-a-photo.jsonl)

- The app uploads a photo under an id it made, then sends a message naming it. The message carries
  the photo's name, media type, size and dimensions; the agent sees the image itself. (G19)

### 28 · [Send a file](transcripts/28-send-a-file.jsonl)

- A file lands in the agent's workspace under `uploads/`, with its own name, and the agent reads it
  there like any file. The server keeps its own copy. (G19)

### 29 · [An upload that fails](transcripts/29-an-upload-that-fails.jsonl)

- A file over 20 MB (20 × 1024 × 1024 bytes) is refused as `too_large` before it is stored.
- Uploading again under the same id, after an answer was lost, returns the same attachment and
  stores nothing new. (G2, G19)
- A message may carry only attachments, with empty text. (G19)
- An upload no message names is deleted after a day. A message naming it later is refused as
  `attachment_missing`, and accepted once the app uploads it again under the same id. (G19)

### 30 · [Another device sees an attachment](transcripts/30-another-device-sees-an-attachment.jsonl)

- Attachments arrive with their messages, in snapshots and history, on every device, and their
  bytes are one request away. (G13, G19)

### 31 · [Pair with a QR code](transcripts/31-pair-with-a-qr-code.jsonl)

- `ito pair` shows a QR code with the address and a code that works once, for five minutes. The app
  exchanges it for a token of its own, and connects with it. (G11, G20)
- A used, wrong or expired code is refused as `pairing_code_rejected`. (G20)

### 32 · [Set up a capability](transcripts/32-set-up-a-capability.jsonl)

- The list shows every capability installed with the server, on or not, with its setup sheet's
  fields. A secret field shows only whether one is set. (G21)
- Switching on a capability whose setup isn't complete leaves it in `setup`. Connecting gives a code
  to approve at the provider; once you approve it, the server saves the token it receives and turns
  the capability on, and the list shows the field set. (G21)
- `GET /v0/server` names the capabilities that are on, with their versions.

### 33 · [A capability needs you](transcripts/33-a-capability-needs-you.jsonl)

- A capability that can't work with its setup shows as `needs_you`, with the reason in its own
  words. Saving a new setup restarts it. (G21)
- Values its fields don't allow are refused as `invalid_request`, and an id the server doesn't know
  as `not_found`.

### 34 · [Ari uses what it remembers](transcripts/34-ari-uses-what-it-remembers.jsonl)

- Pages Ari recalls or reads show as one `memory` step with `action: used`, naming each page by
  address and title, in title order. (G14, G22)
- A page and what's in Ari's mind are fetched from memory, as Markdown without front matter.

### 35 · [Ari updates what it knows](transcripts/35-ari-updates-what-it-knows.jsonl)

- Each page Ari writes shows as a `memory` step with `action: updated` and a `change` id; tapping
  it fetches the page before and after. What happened in your day goes in a note for tonight's
  journal, which the dream writes; the note shows nothing on the wire. (G14, G22)

### 36 · [Forget that](transcripts/36-forget-that.jsonl)

- Forgetting is an ordinary update: the page is rewritten without what you asked Ari to forget.
  (G22)
- The Library lists what Ari changed lately, newest first, one row per change with Ari's note on
  it, and how much is on each shelf.

### 37 · [Choose the model](transcripts/37-choose-the-model.jsonl)

- The list shows every model the engine offers, with its efforts in the engine's own words, whether
  it can see photos, and the current choice: the engine's default until you choose.
- A model or effort the engine doesn't offer is refused as `invalid_request`, with the efforts it
  does have. (G10)
- The choice applies from the next message, and `GET /v0/server` names it.

### 38 · [A walk with Ari](transcripts/38-a-walk-with-ari.jsonl)

- A call has an id the app chose; starting and ending it are events with a place in the
  conversation, so the call shows as a block with its length. (G23)
- On the call's stream, the server says when it's hearing you, captions your words live, and posts
  the finished turn as a spoken message with its recording. The agent gets the words, never the
  recording. (G23, G25)
- Ari's note and reply are spoken a sentence at a time up to the `---` line: each `saying` with an
  id, then its audio, then `said`, which the phone answers with `played` once the audio has played.
  When the last line is played, the call goes back to listening. (G26)

### 40 · [Delete a call's audio](transcripts/40-delete-a-call-s-audio.jsonl)

- Deleting a call's audio removes the recordings, keeps the words, and is an event every app
  receives. (G23)

### 41 · [Another device sees the call](transcripts/41-another-device-sees-the-call.jsonl)

- A snapshot or history page carries every call after the message before its first one, so a call
  that opens the window comes with it, before the spoken message it opened. (G13, G23)

### 42 · [Choose Ari's voice](transcripts/42-choose-ari-s-voice.jsonl)

- The server lists Ari's voices and the one chosen, says a preview as a 24 kHz, mono, 16-bit WAV
  in the voice asked for, and keeps one choice for the whole server, which a preview naming no
  voice speaks in. A voice it doesn't have is an `invalid_request`. (G10)

### 43 · [Before the voice is ready](transcripts/43-before-the-voice-is-ready.jsonl)

- While the voice is loading, the voice list says so with the reason, and a preview is
  `unavailable` with `Retry-After`. `voice.status` says when it's ready. (G10, G24)

### 44 · [When the server can't talk](transcripts/44-when-the-server-can-t-talk.jsonl)

- When the voice fails, `voice.status` carries the reason, the voice list repeats it, and a
  preview is `unavailable` with it, without `Retry-After`. (G10, G24)

### 45 · [Talking over Ari](transcripts/45-talking-over-ari.jsonl)

- Speaking while Ari's voice plays stops it at once with `stop_playback`; the phone answers each
  dropped sentence with `played`, and your words become the next turn. (G25, G26)

### 46 · [A blip in the signal](transcripts/46-a-blip-in-the-signal.jsonl)

- A stream that drops and reconnects within 20 seconds carries on: the server sends the call's
  state first, and the speech made while it was gone is dropped. (G27)

### 47 · [The connection drops](transcripts/47-the-connection-drops.jsonl)

- Past 20 seconds without the stream, the call ends with `end_reason` "The connection dropped.",
  which the phone sees when it's back. (G27)

### 48 · [Mute](transcripts/48-mute.jsonl)

- While muted, the server hears nothing; after unmuting, the next words are an ordinary turn.
  (G25)

### 49 · [The voice fails mid-call](transcripts/49-the-voice-fails-mid-call.jsonl)

- A voice failure mid-call sends `problem`, closes the stream and ends the call with the reason,
  alongside `voice.status`; the ended call refuses a new stream. (G10, G24, G27)

### 50 · [Ari says what it's doing](transcripts/50-ari-says-what-it-s-doing.jsonl)

- While Ari works, the server stays quiet until about 9 seconds have passed, then speaks the
  status once. (G26)

### 51 · [Asked on a call](transcripts/51-asked-on-a-call.jsonl)

- An ask during a call is spoken: an approval's preview in a line, the question, then its choices;
  the next spoken turn answers it. (G25, G26)

### 53 · [An app asks first](transcripts/53-an-app-asks-first.jsonl)

- An app's approval is an `approval` ask inside the running turn, with `turn.status` `waiting`;
  Allow answers it, the message is read into the same turn, and the turn carries on. (G28)

### 54 · [An approval answered in words](transcripts/54-an-approval-answered-in-words.jsonl)

- Any message while an app's approval waits answers it; words other than Allow decline it and
  reach the agent in the same turn. (G28)

### 55 · [Stopped while an app waits](transcripts/55-stopped-while-an-app-waits.jsonl)

- Stopping the turn cancels a waiting app approval before `turn.ended`. (G9, G28)

### 56 · [Relearn my voice](transcripts/56-relearn-my-voice.jsonl)

- The voice list says whether the server has learnt your voice; forgetting it starts learning
  again. (G25)

### 57 · [What Ari learnt lately](transcripts/57-what-ari-learnt-lately.jsonl)

- Every page and journal day Ari writes carries a gist, a line on what it is now, and every change
  a note on what it did; both are fetched from memory, never carried in the log. (G22)
- A page's links come with each linked page's title and other names; links to pages that don't
  exist are left out.

### 58 · [Side threads](transcripts/58-side-threads.jsonl)

- Kumo branches with `start_thread` while answering: `thread.started`, then `message.moved` for the
  message that began it (same id, same position, now with its `thread`), then `thread.changed` with
  its reply count and picture. The message waits there as Next, and the main chat's turn ends
  quietly, with no reply. (G29)
- The thread's own turn starts at once, its events carrying the thread. A message in the main chat
  meanwhile starts a main-chat turn of its own: the two run at the same time, and neither steers the
  other. (G29)
- When the thread's reply ends, `thread.changed` brings its news, and the notification names the
  thread so a tap opens it there. Kumo's `update_thread` marks it done with a result; opening it
  says it's seen. (G29, G15)
- Threads lists open threads first, then done ones newest first.

### 59 · [Blocks in a reply](transcripts/59-blocks-in-a-reply.jsonl)

- A reply's `ari:` blocks travel in its Markdown text; the app draws them, and shows a block it
  doesn't know as its fenced text. A list stays Markdown.
- Tapping one of a reply's choices sends its label as an ordinary message.

### 60 · [Pictures Ari found](transcripts/60-pictures-ari-found.jsonl)

- Ari keeps a picture from the web on the server before showing it, and the block names it as an
  attachment, with its source and credit. (G31)

### 65 · [The Desk](transcripts/65-the-desk.jsonl)

- The Desk comes whole: in the snapshot, from `GET /v0/desk`, and in every `desk.changed`. (G33)
- Answering a card shows it `working` until the box has acted, then removes it or puts its result
  in its place, and what Kumo did counts in `handled`. (G34)
- What Kumo's work on your answer has to tell you comes at once, as a `post` in the conversation.
  (G48)

### 66 · [A mail arrives](transcripts/66-a-mail-arrives.jsonl)

- A new mail goes through the attention pass and sets `last_mail_at`; work runs in a work thread,
  which may change the calendar, put a draft on the Desk and tell you. (G35, G36)
- What it tells you is one `post`, in Kumo's own words, as soon as it's written. (G48)

### 67 · [An invite](transcripts/67-an-invite.jsonl)

- An invite is held on Kumo's calendar, shown with its clash check, and answered through iCloud
  when you tap. (G34, G37)

### 69 · [Getting started](transcripts/69-getting-started.jsonl)

- On a fresh box the snapshot carries `onboarding`. Connecting a mail source starts the catch-up,
  and `onboarding.changed` carries its progress, then what it found. (G39)
- Kumo's question arrives as a post; your answer is an ordinary message. A belief you confirm
  shows its `answer`, and finishing ends getting started for every app. (G39)

### 70 · [Getting started again](transcripts/70-getting-started-again.jsonl)

- Once getting started is done, `POST /v0/onboarding/replay` opens it again without wiping anything.
  With every account already read, no catch-up runs: Kumo asks again as a post and names what it
  believes from memory, and the proposal shows what's in motion now. (G39)

### 71 · [Problems, until they're fixed](transcripts/71-problems-until-fixed.jsonl)

- A capability switched on without its setup is a problem, and one whose service rejects it is
  another, each with its fix; `problems.changed` carries the whole list, and `GET /v0/problems`
  reads it. Fixing it clears it, with an empty list. (G40)

### 73 · [That was wrong](transcripts/73-that-was-wrong.jsonl)

- `GET /v0/work` has today's work: what Kumo handled and what it cleared. (G43)
- "That was wrong" from Kumo's work undoes the call and answers with the entry, `corrected_at` set;
  once Kumo has kept what to do differently on the track it belongs to, Done says so. (G43)

### 74 · [The day made visible](transcripts/74-the-day-made-visible.jsonl)

- Kumo's plan for the day lands on its own calendar a block at a time, each showing in Coming up as
  it lands, and its guess carries `guess` with why. (G44, G33)
- Answering the guess writes it to Kumo's calendar as yours: the item comes back without `guess`,
  and `desk.changed` follows. (G44)

### 78 · [A wake-up](transcripts/78-a-wake-up.jsonl)

- Kumo sets a wake-up with a concrete time, the end of the event it's for, and a short title for its
  plans. It joins `plans` on the Desk, and nothing notifies. `GET /v0/wakeups` lists the same.
  (G49, G33)
- When it comes due, Kumo looks and messages you, Done says so, and the one-off leaves the Desk.
  (G50)

### 79 · [Kumo's plans are yours](transcripts/79-kumos-plans-are-yours.jsonl)

- A wake-up says who made it (`you` asked, or `kumo`), where it came from (`chat`, `mail` with the
  Message-ID), and how it repeats. (G49)
- `PATCH /v0/wakeups/{wake_up}` moves one; for a repeating one, only its next time. `DELETE`
  cancels one. The Desk follows each. (G49, G33)

### 80 · [Your day changes](transcripts/80-your-day-changes.jsonl)

- An event moving on your calendar shows in Coming up, and wakes Kumo with what changed and the
  wake-ups it came from. Kumo moves its wake-up to the new end and messages you. (G51, G50)

### 81 · [When Kumo can't work](transcripts/81-when-kumo-cant-work.jsonl)

- A wake-up Kumo's model couldn't act on waits 15 minutes; nothing is sent in its place. (G52)
- After ten minutes the trouble is a problem, `kumo:work`, and it clears once Kumo's work goes
  through again. (G40, G52)

### 82 · [Learning an area](transcripts/82-learning-an-area.jsonl)

- Kumo opens a track and moves it by judgement, with why as evidence; `GET /v0/work` has every
  track with its stage, counts and evidence. (G53)
- A call Kumo records in a track says so in Done (`track`). "That was wrong" on it steps the track
  back, whatever its stage, with the correction and the call as evidence. (G53, G43)

### 83 · [Travelling](transcripts/83-travelling.jsonl)

- `PUT /v0/devices/{device}/whereabouts` takes the phone's time zone and rough place; the box
  rounds the place and keeps only the latest, which `GET /v0/server` shows with when. (G54)
- A new time zone moves each repeating wake-up to its time there at once, and wakes Kumo to look at
  the rest. (G54)
- The Desk's `ambient` is the weather where the phone is, and follows it. (G55)

### 84 · [Kumo's line and mood](transcripts/84-kumos-line-and-mood.jsonl)

- Kumo sets its line and mood together, and changes them when the moment does; the Desk carries
  them as `line`, and nothing notifies. (G56, G33)

### 85 · [A long quiet stretch](transcripts/85-a-long-quiet-stretch.jsonl)

- Kumo can work for minutes with nothing to show, such as while the model writes a long document in
  one tool call, which Codex streams without a word. The turn keeps running; no timer fails it. (G6)
- Its status stays on what it was last doing, and says "Reconnecting to the model" while the engine
  retries a dropped stream. *App:* how long it has been working, with Stop, from the turn's start
  (`turn.started`, or `started_at` in a snapshot). (G10)
- The reply it was writing when the stream dropped ends `discarded`, since the model writes it again
  from the start: snapshots and history leave it out, and apps hide it. (G7)
- Stop ends it whenever you choose, at once even when the engine no longer answers: the server
  restarts the engine and ends the turn without waiting for it.

### 86 · [When Kumo's paused](transcripts/86-when-kumos-paused.jsonl)

- A usage limit pauses Kumo's background work until the provider's reset time, shown at once as the
  problem `kumo:paused` with when it ends; when the provider doesn't say, Kumo looks again in an hour.
  (G57, G40)
- A wake-up that comes due meanwhile waits, without retries, and so does other work, such as a mail
  arriving. (G57)
- At the reset, Kumo catches up once: each missed wake-up and kind of work once, then one message
  saying what it missed and what it did; the wake-ups show in Done, quietly. A turn in the chat that
  goes through ends the pause early. (G57)

### 87 · [Chapters and what Kumo learnt](transcripts/87-chapters-and-what-kumo-learnt.jsonl)

- Kumo writes a chapter as a page on `memory:chapters/…` with the day it began and the day it
  ended; the server stamps the day Kumo noticed it, and counts the journal days and photos it
  draws on. (G58)
- A change that teaches Kumo something about you carries a line to you; tidying a page carries
  none, so the Library's *What Kumo learnt lately* shows only real learnings, newest first. (G58)
- Chapters are the Library's own row: the shelves leave them out. *App:* Now, then Chapters, then
  what Kumo learnt, then the shelves; a chapter opens as its story, what changed, its links and
  where it came from.

### 88 · [Reply in a thread](transcripts/88-reply-in-a-thread.jsonl)

- Replying to a message in the main chat starts a thread under it (`anchor`), at that message's
  position, and the first reply goes in; Kumo names it after its first answer. A snapshot carries
  every open thread and every thread whose line sits among its messages, while the main chat's
  messages leave out the thread's. (G29)
- `GET /v0/threads/{thread}` opens it with the message it hangs from. In a thread, replying to a
  message quotes a line of it (`quotes`). (G29)
- Moving a message keeps its id and position; the threads it left and joined change their counts.
  Renaming and marking done are yours too (`done.by: you`), and any message in a done thread opens
  it again. (G29)

### 89 · [Kumo comes back to a thread](transcripts/89-kumo-comes-back-to-a-thread.jsonl)

- New thread from Threads: the message starts a thread of yours at the end of the main chat, and
  Kumo names it after its first answer. (G29)
- Kumo's background work posts in the thread: its line moves to the end of the main chat
  (`position`) with the post as its `news`, and the notification carries the thread and its name.
  Seeing it clears the news on every app. (G29, G15)
- Searching Threads matches a thread's name, result or any message in it.

### 90 · [A reply that shows](transcripts/90-a-reply-that-shows.jsonl)

- Where an answer has shape, Ari writes it as blocks: a table that fits a phone with its verdict on
  each row as a chip, its picks in order each with a picture, a price and a line, the number that
  matters, and choices to tap. Every picture is one it kept on the server. (G31)
- A name linked to a page in memory, `[Maya](memory:people/maya-lind)`, opens a small card about her.

### 91 · [A page Kumo made](transcripts/91-a-page-kumo-made.jsonl)

- Ari makes a page with `make_made_page`, whole, and every app hears `made.created`; the reply shows
  it as an `ari:made` card. (G59)
- Opening it fetches its content, your ticks and what changed from `GET /v0/made/{made}`. (G59)
- Ari changes it from the version it read, with a note, and every app hears `made.changed`; no
  message comes with it. (G59)
- A tick carries when you ticked, and every app hears the whole state in `made.state`. (G59)
- The Made shelf comes from `GET /v0/made`, most recently changed first. (G59)

### 92 · [A night's dream](transcripts/92-a-nights-dream.jsonl)

- At the dream time Kumo dreams by itself: what it changes shows as it changes (a wake-up moved or set
  is in the plans at once), each step it starts comes as `dream.progress` (reading back over the day,
  writing Thursday's journal, moving a wake-up), and `dream.finished` carries the record when it's
  done. Nothing notifies. (G60, G33)
- Each line is in one group, `planned`, `tidied`, `noticed` or `saved`, and points at what it's
  about; a line for a change has its entry in Kumo's work (`done`) and `undo`. A change Kumo didn't
  mention gets a plain line of its own, so nothing a dream changed goes unsaid. (G61)
- `GET /v0/dream` gives the dream time, the next one, and the latest record; it's new until
  `POST /v0/dreams/{dream}/seen`. *App:* a moon on the Desk until it's seen, then the sun. (G61)
- Undoing a line's entry takes back that change, here the wake-up, and the record shows it
  `undone`. The dream's entries in Done carry the dream and don't count in `handled`. (G61)

### 93 · [Dream now](transcripts/93-dream-now.jsonl)

- `POST /v0/dream` answers at once with the dream under way (`dreaming`), and `dream.finished`
  follows. Asking again while one runs starts nothing. (G60)
- Dream now is an extra: `next_at` still says tonight's dream, which runs at 04:00 as ever and looks
  back only over what came since Dream now. (G60)
- `PUT /v0/dream/time` moves the dream time, on your local clock. (G60, G61)

### 94 · [Your day in your words](transcripts/94-your-day-in-your-words.jsonl)

- During the day Kumo keeps notes for the dream (`note_day`), with the day each is about; nothing
  shows on the wire. (G61)
- At night the dream writes each day's journal whole, as your own diary in the first person, and
  rewrites an earlier day with what you mentioned later. The record points at both days; their
  words come from memory, never from the log. (G61, G22)

### 95 · [One plan across threads](transcripts/95-one-plan-across-threads.jsonl)

- You tell Kumo four things in three conversations: a change of place in the main chat, a demo in
  one thread, a finished handover in another, and a task still due back in the main chat. Each
  turn has the others in mind, by thread, and what Kumo did since. (G62)
- Kumo keeps one plan without being asked each time: its blocks for the slides and the review, a
  guess at the evening marked as one, and one wake-up it moves and renames rather than doubles,
  so `GET /v0/wakeups` lists one plan with its title. A wake-up that comes due too early looks at
  today so far and moves itself, quietly. (G62, G49, G50)

### 96 · [Today so far](transcripts/96-today-so-far.jsonl)

- Background work has all of today in mind: each conversation named, the newest first, what Kumo
  did from Done, and what's still to come today. (G62)
- Kumo's check-in in a thread is in the main chat's mind next, with the wake-up that sent it, while
  the main chat's own messages are left out of it. (G62)

### 97 · [Understanding you](transcripts/97-understanding-you.jsonl)

- Kumo asks with `add_question` on a track: what it understands, the missing piece, why it would
  help and a few options. Every app hears `question.changed`; no card reaches the Desk and nothing
  notifies. (G63)
- `GET /v0/understanding` has every track, the open questions and what you answered lately. (G63)
- Not now leaves a question open, with `later_at`, and moves it after the rest. (G63)
- An answer of taps and your words is `answered` at once, evidence on its track in `GET /v0/work`;
  Kumo files what it learned in the background, and the question gains `filed`, with nothing more
  asked. (G63)
- Kumo settles a question it learned the answer to elsewhere, with a note on where, and asking the
  same thing again adds nothing. (G63)

### 98 · [Sharing with Kumo](transcripts/98-sharing-with-kumo.jsonl)

- `POST /v0/shares` answers as soon as the share is on disk, `sorting`. (G64)
- The server reads the link's page for its title, summary and site name, and Kumo puts the share in
  the open thread about the role: it arrives there as your message under the share's id, with the
  note as its text and the link in `share`, and that thread's turn answers it. (G64)
- A screenshot that belongs to no open thread starts a thread Kumo names (`thread.started`, by
  `kumo`), where it's your message with its attachment, and is answered there. (G64)
- Each reply notifies, naming its thread. (G64, G15)
- Sharing again under the same id answers `200` with the share `placed` and its thread, and changes
  nothing. (G64)

### 100 · [Full access](transcripts/100-full-access.jsonl)

- Settings reads how Kumo runs from `GET /v0/access`: `sandboxed` until you change it. (G66)
- You turn on full access with Face ID, and the app sends `POST /v0/access/full` with `confirm: true`;
  without it the server refuses. Every app hears `access.changed` with when it began, and the chat
  shows its marker for as long as it lasts. (G66)
- Kumo's work notes the change, so the Desk's handled count moves. (G66)
- From its next turn Kumo runs without the sandbox, says what it's about to do, and installs what the
  browser needs in Ito's own checkout. (G66)
- `DELETE /v0/access/full` puts the sandbox back from the next turn, and Kumo's work notes that too.
  (G66)

### 101 · [A day of places](transcripts/101-a-day-of-places.jsonl)

- The phone uploads what it collected with `POST /v0/location/batches`: live points and visits, under
  a batch id it chose. The answer is lost, and the same batch sent again answers as it did, with
  `repeated`; nothing is taken twice. (G67)
- `GET /v0/places` ranks the places by true hours, each with its `title`. Home is the place slept at
  both nights; the office has Apple's name and no name of yours yet, so that's its title. (G69)
- `GET /v0/location/days/{day}` threads the day: the night at home from the day before, the walk to
  work with its minutes and metres along the points, work, the walk back, and home, `here`. (G69)
- `GET /v0/location/days/{day}/trail` is the same day as a simplified line for the map. (G69)
- `GET /v0/location` says what's kept, from when to when, and which place is home, for Settings. (G67)

### 102 · [Arriving somewhere](transcripts/102-arriving-somewhere.jsonl)

- The phone uploads leaving the office and arriving at dinner. Both are fresh, so once the moment
  settles Kumo looks at them together, keeps a note for tonight with `note_day` and says nothing: no
  message, no notification. (G68)
- iOS ends the visit and starts it again three minutes later. Coming back so soon is no event, so
  Kumo isn't woken, and the day's thread shows dinner as one stay, still going. (G68)

### 103 · [Naming a place](transcripts/103-naming-a-place.jsonl)

- Leaving a spot Kumo can't name wakes it, and it asks about it with `add_question` and the place: a
  `question.changed` with `kind: place` and `place`, the spot, its title, the stay and the time
  there in all, on its Your places track, with its guesses as options. No Desk card, no
  notification. (G69, G63)
- `GET /v0/understanding` has it with the track. *App:* Kumo on the map, at the spot, asking. (G69)
- You tap a guess: the question is answered, Kumo files it, and `GET /v0/places/{place}` shows the
  place with your name, `named_by: you` and a kind from it, with every visit. (G69)

### 104 · [Heat and trips](transcripts/104-heat-and-trips.jsonl)

- Two nights at home and a day at the office upload, then `POST /v0/location/photos` seeds four days
  in Lisbon from photo locations; sent again under another batch, none is taken twice. (G67)
- `GET /v0/location/trips` has the trip, with its country and cities, how far from home, the
  `bounds` of Lisbon and Sintra to fit its map to, without the way from home, and `from_photos`; its
  id is its first day, for a journal map. (G69)
- `GET /v0/location/heat` sums the year in coarse cells, each day away counted as 14 hours, so
  Lisbon glows by the trip's length, full at 500 hours; the week, in fine cells, has home full at
  10. Each cell's `latitude` and `longitude` are where its time went, such as the flat itself,
  rather than the cell's centre. (G69)
- `POST /v0/location/forget` takes March: the photos, the places they made and the trip. (G67)

### 110 · [A place from the phone's guess](transcripts/110-a-place-from-the-phones-guess.jsonl)

- A long lunch uploads at a spot Apple gives only a town for: `GET /v0/places` titles it "A spot in
  Edinburgh", never unnamed. (G69)
- `PUT /v0/places/{place}/guess` keeps the nearest point of interest the phone found as the place's
  `guess`, never its name. (G69)
- Leaving it wakes Kumo, which asks about it; the question's `place` has the title and the guess,
  and the guess comes first among the options. (G69, G63)
- You tap the guess: `GET /v0/places/{place}` has it as the name, `named_by: you`, a kind from it
  and no guess. (G69)

### 111 · [The way between](transcripts/111-the-way-between.jsonl)

- A day uploads with a walk to a station, eight minutes there changing trains and a ride on. Seen a
  day late, it wakes no one. (G67, G68)
- `GET /v0/location/days/{day}` has one move from home to the studio `via` Kestrel Road, with its
  minutes and its metres along the points, and no `mode`, as the box can't be sure how you went; the
  way home, with no points between, has the straight line and no mode either. (G69)

### 105 · [Linking your people](transcripts/105-linking-your-people.jsonl)

- Kumo links its People pages to their cards: Leo's page has the email his card has and only one card
  is Clara Voss, so both are linked on their own, and nothing in Contacts changes. (G70)
- Two cards could be Omar, so a `contact` question waits quietly in Understanding you on the Your
  people track, its options the candidates' uids, each candidate with its Contacts photo and a hint
  from the card alone. No card fits Tilly, so nothing is asked about her. (G70, G63)
- You tap Omar Haddad: the question is answered at once, his page is linked, and `filed` says so,
  with no model and no follow-up. The answer is evidence on the track, naming the card. (G70, G63)

### 106 · [Your people](transcripts/106-your-people.jsonl)

- `GET /v0/people` has every circle in your order, Others last, each person with their Contacts
  photo, when you last saw them (Mira at yesterday's dinner, from the calendar; Omar on Friday, from
  the journal) and what's coming up, soonest first: tonight's run with Leo, then birthdays. (G70)
- `GET /v0/people/omar` brings his card's phones, emails and address for the one-tap actions, what
  Kumo knows from his page, moments together from the journal, newest first, the places you share
  and time together over the last 90 days. (G70)
- `PUT /v0/people/circles` moves Family above Friends and adds Five-a-side; the circles come back in
  the new order with how many people each holds. (G70)

### 107 · [Searching your life](transcripts/107-searching-your-life.jsonl)

- `GET /v0/life/search` for “dinner with Omar” answers first, in Kumo's words, from what memory's
  search found: Orrin's, last Friday, and what you wrote. (G71)
- Then the groups: the two journal days that say it, with their lines, Friday with its thread from
  the photos you took at dinner; Orrin's, where Friday happened; and Omar, with when you last saw
  him. Nothing going on, no made page and no message says it. (G71)
- The same search again gives the same answer, kept, with no new call to the model. (G71)
- You name Orrin's, and `GET /v0/places/{place}` has Friday's visit, Omar as who you went with,
  because Friday's journal names him beside Orrin's, that line as the place's moment, and Kumo's
  line, written from them. (G71)

### 108 · [Your week and month](transcripts/108-your-week-and-month.jsonl)

- `GET /v0/life/days` for the week has today, with the note Kumo kept this morning, and Monday with
  its journal line, newest first and nothing after today; the Northwind autumn as a span; and
  Kumo's line for the week. (G71)
- November has every day so far, its weeks from Monday to Sunday cut to the month, newest first,
  with Kumo's lines for the two weeks its days say something about and none made up for the rest,
  and the month's line. (G71)

### 109 · [Going on, and what Kumo knows](transcripts/109-going-on-and-what-kumo-knows.jsonl)

- `GET /v0/life/going-on` has Northwind under Matters; the spare room once, under Projects, with
  its project page (which names `motion:spare-room`), its steps and the next thing; and Spring 10k,
  a goal page alone. Each thread's marks are its changes; Kumo is working on none of them. (G72)
- `GET /v0/life/about-you` has the Portrait and How to help you, short, and your tastes from the
  topic pages, each naming the page it comes from, then what Kumo learnt lately and Getting to know
  you. (G71)

## Not in this version

Editing or deleting messages, threads inside threads, and reactions.
