"""Tests for the look pass and the bible's images, with a fake LLM and a fake ComfyUI, and for their jobs.
Run: python -m unittest tests.test_images"""
from __future__ import annotations

import io
import json
import re
import socket
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from serial_audio import images, looks, machine
from serial_audio import library as lib
from serial_audio.comfy import IMAGE_MODELS, ComfyClient, ComfyError, image_graph
from serial_audio.llm import LLMError, PassResult
from serial_audio.web import exchange, mirror, views
from serial_audio.web.jobs import HEAVY, build, draw_progress, to_draw
from serial_audio.web.nomad import LLM_KINDS, _draw_units, conflicts, drew_nothing, job_stages

SLUG = "demo"
CHARACTERS = {
    "kael": {"name": "Kael", "aliases": ["the smith"], "gender": "male", "age_group": "adult", "role": "A smith.",
             "description": "A smith who left his forge.", "importance": "major", "chapters_present": [1, 2],
             "facts": [{"chapter": 2, "text": "Has a grey beard."}]},
    "mira": {"name": "Mira", "aliases": [], "gender": "female", "age_group": "young_adult", "role": "A courier.",
             "description": "A courier.", "importance": "recurring", "chapters_present": [1]},
    "guard": {"name": "the guard", "aliases": [], "gender": "male", "age_group": "adult", "role": "A gate guard.",
              "description": "A guard.", "importance": "one_off", "chapters_present": [2]},
}


def fact(text: str, lasting: bool = True) -> dict:
    return {"text": text, "lasting": lasting}


def job(kind, slug=SLUG, chapters=None, args=None):
    return {"kind": kind, "slug": slug, "meta": {"chapters": chapters or []}, "args": args or [kind]}


