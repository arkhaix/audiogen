# Roadmap: two projects that could come from audiogen

AJ wrote these two ideas down on 2026-11-26. He doesn't want either started yet. Each one would be a project of its own that comes out of this one.

Under each project, "What AJ described" is his. The other three parts are Claude's reading of the tree on that day, written so the session that starts the work doesn't have to search for it again.

## The reader

### What AJ described

* A web app, and native mobile apps, that play the audiobook in step with the text.
* The text is the prose as the author wrote it, not the lines of the script.
* The word that is being spoken is highlighted. AJ thinks Kindle does this already.
* The app also shows a generated image for the current scene.

### What exists today

* A chapter's prose is `chapters/<n>/text.md`, with the author's italics, and its script is `script.json`. A script line's words are the chapter's words apart from the speech normalizations. `screenplay.text_runs()` already lines the two up word by word, to find what a script dropped or added.
* For each Breeze take, `take_check.json` keeps Parakeet's tokens with their start times and durations. `takecheck.word_times()` gives when each heard word starts and ends in the take, and the take check already lines up the heard words with the line's words.
* The app plays a rendered chapter and remembers the listening position per chapter.
* The bible has an image of each character and each setting, in each style it was drawn in. `bible/settings.yaml` names the chapters that have a scene in each setting.

### What it would need

* Each line's place in the chapter's audio. The join doesn't record it. It cuts spans out of a take, trims the take to its sound, caps its pauses and puts a gap after it, so a word's time in its take is not its time in the chapter. The join would have to record where each take starts and what it removed.
* One record per chapter that ties each word of the prose to a time in the audio, built from the prose, the script and the takes' word times. It would need a rule for the words that differ: a number that the script spells out, a word that the recognizer heard wrong, the heading line.
* Word times for the chapters that don't have a Breeze take check. Chapters 1 to 6 of The Hundred Reigns are Drama 3 renders.
* The scene of each line. Nothing records it today. An image is of a person or a place, and the draw doesn't paint a moment of the story.
* A player. The web one could grow out of the page's player. Nothing in this repo is a start on a native app.

### Open questions

* Whether the image for a scene is the image of its setting, which exists, or a new painting of the moment with the characters who are in it.
* Whether a file that reader apps already play would do before a player of our own. EPUB 3 has Media Overlays, which tie parts of the text to times in an audio file, and some reader apps highlight the text from them while the audio plays. Nobody has tried one with a chapter of ours. Kindle's version is Immersion Reading, which works for a Kindle book with its Audible audiobook.
* Who the reader is for. The app is AJ's alone and doesn't have a login. A reader for other people would show them an author's text and a performance of it, and whose those are to share is not settled.
* Whether the native apps have to play without a connection, because AJ listens while driving.
* What becomes of the open question about the page's player (`DECISIONS.md`, Not decided yet): the next chapter by itself, a sleep timer, the lock screen's keys and a web manifest. A review advised against them because AJ listens in an audiobook player from saved files. With the reader he would listen in ours.

## The author suite

### What AJ described

* A full editing suite for authors.
* An author writes in whatever system they already use, then pastes the text into the suite.
* The suite renders the audio and draws the scenes, the characters and the rest.
* The author has tools much like the ones the app has today for dialing in the character voices, with more of them. They could fix the timing between specific lines, fix the way certain words are pronounced, render certain lines again with new seeds, and draw scene images again.
* The author makes edits and sees the changes as they go.

### What exists today

* The pipeline from a chapter's text to its audio and the bible's images is this project.
* On the Cast tab AJ plays every candidate of a voice, files or approves one, and recasts with a new description.
* A name or a term gets a say-as. The Names tab shows how each name was heard, and `say-options` renders respellings so AJ picks one by its clip.
* A draw paints candidates for a character or a setting. A redraw paints one subject again, from a description of AJ's own when he gives one, and a pick files another candidate.
* A change to one line already costs one take and a join. A take's key comes from the text its voice is sent, so a render makes only the lines whose key changed, uses the saved take of every other line, and joins the chapter again. The laptop makes takes at about 2x realtime.
* A render takes a flagged take again by itself. `docs/take-quality/escalations.md` is the plan, not built, for a page where AJ picks among the takes of one line.

### What it would need

* An import of pasted text. Today a chapter comes from an EPUB, from Royal Road or from a saved page.
* An edit of one script line: its speaker, its words and its direction. The app doesn't have a job for that, and a screenplay pass writes the whole script.
* A render of chosen lines with new seeds. A render keeps its chapter's seed, and `render` doesn't have an option that names a line.
* A gap that the author sets. `breeze.gap_after()` picks 0.15, 0.35 or 0.5 s from the line's punctuation and the two speakers. The join already accepts a gap for each take, so what is missing is a field on the script line and a place to set it.
* A pronunciation for any word. A say-as is built for names and terms, and a heteronym doesn't get a respelling today (`DECISIONS.md`, "A heteronym gets no respelling and no check").
* Scene images, as for the reader.
* A page that plays a chapter beside its text and lets the author act on the line that is playing. It would read the same record of words and times that the reader needs.
* What makes it a product for other people: accounts, a library per author, and somewhere to render that is not AJ's machines. The Claude passes sign in with AJ's subscription token, and the API backend is the fallback.

### Open questions

* Whether the suite is a new app that uses `serial_audio` as its library, or this app with more pages.
* Where an author's renders would run, and who pays for them.
* Whether the licences of Breeze TTS 2, the image models and the recognizers let an author publish what the suite makes. Nobody has checked.
* How fast "as they go" has to be. A changed line needs its take, its check and a join, and the join has only ever made a whole chapter.
* Whether an author's edit of a script line survives a new screenplay pass of its chapter.

## What the two share

Both need the same two things first, and neither of them needs a new app to build:

* The record of where each word of the prose is in the chapter's audio.
* The scene of each line.

The reader would highlight from the first and pick its image from the second. The suite would use the first to take an author from a word to its line, and the second to know which scenes to draw.
