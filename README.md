# serial_audio

Turns serialized fiction into multi-voice audio performances: a character bible that grows chapter by
chapter, designed voices per character, a screenplay per chapter, and a Fish Audio Drama 3 or Breeze
TTS 2 render.

## Layout

```
library/<slug>/serial.yaml               title, source, narration, casting policy
library/<slug>/bible/characters.yaml     id -> character (aliases, facts by chapter, voice brief, casting bio, voice id)
library/<slug>/bible/pronunciations.yaml term -> respelling
library/<slug>/bible/looks.yaml          character id -> the visual details the text gave, by chapter, each with its passage
library/<slug>/bible/settings.yaml       id -> setting (name, aliases, description, chapters with a scene there, look)
library/_styles.yaml                     the image styles of the whole library: name -> the text that goes in front of a description
library/<slug>/images/                   the bible's images: the descriptions, and under each style's name one record per character or setting with its candidates
library/<slug>/images/_styles.yaml       the serial's own texts of the library's styles, each in place of the library's text
library/<slug>/voices/                   designed voices: brief, clip (wav), encoded Drama 3 voice
library/<slug>/chapters/0001/text.md     cleaned chapter text
library/<slug>/chapters/0001/chapter.yaml status, characters present, pass provenance
library/<slug>/chapters/0001/character_pass.json  raw pass output, for audit
library/<slug>/chapters/0001/look_pass.json       the look pass's answer. A chapter that has it was read for looks
library/<slug>/chapters/0001/author_notes.md      the author's notes around a web chapter (never narrated)
library/<slug>/chapters/0001/breeze_takes.json    the Breeze take of each script line: key, file, voice, seed
library/<slug>/chapters/0001/take_check.json      one entry per take: its evidence and its verdict
library/<slug>/source_index.yaml         web serials: the chapter index as last seen on the site
prompts/                                  system prompts, one per pass
schemas/                                  JSON schemas the passes must return
```

## Commands

```powershell
python -m serial_audio.cli add-epub <file.epub> --slug <slug>
python -m serial_audio.cli add-royalroad <fiction url> --slug <slug> [--chapters 1|1-5|all|none]
python -m serial_audio.cli fetch <slug> [new|1|1-5|all] [--limit N]   # refresh the index, pull chapters
python -m serial_audio.cli fetch <slug> <n> --html <saved page>       # import a chapter from a page saved in the browser, also one the index doesn't have
python -m serial_audio.cli chapters <slug>
python -m serial_audio.cli character-pass <slug> <1|1-5|all> [--backend auto|subscription|api] [--model opus|sonnet|haiku] [--on-limit api|wait|fail]
python -m serial_audio.cli bible <slug> [-v]
python -m serial_audio.cli reset-bible <slug>            # throw the bible away to re-run the pass
python -m serial_audio.cli cast <slug> [--characters a,b] [--candidates 3] [--dry-run] [--engine qwen|breeze] [--asr qwen3|parakeet]
python -m serial_audio.cli bios <slug> [--characters a,b] [--redo]   # casting bios: who each voiced character is, without the plot
python -m serial_audio.cli voices <slug> [-v]            # cast voices and their candidates
python -m serial_audio.cli pick-voice <slug> <id> [--seed N [--round <replaced_at> | --clip <path>]]   # after listening: re-file / approve. --clip files a Breeze candidate that the record doesn't list, by its path on the node that designed it
python -m serial_audio.cli copy-voice <slug> <id> --from <serial> [--voice <id>] [--seed N] [--note "..."]   # file a voice another serial has as this serial's narrator or character
python -m serial_audio.cli cast <slug> --characters <id> --recast [--seed N] [--instruct "..."] [--redo-brief] [--note "..."]
python -m serial_audio.cli voice-effect <slug> <voice> whisper [--level 0.35] | --clear   # effect on one voice in later renders
python -m serial_audio.cli short-title <slug> "<short title>" | --clear   # the name a serial with a long title goes by in the app and in its downloads
python -m serial_audio.cli screenplay <slug> <chapters> [--marks]  # text -> script.json
python -m serial_audio.cli marks <slug> <chapters>   # each script line's emphasis, focus, heteronyms, emotion, energy and pace, again
python -m serial_audio.cli audit-scripts <slug> [chapters]   # the scripts that leave out or repeat a run of the chapter's words, read-only
python -m serial_audio.cli render <slug> <chapters> [--seed N] [--engine drama3|breeze] [--runner cpp|comfyui] [--decode-only]   # script -> audio
python -m serial_audio.cli check-takes <slug> <chapters> [--asr qwen3|parakeet] [--redo]   # flag Breeze takes that do not say their line
python -m serial_audio.cli measure-takes <slug> <chapters> [--stored] [--json]   # each voice's take measures and what the check flags, read-only
python -m serial_audio.cli backlog <slug> [chapters] [--all] [--json]   # the chapters a render would change, read-only
python -m serial_audio.cli say-options <slug> <term> [--dry-run | --render-only | --add <spelling>]   # respellings of a term, each said in a line of the script and screened in seven more. It doesn't file any
python -m serial_audio.cli look-pass <slug> <1|1-5|all> [--redo]   # what the characters and places of each chapter look like, into bible/looks.yaml and bible/settings.yaml
python -m serial_audio.cli draw <slug> [--characters a,b] [--settings x,y] [--candidates 2] [--redraw] [--prompt "..."] [--style name] [--style-text "..."] [--style-own|--style-shared] [--image-model qwen21|krea2] [--dry-run]   # an image for each character and setting that needs one
python -m serial_audio.cli pick-image <slug> <characters/id|settings/id> [--seed N] [--style name]   # after looking: file another candidate / approve
python -m serial_audio.cli style <name> --text "..."                      # give one of the library's image styles its text, or make the style
python -m serial_audio.cli style <name> --text "..." --serial <slug>      # give one serial its own text of a style, in place of the library's
python -m serial_audio.cli style <name> --shared --serial <slug>          # the serial paints with the library's text again
python -m serial_audio.cli style <name> --rename <new> [--serial <slug>]  # rename a style in every serial, or move one serial's images to another style
python -m serial_audio.cli images <slug> [-v]            # the bible's images, and how far the look pass has read
python -m serial_audio.cli prune-media [--days 7] [--dry-run]   # on the app's machine: remove the media mirror's files that no serial names
```