class LibraryCase(unittest.TestCase):
    """A library in a temporary folder with one serial: three characters, and two chapters with a character pass."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for patch in (mock.patch.object(lib, "LIBRARY", self.root / "library"),
                      mock.patch.object(machine, "COMFY_OUTPUT", self.root / "output"),
                      mock.patch.object(machine, "breeze_server_pids", lambda: [])):
            patch.start()
            self.addCleanup(patch.stop)
        lib.save_serial(SLUG, {"title": "Demo", "author": "A. Writer", "description": "A smith goes to war.",
                               "source": {"tags": ["Fantasy"]}})
        lib.save_bible(SLUG, {"characters": {k: dict(v) for k, v in CHARACTERS.items()}, "pronunciations": {}})
        for n, (present, text) in enumerate(((["kael", "mira"], "Kael met Mira at the Gilded Anchor."),
                                             (["kael", "guard"], "Kael passed the guard at the gate.")), 1):
            folder = lib.chapter_dir(SLUG, n)
            folder.mkdir(parents=True)
            (folder / "text.md").write_text(f"# Chapter {n}\n\n{text}\n", encoding="utf-8")
            lib.save_chapter_meta(SLUG, n, {"number": n, "label": f"Chapter {n}", "title": f"Part {n}",
                                            "word_count": 8, "status": "characters", "characters_present": present})


class FakeLLM:
    """run_pass that gives the look pass its next queued answer, describes every record of an image pass and
    writes a text for a style pass. An image pass and a style pass number their answers, each from 1."""

    def __init__(self, answers=()):
        self.answers = list(answers)
        self.calls: list[tuple[str, str, str]] = []
        self.drop: set[str] = set()

    def __call__(self, system_prompt, user_text, schema, **kwargs):
        fields = schema["properties"]
        kind = "images" if "images" in fields else "style" if "text" in fields else "looks"
        self.calls.append((kind, user_text, kwargs.get("instruction") or ""))
        n = self.count(kind)
        if kind == "looks":
            data = self.answers.pop(0)
        elif kind == "style":
            data = {"text": f"Style {n}."}
        else:
            ids = re.findall(r"^## (\S+)$", user_text, re.M)
            data = {"images": [{"id": i, "prompt": f"Picture {n} of {i}."} for i in ids if i not in self.drop]}
        return PassResult(data=data, backend="fake", model="fake", cost_estimate_usd=0.0)

    def last(self, kind: str) -> str:
        """The input of the last pass of a kind."""
        return next(text for called, text, _ in reversed(self.calls) if called == kind)

    def count(self, kind: str) -> int:
        return sum(1 for call in self.calls if call[0] == kind)


CHAPTER_1 = {
    "characters": [{"id": "kael", "look": [fact('Broad and soot-marked, "arms like bridge cables"'),
                                           fact("A borrowed green cloak", lasting=False)]}],
    "new_settings": [{"id": "the-gilded-anchor", "name": "The Gilded Anchor", "aliases": ["the Anchor", "the inn"],
                      "description": "A harbour inn.", "look": [fact("Low beams black with smoke")],
                      "evidence": "met Mira at the Gilded Anchor"}],
    "settings": [],
}
CHAPTER_2 = {
    "characters": [{"id": "kael", "look": [fact("A burn scar across the right hand")]}],
    "new_settings": [{"id": "north-gate", "name": "the north gate", "aliases": [], "description": "A city gate.",
                      "look": [], "evidence": "at the gate"}],
    "settings": [{"id": "the-gilded-anchor", "new_aliases": ["the Anchor", "Old Anchor"], "look": []}],
}


class LookPassTest(LibraryCase):
    def run_pass(self, number, *answers, **kwargs):
        llm = FakeLLM(answers)
        with mock.patch.object(looks, "run_pass", llm):
            looks.look_pass(SLUG, number, log=lambda *a: None, **kwargs)
        return llm

    def test_a_pass_records_the_looks_and_the_settings_of_its_chapter(self):
        # The input lists the characters of this chapter alone, by id, and no setting yet.
        llm = self.run_pass(1, CHAPTER_1)
        text = llm.calls[0][1]
        self.assertIn("kael | Kael | the smith | male/adult | A smith.", text)
        self.assertIn("mira | Mira", text)
        self.assertNotIn("guard |", text)
        self.assertIn("(none yet)", text)
        self.assertIn("Kael met Mira at the Gilded Anchor.", text)

        # A detail of one scene keeps its mark. A character without a new detail gets no entry.
        self.assertEqual(looks.load_looks(SLUG), {"kael": [
            {"chapter": 1, "text": 'Broad and soot-marked, "arms like bridge cables"'},
            {"chapter": 1, "text": "A borrowed green cloak", "lasting": False}]})
        place = looks.load_settings(SLUG)["the-gilded-anchor"]
        self.assertEqual((place["name"], place["aliases"], place["chapters_present"], place["first_seen"]),
                         ("The Gilded Anchor", ["the Anchor", "the inn"], [1], 1))
        self.assertEqual(place["look"], [{"chapter": 1, "text": "Low beams black with smoke"}])

        # The chapter's own file holds the answer and who gave it, and marks the chapter as read.
        saved = lib.load_json(lib.chapter_dir(SLUG, 1) / looks.PASS_FILE)
        self.assertEqual(saved["characters"], CHAPTER_1["characters"])
        self.assertEqual(saved["pass"]["backend"], "fake")
        self.assertEqual(looks.unread(SLUG), [2])

    def test_a_later_pass_sees_the_record_and_adds_to_it(self):
        self.run_pass(1, CHAPTER_1)
        llm = self.run_pass(2, CHAPTER_2)
        text = llm.calls[0][1]

        # Each character's look so far is in the input, with the detail of one scene marked.
        self.assertIn('look so far: Broad and soot-marked, "arms like bridge cables" / A borrowed green cloak '
                      "(that scene only)", text)
        # A setting the chapter does not name is listed without its look.
        self.assertIn("the-gilded-anchor | The Gilded Anchor | the Anchor, the inn | A harbour inn.", text)
        self.assertNotIn("Low beams", text)

        # A known setting with a scene in the chapter counts the chapter and takes only the alias it lacks.
        places = looks.load_settings(SLUG)
        anchor = places["the-gilded-anchor"]
        self.assertEqual((anchor["chapters_present"], anchor["last_seen"]), ([1, 2], 2))
        self.assertEqual(anchor["aliases"], ["the Anchor", "the inn", "Old Anchor"])
        self.assertEqual(places["north-gate"]["chapters_present"], [2])
        self.assertEqual([f["chapter"] for f in looks.load_looks(SLUG)["kael"]], [1, 1, 2])
        self.assertEqual(looks.unread(SLUG), [])

    def test_a_setting_named_in_the_chapter_is_listed_with_its_look(self):
        self.run_pass(1, CHAPTER_1)
        meta, text = lib.load_chapter(SLUG, 2)
        shown = looks.build_look_input(lib.load_serial(SLUG), meta, text + " He slept at the inn.", {},
                                       looks.load_looks(SLUG), looks.load_settings(SLUG))
        self.assertIn("    look so far: Low beams black with smoke", shown)
        self.assertIn("## Characters in this chapter\n\n(none)", shown)

    def test_a_pass_of_a_chapter_again_replaces_what_the_first_recorded(self):
        self.run_pass(1, CHAPTER_1)
        self.run_pass(2, CHAPTER_2)
        again = {"characters": [{"id": "mira", "look": [fact("Red hair in a braid")]}], "new_settings": [],
                 "settings": []}
        llm = self.run_pass(1, again)

        # The input no longer has chapter 1's details, and the setting only chapter 1 made is gone from chapter 1.
        self.assertNotIn("soot-marked", llm.calls[0][1])
        record = looks.load_looks(SLUG)
        self.assertEqual(record["kael"], [{"chapter": 2, "text": "A burn scar across the right hand"}])
        self.assertEqual(record["mira"], [{"chapter": 1, "text": "Red hair in a braid"}])
        anchor = looks.load_settings(SLUG)["the-gilded-anchor"]
        self.assertEqual((anchor["chapters_present"], anchor["first_seen"], anchor["look"]), ([2], 2, []))

    def test_an_answer_that_breaks_a_rule_is_sent_back_once(self):
        bad = {"characters": [{"id": "guard", "look": [fact("A dented helm")]}],
               "new_settings": [{"id": "The Gate!", "name": "the gate", "aliases": [], "description": "A gate.",
                                 "look": [], "evidence": "x"}],
               "settings": [{"id": "nowhere", "new_aliases": [], "look": []}]}
        llm = self.run_pass(1, bad, CHAPTER_1)
        self.assertEqual(llm.count("looks"), 2)
        for part in ("`guard` under `characters` is not in the list", "`The Gate!` is not a kebab-case slug",
                     "`nowhere` under `settings` is not a known setting"):
            self.assertIn(part, llm.calls[1][2])
        self.assertIn("kael", looks.load_looks(SLUG))

        # A second bad answer fails the pass, and the record and the chapter stay as they were.
        with self.assertRaises(LLMError):
            self.run_pass(2, bad, bad)
        self.assertEqual(looks.unread(SLUG), [2])
        self.assertNotIn("guard", looks.load_looks(SLUG))

        # A setting the record has is not new, and an id can't be new twice.
        self.run_pass(2, CHAPTER_2)
        twice = dict(CHAPTER_1["new_settings"][0], id="quay")
        problems = looks.validate_look_output({"characters": [], "settings": [],
                                               "new_settings": [CHAPTER_1["new_settings"][0], twice, twice]},
                                              {}, looks.load_settings(SLUG))
        self.assertEqual(len(problems), 2)
        self.assertTrue(any("already a setting" in p for p in problems) and any("more than once" in p for p in problems))

    def test_a_chapter_without_a_character_pass_is_refused(self):
        folder = lib.chapter_dir(SLUG, 3)
        folder.mkdir(parents=True)
        (folder / "text.md").write_text("# Chapter 3\n\nText.\n", encoding="utf-8")
        lib.save_chapter_meta(SLUG, 3, {"number": 3, "label": "Chapter 3", "title": "x", "word_count": 1, "status": "fetched"})
        with self.assertRaises(ValueError):
            self.run_pass(3, CHAPTER_1)
        self.assertEqual(looks.unread(SLUG), [1, 2])

    def test_a_detail_of_a_second_appearance_keeps_its_slug(self):
        armour = {"characters": [{"id": "kael", "look": [
            fact("Broad and soot-marked"),
            {"text": "Plate of black iron with a horned helm", "lasting": True, "appearance": "War Plate"},
            {"text": "The plate is dented at the shoulder", "lasting": False, "appearance": "war-plate"}]}],
            "new_settings": [], "settings": []}
        self.run_pass(1, armour)

        # The record keeps the appearance as a slug, however the pass wrote it, and no key for the everyday look.
        self.assertEqual(looks.load_looks(SLUG)["kael"], [
            {"chapter": 1, "text": "Broad and soot-marked"},
            {"chapter": 1, "text": "Plate of black iron with a horned helm", "appearance": "war-plate"},
            {"chapter": 1, "text": "The plate is dented at the shoulder", "lasting": False, "appearance": "war-plate"}])

        # The next chapter's input shows the slug in front of each of the appearance's details. A detail in the
        # words of an everyday one is kept when it is the appearance's.
        again = {"characters": [{"id": "kael", "look": [
            {"text": "Broad and soot-marked", "lasting": True, "appearance": "war-plate"},
            {"text": "Broad and soot-marked", "lasting": True, "appearance": ""}]}], "new_settings": [], "settings": []}
        llm = self.run_pass(2, again)
        self.assertEqual(looks.load_looks(SLUG)["kael"][3:],
                         [{"chapter": 2, "text": "Broad and soot-marked", "appearance": "war-plate"}])
        self.assertIn("look so far: Broad and soot-marked / [war-plate] Plate of black iron with a horned helm / "
                      "[war-plate] The plate is dented at the shoulder (that scene only)", llm.calls[0][1])

    def test_a_detail_keeps_a_quote_that_is_the_chapters_words(self):
        quoted = {"characters": [{"id": "kael", "look": [
            {"text": "Meets people at inns", "lasting": True, "quote": "kael met  Mira at the *Gilded Anchor*."},
            {"text": "Tall", "lasting": True, "quote": "Kael was as tall as a door."}]}],
            "new_settings": [{"id": "the-gilded-anchor", "name": "The Gilded Anchor", "aliases": [],
                              "description": "A harbour inn.", "evidence": "at the Gilded Anchor",
                              "look": [{"text": "An inn", "lasting": True, "quote": "Kael met Mira ... the Gilded Anchor."}]}],
            "settings": []}
        said: list[str] = []
        with mock.patch.object(looks, "run_pass", FakeLLM([quoted])):
            looks.look_pass(SLUG, 1, log=said.append)

        # A quote stands whatever its case, spacing and emphasis marks, and with a part left out. A quote that is
        # not in the chapter is dropped, its detail stays, and the log counts it. The parts around a gap stand
        # only in their order.
        self.assertFalse(looks.stands_in("the Gilded Anchor ... Kael met", "Kael met Mira at the Gilded Anchor."))
        self.assertFalse(looks.stands_in(None, "None of them saw it."))
        self.assertEqual(looks.load_looks(SLUG)["kael"], [
            {"chapter": 1, "text": "Meets people at inns", "quote": "kael met Mira at the *Gilded Anchor*."},
            {"chapter": 1, "text": "Tall"}])
        self.assertEqual(looks.load_settings(SLUG)["the-gilded-anchor"]["look"],
                         [{"chapter": 1, "text": "An inn", "quote": "Kael met Mira ... the Gilded Anchor."}])
        self.assertIn("chapter 1: 1 detail(s) kept without a quote", "\n".join(said))

    def test_reset_removes_the_record_and_every_pass(self):
        self.run_pass(1, CHAPTER_1)
        self.assertEqual(looks.reset(SLUG), 1)
        self.assertEqual((looks.load_looks(SLUG), looks.load_settings(SLUG), looks.unread(SLUG)), ({}, {}, [1, 2]))


class FakeClient(ComfyClient):
    """ComfyUI that writes a file for each save node of a graph and records the graphs it ran."""

    ran: list[dict] = []
    urls: set[str] = set()
    fail_at: int | None = None
    freed = 0

    def run(self, graph, timeout=900, log=None, report_every=600.0):
        if FakeClient.fail_at is not None and len(FakeClient.ran) >= FakeClient.fail_at:
            raise ComfyError("ComfyUI execution error: out of memory")
        FakeClient.ran.append(graph)
        FakeClient.urls.add(self.base_url)
        outputs = {}
        for node in ("save", "save_thumb"):
            prefix = graph[node]["inputs"]["filename_prefix"]
            sub, _, name = prefix.rpartition("/")
            path = self.output_dir / sub / f"{name}_00001_.webp"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"{node} {graph['sample']['inputs']['seed']}".encode())
            outputs[node] = {"images": [{"filename": path.name, "subfolder": sub, "type": "output"}]}
        return {"outputs": outputs, "status": {"completed": True}}

    def free(self, settle=2.0):
        FakeClient.freed += 1


class FakeServer:
    """ComfyServer that starts nothing. With `found` set, it finds a ComfyUI at that address."""

    started = 0
    found: str | None = None

    def __init__(self, url, log_path, log=print):
        self.url = url

    def __enter__(self):
        FakeServer.started += 1
        self.url = FakeServer.found or self.url
        return self

    def __exit__(self, *exc):
        pass


class ImageCase(LibraryCase):
    """LibraryCase with a look record, a fake LLM for the image pass and a fake ComfyUI."""

    def setUp(self):
        super().setUp()
        looks.save(SLUG, {"kael": [{"chapter": 1, "text": "Broad and soot-marked"},
                                   {"chapter": 1, "text": "A borrowed green cloak", "lasting": False}],
                          "guard": [{"chapter": 2, "text": "A dented helm"}]},
                   {"the-gilded-anchor": {"name": "The Gilded Anchor", "aliases": [], "description": "A harbour inn.",
                                          "chapters_present": [1, 2], "look": [{"chapter": 1, "text": "Low beams"}]},
                    "north-gate": {"name": "the north gate", "aliases": [], "description": "A city gate.",
                                   "chapters_present": [2], "look": [{"chapter": 2, "text": "Iron-bound oak"}]}})
        self.llm = FakeLLM()
        FakeClient.ran, FakeClient.fail_at, FakeClient.freed, FakeServer.started = [], None, 0, 0
        FakeClient.urls, FakeServer.found = set(), None
        for patch in (mock.patch.object(images, "run_pass", self.llm),
                      mock.patch.object(images, "ComfyClient", FakeClient),
                      mock.patch.object(images, "ComfyServer", FakeServer)):
            patch.start()
            self.addCleanup(patch.stop)
        self.log: list[str] = []

    def draw(self, **kwargs):
        return images.draw(SLUG, log=self.log.append, **kwargs)

    def said(self) -> str:
        return "\n".join(self.log)


# what a description of Kael goes by in ImageCase's look record, which is not the cloak of one scene
KAEL_DETAILS = [{"chapter": 1, "text": "Broad and soot-marked"}]
WAR_PLATE = {"chapter": 2, "text": "Black plate with a horned helm", "appearance": "war-plate",
             "quote": "The plate closed over him, black, and the helm grew horns."}


class PlanTest(ImageCase):
    def found(self):
        return images.subjects(lib.load_bible(SLUG), looks.load_looks(SLUG), looks.load_settings(SLUG))

    def test_a_draw_for_everyone_takes_the_described_subjects_the_policy_covers(self):
        # Mira is recurring, and her bible entry describes her though the text has given no look detail. The guard
        # is a one-off. The gate has scenes in one chapter. So the major character, the recurring one and the
        # setting of two chapters are drawn, in that order.
        todo = images.plan(lib.load_serial(SLUG), self.found(), set())
        self.assertEqual(todo, {"keys": ["characters/kael", "characters/mira", "settings/the-gilded-anchor"],
                                "undescribed": [], "left": 0, "kept": []})

        # A setting that qualifies waits while the text has given no look detail of it.
        bare = self.found()
        bare["settings/the-gilded-anchor"]["look"] = []
        waiting = images.plan(lib.load_serial(SLUG), bare, set())
        self.assertEqual((waiting["keys"], waiting["undescribed"]),
                         (["characters/kael", "characters/mira"], ["settings/the-gilded-anchor"]))

        # A subject that has an image is left out, and the limit leaves the rest for the next draw.
        self.assertEqual(images.plan(lib.load_serial(SLUG), self.found(), {"characters/kael"})["keys"],
                         ["characters/mira", "settings/the-gilded-anchor"])
        limited = images.plan(lib.load_serial(SLUG), self.found(), set(), limit=1)
        self.assertEqual((limited["keys"], limited["left"]), (["characters/kael"], 2))

        # serial.yaml image_policy widens both rules.
        wide = {"image_policy": {"characters_for": ["major", "one_off"], "setting_chapters": 1}}
        self.assertEqual(images.plan(wide, self.found(), set())["keys"],
                         ["characters/kael", "characters/guard", "settings/the-gilded-anchor", "settings/north-gate"])

    def test_a_second_appearance_is_a_subject_of_its_own(self):
        record_looks = looks.load_looks(SLUG)
        record_looks["kael"].append(dict(WAR_PLATE))
        looks.save(SLUG, record_looks, looks.load_settings(SLUG))
        found = self.found()

        # The character keeps its everyday details and names its other appearance. The appearance has the
        # character's fields, its own details and the everyday ones beside them.
        kael, plate = found["characters/kael"], found["characters/kael--war-plate"]
        self.assertEqual(([f["text"] for f in kael["look"]], kael["appearances"]),
                         (["Broad and soot-marked", "A borrowed green cloak"], ["war-plate"]))
        self.assertEqual((plate["id"], plate["of"], plate["appearance"], plate["name"], plate["importance"]),
                         ("kael--war-plate", "kael", "war-plate", "Kael, war plate", "major"))
        self.assertEqual((plate["look"], plate["everyday"]), ([WAR_PLATE], kael["look"]))
        self.assertNotIn("appearances", found["characters/mira"])

        # A draw for everyone leaves out an appearance that one chapter shows, and a named draw paints it.
        self.assertEqual(images.plan(lib.load_serial(SLUG), found, set())["keys"],
                         ["characters/kael", "characters/mira", "settings/the-gilded-anchor"])
        self.assertEqual(images.plan(lib.load_serial(SLUG), found, set(), named=["characters/kael--war-plate"])["keys"],
                         ["characters/kael--war-plate"])

        # With a detail from a second chapter, a draw for everyone takes the appearance right after its
        # character. serial.yaml image_policy sets how many chapters that needs.
        record_looks["kael"].append({"chapter": 1, "text": "The plate smokes", "appearance": "war-plate"})
        twice = images.subjects(lib.load_bible(SLUG), record_looks, looks.load_settings(SLUG))
        self.assertEqual(images.plan(lib.load_serial(SLUG), twice, set())["keys"],
                         ["characters/kael", "characters/kael--war-plate", "characters/mira", "settings/the-gilded-anchor"])
        self.assertEqual(images.plan({"image_policy": {"appearance_chapters": 1}}, found, set())["keys"][:2],
                         ["characters/kael", "characters/kael--war-plate"])

        # A character whose id reads like the appearance's keeps the key. The appearance is then no subject, and
        # its details stay with the everyday look, so the page still shows them.
        bible = lib.load_bible(SLUG)
        bible["characters"]["kael--war-plate"] = dict(CHARACTERS["guard"], name="Plate")
        taken = images.subjects(bible, record_looks, {})
        self.assertEqual((taken["characters/kael--war-plate"]["name"], "appearances" in taken["characters/kael"]),
                         ("Plate", False))
        self.assertEqual([f["text"] for f in taken["characters/kael"]["look"][-2:]],
                         [WAR_PLATE["text"], "The plate smokes"])

    def test_named_subjects_are_drawn_whatever_the_policy_says(self):
        found = self.found()
        todo = images.plan({}, found, {"characters/kael"}, named=["characters/mira", "characters/kael", "settings/north-gate"])
        self.assertEqual((todo["keys"], todo["kept"]), (["characters/mira", "settings/north-gate"], ["characters/kael"]))
        again = images.plan({}, found, {"characters/kael"}, named=["characters/kael"], redraw=True)
        self.assertEqual((again["keys"], again["kept"]), (["characters/kael"], []))
        with self.assertRaises(ComfyError):
            images.plan({}, found, set(), named=["characters/nobody"])

    def test_an_id_that_cannot_name_a_file_is_no_subject(self):
        bible = {"characters": {"../x": dict(CHARACTERS["kael"]), "kael": dict(CHARACTERS["kael"])}}
        self.assertEqual(list(images.subjects(bible, {}, {"Bad Id": {"name": "x"}})), ["characters/kael"])
        for bad in ("characters/../x", "voices/kael", "characters/", "kael"):
            with self.assertRaises(ValueError):
                images.split_key(bad)


class DrawTest(ImageCase):
    def test_a_dry_run_describes_and_paints_nothing(self):
        briefs = self.draw(dry_run=True)
        self.assertEqual([b["id"] for b in briefs], ["characters/kael", "characters/mira", "settings/the-gilded-anchor"])
        self.assertEqual((FakeClient.ran, FakeServer.started), ([], 0))

        # The pass gets the serial, the bible's entry with its facts and each look detail with its chapter. A
        # character without a look detail is described from its entry alone. The pass is told of no style,
        # because one description serves them all.
        text = self.llm.calls[0][1]
        self.assertNotIn("style", text)
        for part in ("# Images for Demo by A. Writer", "tags: Fantasy", "blurb: A smith goes to war.",
                     "## characters/kael", "kind: character",
                     "importance: major", "facts:\n- chapter 2: Has a grey beard.",
                     "- chapter 1: Broad and soot-marked",
                     "- chapter 1 (that scene only): A borrowed green cloak",
                     "## characters/mira", "description: A courier.", "facts:\n- (none)",
                     "look:\n- (the text has given none yet)", "## settings/the-gilded-anchor",
                     "scenes in chapters: 1, 2"):
            self.assertIn(part, text)
        cache = images.load_briefs(SLUG)
        self.assertEqual(cache["briefs"]["characters/kael"],
                         {"prompt": "Picture 1 of characters/kael.", "facts": 2,
                          "look": images.look_digest(looks.load_looks(SLUG)["kael"]), "details": KAEL_DETAILS})

        # The library has no style yet, so the draw makes the default one, and the style pass writes its text
        # from its name. The library keeps the text, and the serial's own file has none.
        self.assertEqual(self.llm.calls[1][:2], ("style", "# New style: painterly\n\n## Styles the library has\n- (none yet)\n"))
        self.assertEqual(images.load_styles(), {"painterly": "Style 1."})
        self.assertEqual(lib.load_yaml(lib.LIBRARY / "_styles.yaml"), {"styles": {"painterly": "Style 1."}})
        self.assertEqual(list(lib.load_yaml(images.images_dir(SLUG) / "_briefs.yaml")), ["briefs"])

        # A second run finds the descriptions and the style's text and asks nothing.
        self.draw(dry_run=True)
        self.assertEqual((self.llm.count("images"), self.llm.count("style")), (1, 1))

    def test_an_appearance_is_described_and_painted_apart_from_the_everyday_look(self):
        record_looks = looks.load_looks(SLUG)
        record_looks["kael"].append(dict(WAR_PLATE))
        looks.save(SLUG, record_looks, looks.load_settings(SLUG))
        self.draw(characters=["kael", "kael--war-plate"], candidates=1)
        text = self.llm.calls[0][1]
        everyday, plate = text.split("## characters/kael--war-plate")

        # The everyday portrait is told of the other appearance and gets none of its details. The appearance
        # gets its own details first and the everyday ones after them.
        self.assertIn("other appearances, each with a picture of its own: war plate", everyday)
        self.assertNotIn("Black plate", everyday)
        self.assertIn("name: Kael, war plate\nappearance: war plate\n", plate)
        self.assertEqual((everyday.count("facts:"), plate.count("facts:")), (1, 0))
        self.assertIn("look in this appearance:\n- chapter 2: Black plate with a horned helm\n"
                      "everyday look:\n- chapter 1: Broad and soot-marked", plate)

        # Each has a record and files of its own, and each record keeps the passages its description saw.
        record = images.load_record(SLUG, "characters/kael--war-plate", "painterly")
        self.assertEqual((record["id"], record["candidates"][0]["image"]),
                         ("kael--war-plate", "images/painterly/characters/kael--war-plate/1000.webp"))
        self.assertEqual(record["basis"]["details"],
                         [{"chapter": 2, "text": WAR_PLATE["text"], "quote": WAR_PLATE["quote"]}])
        self.assertEqual(images.load_record(SLUG, "characters/kael", "painterly")["basis"]["details"], KAEL_DETAILS)

        # The bible page lists the appearance under its character, with its details, its image and the passages.
        kael = next(c for c in views.bible(SLUG)["characters"] if c["id"] == "kael")
        self.assertEqual([f["text"] for f in kael["look"]], ["Broad and soot-marked", "A borrowed green cloak"])
        shown = kael["appearances"][0]
        self.assertEqual((shown["id"], shown["appearance"], shown["name"], shown["look"]),
                         ("kael--war-plate", "war-plate", "Kael, war plate", [WAR_PLATE]))
        self.assertEqual((shown["images"]["painterly"]["seed"], shown["images"]["painterly"]["details"]),
                         (1000, [{"chapter": 2, "text": WAR_PLATE["text"], "quote": WAR_PLATE["quote"]}]))
        self.assertEqual(kael["images"]["painterly"]["details"], KAEL_DETAILS)

    def test_a_draw_files_the_first_candidate_of_each_subject(self):
        filed = self.draw(candidates=2)
        self.assertEqual([r["id"] for r in filed], ["kael", "mira", "the-gilded-anchor"])
        self.assertEqual(FakeServer.started, 1)

        # Each candidate is one prompt with its own seed, in the size of its kind, from the style, the framing
        # and the description.
        self.assertEqual([g["sample"]["inputs"]["seed"] for g in FakeClient.ran], [1000, 1001] * 3)
        first, place = FakeClient.ran[0], FakeClient.ran[4]
        self.assertEqual(first["text"]["inputs"]["prompt"],
                         f"Style 1. {images.FRAMING['characters']} Picture 1 of characters/kael.")
        self.assertEqual((first["latent"]["inputs"]["width"], first["latent"]["inputs"]["height"]), (896, 1152))
        self.assertEqual((place["latent"]["inputs"]["width"], place["latent"]["inputs"]["height"]), (1344, 768))
        self.assertEqual(first["save"]["inputs"]["filename_prefix"], "images/demo/painterly/characters/kael/s1000")
        self.assertEqual(first["unet"]["inputs"]["unet_name"], IMAGE_MODELS["qwen21"]["unet"])

        # The record names the candidates by their place in the serial's folder, and the files left ComfyUI's.
        record = images.load_record(SLUG, "characters/kael", "painterly")
        self.assertEqual((record["status"], record["seed"], record["chosen"], record["model"]), ("auto", 1000, 0, "qwen21"))
        self.assertEqual(record["basis"], {"facts": 2, "look": images.look_digest(looks.load_looks(SLUG)["kael"]),
                                           "details": KAEL_DETAILS})
        self.assertEqual(FakeClient.urls, {"http://127.0.0.1:8188"})
        self.assertEqual(record["candidates"], [
            {"seed": 1000, "image": "images/painterly/characters/kael/1000.webp", "thumb": "images/painterly/characters/kael/1000.thumb.webp"},
            {"seed": 1001, "image": "images/painterly/characters/kael/1001.webp", "thumb": "images/painterly/characters/kael/1001.thumb.webp"}])
        folder = lib.serial_dir(SLUG)
        self.assertEqual((folder / "images/painterly/characters/kael/1001.webp").read_bytes(), b"save 1001")
        self.assertEqual((folder / "images/painterly/characters/kael/1001.thumb.webp").read_bytes(), b"save_thumb 1001")
        self.assertEqual([p for p in (self.root / "output").rglob("*") if p.is_file()], [])

        # Everyone the policy covers now has an image, so the next draw does nothing.
        self.assertEqual(self.draw(), [])
        self.assertIn("nothing to draw", self.said())
        self.assertEqual(len(FakeClient.ran), 6)

    def test_a_redraw_keeps_the_old_round_and_starts_at_a_new_seed(self):
        self.draw(characters=["kael"], candidates=2)
        self.assertEqual(self.draw(characters=["kael"]), [])
        self.assertIn("already drawn, kept", self.said())

        # The description is cached and the text gave nothing new, so the redraw asks no LLM.
        self.draw(characters=["kael"], redraw=True, candidates=1, note="too old", image_model="krea2")
        self.assertEqual(self.llm.count("images"), 1)
        record = images.load_record(SLUG, "characters/kael", "painterly")
        self.assertEqual((record["seed"], record["model"], [c["seed"] for c in record["candidates"]]), (1002, "krea2", [1002]))
        old = record["history"][0]
        self.assertEqual(([c["seed"] for c in old["candidates"]], old["why_replaced"], old["model"]), ([1000, 1001], "too old", "qwen21"))
        self.assertEqual(FakeClient.ran[-1]["unet"]["inputs"]["unet_name"], IMAGE_MODELS["krea2"]["unet"])

        # A new detail from the text makes the next redraw ask for the description again, in the same style.
        record_looks, places = looks.load_looks(SLUG), looks.load_settings(SLUG)
        record_looks["kael"].append({"chapter": 2, "text": "A burn scar"})
        looks.save(SLUG, record_looks, places)
        self.draw(characters=["kael"], redraw=True, candidates=1)
        self.assertEqual((self.llm.count("images"), self.llm.count("style")), (2, 1))
        latest = images.load_record(SLUG, "characters/kael", "painterly")
        self.assertEqual((latest["basis"], latest["seed"], len(latest["history"])),
                         ({"facts": 3, "look": images.look_digest(record_looks["kael"]),
                           "details": KAEL_DETAILS + [{"chapter": 2, "text": "A burn scar"}]}, 1003, 2))
        self.assertTrue(latest["prompt"].startswith("Style 1. "))

        # A chapter read again can change a detail and keep the count. The description is asked for again then too.
        record_looks["kael"][0]["text"] = "Lean and silver-haired"
        looks.save(SLUG, record_looks, places)
        self.draw(characters=["kael"], redraw=True, candidates=1)
        self.assertEqual(self.llm.count("images"), 3)
        self.assertIn("- chapter 1: Lean and silver-haired", self.llm.calls[-1][1])

    def test_a_seed_that_is_used_does_not_paint_over_its_candidate(self):
        self.draw(characters=["kael"], candidates=2)
        folder = lib.serial_dir(SLUG) / "images/painterly/characters/kael"
        old = (folder / "1000.webp").stat().st_mtime_ns

        # A candidate's file is named by its seed, so a redraw from a used seed starts at the first free one.
        for asked in (1000, 1001, 999):
            self.draw(characters=["kael"], redraw=True, candidates=2, seed0=asked)
        record = images.load_record(SLUG, "characters/kael", "painterly")
        rounds = [[c["seed"] for c in r["candidates"]] for r in record["history"]]
        rounds.append([c["seed"] for c in record["candidates"]])
        self.assertEqual(rounds, [[1000, 1001], [1002, 1003], [1004, 1005], [1006, 1007]])
        self.assertEqual((folder / "1000.webp").stat().st_mtime_ns, old)
        self.assertIn("a candidate has a seed from 1000 on already, so the draw starts at 1002", self.said())

        # A seed range that is free is used as asked.
        self.draw(characters=["kael"], redraw=True, candidates=1, seed0=5000)
        self.assertEqual(images.load_record(SLUG, "characters/kael", "painterly")["seed"], 5000)

    def test_the_prompts_go_to_the_comfyui_the_server_found(self):
        FakeServer.found = "http://100.64.0.9:8188"
        self.draw(characters=["kael"], candidates=1)
        self.assertEqual((FakeClient.urls, FakeClient.freed), ({"http://100.64.0.9:8188"}, 1))

    def test_a_draw_needs_a_candidate(self):
        with self.assertRaises(ComfyError):
            self.draw(characters=["kael"], candidates=0)
        self.assertEqual((self.llm.calls, FakeClient.ran), ([], []))

    def test_a_description_of_your_own_replaces_the_pass(self):
        self.draw(characters=["mira"], prompt="  A wiry courier\n with red hair. ", candidates=1, seed0=7)
        self.assertEqual(self.llm.count("images"), 0)
        record = images.load_record(SLUG, "characters/mira", "painterly")
        self.assertEqual((record["brief"], record["seed"]), ("A wiry courier with red hair.", 7))
        # The style is the library's first, which has no text before this draw, so the style pass writes it.
        self.assertEqual(record["prompt"], f"Style 1. {images.FRAMING['characters']} A wiry courier with red hair.")

        # The text's later details don't replace a description written by hand, and a fresh one is asked for by name.
        record_looks, places = looks.load_looks(SLUG), looks.load_settings(SLUG)
        record_looks["mira"] = [{"chapter": 2, "text": "A red braid"}]
        looks.save(SLUG, record_looks, places)
        self.draw(characters=["mira"], redraw=True, candidates=1)
        self.assertEqual([kind for kind, _, _ in self.llm.calls], ["style"])
        self.draw(characters=["mira"], redraw=True, candidates=1, redo_brief=True)
        self.assertEqual(self.llm.count("images"), 1)
        with self.assertRaises(ComfyError):
            self.draw(characters=["mira", "kael"], redraw=True, prompt="One description")

    def test_the_serial_sets_the_model_and_the_draw_the_style(self):
        serial = lib.load_serial(SLUG)
        serial.update(image_model="krea2")
        lib.save_serial(SLUG, serial)
        self.draw(characters=["kael"], candidates=1, style_text="Woodcut.")
        # The text that came with the draw is the style's, so no style pass writes one.
        self.assertEqual((images.load_styles(), self.llm.count("style")), ({"painterly": "Woodcut."}, 0))
        graph = FakeClient.ran[0]
        self.assertEqual(graph["text"]["class_type"], "CLIPTextEncode")
        self.assertTrue(graph["text"]["inputs"]["text"].startswith("Woodcut. "))
        with self.assertRaises(ComfyError):
            self.draw(characters=["mira"], image_model="dalle")

    def test_a_draw_that_is_given_a_style_keeps_it_for_later_draws(self):
        self.draw(characters=["kael"], candidates=1)
        self.assertEqual(images.load_styles(), {"painterly": "Style 1."})

        # The given text replaces the one the style pass wrote, for this draw and in the library's list. The
        # description stays, because the style is not part of it.
        self.draw(characters=["kael"], redraw=True, candidates=1, style_text="  Ink and\n wash. ")
        self.assertEqual(self.llm.count("images"), 1)
        self.assertTrue(FakeClient.ran[-1]["text"]["inputs"]["prompt"].startswith("Ink and wash. "))
        self.assertEqual(images.load_styles(), {"painterly": "Ink and wash."})
        self.assertEqual(images.load_record(SLUG, "characters/kael", "painterly")["style"], "Ink and wash.")

        # A later draw without a style uses the kept one, and no style pass writes another.
        self.draw(characters=["mira"], candidates=1)
        self.assertEqual(self.llm.count("style"), 1)
        self.assertTrue(FakeClient.ran[-1]["text"]["inputs"]["prompt"].startswith("Ink and wash. "))

    def test_a_second_style_has_images_of_its_own_from_the_same_descriptions(self):
        self.draw(characters=["kael"], candidates=1)
        before = images.load_record(SLUG, "characters/kael", "painterly")
        self.draw(style="anime", style_text="Cel shading.", candidates=1)

        # A draw for everyone in the new style takes every subject, also the one the first style has. It asks
        # the image pass only for the descriptions no draw has asked for, and no style pass, because the
        # style's text came with the draw.
        self.assertEqual(list(images.records(SLUG, "anime")),
                         ["characters/kael", "characters/mira", "settings/the-gilded-anchor"])
        self.assertEqual((self.llm.count("images"), self.llm.last("images").count("\n## ")), (2, 2))
        self.assertEqual(self.llm.count("style"), 1)

        # Its records and files are under its name, in its text, from the description the first style has. The
        # first style's image and the order of the styles stay.
        anime = images.load_record(SLUG, "characters/kael", "anime")
        self.assertEqual((anime["brief"], anime["style"], anime["seed"], anime["candidates"][0]["image"]),
                         (before["brief"], "Cel shading.", 1000, "images/anime/characters/kael/1000.webp"))
        self.assertEqual(FakeClient.ran[1]["save"]["inputs"]["filename_prefix"], "images/demo/anime/characters/kael/s1000")
        self.assertEqual(images.load_record(SLUG, "characters/kael", "painterly"), before)
        self.assertEqual(images.load_styles(), {"painterly": "Style 1.", "anime": "Cel shading."})

        # A draw that names no style paints in the first, and a pick names the style whose image it files.
        self.draw(characters=["mira"], candidates=2)
        self.assertEqual(list(images.records(SLUG, "painterly")), ["characters/kael", "characters/mira"])
        picked = images.pick_image(SLUG, "characters/mira", style="anime", approve=True)
        self.assertEqual((picked["status"], images.load_record(SLUG, "characters/mira", "painterly")["status"]),
                         ("approved", "auto"))
        with self.assertRaises(FileNotFoundError):
            images.pick_image(SLUG, "settings/the-gilded-anchor", style="painterly")

        # A name that would not be a folder of its own is refused before anything is asked or painted.
        for bad in ("characters", "../x", "Film Still"):
            with self.assertRaises(ComfyError):
                self.draw(style=bad)
        self.assertEqual(self.llm.count("images"), 2)

        # A new style needs its text. A draw that asks no LLM can't get one, also when every description is
        # there. Nothing is painted, and the style is not made.
        painted = len(FakeClient.ran)
        with self.assertRaises(ComfyError) as failed:
            self.draw(style="ink-wash", briefed=True)
        self.assertIn("the style ink-wash has no text yet", str(failed.exception))
        self.assertEqual((len(FakeClient.ran), list(images.load_styles())), (painted, ["painterly", "anime"]))

        # Any other draw has the style pass write the text from the style's name, with the library's styles
        # beside it, and no image pass, because every description is there. The library keeps the text.
        self.draw(style="ink-wash", characters=["kael"], candidates=1)
        self.assertEqual((self.llm.count("images"), self.llm.count("style")), (2, 2))
        self.assertEqual(self.llm.last("style"), "# New style: ink wash\n\n## Styles the library has\n"
                                                 "- painterly: Style 1.\n- anime: Cel shading.\n")
        self.assertEqual(images.load_styles(), {"painterly": "Style 1.", "anime": "Cel shading.", "ink-wash": "Style 2."})
        self.assertTrue(FakeClient.ran[-1]["text"]["inputs"]["prompt"].startswith("Style 2. "))
        self.assertEqual(images.load_record(SLUG, "characters/kael", "ink-wash")["style"], "Style 2.")

        # A text is kept also when the draw finds nothing to draw.
        self.assertEqual(self.draw(style="anime", style_text="Flat colours."), [])
        self.assertEqual(images.load_styles()["anime"], "Flat colours.")

    def test_every_serial_paints_in_the_librarys_styles(self):
        other = "second"
        lib.save_serial(other, {"title": "Second", "author": "B. Writer"})
        lib.save_bible(other, {"characters": {"vey": dict(CHARACTERS["kael"], name="Vey")}, "pronunciations": {}})
        self.draw(characters=["kael"], candidates=1, style="film", style_text="A film still.")
        self.draw(characters=["kael"], candidates=1, style="anime")

        # A serial that has drawn nothing has the library's styles from the start, with their texts. A draw of
        # it that names none paints in the library's first, and no style pass runs for a style that has a text.
        shown = views.bible(other)["draw"]["styles"]
        self.assertEqual(shown, [{"name": "film", "text": "A film still.", "drawn": False, "ready": 1},
                                 {"name": "anime", "text": "Style 1.", "drawn": False, "ready": 1}])
        images.draw(other, candidates=1, log=self.log.append)
        images.draw(other, candidates=1, style="anime", log=self.log.append)
        self.assertEqual(self.llm.count("style"), 1)
        self.assertEqual({name: images.load_record(other, "characters/vey", name)["style"] for name in ("film", "anime")},
                         {"film": "A film still.", "anime": "Style 1."})

        # A serial's own first style is the first of the library's that it has an image in. A style of another
        # serial doesn't show on its page as one it has drawn.
        lib.save_serial("third", {"title": "Third"})
        lib.save_bible("third", {"characters": {"ona": dict(CHARACTERS["mira"], name="Ona")}, "pronunciations": {}})
        images.draw("third", candidates=1, style="anime", log=self.log.append)
        self.assertEqual([images.first_style(s) for s in (SLUG, other, "third", "fourth")],
                         ["film", "film", "anime", "film"])
        self.assertEqual([(s["name"], s["drawn"]) for s in views.bible("third")["draw"]["styles"]],
                         [("film", False), ("anime", True)])

        # A text that a draw of one serial sets is the text of the next draw of another.
        images.draw(other, characters=["vey"], redraw=True, candidates=1, style="film", style_text="Grainy film.",
                    log=self.log.append)
        self.draw(characters=["kael"], redraw=True, candidates=1, style="film")
        self.assertEqual(images.load_record(SLUG, "characters/kael", "film")["style"], "Grainy film.")

    def test_a_style_the_list_lacks_keeps_the_text_its_images_were_painted_with(self):
        # A library from before it had one list of styles: the serial has images in a style, each record has
        # the text it was painted with, and the library's list has nothing.
        self.draw(characters=["kael"], candidates=2, style="film", style_text="An old film still.")
        images.styles_path().unlink()
        self.assertEqual((images.load_styles(), images.drawn_styles(SLUG)), ({}, ["film"]))

        # The serial's own style is still its first: a pick and a count without a style's name go by it, and
        # the page shows it as drawn, without a text.
        self.assertEqual((images.first_style(SLUG), to_draw(SLUG)), ("film", 2))
        self.assertEqual(images.pick_image(SLUG, "characters/kael", seed=1001)["seed"], 1001)
        self.assertEqual(views.bible(SLUG)["draw"]["styles"], [{"name": "film", "text": None, "drawn": True, "ready": 2}])

        # A draw in it paints with the text of the images it has, also where no LLM runs, and no style pass
        # writes another. The library's list has the text from then on.
        self.draw(characters=["mira"], dry_run=True)
        filed = self.draw(characters=["mira"], candidates=1, briefed=True)
        self.assertEqual((filed[0]["style"], self.llm.count("style")), ("An old film still.", 0))
        self.assertEqual(images.load_styles(), {"film": "An old film still."})

        # A style nothing was painted in has no such text, so the style pass writes it.
        self.draw(characters=["kael"], candidates=1, style="anime")
        self.assertEqual((self.llm.count("style"), images.load_styles()["anime"]), (1, "Style 1."))

    def test_a_draw_keeps_what_another_job_did_to_the_styles_meanwhile(self):
        # Where the app runs its jobs itself, a draw and a style job work in one copy of the library. A style
        # that is made, and a text that is changed, while the draw's image pass runs stay when the draw then
        # keeps the text of its own style, and the style pass sees them.
        images.save_styles({"film": "An old film still."})

        def edits_first(system_prompt, user_text, schema, **kwargs):
            if "images" in schema["properties"]:
                images.set_style("film", "An edited film still.")
                images.set_style("noir", "Deep shadows.")
            return self.llm(system_prompt, user_text, schema, **kwargs)

        with mock.patch.object(images, "run_pass", edits_first):
            self.draw(characters=["kael"], candidates=1, style="ink")
        self.assertEqual(images.load_styles(), {"film": "An edited film still.", "noir": "Deep shadows.", "ink": "Style 1."})
        self.assertIn("- film: An edited film still.\n- noir: Deep shadows.\n", self.llm.last("style"))

        # On one machine a style job waits for a running draw, of any serial, and for a draw that was started
        # outside the app. Beside any other job it starts.
        from serial_audio.web.jobs import JobManager
        m = JobManager(state_dir=self.root / "state", autostart=False)
        self.addCleanup(m._lock_file.close)
        style = {**job("style", slug=None), "heavy": False, "title": "Style text · film"}
        drawing = {**job("draw", slug="other"), "heavy": True, "title": "Draw · everyone who needs an image"}
        self.assertEqual(m._blocker(style, [drawing], [], False, 0.0),
                         "waiting for Draw · everyone who needs an image, which works with the library's styles")
        self.assertIsNone(m._blocker(style, [{**drawing, "kind": "render"}], [], False, 0.0))
        m.external = [{"kind": "draw", "heavy": True, "pid": 1}]
        self.assertIn("an outside draw", m._blocker(style, [], [], False, 0.0))

    def test_a_file_that_is_no_list_of_styles_reads_as_empty(self):
        for data in (None, [], "film", {"styles": ["film"]}, {"film": "A film still."}):
            self.assertEqual(images.read_styles(data), {}, data)
        kept = images.read_styles({"styles": {"film": "A film still.", "characters": "x", "Bad Name": "x",
                                              "empty": " ", "count": 3, "ink-wash": "Ink."}})
        self.assertEqual(kept, {"film": "A film still.", "ink-wash": "Ink."})

    def test_the_style_pass_must_return_a_text(self):
        with mock.patch.object(images, "run_pass", lambda *a, **k: PassResult(data={"text": " \n "}, backend="fake",
                                                                              model="fake", cost_estimate_usd=0.0)):
            with self.assertRaises(LLMError):
                images.style_pass("film", {})
        self.assertEqual(images.load_styles(), {})

    def test_a_briefed_draw_asks_no_llm(self):
        # The stage that paints runs where no LLM does. It paints what has a description and leaves the rest.
        self.draw(characters=["kael"], dry_run=True)
        filed = self.draw(characters=["kael", "mira"], briefed=True, candidates=1)
        self.assertEqual(([r["id"] for r in filed], self.llm.count("images")), (["kael"], 1))
        self.assertIn("no description yet, left for the next draw: characters/mira", self.said())

        # With nothing left to paint, it doesn't reach for ComfyUI at all.
        started = FakeServer.started
        self.assertEqual(self.draw(characters=["mira"], briefed=True), [])
        self.assertEqual(FakeServer.started, started)

    def test_a_failure_keeps_the_subjects_painted_before_it(self):
        FakeClient.fail_at = 2
        with self.assertRaises(ComfyError):
            self.draw(candidates=2)
        self.assertEqual(list(images.records(SLUG, "painterly")), ["characters/kael"])
        # ComfyUI is asked to unload once, at the end, so the next job has the card
        self.assertEqual(FakeClient.freed, 1)

    def test_no_image_is_painted_beside_a_breeze_server(self):
        with mock.patch.object(machine, "breeze_server_pids", lambda: [4242]):
            with self.assertRaises(ComfyError) as caught:
                self.draw(characters=["kael"])
        self.assertIn("4242", str(caught.exception))
        self.assertEqual((FakeClient.ran, FakeServer.started), ([], 0))

    def test_the_pass_must_describe_every_subject(self):
        self.llm.drop = {"settings/the-gilded-anchor"}
        with self.assertRaises(LLMError):
            self.draw(dry_run=True)
        self.assertEqual((images.load_briefs(SLUG)["briefs"], images.load_styles()), ({}, {}))


class StyleTest(ImageCase):
    """ImageCase with a second serial, `second`, which has one major character."""

    def setUp(self):
        super().setUp()
        lib.save_serial("second", {"title": "Second", "author": "B. Writer"})
        lib.save_bible("second", {"characters": {"vey": dict(CHARACTERS["kael"], name="Vey")}, "pronunciations": {}})

    def draw_second(self, **kwargs):
        return images.draw("second", log=self.log.append, candidates=1, **kwargs)

    def test_a_style_gets_its_text_by_name(self):
        self.assertEqual(images.set_style("film", "  A film\n still. "), {"film": "A film still."})
        images.set_style("anime", "Cel shading.")

        # A new text keeps the style's place in the list.
        self.assertEqual(images.set_style("film", "Grainy film."), {"film": "Grainy film.", "anime": "Cel shading."})
        for name, text in (("Film Still", "x"), ("settings", "x"), ("film", " \n "), ("", "x")):
            with self.assertRaises(ValueError, msg=(name, text)):
                images.set_style(name, text)
        self.assertEqual(images.load_styles(), {"film": "Grainy film.", "anime": "Cel shading."})

    def test_a_rename_moves_the_images_of_every_serial(self):
        self.draw(characters=["kael"], candidates=2, style="film", style_text="A film still.")
        self.draw(characters=["kael"], candidates=1, style="film", redraw=True)
        self.draw(characters=["kael"], candidates=1, style="anime", style_text="Cel shading.")
        self.draw_second(style="film")
        before = images.load_record(SLUG, "characters/kael", "film")
        briefs = images.load_briefs(SLUG)
        self.assertEqual(images.rename_style("film", "noir", log=self.log.append), [SLUG, "second"])
        self.assertIn("demo: 1 image record(s) moved from the style film to noir", self.said())

        # The style keeps its place and its text in the library's list, and the descriptions stay.
        self.assertEqual(images.load_styles(), {"noir": "A film still.", "anime": "Cel shading."})
        self.assertEqual(images.load_briefs(SLUG), briefs)

        # Each record is under the new name. Its candidates, also those of its earlier round, name files that
        # are there, and the rest of it is as it was.
        folder = lib.serial_dir(SLUG)
        record = images.load_record(SLUG, "characters/kael", "noir")
        self.assertEqual([c["image"] for c in record["candidates"]], ["images/noir/characters/kael/1002.webp"])
        self.assertEqual([c["thumb"] for c in record["history"][0]["candidates"]],
                         ["images/noir/characters/kael/1000.thumb.webp", "images/noir/characters/kael/1001.thumb.webp"])
        for batch in [record] + record["history"]:
            for cand in batch["candidates"]:
                self.assertTrue((folder / cand["image"]).is_file() and (folder / cand["thumb"]).is_file(), cand)
        plain = {k: v for k, v in record.items() if k not in ("candidates", "history")}
        self.assertEqual(plain, {k: v for k, v in before.items() if k not in ("candidates", "history")})
        self.assertFalse((folder / "images" / "film").exists())
        self.assertEqual(images.load_record("second", "characters/vey", "noir")["candidates"][0]["image"],
                         "images/noir/characters/vey/1000.webp")

        # The other style's images stay, and the page shows both under their names.
        self.assertEqual(images.load_record(SLUG, "characters/kael", "anime")["candidates"][0]["image"],
                         "images/anime/characters/kael/1000.webp")
        b = views.bible(SLUG)
        kael = next(c for c in b["characters"] if c["id"] == "kael")
        self.assertEqual([(s["name"], s["drawn"]) for s in b["draw"]["styles"]], [("noir", True), ("anime", True)])
        self.assertRegex(kael["images"]["noir"]["url"], r"^/media/lib/demo/images/noir/characters/kael/1002\.webp\?v=\d+$")

        # A rename is refused, and changes nothing, for a style nothing has, for a name the library's list
        # has, for the same name and for a name that names no folder.
        for name, new in (("film", "ink"), ("noir", "anime"), ("noir", "noir"), ("noir", "Bad Name"), ("noir", "characters")):
            with self.assertRaises(ValueError, msg=(name, new)):
                images.rename_style(name, new)
        self.assertEqual(list(images.load_styles()), ["noir", "anime"])
        self.assertTrue(images.drawn_in(SLUG, "noir") and images.drawn_in("second", "noir"))

    def test_a_rename_in_one_serial_moves_only_its_images(self):
        self.draw(characters=["kael"], candidates=1, style="film", style_text="A film still.")
        self.draw_second(style="film")
        images.set_style("painterly", "Visible brushwork.")

        # The serial's images go under the other style's name, and the library's list and the other serial's
        # images stay. The serial's first style is then the one it has images in.
        self.assertEqual(images.rename_style("film", "painterly", slug="second", log=self.log.append), ["second"])
        self.assertEqual(images.load_styles(), {"film": "A film still.", "painterly": "Visible brushwork."})
        self.assertEqual([images.drawn_in(s, name) for s, name in ((SLUG, "film"), ("second", "film"), ("second", "painterly"))],
                         [True, False, True])
        self.assertEqual(images.load_record("second", "characters/vey", "painterly")["candidates"][0]["image"],
                         "images/painterly/characters/vey/1000.webp")
        self.assertEqual((images.first_style("second"), images.first_style(SLUG)), ("painterly", "film"))

        # It is refused for a serial that has no image in the style, for one that has images under the new
        # name, and for a serial the library doesn't have.
        with self.assertRaises(ValueError) as none:
            images.rename_style("film", "painterly", slug="second")
        self.assertIn("second has no images in the style film", str(none.exception))
        self.draw_second(style="film")
        for slug in ("second", "nope"):
            with self.assertRaises(ValueError, msg=slug):
                images.rename_style("film", "painterly", slug=slug)
        self.assertTrue(images.drawn_in("second", "film") and images.drawn_in("second", "painterly"))

    def test_a_rename_that_was_cut_short_is_finished_by_the_next(self):
        self.draw(characters=["kael"], candidates=1, style="film", style_text="A film still.")
        self.draw_second(style="film")

        # The first run renamed the style in the list and moved one serial's images. The next one moves the
        # other serial's, and a third finds nothing left with the old name.
        images.save_styles({"noir": "A film still."})
        images.rename_style("film", "noir", slug=SLUG, log=self.log.append)
        self.assertEqual(images.rename_style("film", "noir", log=self.log.append), ["second"])
        self.assertEqual((images.load_styles(), images.drawn_in("second", "noir"), images.drawn_in("second", "film")),
                         ({"noir": "A film still."}, True, False))
        with self.assertRaises(ValueError):
            images.rename_style("film", "noir")

    def test_a_serial_paints_with_its_own_text_of_a_style(self):
        self.draw(characters=["kael"], candidates=1, style_text="Visible brushwork.")
        self.draw_second()

        # A text that comes as the serial's own is kept with the serial, and the library's text stays. The
        # serial paints with its own from that draw on, and the other serial with the library's.
        self.draw(characters=["kael"], redraw=True, candidates=1, style_text=" Cosmic blues\n and violets. ",
                  style_own=True)
        self.assertEqual((images.load_own_styles(SLUG), images.load_own_styles("second"), images.load_styles()),
                         ({"painterly": "Cosmic blues and violets."}, {}, {"painterly": "Visible brushwork."}))
        self.assertEqual(images.load_record(SLUG, "characters/kael", "painterly")["style"], "Cosmic blues and violets.")
        self.draw(characters=["mira"], candidates=1)
        self.assertTrue(FakeClient.ran[-1]["text"]["inputs"]["prompt"].startswith("Cosmic blues and violets. "))
        self.draw_second(characters=["vey"], redraw=True)
        self.assertEqual(images.load_record("second", "characters/vey", "painterly")["style"], "Visible brushwork.")

        # A new text of the library's reaches the other serial and not this one, also where no LLM runs. The
        # page has the text the serial paints with, and beside a text of the serial's own the library's.
        self.draw_second(characters=["vey"], redraw=True, style_text="Thick oils.")
        self.draw(characters=["mira"], redraw=True, candidates=1, briefed=True)
        self.assertEqual((images.load_record("second", "characters/vey", "painterly")["style"],
                          images.load_record(SLUG, "characters/mira", "painterly")["style"]),
                         ("Thick oils.", "Cosmic blues and violets."))
        self.assertEqual(views.bible(SLUG)["draw"]["styles"],
                         [{"name": "painterly", "text": "Cosmic blues and violets.", "drawn": True, "ready": 1,
                           "own": True, "shared": "Thick oils."}])
        self.assertEqual(views.bible("second")["draw"]["styles"],
                         [{"name": "painterly", "text": "Thick oils.", "drawn": True, "ready": 0}])

        # A text for every serial is this serial's too: its own text goes, and it paints with the library's.
        self.draw(characters=["kael"], redraw=True, candidates=1, style_text="Gouache.")
        self.assertEqual((images.load_own_styles(SLUG), images.load_styles()), ({}, {"painterly": "Gouache."}))
        self.assertEqual(images.load_record(SLUG, "characters/kael", "painterly")["style"], "Gouache.")

        # A draw can take the serial's own text away without a new one. Both are kept when the draw finds
        # nothing to draw.
        self.assertEqual(self.draw(characters=["kael"], style_text="Cosmic blues.", style_own=True), [])
        self.assertEqual(images.load_own_styles(SLUG), {"painterly": "Cosmic blues."})
        self.assertEqual(self.draw(characters=["kael"], style_shared=True), [])
        self.assertEqual((images.load_own_styles(SLUG), images.load_styles()), ({}, {"painterly": "Gouache."}))
        self.draw(characters=["kael"], redraw=True, candidates=1)
        self.assertEqual(images.load_record(SLUG, "characters/kael", "painterly")["style"], "Gouache.")

        # Each text came with a draw, so no style pass wrote one.
        self.assertEqual(self.llm.count("style"), 0)

    def test_a_serials_own_text_stands_in_for_a_text_the_library_has(self):
        images.set_style("film", "A film still.")
        self.assertEqual(images.set_own_style(SLUG, "film", "  Grainy\n film. "), {"film": "Grainy film."})

        # Taking it away leaves the serial with the library's text, and a serial that had none gets no file.
        self.assertEqual((images.set_own_style(SLUG, "film", None), images.set_own_style("second", "film", None)),
                         ({}, {}))
        self.assertFalse(images.own_styles_path("second").exists())

        # A text of a serial's own is refused for a style the library doesn't have, for a name that names no
        # folder and for an empty text.
        for name, text in (("noir", "x"), ("Film Still", "x"), ("settings", "x"), ("film", " \n ")):
            with self.assertRaises(ValueError, msg=(name, text)):
                images.set_own_style(SLUG, name, text)

        # It is written only into a serial the library has, and so is its removal. A name that is no folder's
        # name by itself is no serial, also when a folder with a serial.yaml is where it points.
        lib.save_serial("second", {"title": "Second"})
        (self.root / "outside").mkdir()
        (self.root / "outside" / "serial.yaml").write_text("title: Outside\n", encoding="utf-8")
        for slug in ("nope", "../outside", "second/../second", ""):
            for text in ("x", None):
                with self.assertRaises(ValueError, msg=(slug, text)):
                    images.set_own_style(slug, "film", text)
        self.assertEqual(sorted(p.name for p in lib.LIBRARY.iterdir() if p.is_dir()), [SLUG, "second"])
        self.assertFalse((self.root / "outside" / "images").exists())

        # A draw refuses the first of those before it asks or paints anything. It also refuses a text of the
        # serial's own that comes without the text, or with a return to the library's.
        for bad in ({"style": "noir", "style_text": "x", "style_own": True}, {"style": "film", "style_own": True},
                    {"style": "film", "style_text": "x", "style_own": True, "style_shared": True}):
            with self.assertRaises(ComfyError, msg=bad):
                self.draw(characters=["kael"], **bad)
        self.assertEqual((images.load_own_styles(SLUG), images.load_styles(), len(self.llm.calls), FakeClient.ran),
                         ({}, {"film": "A film still."}, 0, []))

    def test_a_rename_takes_a_serials_own_text_along(self):
        self.draw(characters=["kael"], candidates=1, style="film", style_text="A film still.")
        self.draw_second(style="film")
        images.set_own_style(SLUG, "film", "Sunlit film.")
        images.set_own_style("second", "film", "Grainy film.")

        # A rename in the library's list renames each serial's own text of the style.
        images.rename_style("film", "noir", log=self.log.append)
        self.assertEqual((images.load_own_styles(SLUG), images.load_own_styles("second")),
                         ({"noir": "Sunlit film."}, {"noir": "Grainy film."}))

        # A rename in one serial takes that serial's own text to the other style and leaves the other serial's.
        # The serial then paints in that style with the text its images there were painted with.
        images.set_style("painterly", "Visible brushwork.")
        images.rename_style("noir", "painterly", slug="second", log=self.log.append)
        self.assertEqual((images.load_own_styles(SLUG), images.load_own_styles("second")),
                         ({"noir": "Sunlit film."}, {"painterly": "Grainy film."}))
        self.draw_second(characters=["vey"], redraw=True)
        self.assertEqual(images.load_record("second", "characters/vey", "painterly")["style"], "Grainy film.")

        # A serial that has its own text under the new name keeps it, and its text under the old name stays.
        images.set_own_style(SLUG, "painterly", "Loose watercolour.")
        images.rename_style("noir", "painterly", slug=SLUG, log=self.log.append)
        self.assertEqual(images.load_own_styles(SLUG), {"noir": "Sunlit film.", "painterly": "Loose watercolour."})

        # A serial's own text stands in for a text the library has. So a rename in one serial to a name the
        # library's list lacks moves the images and leaves the serial's own text where it is.
        images.rename_style("painterly", "ink", slug="second", log=self.log.append)
        self.assertEqual((images.load_own_styles("second"), images.drawn_in("second", "ink")),
                         ({"painterly": "Grainy film."}, True))

    def test_a_rename_that_was_cut_short_at_the_own_texts_is_finished_by_the_next(self):
        # No serial has an image in the style, and two have their own text of it. The first run renamed the
        # style in the list and the first serial's own text, and was cut before the second's.
        images.set_style("film", "A film still.")
        images.set_own_style(SLUG, "film", "Sunlit film.")
        images.set_own_style("second", "film", "Grainy film.")
        images.save_styles({"noir": "A film still."})
        lib.replace_yaml(images.own_styles_path(SLUG), {"styles": {"noir": "Sunlit film."}})

        # The next run finds the own text that still has the old name and renames it, and a third finds nothing.
        self.assertEqual(images.rename_style("film", "noir", log=self.log.append), [])
        self.assertEqual((images.load_own_styles(SLUG), images.load_own_styles("second"), images.load_styles()),
                         ({"noir": "Sunlit film."}, {"noir": "Grainy film."}, {"noir": "A film still."}))
        with self.assertRaises(ValueError):
            images.rename_style("film", "noir")

    def test_the_style_command_sets_and_renames(self):
        from serial_audio import cli
        self.draw(characters=["kael"], candidates=1, style="film", style_text="A film still.")
        with mock.patch("sys.stdout", io.StringIO()) as out, mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(cli.main(["style", "painterly", "--text=Visible brushwork."]), 0)
            self.assertEqual(cli.main(["style", "film", "--rename", "noir", "--serial", SLUG]), 0)
            self.assertEqual(cli.main(["style", "painterly", "--rename", "oils"]), 0)
            # A request that names none of the three or two of them, a return to the library's text that names
            # no serial, and a rename that can't be done, change nothing.
            self.assertEqual([cli.main(["style", "film", *more]) for more in ([], ["--text=x", "--rename", "y"],
                                                                              ["--text=x", "--shared", "--serial", SLUG],
                                                                              ["--shared"])], [2, 2, 2, 2])
            self.assertEqual(cli.main(["style", "nothing", "--rename", "ink"]), 1)
            self.assertEqual((images.load_styles(), images.load_own_styles(SLUG)),
                             ({"film": "A film still.", "oils": "Visible brushwork."}, {}))

            # With a serial the text is that serial's own, and the library's stays. The serial gives it up
            # again, and it can't have one of a style the library doesn't have.
            self.assertEqual(cli.main(["style", "film", "--text=Grainy film.", "--serial", SLUG]), 0)
            self.assertEqual(images.load_own_styles(SLUG), {"film": "Grainy film."})
            self.assertEqual(cli.main(["style", "film", "--shared", "--serial", SLUG]), 0)
            self.assertEqual(cli.main(["style", "nothing", "--text=x", "--serial", SLUG]), 1)
            # Neither writes into a serial the library doesn't have.
            self.assertEqual([cli.main(["style", "film", *how, "--serial", "nope"]) for how in (["--text=x"], ["--shared"])],
                             [1, 1])
            self.assertFalse(lib.serial_dir("nope").exists())
        self.assertEqual((images.load_styles(), images.load_own_styles(SLUG)),
                         ({"film": "A film still.", "oils": "Visible brushwork."}, {}))
        self.assertEqual((images.drawn_in(SLUG, "noir"), images.drawn_in(SLUG, "film")), (True, False))
        self.assertIn("style painterly: Visible brushwork.", out.getvalue())
        self.assertIn(f"style film, for {SLUG} alone: Grainy film.", out.getvalue())
        self.assertIn(f"style film: {SLUG} paints with the library's text, A film still.", out.getvalue())
        self.assertIn("style: the library has no style nothing", err.getvalue())
        self.assertIn("style: no serial nope in the library", err.getvalue())


class PickTest(ImageCase):
    def test_a_pick_files_another_candidate_and_approves_it(self):
        self.draw(characters=["kael"], candidates=2)
        record = images.pick_image(SLUG, "characters/kael", seed=1001)
        self.assertEqual((record["seed"], record["chosen"], record["status"]), (1001, 1, "approved"))
        kept = images.pick_image(SLUG, "characters/kael", seed=1000, approve=False)
        self.assertEqual((kept["seed"], kept["chosen"], kept["status"]), (1000, 0, "approved"))
        with self.assertRaises(ValueError):
            images.pick_image(SLUG, "characters/kael", seed=5)
        with self.assertRaises(FileNotFoundError):
            images.pick_image(SLUG, "characters/mira")

        # A key that is not a subject's is refused before a file is read or written.
        before = (lib.serial_dir(SLUG) / "serial.yaml").read_bytes()
        for bad in ("settings/../../serial", "characters/../../serial", "voices/kael", "kael"):
            with self.assertRaises(ValueError):
                images.pick_image(SLUG, bad)
        self.assertEqual((lib.serial_dir(SLUG) / "serial.yaml").read_bytes(), before)

    def test_a_pick_from_an_earlier_round_brings_the_round_back(self):
        self.draw(characters=["kael"], candidates=2)
        self.draw(characters=["kael"], candidates=1, redraw=True, prompt="Another look.")
        record = images.pick_image(SLUG, "characters/kael", seed=1001)

        # The earlier round is the current one again, with its own description, and the newer one is history.
        self.assertEqual((record["seed"], record["chosen"], record["brief"]), (1001, 1, "Picture 1 of characters/kael."))
        self.assertEqual([c["seed"] for c in record["candidates"]], [1000, 1001])
        self.assertEqual(len(record["history"]), 1)
        self.assertEqual((record["history"][0]["brief"], [c["seed"] for c in record["history"][0]["candidates"]]),
                         ("Another look.", [1002]))
        self.assertEqual(images.next_seed(record), 1003)
        self.assertEqual(images.load_record(SLUG, "characters/kael", "painterly"), record)


class GraphTest(unittest.TestCase):
    def test_each_model_has_a_graph_that_saves_the_image_and_a_small_copy(self):
        for model, spec in IMAGE_MODELS.items():
            graph = image_graph(model=model, prompt="a tower", seed=3, width=896, height=1152, prefix="images/x/s3", thumb=256)
            for node in graph.values():
                for value in node["inputs"].values():
                    if isinstance(value, list):
                        self.assertIn(value[0], graph, (model, value))
            self.assertEqual(graph["sample"]["inputs"]["steps"], spec["steps"])
            self.assertEqual(graph["clip"]["inputs"]["type"], spec["clip_type"])
            self.assertEqual(graph["save"]["inputs"]["filename_prefix"], "images/x/s3")
            self.assertEqual(graph["save_thumb"]["inputs"]["filename_prefix"], "images/x/s3_thumb")
            self.assertEqual((graph["small"]["inputs"]["width"], graph["small"]["inputs"]["height"]), (256, 0))
        with self.assertRaises(ComfyError):
            image_graph(model="sd15", prompt="x", seed=1, width=64, height=64, prefix="p", thumb=8)


FAKE_MAIN = '''
import argparse, json
from http.server import BaseHTTPRequestHandler, HTTPServer
ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int)
ap.add_argument("--listen")
args, rest = ap.parse_known_args()
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        body = json.dumps({"system": {"argv": rest}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
HTTPServer((args.listen, args.port), H).serve_forever()
'''


class ComfyServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        main = root / "comfy" / "ComfyUI" / "main.py"
        main.parent.mkdir(parents=True)
        main.write_text(FAKE_MAIN, encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.url = f"http://127.0.0.1:{s.getsockname()[1]}"
        self.log_path = root / "out" / "comfyui.log"
        for patch in (mock.patch.object(machine, "COMFY_MAIN", main),
                      mock.patch.object(machine, "COMFY_PYTHON", Path(sys.executable)),
                      mock.patch.object(images, "COMFY_START_POLL", 0.1)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_it_starts_a_comfyui_when_none_answers_and_stops_it(self):
        said = []
        with images.ComfyServer(self.url, self.log_path, said.append) as server:
            proc = server.proc
            self.assertIsNotNone(proc)
            self.assertTrue(server.answers())
            self.assertIn("started ComfyUI", said[0])

            # A second job finds it up, uses it and leaves it up.
            with images.ComfyServer(self.url, self.log_path, said.append) as other:
                self.assertIsNone(other.proc)
            self.assertTrue(server.answers())

            # A ComfyUI on another address of this machine is used too, and no second one is started beside it.
            port = self.url.rsplit(":", 1)[1]
            with mock.patch.object(machine, "local_addresses", lambda: ["127.0.0.1"]):
                with images.ComfyServer(f"http://[::1]:{port}", self.log_path, said.append) as third:
                    self.assertEqual((third.proc, third.url), (None, self.url))
            self.assertIn(f"using the ComfyUI that is up at {self.url}", said[-1])
            self.assertTrue(server.answers())
        self.assertIsNotNone(proc.poll())
        self.assertFalse(images.ComfyServer(self.url, self.log_path).answers())
        self.assertTrue(self.log_path.is_file())

    def test_a_comfyui_that_cannot_start_is_an_error(self):
        # A ComfyUI that ends while it starts, one on another machine, and a machine without one.
        machine.COMFY_MAIN.write_text("raise SystemExit(3)\n", encoding="utf-8")
        with self.assertRaises(ComfyError) as caught:
            images.ComfyServer(self.url, self.log_path).__enter__()
        self.assertIn("exited with 3", str(caught.exception))
        with self.assertRaises(ComfyError):
            images.ComfyServer("http://comfy.invalid:8188", self.log_path).__enter__()
        machine.COMFY_MAIN.unlink()
        with self.assertRaises(ComfyError) as caught:
            images.ComfyServer(self.url, self.log_path).__enter__()
        self.assertIn("none to start", str(caught.exception))


class StopTest(unittest.TestCase):
    def test_a_stopped_draw_is_cleaned_up_at_the_comfyui_it_painted_with(self):
        from serial_audio import worker

        # The draw's ComfyUI is the one that is up: at the address given, else on another address of the machine.
        with mock.patch.object(images.ComfyServer, "answers", lambda self, url=None: True):
            self.assertEqual(images.comfy_up("http://127.0.0.1:8188/"), "http://127.0.0.1:8188")
        with mock.patch.object(images.ComfyServer, "answers", lambda self, url=None: False), \
                mock.patch.object(images.ComfyServer, "elsewhere", lambda self: "http://10.0.0.2:8188"):
            self.assertEqual(images.comfy_up("http://127.0.0.1:8188"), "http://10.0.0.2:8188")
            self.assertEqual(worker.draw_comfy("http://127.0.0.1:8188"), "http://10.0.0.2:8188")

        # With none up, or when the look fails, the worker keeps the address it was given.
        with mock.patch.object(images, "comfy_up", lambda url: None):
            self.assertEqual(worker.draw_comfy("http://127.0.0.1:8188"), "http://127.0.0.1:8188")
        with mock.patch.object(images, "comfy_up", side_effect=OSError("no route")):
            self.assertEqual(worker.draw_comfy("http://127.0.0.1:8188"), "http://127.0.0.1:8188")

        # The worker asks that ComfyUI to unload, and a ComfyUI that does not answer is no error.
        freed = []
        with mock.patch.object(machine, "listening", lambda url: True):
            with mock.patch.object(ComfyClient, "free", lambda self, settle=2.0: freed.append((self.base_url, settle))):
                self.assertTrue(worker.unload_comfy("http://10.0.0.2:8188"))
            self.assertEqual(freed, [("http://10.0.0.2:8188", 0.0)])
            with mock.patch.object(ComfyClient, "free", side_effect=ComfyError("down")):
                self.assertFalse(worker.unload_comfy("http://10.0.0.2:8188"))
        # A ComfyUI that is not listening is not asked, because a refused connection takes 2 s on Windows.
        with mock.patch.object(machine, "listening", lambda url: False), \
                mock.patch.object(ComfyClient, "free", lambda self, settle=2.0: freed.append("asked")):
            self.assertFalse(worker.unload_comfy("http://10.0.0.2:8188"))
        self.assertEqual(len(freed), 1)


class JobsTest(ImageCase):
    def test_the_jobs_build_cli_args(self):
        one = build("look-pass", {"slug": SLUG, "chapters": "1-2", "model": "opus", "redo": True})
        self.assertEqual(one["args"], ["look-pass", SLUG, "1-2", "--backend", "auto", "--model", "opus",
                                       "--on-limit", "api", "--redo"])
        # A look pass that names no model runs with Sonnet, where the other passes run with Opus.
        self.assertEqual(build("look-pass", {"slug": SLUG, "chapters": "1"})["args"][3:7],
                         ["--backend", "auto", "--model", "sonnet"])
        self.assertEqual((one["heavy"], one["gpu"], one["title"], one["meta"]),
                         (True, False, "Look pass · ch 1-2", {"chapters": [1, 2]}))
        self.assertTrue({"look-pass", "draw"} <= HEAVY and "look-pass" in LLM_KINDS)

        # A draw for everyone counts its subjects when it is queued, for its estimate.
        every = build("draw", {"slug": SLUG, "image_model": "krea2"}, comfy_url="http://c:1")
        self.assertEqual(every["args"], ["draw", SLUG, "--candidates", "2", "--comfy-url", "http://c:1", "--backend",
                                         "auto", "--model", "opus", "--on-limit", "api", "--image-model", "krea2"])
        self.assertEqual((every["gpu"], every["comfy"], every["title"]), (True, True, "Draw · everyone who needs an image"))
        # A style's name and its text go to both stages, the text after an equals sign as a description does.
        # The job says which style it paints in.
        styled = build("draw", {"slug": SLUG, "style": "ink", "style_text": " Ink and wash. "}, comfy_url="http://c:1")
        self.assertEqual(styled["args"][-3:], ["--style", "ink", "--style-text=Ink and wash."])
        self.assertEqual((styled["title"], styled["meta"]["style"], styled["meta"]["subjects"]),
                         ("Draw · everyone who needs an image · ink", "ink", 3))
        self.assertEqual([s["args"][-4:] for s in job_stages({"kind": "draw", **styled})],
                         [["--style", "ink", "--style-text=Ink and wash.", "--dry-run"],
                          ["--style", "ink", "--style-text=Ink and wash.", "--briefed"]])
        # The job says what it does to the library's styles: it makes one that has no text, or it sets a text.
        # A draw in a style that has its text says nothing, because it only reads them.
        self.assertEqual(every["meta"], {"characters": [], "settings": [], "candidates": 2, "dry_run": False,
                                         "styles": "makes", "subjects": 3})
        self.assertEqual((styled["meta"]["styles"], build("draw", {"slug": SLUG, "style": "ink"})["meta"]["styles"]),
                         ("sets", "makes"))
        images.save_styles({"ink": "Ink and wash."})
        self.assertEqual([build("draw", {"slug": SLUG, **p})["meta"].get("styles")
                          for p in ({}, {"style": "ink"}, {"style": "film"}, {"style": "ink", "style_text": "Ink."})],
                         [None, None, "makes", "sets"])
        # A text that is the serial's own, and a return to the library's text, go to both stages as a flag.
        # Neither writes the library's styles, so the job doesn't say that it does.
        own_text = build("draw", {"slug": SLUG, "style": "ink", "style_text": " Thin ink. ", "style_own": True})
        shared_again = build("draw", {"slug": SLUG, "style": "ink", "style_shared": True})
        self.assertEqual((own_text["args"][-4:], shared_again["args"][-3:]),
                         (["--style", "ink", "--style-text=Thin ink.", "--style-own"], ["--style", "ink", "--style-shared"]))
        self.assertEqual([s["args"][-2:] for s in job_stages({"kind": "draw", **own_text})],
                         [["--style-own", "--dry-run"], ["--style-own", "--briefed"]])
        self.assertEqual((own_text["meta"].get("styles"), shared_again["meta"].get("styles")), (None, None))
        images.styles_path().unlink()
        self.assertEqual((_draw_units(every["meta"]), to_draw(SLUG)), (6, 3))

        # A redraw of one subject carries its description and its note after an equals sign.
        redo = build("draw", {"slug": SLUG, "settings": ["north-gate"], "redraw": True, "candidates": 3, "seed": 5,
                              "prompt": "-A gate of oak.", "note": "too new"})
        self.assertEqual(redo["args"][redo["args"].index("--seed"):],
                         ["--seed", "5", "--settings", "north-gate", "--redraw", "--prompt=-A gate of oak.", "--note=too new"])
        self.assertEqual((redo["title"], _draw_units(redo["meta"])), ("Redraw · north-gate", 3))
        dry = build("draw", {"slug": SLUG, "characters": ["kael"], "dry_run": True})
        self.assertEqual((dry["gpu"], dry["comfy"], dry["title"]), (False, False, "Image briefs · kael"))

        pick = build("pick-image", {"slug": SLUG, "subject": "characters/kael", "seed": 1001})
        self.assertEqual((pick["args"], pick["heavy"], pick["title"]),
                         (["pick-image", SLUG, "characters/kael", "--seed", "1001"], False, "Approve image · kael (seed 1001)"))
        inked = build("pick-image", {"slug": SLUG, "subject": "characters/kael", "seed": 1001, "style": "ink"})
        self.assertEqual((inked["args"][-2:], inked["title"], inked["meta"]),
                         (["--style", "ink"], "Approve image · kael (seed 1001) · ink",
                          {"subject": "characters/kael", "style": "ink"}))

        # A style job gives one of the library's styles its text, gives a serial its own text of one or takes
        # that away, or renames a style in every serial or in one. It is a quick job, and it belongs to a serial
        # only when it names one.
        text = build("style", {"name": "film", "text": " -A film still. "})
        self.assertEqual((text["args"], text["heavy"], text["title"], text["slug"], text["meta"]),
                         (["style", "film", "--text=-A film still."], False, "Style text · film", None, {"style": "film"}))
        rename = build("style", {"name": "film", "rename": "painterly"})
        self.assertEqual((rename["args"], rename["title"], rename["slug"], rename["meta"]),
                         (["style", "film", "--rename", "painterly"], "Rename style · film to painterly", None,
                          {"style": "film", "rename": "painterly"}))
        one = build("style", {"name": "film", "rename": "painterly", "slug": SLUG})
        self.assertEqual((one["args"][-2:], one["slug"]), (["--serial", SLUG], SLUG))
        # A job for a serial's own text says so, because it writes that serial's file and not the library's.
        images.save_styles({"film": "A film still."})
        mine = build("style", {"name": "film", "text": " Grainy film. ", "slug": SLUG})
        self.assertEqual((mine["args"], mine["heavy"], mine["title"], mine["slug"], mine["meta"]),
                         (["style", "film", "--text=Grainy film.", "--serial", SLUG], False, "Own style text · film",
                          SLUG, {"style": "film", "own": True}))
        back = build("style", {"name": "film", "shared": True, "slug": SLUG})
        self.assertEqual((back["args"], back["title"], back["slug"], back["meta"]),
                         (["style", "film", "--shared", "--serial", SLUG], "Library's style text again · film", SLUG,
                          {"style": "film", "own": True}))
        images.styles_path().unlink()

        # Bad requests are refused before anything is queued. A serial's own text of a style is one of them
        # while the library has no such style.
        for kind, bad in (("style", {"name": "film"}), ("style", {"name": "film", "text": "x", "rename": "y"}),
                          ("style", {"name": "Film Still", "text": "x"}), ("style", {"name": "film", "rename": "film"}),
                          ("style", {"name": "film", "rename": "settings"}), ("style", {"text": "x"}),
                          ("style", {"name": "film", "text": "x", "slug": SLUG}),
                          ("style", {"name": "film", "shared": True}),
                          ("style", {"name": "film", "text": "x", "shared": True, "slug": SLUG}),
                          ("style", {"name": "film", "text": "x", "slug": "nope"}),
                          ("style", {"name": "film", "rename": "ink", "slug": "nope"}),
                          ("draw", {"slug": SLUG, "style": "ink", "style_own": True}),
                          ("draw", {"slug": SLUG, "style": "ink", "style_text": "x", "style_own": True, "style_shared": True}),
                          ("draw", {"slug": SLUG, "style": "ink", "style_text": "x", "style_own": True}),
                          ("draw", {"slug": SLUG, "redraw": True}), ("draw", {"slug": SLUG, "prompt": "x"}),
                          ("draw", {"slug": SLUG, "characters": ["a", "b"], "prompt": "x"}),
                          ("draw", {"slug": SLUG, "settings": ["../x"]}), ("draw", {"slug": SLUG, "image_model": "dalle"}),
                          ("draw", {"slug": SLUG, "style": "Ink and wash."}), ("draw", {"slug": SLUG, "style": "settings"}),
                          ("pick-image", {"slug": SLUG, "subject": "characters/kael", "style": "../x"}),
                          ("draw", {"slug": SLUG, "candidates": 9}), ("pick-image", {"slug": SLUG, "subject": "voices/kael"}),
                          ("pick-image", {"slug": SLUG, "subject": "characters/../x"}), ("look-pass", {"slug": SLUG}),
                          ("look-pass", {"slug": SLUG, "chapters": "new"}),
                          ("look-pass", {"slug": "nope", "chapters": "1"})):
            with self.assertRaises(ValueError, msg=(kind, bad)):
                build(kind, bad)

    def test_the_jobs_run_where_their_work_is(self):
        # A look pass is one Claude stage. A draw describes on a Claude node and paints on a ComfyUI node, which
        # asks no LLM. A draw from a description of your own paints only, and a pick runs on the app's machine.
        self.assertEqual(job_stages(job("look-pass", args=["look-pass", SLUG, "1"])),
                         [{"class": "llm", "args": ["look-pass", SLUG, "1"]}])
        args = ["draw", SLUG, "--candidates", "2", "--redo-brief"]
        stages = job_stages(job("draw", args=args))
        self.assertEqual([(s["class"], s["label"]) for s in stages], [("llm", "descriptions"), ("comfyui", "images")])
        self.assertEqual(stages[0]["args"], args + ["--dry-run"])
        self.assertEqual(stages[1]["args"], ["draw", SLUG, "--candidates", "2", "--briefed"])
        images.save_styles({"painterly": "Visible brushwork."})
        own = job_stages(job("draw", args=["draw", SLUG, "--characters", "kael", "--prompt=A smith."]))
        self.assertEqual(own, [{"class": "comfyui", "args": ["draw", SLUG, "--characters", "kael", "--prompt=A smith.", "--briefed"]}])
        self.assertEqual([s["class"] for s in job_stages(job("draw", args=["draw", SLUG, "--dry-run"]))], ["llm"])
        self.assertIsNone(job_stages(job("pick-image")))

        # A draw from a description of your own in a style that has no text yet needs the style pass, so it has
        # the Claude stage too. With the style's text in the request it paints only. A style job runs on the
        # app's machine.
        new = build("draw", {"slug": SLUG, "characters": ["kael"], "prompt": "A smith.", "style": "ink"})
        self.assertEqual([s["class"] for s in job_stages({"kind": "draw", **new})], ["llm", "comfyui"])
        given = build("draw", {"slug": SLUG, "characters": ["kael"], "prompt": "A smith.", "style": "ink",
                               "style_text": "Ink and wash."})
        self.assertEqual([s["class"] for s in job_stages({"kind": "draw", **given})], ["comfyui"])
        self.assertIsNone(job_stages(job("style")))

        # The stages go by the library's list as it is when the job is scheduled. A draw that was queued while
        # its style had a text gets the Claude stage once a rename ahead of it has taken the style's name away.
        queued = {"kind": "draw", **build("draw", {"slug": SLUG, "characters": ["kael"], "prompt": "A smith.",
                                                   "style": "painterly"})}
        self.assertEqual([s["class"] for s in job_stages(queued)], ["comfyui"])
        images.rename_style("painterly", "oils")
        self.assertEqual([s["class"] for s in job_stages(queued)], ["llm", "comfyui"])

        # A draw that sets the serial's own text, or takes it away, has the stages of any draw in a style of
        # the library.
        for more in ({"style_text": "Thick oils.", "style_own": True}, {"style_shared": True}):
            mine = {"kind": "draw", **build("draw", {"slug": SLUG, "characters": ["kael"], "prompt": "A smith.",
                                                     "style": "oils", **more})}
            self.assertEqual([s["class"] for s in job_stages(mine)], ["comfyui"], more)

        # A draw whose descriptions stage found nothing to draw ends there, without a wait for the card.
        log = "[worker] Draw on dev-arch, stage 0\n$ python -m serial_audio.cli draw demo\nnothing to draw\n[worker] exit 0\n"
        self.assertTrue(drew_nothing(job("draw"), log))
        self.assertFalse(drew_nothing(job("draw"), "drawing 2: a, b\n-- a\n   There is nothing to draw on the wall.\n"))
        self.assertFalse(drew_nothing(job("cast"), log))

    def test_the_jobs_wait_only_for_what_shares_their_files(self):
        # Looks, settings and images are files of their own, so none of the three waits for a chapter job, a cast
        # or a character pass of another chapter, and none of those waits for them.
        others = [job("render", chapters=[1]), job("screenplay", chapters=[1]), job("check-takes", chapters=[1]),
                  job("cast"), job("bios"), job("pick-voice"), job("say-as"), job("character-pass", chapters=[2]),
                  job("fetch")]
        for kind in ("look-pass", "draw", "pick-image"):
            mine = job(kind, chapters=[1] if kind == "look-pass" else None)
            for other in others:
                self.assertFalse(conflicts(mine, other), (kind, other["kind"]))
                self.assertFalse(conflicts(other, mine), (other["kind"], kind))

        # A look pass reads who is in its chapter from the chapter's character pass, and the text from its
        # import. So it and each of them wait for each other on a chapter that both work on.
        page = job("fetch", chapters=[1], args=["fetch", SLUG, "1", "--html", "p"])
        for reader in (job("character-pass", chapters=[1]), page):
            self.assertTrue(conflicts(job("look-pass", chapters=[1]), reader), reader["kind"])
            self.assertTrue(conflicts(reader, job("look-pass", chapters=[1])), reader["kind"])
            self.assertTrue(conflicts(job("look-pass", chapters=[1, 2]), reader), reader["kind"])
            self.assertFalse(conflicts(job("look-pass", chapters=[2]), reader), reader["kind"])
            self.assertFalse(conflicts(reader, job("look-pass", chapters=[2, 3])), reader["kind"])

        # Two look passes write one record, two draws the descriptions, and two picks may write one image's
        # record. A look pass and a draw or a pick share no file.
        self.assertTrue(conflicts(job("look-pass", chapters=[1]), job("look-pass", chapters=[2])))
        for a, b in (("draw", "draw"), ("pick-image", "pick-image")):
            self.assertTrue(conflicts(job(a), job(b)), (a, b))
        for a, b in (("look-pass", "draw"), ("draw", "look-pass"), ("look-pass", "pick-image"), ("pick-image", "look-pass")):
            self.assertFalse(conflicts(job(a), job(b)), (a, b))

        # A pick and a draw wait for each other only when the draw names the pick's subject. A draw for everyone
        # takes the subjects without an image, so a pick starts beside it.
        pick = {**job("pick-image"), "meta": {"subject": "characters/kael"}}
        every = {**job("draw"), "meta": {"characters": [], "settings": [], "subjects": 4}}
        redraw = {**job("draw"), "meta": {"characters": ["kael"], "settings": []}}
        place = {**job("draw"), "meta": {"characters": ["mira"], "settings": ["kael"]}}
        for draw, waits in ((every, False), (redraw, True), (place, False)):
            self.assertEqual(conflicts(pick, draw), waits, draw["meta"])
            self.assertEqual(conflicts(draw, pick), waits, draw["meta"])
        self.assertTrue(conflicts(job("pick-image"), redraw))

        # A reset of the bible and each of them wait for each other, and another serial's jobs never do.
        for kind in ("look-pass", "draw", "pick-image"):
            self.assertTrue(conflicts(job(kind), job("reset-bible")) and conflicts(job("reset-bible"), job(kind)), kind)
            self.assertFalse(conflicts(job(kind), job(kind, slug="other")), kind)

    def test_the_jobs_that_write_the_librarys_styles_wait_across_serials(self):
        def both(a, b):
            return conflicts(a, b) and conflicts(b, a)

        def neither(a, b):
            return not conflicts(a, b) and not conflicts(b, a)

        def writer(mark, slug=SLUG, stage=None):
            n = {} if stage is None else {"nomad": {"stage": stage, "stages": [{}, {}]}}
            return {**job("draw", slug=slug), "meta": {"characters": [], "settings": [], "styles": mark}, **n}

        # A draw that makes a style or sets a style's text writes the library's styles file whole. So two of
        # them wait for each other, whatever their serials.
        for mark in ("makes", "sets"):
            self.assertTrue(both(writer(mark), writer("makes", slug="other")), mark)
            self.assertTrue(both(writer(mark, stage=0), writer("sets", slug="other")), mark)

            # A draw that only reads the styles has them with its bundle, so it and a writer of another serial
            # don't wait, and a running backlog draw still gives the laptop to a draw that makes a style.
            self.assertTrue(neither(writer(mark), job("draw", slug="other")), mark)
            for other in (job("pick-image", slug="other"), job("look-pass", slug="other"), job("render", slug="other")):
                self.assertTrue(neither(writer(mark), other), (mark, other["kind"]))

            # The write is in the draw's first stage. Once that has ended, the draw only paints.
            self.assertTrue(neither(writer(mark, stage=1), writer("makes", slug="other")), mark)
        self.assertTrue(neither(job("draw"), job("draw", slug="other")))
        self.assertTrue(both(writer("makes"), job("draw")))

        # A style job that sets a text is one more writer of the file: it waits for a style job and for a draw
        # that still has its write ahead, and for no draw that only paints and no image pick.
        text = {**job("style", slug=None), "meta": {"style": "film"}}
        for other in (dict(text), writer("makes"), writer("sets", slug="other", stage=0)):
            self.assertTrue(both(text, other), other["kind"])
        for other in (job("draw"), writer("makes", stage=1), job("pick-image"), job("look-pass", chapters=[1])):
            self.assertTrue(neither(text, other), other["kind"])

        # A style job for a serial's own text writes that serial's file and not the library's. So it waits
        # for its serial's draws, image picks and style jobs, and for no job of another serial and no job that
        # writes the library's list.
        mine = {**job("style"), "meta": {"style": "film", "own": True}}
        for other in (job("draw"), job("pick-image"), dict(mine), writer("makes")):
            self.assertTrue(both(mine, other), other["kind"])
        for other in (text, writer("makes", slug="other"), writer("sets", slug="other", stage=0),
                      {**mine, "slug": "other"}, job("draw", slug="other"), job("pick-image", slug="other"),
                      job("look-pass", chapters=[1]), job("render", chapters=[1])):
            self.assertTrue(neither(mine, other), (other["kind"], other.get("slug")))

        # A rename moves the folders that every draw and image pick of the style writes to. So it and each of
        # them wait for each other, in every serial, whether it names a serial or none. Of the other jobs
        # only a reset of its own serial's bible waits for it, as for every job of that serial.
        for slug in (None, SLUG, "other"):
            rename = {**job("style", slug=slug), "meta": {"style": "film", "rename": "noir"}}
            for other in (job("draw"), job("pick-image"), text, dict(rename), job("draw", slug="third"),
                          writer("makes", stage=1), mine, {**mine, "slug": "third"}):
                self.assertTrue(both(rename, other), (slug, other["kind"]))
            for other in (job("look-pass", chapters=[1]), job("render", chapters=[1]), job("cast"), job("screenplay"),
                          job("character-pass"), job("fetch"), job("say-as")):
                self.assertTrue(neither(rename, other), (slug, other["kind"]))
            self.assertEqual(both(rename, job("reset-bible")), slug == SLUG)

    def test_a_draw_reports_its_images_from_its_log(self):
        self.assertEqual(draw_progress("$ python -m serial_audio.cli draw demo\n", 2)["phase"], "briefs")
        log = ("drawing 2: characters/kael, settings/x\n-- characters/kael\n   A smith.\n"
               "   characters/kael seed 1000: drawn in 90 s\n   characters/kael seed 1001: drawn in 40 s\n"
               "   settings/x seed 1000: drawn in 50 s\n")
        p = draw_progress(log, 2)
        self.assertEqual((p["phase"], p["fraction"], p["eta"], p["detail"]), ("images", 0.75, 50, "drawn 3 of 4 images"))
        self.assertIsNone(draw_progress("drawing 2: a, b\n", 2)["eta"])
        self.assertEqual(draw_progress("nothing to draw\n", 2)["fraction"], 1.0)


class FilesTest(ImageCase):
    def test_a_bundle_leaves_the_images_out_and_a_stopped_draw_keeps_them(self):
        self.draw(characters=["kael"], candidates=1)
        images.set_own_style(SLUG, "painterly", "Cosmic blues.")
        data = exchange.build_bundle(SLUG, {"job": "j"}, root=self.root)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
            listed = json.loads(z.read(exchange.BUNDLE_FILE))["manifest"]
        self.assertIn(f"library/{SLUG}/images/painterly/characters/kael.yaml", names)
        self.assertIn(f"library/{SLUG}/images/_styles.yaml", names)
        self.assertIn(f"library/{SLUG}/bible/looks.yaml", names)
        self.assertNotIn(f"library/{SLUG}/images/painterly/characters/kael/1000.webp", names)
        self.assertEqual(listed["images/painterly/characters/kael/1000.webp"]["shipped"], False)
        self.assertEqual(listed["images/painterly/characters/kael/1000.thumb.webp"]["shipped"], False)

        # A worker's new images, records and looks, and the serial's own style text that its draw set, reach
        # the library also when its job failed or was stopped.
        work = self.root / "work" / "library" / SLUG
        for rel, text in (("images/painterly/characters/mira/1000.webp", "image"), ("images/painterly/characters/mira.yaml", "id: mira\n"),
                          ("images/_styles.yaml", "styles: {painterly: Violets.}\n"),
                          ("bible/looks.yaml", "mira: []\n"), ("chapters/0001/look_pass.json", "{}"),
                          ("bible/characters.yaml", "changed: true\n"), ("bible/looks.yaml.part", "mira: ["),
                          ("images/painterly/characters/mira.yaml.part", "id: mi")):
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            (work / rel).write_text(text, encoding="utf-8")
        changed = {rel: change for rel, change in exchange.changes(work, listed).items()}
        info, archive = exchange.read_result(exchange.build_result(work, {"job": "j"}, changed))
        report = exchange.apply_result(SLUG, info, archive, success=False, conflicts_dir=self.root / "conflicts",
                                       root=self.root)
        self.assertEqual(sorted(report["applied"]), ["bible/looks.yaml", "chapters/0001/look_pass.json", "images/_styles.yaml",
                                                     "images/painterly/characters/mira.yaml", "images/painterly/characters/mira/1000.webp"])
        self.assertEqual(images.load_own_styles(SLUG), {"painterly": "Violets."})
        # A file that a stop left half written has another name, and stays with the worker.
        self.assertEqual(report["held"], ["bible/characters.yaml", "bible/looks.yaml.part",
                                          "images/painterly/characters/mira.yaml.part"])

    def test_a_bundle_carries_the_librarys_styles_and_a_result_brings_them_back(self):
        # A library without styles sends none.
        with zipfile.ZipFile(io.BytesIO(exchange.build_bundle(SLUG, {"job": "j"}, root=self.root))) as z:
            self.assertEqual(json.loads(z.read(exchange.BUNDLE_FILE))["shared"], {})
            self.assertNotIn("library/_styles.yaml", z.namelist())

        # The styles file is not a serial's, so the bundle has it beside the serial's folder, with its hash.
        images.save_styles({"film": "A film still."})
        work = self.root / "work"
        with zipfile.ZipFile(io.BytesIO(exchange.build_bundle(SLUG, {"job": "j"}, root=self.root))) as z:
            info = json.loads(z.read(exchange.BUNDLE_FILE))
            z.extractall(work)
        there, folder = work / "library", work / "library" / SLUG
        self.assertEqual(info["shared"], {"_styles.yaml": exchange.sha256_file(images.styles_path())})
        self.assertEqual((there / "_styles.yaml").read_bytes(), images.styles_path().read_bytes())
        self.assertNotIn("_styles.yaml", info["manifest"])
        self.assertEqual(exchange.shared_changes(there, info["shared"]), {})

        # The style a worker's draw made reaches the library, also when its job was stopped.
        with mock.patch.object(lib, "LIBRARY", there):
            images.save_styles({**images.load_styles(), "anime": "Cel shading."})
        shared = exchange.shared_changes(there, info["shared"])
        self.assertEqual((list(shared), shared["_styles.yaml"]["base"]), (["_styles.yaml"], info["shared"]["_styles.yaml"]))
        got, archive = exchange.read_result(exchange.build_result(folder, {"job": "j"}, {}, shared=shared))
        report = exchange.apply_result(SLUG, got, archive, success=False, conflicts_dir=self.root / "conflicts",
                                       root=self.root)
        self.assertEqual((report["applied"], report["held"], report["conflicts"]), (["../_styles.yaml"], [], []))
        self.assertEqual(images.load_styles(), {"film": "A film still.", "anime": "Cel shading."})

        # A second worker with the same bundle made another style. The library's list changed since its
        # bundle, so the app keeps its own and puts the worker's aside.
        with mock.patch.object(lib, "LIBRARY", there):
            images.save_styles({"film": "A film still.", "ink": "Ink and wash."})
        shared = exchange.shared_changes(there, info["shared"])
        got, archive = exchange.read_result(exchange.build_result(folder, {"job": "j"}, {}, shared=shared))
        report = exchange.apply_result(SLUG, got, archive, success=True, conflicts_dir=self.root / "conflicts",
                                       root=self.root)
        self.assertEqual((report["applied"], report["conflicts"]), ([], ["../_styles.yaml"]))
        self.assertEqual(list(images.load_styles()), ["film", "anime"])
        self.assertEqual(images.read_styles(lib.load_yaml(self.root / "conflicts" / "_styles.yaml"))["ink"], "Ink and wash.")

        # A result can't name any other file as the library's own, and a file it names has to be in it whole.
        def result(shared: dict, files: dict) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr(exchange.RESULT_FILE, json.dumps({"changes": {}, "shared": shared}))
                for name, data in files.items():
                    z.writestr(name, data)
            return buf.getvalue()

        for shared in ({"../demo/serial.yaml": {"base": None, "sha256": "0"}}, {"_styles.yaml": "x"}, ["_styles.yaml"]):
            with self.assertRaises(exchange.ExchangeError, msg=shared):
                exchange.read_result(result(shared, {}))
        listed = {"_styles.yaml": {"base": None, "sha256": "0" * 64}}
        for files in ({}, {"shared/_styles.yaml": "styles: {}\n"}):
            got, archive = exchange.read_result(result(listed, files))
            with self.assertRaises(exchange.ExchangeError, msg=files):
                exchange.apply_result(SLUG, got, archive, success=True, conflicts_dir=self.root / "conflicts",
                                      root=self.root)
        self.assertEqual(list(images.load_styles()), ["film", "anime"])

    def test_a_save_that_is_cut_short_leaves_the_old_record(self):
        record, places = looks.load_looks(SLUG), looks.load_settings(SLUG)

        def cut(data, fh, **kwargs):
            fh.write("kael: [")
            fh.flush()
            raise KeyboardInterrupt

        with mock.patch.object(lib.yaml, "safe_dump", cut):
            for save in (lambda: looks.save(SLUG, {"kael": []}, {}),
                         lambda: images.save_briefs(SLUG, {"briefs": {"characters/kael": {"prompt": "x"}}}),
                         lambda: images.save_styles({"film": "A film still."})):
                with self.assertRaises(KeyboardInterrupt):
                    save()
        self.assertEqual((looks.load_looks(SLUG), looks.load_settings(SLUG)), (record, places))
        self.assertEqual((images.load_briefs(SLUG), images.load_styles()), ({"briefs": {}}, {}))

        # A serial's own text of a style is saved the same way.
        images.set_style("film", "A film still.")
        images.set_own_style(SLUG, "film", "Grainy film.")
        with mock.patch.object(lib.yaml, "safe_dump", cut), self.assertRaises(KeyboardInterrupt):
            images.set_own_style(SLUG, "film", "Sunlit film.")
        self.assertEqual(images.load_own_styles(SLUG), {"film": "Grainy film."})

    def test_the_backup_copies_the_images_and_keeps_them_out_of_the_snapshot(self):
        self.draw(characters=["kael"], candidates=1)
        dest = self.root / "backup"
        dest.mkdir()
        (dest / mirror.MARKER).write_text("", encoding="utf-8")
        report = mirror.backup(lib.LIBRARY, dest)
        self.assertEqual(report["images_copied"], 2)
        with tarfile.open(dest / "snapshots" / report["snapshot"]) as tar:
            names = tar.getnames()
        self.assertIn(f"library/{SLUG}/images/painterly/characters/kael.yaml", names)
        self.assertIn(f"library/{SLUG}/images/_briefs.yaml", names)
        self.assertEqual([n for n in names if n.endswith(".webp")], [])
        self.assertTrue((dest / "library" / SLUG / "images/painterly/characters/kael/1000.webp").is_file())
        self.assertEqual(mirror.backup(lib.LIBRARY, dest, now=1e9)["images_copied"], 0)

    def test_the_bible_view_has_the_looks_the_settings_and_the_images(self):
        self.draw(characters=["kael"], candidates=2)
        lib.save_json(lib.chapter_dir(SLUG, 1) / looks.PASS_FILE, {})
        record_looks, places = looks.load_looks(SLUG), looks.load_settings(SLUG)
        record_looks["kael"].append({"chapter": 2, "text": "A burn scar"})
        looks.save(SLUG, record_looks, places)
        b = views.bible(SLUG)

        # A character has its look details and its image, with how many details the image has not seen.
        kael = next(c for c in b["characters"] if c["id"] == "kael")
        self.assertEqual([f["text"] for f in kael["look"]][-1], "A burn scar")
        image = kael["images"]["painterly"]
        self.assertEqual((image["status"], image["seed"], image["new_facts"], len(image["candidates"])), ("auto", 1000, 1, 2))
        self.assertTrue(image["changed"])
        self.assertRegex(image["url"], r"^/media/lib/demo/images/painterly/characters/kael/1000\.webp\?v=\d+$")
        self.assertRegex(image["thumb"], r"^/media/lib/demo/images/painterly/characters/kael/1000\.thumb\.webp\?v=\d+$")
        self.assertEqual(next(c for c in b["characters"] if c["id"] == "mira")["images"], {})

        # The settings come with the most chapters first, and the page knows what is left to read and to draw.
        self.assertEqual([s["id"] for s in b["settings"]], ["the-gilded-anchor", "north-gate"])
        self.assertEqual(b["looks"], {"read": [1], "unread": [2]})
        self.assertEqual(b["draw"]["styles"], [{"name": "painterly", "text": "Style 1.", "drawn": True, "ready": 2}])
        self.assertEqual((b["draw"]["ready"], b["draw"]["undescribed"], b["draw"]["model"]), (3, 0, "qwen21"))
        self.assertEqual(b["draw"]["models"], {k: m["label"] for k, m in IMAGE_MODELS.items()})
        rows = views.serial_detail(SLUG, 0.5)["chapters"]
        self.assertEqual([r["looked"] for r in rows], [True, False])

        # An image whose description saw the details as they are is neither behind nor changed. A detail that
        # a chapter read again words differently changes it without a new count.
        self.assertEqual(next(s for s in b["settings"] if s["id"] == "the-gilded-anchor")["images"], {})
        self.draw(settings=["the-gilded-anchor"], candidates=1)
        place = next(s for s in views.bible(SLUG)["settings"] if s["id"] == "the-gilded-anchor")
        self.assertEqual((place["images"]["painterly"]["new_facts"], place["images"]["painterly"]["changed"]), (0, False))
        places["the-gilded-anchor"]["look"][0]["text"] = "High white rafters"
        looks.save(SLUG, record_looks, places)
        place = next(s for s in views.bible(SLUG)["settings"] if s["id"] == "the-gilded-anchor")
        self.assertEqual((place["images"]["painterly"]["new_facts"], place["images"]["painterly"]["changed"]), (0, True))

        # A setting with scenes in two chapters and no look detail is counted as waiting for one.
        places["north-gate"].update(chapters_present=[1, 2], look=[])
        looks.save(SLUG, record_looks, places)
        self.assertEqual(views.bible(SLUG)["draw"]["undescribed"], 1)

    def test_the_bible_view_survives_a_malformed_record(self):
        self.draw(characters=["kael"], candidates=1)
        folder = lib.serial_dir(SLUG)
        lib.save_yaml(folder / "bible/looks.yaml", ["not", "a", "mapping"])
        lib.save_yaml(folder / "bible/settings.yaml", {"the-gilded-anchor": "an inn", "north-gate": {
            "name": "the north gate", "chapters_present": 2, "look": "oak"}})
        record = images.load_record(SLUG, "characters/kael", "painterly")
        lib.save_yaml(folder / "images/painterly/characters/kael.yaml", {**record, "basis": "two facts", "chosen": "first"})
        b = views.bible(SLUG)
        kael = next(c for c in b["characters"] if c["id"] == "kael")
        self.assertEqual((kael["look"], kael["images"]["painterly"]["seed"], kael["images"]["painterly"]["new_facts"]), ([], 1000, 0))
        self.assertEqual([(s["id"], s["look"], s["chapters_present"]) for s in b["settings"]], [("north-gate", [], [])])


if __name__ == "__main__":
    unittest.main()