## Web app

The library of record and the app live on the containers VM since 2026-11-07, at https://audiogen.grayfam.us
(http://containers.goblin-truck.ts.net:8765 over the tailnet). There the app runs with `--executor nomad` and
dispatches renders, casting and the Claude passes to the Nomad cluster. `deploy/README.md` has the deployment, the
node setup and how a job runs. `D:\fish\library` is a retired copy, so don't run the CLI or a local app against it.

```powershell
python -m serial_audio.web                          # http://127.0.0.1:8765/, every job on this machine
python -m serial_audio.web --host 100.81.138.51     # reachable over Tailscale, e.g. from a phone
```

Run a local instance from a copy of the code that has its own `library/`, with its own `--state-dir`. The app shows
each serial's chapters on the way to audio and plays rendered chapters,
remembering the listening position per chapter. The chapter list folds a volume whose chapters are all rendered,
except the last volume and the one with the chapter last played on that device, and a volume's row opens or folds
it. A Continue bar above the list plays that chapter from where it stopped, or the one after it when it ended, and
the serial's card in the library has the same. On the Cast tab you can play every candidate, file or approve
one, recast with a new description, or cast the characters who have no voice yet. Copy a voice, on a voice's card
and above the list of characters without a voice, gives that id a voice that another serial has, or another voice of
the same serial: its dialog lists the voices of the serial you pick, plays the one you pick and queues a `copy-voice`
job. A serial that has no narrator voice, and that no named character narrates, has the button in a note at the top,
so a new serial can get its narrator before its first cast. A candidate of an earlier round is filed from that
round, also when a later round has a candidate of the same seed. An approved voice is one row that
opens to its card. Each voice card shows the
character's casting bio: age, race, station, temperament and habits of speech, without the plot. Write bios queues a
`bios` job for the voices that don't have one, and Rewrite bio on a card writes that one again from the bible as it
stands. The bible and pronunciations are searchable. The app has no login, so bind it only to an address you trust. It answers only to localhost,
the machine's name, the `--host` address and any `--allow-host` name, and refuses POSTs from other web pages.
A second instance on the same `.webapp/` or port refuses to start.

With `--backup-dir <folder>` the app backs the library up once a day. It writes `snapshots/library-<time>.tar.gz`
with every library file but the audio, the uploads in `incoming/` and `placement.json`, and keeps the newest 30. It
copies new or changed audio to `library/<slug>/audio/` and never deletes an audio copy. The folder must hold a file named
`.serial-audio-backup`, so an unmounted disk doesn't get a backup. The header says "backup failing" when the last try
failed, and its tooltip gives the time of the last backup. `deploy/README.md` has the restore steps.

On a browser that can write to a folder (one with `showDirectoryPicker`), the serial page has a Save to this device
button. The first time, it asks for a folder, such as the root folder of Smart AudioBook Player. It writes every
rendered chapter that the device doesn't have yet to `<serial>/<NNN> - <chapter title>.opus` there, where `<serial>`
is the serial's short title, or its title when it doesn't have one. A chapter you
delete after listening is written again only after a new render. The browser remembers the folder and the saved
chapters, so another browser, or the same one after its site data is cleared, starts over. After a serial gets or
loses a short title, the button also moves the saved chapters into the folder of the new name, and it reads Rename
the folder on this device when no chapter is new. A chapter that can't be read stops the move, and the next press
takes it up again. The press saves the new chapters all the same.

With `--publish-dir <folder>` the app copies every rendered chapter to `<serial>/<NNN> - <chapter title>.opus`
in that folder within five minutes of its render, for an audiobook player that reads one folder per book. A chapter
is copied again only after it is rendered again, so a copy you delete after listening stays deleted. A serial's
folder is renamed when the serial gets or loses a short title. The app doesn't
write into a folder it did not make, and the `--publish-dir` folder must already hold something, which shows that its
disk is mounted. `--publish-skip <slug>` keeps a serial out. The header says "audiobook folders failing" when a pass failed.

Every change goes through `python -m serial_audio.cli` as a background job, under `serial_audio/web/runjob.py`,
so a job keeps running when the server stops and is picked up again when it starts. Job records and logs live in
`.webapp/`. The rest of this paragraph is the one-machine executor (`--executor local`), and `deploy/README.md` has
the cluster's rules, with the media mirror that lets a Breeze job run on any `breeze` node. Heavy jobs (character pass, screenplay, cast, casting bios, render) run one at a time, in order, and wait while
any pipeline process the app did not start is running, including a PowerShell script that calls the CLI, or
while ComfyUI is busy with a prompt the app did not queue. A render or cast that queues ComfyUI prompts also waits
for ComfyUI to answer. A Breeze render under `breeze-server` does not, so it runs with ComfyUI down. A render job is
queued with the engine and runner `serial.yaml` names at that moment, as explicit `--engine` and `--runner` flags.
Quick jobs (pick a voice, import a saved page, add a serial) run straight away, except beside a job that rewrites
the bible. A job waits for the jobs it needs, such as a render for its chapter's screenplay and its voices, and it is
skipped when one of them fails, is stopped or is cancelled. Which job needs which follows from what each kind reads
and writes (`serial_audio/web/deps.py`), not from which jobs were queued together. Run again on the job that failed
queues it again and brings back the jobs that were skipped for it. A queued render is skipped when the chapter was rendered after it was queued.
A job whose request has `"backlog": true` in its params is backlog work, and the job list marks it. It starts only
when no job that is not backlog work is running or queued, on either executor. Backlog renders and take checks run
beside each other, one on each `breeze` node, each on the node where it ends soonest, and a backlog job of any other kind runs alone. A job that is not backlog work never waits for queued backlog work, and a backlog job that is already
running is left to finish. A backlog render isn't queued while a backlog render with the same arguments waits, because
the one that waits reads every change made before it starts, and a queued one is skipped when a render with the same
arguments has left it nothing to do. `backlog <slug>` lists the chapters a render would change: the takes it would make, the
flagged takes it would take again, whether it would join audio the chapter doesn't have from the current Breeze
join, the saved takes it would only hear, and the engine of the last render. A render records a hash of the cuts its
join made, so a join counts as due when the cuts a join would make now differ, such as a tail that newer rules cut. A
render from before it recorded the hash counts as having made every cut but one that ends a take.
Stopping a running render or cast also cancels its ComfyUI prompt by id. Nothing else in ComfyUI is touched.
Stopping a Breeze render under `breeze-server` stops that server too, and its finished takes stay for the next render.

The Jobs page shows the time left for each running job. A Breeze render counts its setup, its takes, the check
before the join, the join and the sending back, and its time left runs down between the lines of its log. On the
cluster each queued job shows how long it takes, on which node, and when it is expected to end, and the queue's
heading says when the last job ends. Each node's own jobs give its timings, so the figures follow a change to the
pipeline within a few jobs (`deploy/README.md`, How a job runs). A queued job has no time until the app has counted
its takes, while the queue is on hold, and while no ready node offers its class. The header counts the jobs that
failed since the Jobs page was last open on that device, in red beside the count of queued jobs, and says how many
nodes are on hold. The Finished list has a filter for the failed jobs.

On the cluster each node's row there has a Hold button and a Going offline button. Hold stops the app from sending the
node jobs until Resume, for a machine whose card is busy with other work. Going offline does the same until the node
has been away and is back, for a machine that is about to be turned off. The node finishes the job it has either way.
A job whose node goes away before it ends is queued again (`deploy/README.md`, How a job runs, point 7).

A running job that loses no work by it has a Pause button: a Breeze render before its join, and a draw that is not a
redraw. Pause stops the job where it is and keeps it in the queue, in its place, until Resume, and the queued jobs
that need it stay queued. Stop asks first. For a job on the cluster its dialog offers Stop and queue again, which stops
the job and puts it back in its place at once. A plain Stop ends the job and skips the queued jobs that need it, and
the dialog says how many. Cancel on a queued job does the same, and asks first when another job needs it.

A queued job has buttons that move it to the top, up, down and to the bottom, and a handle to drag it. Select several
jobs to move or cancel them together, and drag one of them to move them all. Backlog work stays behind every other
job, so a job moves among its own kind of work. A job stays behind the jobs it needs, so a render moved to the top
stops behind its screenplay.

The chapter page shows the take check, with each flagged or out-of-range take's script line, transcript and a
play button, and a Check takes button that runs it as a job.
Every chapter with audio has a download button on the serial page and the chapter page. `GET /download/<slug>/<n>`
sends the file as an attachment named `<serial> - <NNN> - <chapter title>.opus`, so an audiobook reader on a phone
sorts the chapters in order.
A serial with a long title can go by a short title. Short title on the serial page queues a `short-title` job, which
sets `short_title` in `serial.yaml`. The app then shows the serial by that name on the library page, the serial's
pages and the Jobs page, and uses it for `<serial>` in a download's name and for the folder of the saved chapters.
The title stays as it is. The serial page shows it under the short title, and the Claude passes still read it. An
empty short title in the dialog removes it. A short title is refused when it gives the folder name that another
serial's short title or title gives, such as "Test Short" beside "Test: Short".
On a Royal Road serial, Import saved pages has a box named process the chapters after import. With it ticked, the
import queues the imports, then each imported chapter's character pass with a cast of new voices and a
look pass after it, then the screenplays and the renders, with the Process dialog's defaults and the LLM settings last chosen in a dialog. Only a
chapter that nothing has been made from yet is processed: a new chapter, or one on disk at status `fetched` whose text
is replaced. A replaced chapter that has a character pass, a script or audio from its old text is left for the Process
dialog and its redo boxes. The browser remembers the box.
The bible page shows what each character looks like and its image. A bar at the top says how many chapters the look
pass has read and has a button that queues a `look-pass` job for the rest. It also says how many main characters
and common settings have no image, and Draw them queues a `draw` job for them. The image styles belong to the
library, so the Draw dialog of every serial offers all of them, also in a serial that has no image yet, and a new
style needs only its name. A change to a style's text in the dialog is for every serial, unless the box under the
text is ticked: the text is then that serial's own, and the other serials keep the library's. A serial that has
its own text shows the box ticked, and a draw with the box cleared has it paint with the library's text again. A
serial with images in two styles or more has a Style switch there, and the page shows, draws and picks the images
of the style that is switched on.
The dialog of Draw them has a box for background work, ticked by default: the draw then starts when the queue is
empty and gives the laptop to any other job, and goes on afterwards with the subjects it has not painted. A character's row
has its image, the candidates with Use this and Approve, which queue a quick `pick-image` job, its look details by
chapter, each with the passage it comes from, and Draw or Redraw, which opens a dialog with the description to edit.
An image lists the passages it was painted from. A second appearance of a character, such as a suit of armour, has
its own image and its own details under the character. When the text has given more details
than the image's description saw, the row says so. A Settings section lists the places where scenes happen in the
same way, the ones with the most chapters first. An image opens large on the page, with the subject's other
candidates a step away. The Image filter keeps the rows without an image, with an image that is not approved, or
with details newer than the image. The search reads names, aliases, roles and places, and with its box ticked the
facts, looks and descriptions too, which the browser's own search doesn't find in a row that has not been opened. The Process dialog has a Look pass stage. It is ticked when the
selection has a character pass to run, and it reads the chapters that get one, with Sonnet unless the stage names
another model. Two boxes add the selected chapters that have a character pass already: the ones without a look
pass, and the ones to read again.
The bible page lists the pronunciations with their say-as overrides first. Edit, Override and Add an override queue a
quick `say-as` job, and the table refreshes when it finishes. `say-as <slug> <term> <spoken>` does the same from the
command line, and `--clear` removes an override. A term added only for an override has no respelling, and clearing
its override removes the entry.
The Names tab lists the names of the bible by how many ways the takes said them, the most takes off the usual way
first. The ways are sorted by sound, from the phones the take check decodes, and shown in phonetic letters with their
counts. That sorting is a hint. A name that has a say-as comes before the others when takes add a sound to its
spelling, and shows how many do, over the chapters whose check was judged by the rules as they are now and with the name's spelling as it is now. The option in use shows that count under its screen's count. When four takes or more add a sound, and over a quarter of the takes that say the name, the tab marks the spelling unsteady: on the closed card, in a warning at the top of the open card, and in the colour of that count. A name whose takes have not been heard for sound yet is listed by how the recognizer spelled it. Get options
queues a `say-options` job for a name: a Claude pass proposes four to six respellings, and the voice that says one
of the script's lines with the name says that line once for the name as written and once for each respelling, from
the seed the chapter's render uses for the line. Each option has a play button, how the recognizer wrote the name in
it, and Use this, which queues the `say-as` job for it. On a node with the phone model the job also screens each
option (`pronounce.SCREENS`): it says the option in seven other lines that have the name, each in its own speaker's
voice, and counts how many of the eight takes say the name without an added sound, by the take check's `name` rule
against the option's own spelling. A take in which the name can't be placed counts as one that doesn't. A render
takes a take that adds a sound again, up to five times, so this count says about how many first takes a render will
make twice. The screen also finds the option's usual
saying by its vowels (`phones.usual`) and counts the takes that are clean and say the vowels as it does, by both
recognizers (`phones.compared`). That second count says how many takes sound alike. It can't say that they sound
right. The clip has to be one of them, so that what AJ hears is how the option is mostly said. While it is not, the
job says the clip's line from another seed and the option in seven more lines, for three rounds at most
(`pronounce.unsure`), which is 24 takes. Each option
has a play button, how the recognizer wrote the name in it, its two counts, and Use this, which queues the `say-as`
job for it. An option is shown without Use this only when its clip is still not said the usual way after the last
round (`pronounce.offered`). Neither count holds an option back. The name as written shows no count and keeps Use this,
because the rule doesn't judge a name as written. The job never files an option itself. Screen them, or
Screen again, says every option again in its line and in the seven others with new seeds, and counts the new takes
with the earlier ones. A count from an older version of the screen (`pronounce.SCREEN_V`) is not shown, and its
option is screened again. Eight
takes are a coarse measure, and even 30 can't rank two spellings that are 20 points apart, so screen again before you
drop a spelling you like. Neither count can tell a right vowel from a wrong one, so listen to the clip, which is how
the option is mostly said. Say them makes the
takes again for options that don't have any. The tab also has a box for a spelling of your own. Hear it adds the
spelling to the options and has the voice say it, without a Claude pass, and Save files it as the say-as. New options
replaces the options, the typed ones too. After a change it
offers to queue a render of every chapter whose takes say the name, as backlog work, with the chapters from the one
you are on first. A chapter whose check is from before 2026-11-12 doesn't have names until a take check or a render
checks it again.

## Pipeline per chapter

1. `add-epub` or `add-royalroad`/`fetch` writes `text.md`; status `fetched`. Royal Road pages are fetched over
   HTTP/2 with a Chrome TLS fingerprint (`curl_cffi`), one request every two seconds; the per-page hidden decoy paragraph and
   ads are dropped, blockquotes (LitRPG system text, letters) become `> ` blocks, and the author's
   notes go to `author_notes.md`. Both parsers keep italics inside a paragraph as `*...*`, and an EPUB chapter
   ingested before 2026-11-12 doesn't have them.
2. `character-pass` updates the bible with who appears, who is new, voice briefs; status `characters`.
3. `cast` designs a voice for each uncast major/recurring character. A casting pass writes a
   voice-design instruction and sample line, and breeze-server designs N candidates from it with Breeze TTS 2
   voice design. Each is transcribed with the same recognizer as the take check (step 5), and the best
   transcript match that isn't clipped is filed under `voices/` (status `auto` until you listen and `pick-voice`).
   Before one is filed, every candidate's clip is brought to -18 LUFS under the audio Python, because a Breeze take
   comes out at the level of its voice's cast clip. A voice cast before 2026-11-12 keeps the clip it has. A Breeze
   voice has no Drama 3 voice file, so it serves only Breeze renders. A third-person serial also
   gets a narrator, cast first as the voice `narrator` from the blurb, tags, and opening of chapter 1
   (set `narrator_brief` in `serial.yaml` to steer it). Recurring characters who have not spoken yet
   are cast once they do. With `cast_engine: qwen` in `serial.yaml`, or `--engine qwen`, ComfyUI makes the
   candidates with Qwen3-TTS Voice Design instead and encodes each as a Drama 3 voice. Beside each brief the
   casting pass writes, a bio pass writes the character's casting bio into the bible under `bio`, from the whole
   record with its facts: who the character is, in 50 words at most, for the listener who judges the voice. It
   leaves out events and what a character conceals. `bios` writes the bios of voices cast before, or again with
   `--redo` after later chapters changed the record. `copy-voice` files a voice that another serial has, in place
   of a design: the narrator, or a character, gets that voice's record with its clip, byte for byte, and its status,
   and the record names the serial it came from under `copied_from`. It is a copy, so a later recast in the other
   serial doesn't reach it. The voice the id had becomes an earlier round, as in a recast, and a serial that gets
   its narrator this way before its first cast keeps it, because the cast then designs none. A chapter's next
   render makes the lines of that voice again, because a take's key has the hash of its voice's clip. The copy
   refuses a voice that the other serial's next cast for everyone would file again, which is a voice whose
   character the bible there lists without one, as after a reset of the bible. A first-person narrator that the
   text doesn't name is the bible's character `narrator`, and it has the serial's narrator voice, so a cast for
   everyone leaves it alone. Until 2026-12-01 every cast designed that narrator again.
4. `screenplay` turns the chapter into ordered lines with speakers and sparse directions, verbatim
   apart from speech normalizations, and sets status `scripted`. The pass checks its answer and sends the problems
   back once. A line's text can't have a pair of asterisks around words, which is how `text.md` marks italics. The
   script's word count has to be within 0.9 to 1.2 of the
   chapter's, and the chapter's words are compared with the script's in order, without the heading lines. A run of
   more than 4 chapter words that the script leaves out, or of more than 4 script words that the chapter doesn't
   have there, such as a repeated passage, is a problem that quotes the run. `audit-scripts <slug> [chapters]` lists
   the existing scripts that have such a run, and it writes nothing.
   A second pass, the marks pass, reads a saved script beside the chapter's text and gives each line five
   fields that nothing reads yet and that no take key holds: `focus` (the word a contrast or a correction stresses), `heteronyms` (each word whose reading the
   context decides, with a respelling of how it sounds here), and `emotion`, `energy` and `pace`, which restate the
   direction. Its answer names only the lines that have a mark. A word it names that its line doesn't have is left
   out. A screenplay pass runs it only with `--marks`, and no job asks for it yet, because nothing reads the
   fields and the pass costs about a third of a screenplay pass again. `marks <slug> <chapters>` runs it on a
   chapter that has a script. It never changes a line's speaker, text or direction. Its answer also names an
   `emphasis` for a line, which is not kept, because that field comes from the chapter's italics.
   Until a job runs it, use it only in a scratch copy.
   `emphasis` holds the words of a line that the chapter's text sets in italics for stress.
   `screenplay.italic_emphasis()` finds them without a Claude pass: an italic span of one to three words that
   lies in one line, is not the whole line and stands in it once. A span with a capitalized word is a name or a
   title and doesn't count, unless the word opens a sentence and the bible doesn't have it. A render that makes
   takes writes the field into a script that doesn't record `screenplay.EMPHASIS_V` yet, and a join-only run
   leaves the script alone. `breeze.voice_text()` then puts each of those words between asterisks in the text
   the voice is sent, which moves the stress onto the word. A line with the field has another take key, so a
   chapter's first render after this makes those lines again, 9 lines in a median chapter of The Hundred Reigns.
   The token map and the take check are the same with and without the asterisks.
5. `render` maps speakers to Drama 3 slots (narrator = 0, unvoiced speakers read by the narrator),
   generates codes with the cast voices in one ComfyUI run, frees the card, decodes in a second run,
   and encodes the audio as Ogg Opus to `audio/chNNNN.opus`; status `rendered`. Every render writes Opus,
   at 24 kHz from Breeze and resampled to 48 kHz from Drama 3, because Opus takes only a few sample rates.
   With `render_engine: breeze` in `serial.yaml`, or `--engine breeze`, which is the default when
   `serial.yaml` names no engine, `render` instead makes one Breeze TTS 2 take per line. Each take clones the
   speaker's cast clip, and a line with a direction gets it as the instruction. The default runner, `cpp`,
   starts Breeze-TTS-2.cpp's `breeze-server` (Vulkan build in `D:\comfy\breeze-cpp\bin`, Q8_0 weights in
   `D:\comfy\breeze-cpp\models`) on 127.0.0.1:8137 for the render and stops it after. On the cluster the server
   stays up for the next job of the same worker instead, and so does the Parakeet process (`deploy/README.md`, How a
   job runs). `--runner comfyui`,
   or `breeze_runner: comfyui` in `serial.yaml`, queues the ComfyUI-Breeze-TTS-2 nodes instead, one prompt per
   line. The `cpp` runner refuses to start while any other breeze-server runs, and a take whose length
   does not fit its line is taken again with new seeds, up to twice. `breeze_takes.json` in the chapter folder lists the
   takes, so a rerun renders only new or changed lines and `--decode-only` joins the saved takes again. A render
   without `--seed` uses the seed of the chapter's last Breeze render, so it reuses those takes, and 1 for a chapter
   that has none.
   When the recognizer is Parakeet, `render` hears each new take on the CPU while breeze-server makes the next
   one, one take at a time (`breeze.HEAR_AHEAD`). Before the join, while breeze-server is still up, it hears the
   takes that are left, up to eight at the same time and 60 s of audio together (`asr.PARAKEET_AT_ONCE`,
   `parakeet_asr.AT_ONCE_SECONDS`), and judges them all. It takes a flagged line again with new seeds, in up to two rounds, or five while its take is flagged for a name, and keeps a new take only when it ranks
   above the old one. `breeze_takes.json` marks a replaced take with `retaken`, and `render.check` lists those lines.
   A saved take that an earlier check flagged goes through the same check and rounds, and it stays unless a new take
   ranks above it. `retake_rounds` on a take records the last round its line went through. A later render goes on
   from that round, and a line that stays flagged after every round is left alone. A flagged line of more than 60
   words is taken again in pieces of about 40 words, split at its sentences and clauses and joined into its one
   take with 0.25 s between them, and the take records the count under `pieces`. A saved take that doesn't have
   evidence from the current check is heard before the join too, so a finding costs one retake while the server is
   up. Three limits bound the retakes. A line gets three rounds of three tries at most, over every render of its take,
   which is nine generations. A line whose take is flagged for a name gets five retake rounds where another
   gets two, so 18 generations at most. A line in pieces is taken in its retake rounds, with three tries for each piece
   in a round. A
   render takes lines again 8 times or for an eighth of its takes, whichever is more, the worst lines first, and
   leaves the rest for a later render. When one reason flags four or more takes
   of a voice and over a quarter of them, the cause is the voice: the render records a voice finding under
   `render.voice_findings`, marks those takes `retake_held` and doesn't take them again.
   The check keeps one entry per take in `take_check.json` beside the script. An entry holds the take's evidence in
   two versioned blocks: `asr` has the transcript and Parakeet's raw tokens with their start times, durations and
   log-probabilities, and `signal` has what `take_measure.py` reads from the audio at its own sample rate (length,
   K-weighted level, peak, the longest run of full-scale samples, the span of speech, the silent runs inside it, how
   far the last second falls below the rest, and the spread and the largest step of loudness between windows of one
   second). On a machine that has their models, four more blocks join them: `vad` has the speech that Silero VAD v5
   finds, `speaker` has TitaNet small's embedding of the voice, packed as int8 values in base64, `asr2` has the
   transcript of a second recognizer from another family, Moonshine base English, and `phone` has the phones that
   ZIPA small decodes with no text to guide it, as one string with the second each phone starts at. A saved take that lacks only these
   is heard for them alone, and its transcript and signal stay. `takecheck.judge()`
   derives the rest from the blocks: the word counts, the verdict, the reasons for a retake and the repairs for the
   join. The words of the line come from `breeze.voice_text()`, which builds the text the voice is sent and a token
   map that says which words are names and what punctuation follows each word. A name matches the recognizer's own
   spelling of it, in one word or two, and the entry records each spelling under `names`. Two words heard as one, one
   heard as two, and a contraction heard as its two words all count as heard. A vocal event in parentheses is not a
   word of the line. A take is flagged when a reason for a retake holds:
   * `inserted`, `dropped`: three or more added or missing words.
   * `substituted`: three or more changed words outside names that are 30% of the line or more.
   * `ending`: the last word is missing.
   * `short`: a line of one to three words with an added or a missing word.
   * `length`: a line of one to three words, or with fewer than two words outside its names, whose speech per word is under 0.1 s or over 2 s. When the recognizer hears nothing in such a line, this is the only rule that judges it.
   * `clipped`: three or more full-scale samples in a row.
   * `fading`: an ending 16 dB or more below the speech before it.
   * `swing`: a spread of 13.5 dB or a step of 16 dB in loudness between windows of one second.
   * `rate`: speech per word under 0.45 or over 2.6 times the voice's median in the chapter, for a line of four words or more.
   * `level`: a level over 12 dB from the voice's median in the chapter, after the offset its direction calls for.
   * `tail`: Parakeet or the second recognizer heard a word after the line's last word, and the take's sound goes on more than 0.5 s past that word, in a line of four words or more that doesn't ask for a sound after its words, such as "(laugh)" or a direction that names a sound like laughing, a cough, a sigh, weeping or purring (`takecheck.TAIL_SOUNDS`).
   * `drift`: the voice's embedding lies more than 10 median absolute deviations, and at least 0.1, below the median similarity of the voice's takes in the chapter to their centre. Only a take with 3 s of speech or more, of a line without a direction or a vocal event, is judged on this, and only a voice with 8 such takes in the chapter has a centre.
   * `garbled`: a take of a line of four words or more that would be suspect, and that the second recognizer hears wrong too, by the same word rules.
   * `name`: the take adds a sound to a name that has a say-as. Both recognizers have to hear it: Parakeet's spelling of the name and ZIPA's phones in the name's place each have a syllable or a consonant that the say-as spelling doesn't have, the same one. `phones.adds` compares them as skeletons, the consonants in order with one mark for each run of vowels, so a vowel that only sounds different is not heard, and neither is a sound the take leaves out. A name without a say-as is not judged. `takecheck.NAME_FLAGS` switches the flag off and keeps the record.

   A take with a high word error rate and no reason is suspect. `repairs.cuts` lists each pause of 0.6 s or more
   between two words of the line that have no punctuation between them, cut down to 0.25 s. When the take's sound goes on more than 0.5 s past the line's last word, Parakeet
   heard that word and no word after it, and so did the second recognizer when the take has its transcript, and a
   silent run sets the sound apart, it also lists a cut from
   inside that run to the end of the file, which ends the take with a fade out. A line with a vocal event
   or a direction about pace keeps its pauses. The file also holds each voice's baseline for the chapter, the median
   and spread of its level and of its seconds of speech per word, the centre of its embeddings with the median and
   spread of their similarity to it, and the version of the rules. Each entry of a take with a phone block
   records under `said` the phones of every name in it, and under `missed` the names the `name` rule found. A
   render takes a take that `name` flags again however many takes of the name it flags, and `name` gives no voice
   finding. A spelling that many takes miss shows on the Names tab as unsteady. The file records the picked spellings it was judged
   with, under `names`, and it is judged again when a name gets, changes or loses its say-as. A render judges the
   saved evidence again when the rules are newer than the file's. `render.check` in `chapter.yaml` has the summary.
   After the join, `render` runs the check over the whole chapter and reuses the evidence gathered before the join.
   When the recognizer can't run, the check is skipped and recorded as such. `check-takes <slug> <chapters>` runs it
   on its own. It reuses the saved evidence of a take whose audio and block versions are unchanged, hears the other
   takes, and judges every take again. `--redo` hears everything again. A take the length guard kept out of range is
   listed beside the flagged ones. `measure-takes <slug> <chapters>` prints each voice's distribution of every measure
   and the takes each reason flags, and `--json` adds one row per take. It hears with Parakeet the takes that
   don't have saved evidence. With `--stored` it doesn't hear a take, and it reports from the saved evidence of
   either recognizer. It doesn't write anything.
   The recognizer is Parakeet TDT 0.6B v2 through sherpa-onnx when its model folder exists
   (`SERIAL_AUDIO_PARAKEET_MODEL`), and Qwen3-ASR in ComfyUI otherwise. `--asr` or `SERIAL_AUDIO_ASR` picks one.
   The child that runs Parakeet gathers the other blocks too, each from a model folder beside Parakeet's:
   `silero-vad-v5`, `titanet-small` and `moonshine-base-en-2026-02-27`. A machine without a folder, or with a folder
   that lacks a file or whose model doesn't load, doesn't gather that block, and the check logs the folder that lacks
   a file. `drift` needs the speaker block and `garbled` the second transcript. `tail` and the cut of a tail need
   only Parakeet and the signal block, and a speech detector's block can only move the end of the sound later.
   `docs/machines.md` has the Parakeet install on the Mac and on the laptop, and the list of the other models.
   `breeze_join.py` joins the takes under the audio Python, which is ComfyUI's embedded Python on the laptop, and
   masters the chapter. For each take it makes the cuts the check recorded under `repairs.cuts`, fills the clicks in
   from the audio around them, applies the voice's effect, caps a pause at 0.75 s and fades the take in and out over
   3 ms, because Breeze sometimes starts a take at full level on its first sample. It then levels the takes on
   K-weighted loudness. Each voice gets one gain that brings its median take to the target, because a Breeze take
   comes out at the level of its voice's cast clip. Each take then moves toward the target plus the offset of its
   direction's class, by 6 dB at most and by less when it has under 1.5 s of speech: whisper -6 dB, soft -3,
   normal 0, raised +2 and shout +3. The gap after a take comes from the script: 0.15 s when the sentence goes on
   into the next line, 0.35 s before the same speaker and 0.5 s before another one. The chapter is compressed 3 to 1
   where 0.4 s of it is over 6 dB above the target, brought to -18 LUFS as one channel, limited to a true peak of
   -1 dB and written as Opus at 40 kbps. The loudness and the peak are measured on the Opus file as it plays, and
   the file is written again when it misses either. `render.join` is the version of the join that made the audio,
   and `render.loudness`, `render.true_peak`, `render.pauses_cut` and `render.clicks_filled` say what it measured
   and did.
6. `look-pass` reads a chapter that has a character pass for what its characters and its places look like. The
   pass is sent the characters of the chapter, each with the look recorded so far, and the settings recorded so
   far. It returns the visual details the chapter adds, each as a short statement with the passage of the chapter
   that shows it, and marks a detail of one scene, such as a disguise. The record keeps a passage only when it is
   the chapter's own words. A detail of a second appearance that the story returns to, such as armour that a Class
   forms around a character, names that appearance with a slug, and the pass uses the slug again in later
   chapters. A setting is a place where a scene
   happens, and a known setting counts each chapter with a scene there. The details go to `bible/looks.yaml` and
   `bible/settings.yaml`, and the chapter's `look_pass.json` holds the answer. `--redo` reads a chapter again and
   replaces what its pass recorded. No other step reads these files, so the pass can run at any time after the
   chapter's character pass. `reset-bible` deletes them with the bible. The pass runs with Sonnet unless `--model`
   names another, where the other passes default to Opus.
7. `draw` makes the bible's images. Without names it draws every major or recurring character, each second
   appearance of one that has look details from two chapters, and every setting with scenes in two chapters and
   a look detail, as far as they have no image, 24 at most in one run, the most important first. `image_policy`
   in `serial.yaml` changes the three rules (`characters_for`, `appearance_chapters`, `setting_chapters`).
   An image pass writes a description of each from its bible entry, with the facts the character pass kept, and
   its look details, so a character is drawn before any look pass has read its chapters. A second appearance is a
   subject of its own with the id `<character>--<appearance>`, such as `simon--overlord-armor`, and its
   description is the character in that appearance. The library has one list of image styles,
   `library/_styles.yaml`, and every serial paints in them. A style has a name, such as `film`, and a text that
   goes in front of every description, and a subject has an image of its own in each style it was drawn in, from
   the one description. `--style` names the style a draw paints in. Without it the draw paints in the first of
   the library's styles that the serial has an image in, else in the library's first. A name the library doesn't
   have makes a new style, and a style pass (`prompts/style_pass.system.md`) writes its text from the name
   alone, so `film` gets a film still whatever the story. A style that the list lacks and the serial has images
   in keeps the text of those images. `--style-text` sets the style's text from that draw
   on, for every serial, and the images that exist keep theirs until they are drawn again. A serial can have
   its own text of a style, in `images/_styles.yaml` of its folder, and it then paints with that text in place
   of the library's: `--style-text` with `--style-own` sets it and leaves the library's text, `--style-shared`
   takes it away, and so does a `--style-text` without `--style-own`, because a text for every serial is that
   serial's too. A serial can't have its own text of a style the library doesn't have. The Draw dialog has
   the fields and a box for the serial's own text. `style <name> --text` sets a text without a draw, and with
   `--serial` a serial's own, and `style <name> --shared --serial <slug>` takes a serial's own text away.
   `style <name> --rename <new>` renames a style in the list and moves every serial's images in it and own
   text of it. With `--serial` it moves one serial's images to another style and leaves the list, and the
   serial's own text goes along when the library has that style. A job that is queued with the old name
   makes a style of that name again. ComfyUI then paints the candidates, 2 by
   default and one prompt each, from the style, a fixed framing for portraits or for places, and the description.
   A character is 896 by 1152 and a setting 1344 by 768, saved as WebP with a small copy for the lists. The model
   is Qwen Image 2.1, or Krea 2 turbo with `--image-model krea2` or `image_model` in `serial.yaml`. The prompts
   go to the ComfyUI that is up on the machine: the one at `--comfy-url`, else one that answers on the same port
   of another address of the machine. Only when none is up does `draw` start one, and it stops that one at the
   end. It doesn't paint while a breeze-server runs, and it asks ComfyUI to unload its models when it is done.
   The first candidate is filed with status `auto`, and `pick-image` files another one or approves it. `--redraw`
   paints a named subject again and keeps the old round in its record. A candidate's file is named by its seed,
   so a `--seed` that the subject has used starts at its first free seed instead. A description is asked for
   again when the subject's look details are not the ones the cached description saw. An image's record keeps
   the details and the passages its description saw. `--prompt` gives the
   description for one subject, and a later draw keeps it. The candidates are library files under `images/`, so
   a pick doesn't need the node that painted them.

A Drama 3 render and a Qwen cast need ComfyUI (portable, `D:\comfy`) running with the ComfyUI-Drama3 and
ComfyUI-Qwen-TTS node packs. A Breeze render under breeze-server and a Breeze cast don't. Every ComfyUI step runs as its own prompt with `POST /free` in between: on an 8 GB card the
Drama 3 codec must load alone, or ComfyUI loads it partially and it fails with a device mismatch.
The `cpp` runner uses about 3.8 GB of the card and generates at about 2x realtime. It asks ComfyUI to
unload its models first. The `comfyui` runner needs the ComfyUI-Breeze-TTS-2 node pack and ComfyUI
started with `--highvram`: under the default dynamic VRAM its CUDA graph capture fails and its codec ends
up split across CPU and GPU. It uses about 7.7 GB of the card and generates at about 0.5x realtime.

## LLM backends

`subscription` runs headless Claude Code (`claude -p`) under AJ's Claude subscription, with the token in
`CLAUDE_CODE_OAUTH_TOKEN` when the environment has one and the claude.ai login otherwise, so it draws on
subscription usage. `api` uses the Anthropic SDK and `ANTHROPIC_API_KEY`. `auto` tries the
subscription first and, on a usage-limit message, falls back to the API, waits for the reset, or fails,
per `--on-limit`. Both backends get the same prompt, input, and schema; every chapter records which one ran.
