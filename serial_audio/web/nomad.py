"""Runs the web app's jobs on the Nomad cluster.

NomadJobManager keeps JobManager's queue, records, needs and progress parsing, and changes where a job runs. Jobs
that need a GPU, ComfyUI or Claude are dispatched as Nomad jobs (deploy/nomad/serial-audio.nomad.hcl) to a node
whose client meta offers their class. Quick library jobs (fetch, add a serial, reset the bible) run on the app's
own machine. A worker fetches its job's bundle from the app, streams its log back and returns the files it changed,
which the app writes into the library unless they changed there meanwhile.

Jobs on different chapters, serials or nodes run at the same time. A job waits for the jobs it needs, which
deps.needs() names. Jobs on the same chapter also wait for each other, and conflicts() says which job waits for a
job that rewrites a serial's bible or voices. A node runs one GPU job at a time, and LLM_SLOTS Claude jobs run at
once.

The app's media mirror holds a copy of every take and cast candidate a worker sent it, so a join, a take check and
a render that reuses takes run on any breeze node, and picking a voice runs on the app's machine. A chapter whose
takes the mirror lacks still needs the node that made them.
"""
from __future__ import annotations

import hashlib
import heapq
import hmac
import json
import math
import os
import re
import secrets
import signal
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .. import library as lib
from .. import machine
from ..breeze import render_changes, reusable_takes
from . import deps, exchange, kinds
from .jobs import (BACKLOG_BESIDE, CHECK_HEAD_RE, LOG_MARKS, OVERRUN_SHARE, PAUSED_WAIT, PRECHECK_RE,
                   QUICK_SETUP_SECONDS, RENDER_COST, RENDER_HEAD_RE, ROOT, TAKES_HEAD_RE, WORDS_PER_LINE,
                   JobManager, _slug, _ts, backlog_wait, between_stages, now_iso, read_state, read_tail, said,
                   start_order, write_state)

NAMESPACE = "serial-audio"
PREFIX = "serial-audio"
CLASSES = ("breeze", "comfyui", "llm")
GPU_CLASSES = {"breeze", "comfyui"}
# the kinds of each group that the wait rules read, by the flags of kinds.KINDS, which says what each means
LLM_KINDS = set(kinds.having("llm"))
LOOK_KINDS = set(kinds.having("look"))
SYNC_KIND = kinds.SYNC
SERIAL_WIDE = set(kinds.having("serial_wide"))
CONFIG_WRITERS = set(kinds.having("config_writer"))
CHAPTER_KINDS = set(kinds.having("chapter"))
# pairs of serial-wide jobs that share no file: a fetch writes chapter files, the index and serial.yaml, and bios
# writes bible/characters.yaml. A short title is in serial.yaml, which bios, a say-as and the options of a term
# don't write
NO_SHARED_FILE = {frozenset({"bios", "fetch"}), frozenset({"short-title", "bios"}),
                  frozenset({"short-title", "say-as"}), frozenset({"short-title", "say-options"})}
NO_CHAPTER_INPUT = set(kinds.having("no_chapter_input"))
NO_SCRIPT_INPUT = set(kinds.having("no_script_input"))
VOICE_READERS = set(kinds.having("voice_reader"))
VOICE_WRITERS = set(kinds.having("voice_writer"))
# seconds per Breeze take by GPU type, until a node's own render records give its rate
RATE_DEFAULT = {"nvidia": 3.0, "metal": 18.0, "none": 25.0}
RATE_MIN_TAKES = 20
RATE_KEEP = 3
TAKES_CACHE_SECONDS = 600.0
STALE_LOG_SECONDS = 600.0
JOIN_ESTIMATE = 90.0
CHECK_PER_TAKE = 0.5
# seconds per take to fetch a chapter's takes from the app and send them back from the new node
MOVE_PER_TAKE = 0.05
# a cast candidate is about nine seconds of audio, two takes' worth
CAST_TAKES = 2
# about seven options, each said in pronounce.SCREEN_TAKES lines
OPTION_TAKES = 56
DEFAULT_LINES = 200
# a render that makes under half of its chapter's lines is a touch-up, and its takes run longer than a chapter's
TOUCH_RATIO = 1.25
# seconds the check before the join takes in a render of a whole chapter, as (fixed, per take heard)
WHOLE_CHECK = (20.0, 0.9)
# seconds from a dispatch to the job's step on the node, without any wait for the machine
PRE_STEP = 6.0
# how many timings of one kind of work a node keeps, and the fewest that scale the default
TIMING_KEEP = 12
TIMING_MIN = 3
# seconds a stage takes on a Claude node, as (fixed, per word of its chapters), until its own jobs say
LLM_COST = {"screenplay": (40.0, 0.028), "character-pass": (30.0, 0.01), "look-pass": (25.0, 0.008)}
# seconds a draw takes on a GPU node, as (fixed, per image), until its own draws say
DRAW_COST = (45.0, 35.0)
# the subjects a draw for everyone is costed at when nobody counted them
DRAW_SUBJECTS = 12
LLM_STAGE = 45.0
OTHER_STAGE = 120.0
LOCAL_SECONDS = 5.0
# the takes of queued renders counted in one pass, outside the lock, at about half a second each
WORK_PER_TICK = 2
# the seconds between two forecasts of the queue, for each second one takes
OUTLOOK_REST = 20.0
# the bytes before a new piece of a worker's log that are read with it, so a line cut in two is still found
MARK_OVERLAP = 64
WAIT_MARGIN = 120.0
LLM_SLOTS = 3
NODE_POLL = 15.0
JOB_POLL = 5.0
END_GRACE = 30.0
BUNDLE_BUILDS = 3
TAKE_BACKS = 2
# how often in a row a job whose node went away is queued again, and 0 switches that off
LOST_BACKS = 2
# the minutes a node can be disconnected before Nomad calls its allocation lost: lost_after in the job spec
LOST_AFTER_MINUTES = 30
EVICT = True
EVICT_SECONDS = 20.0
STOP_GRACE = 90.0
TICK_SECONDS = 2.0
TAIL_BYTES = 6000
DISPATCH_RETRY = 15.0
# whether a worker that finishes a job of HAND_CLASSES is handed the job its node would get next
HAND_NEXT = True
HAND_CLASSES = ("breeze",)
PLACEMENT_FILE = "placement.json"
WINDOWS_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")


class NomadError(RuntimeError):
    def __init__(self, status: int | None, message: str):
        super().__init__(message)
        self.status = status


class WorkerError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class NomadClient:
    """The few Nomad HTTP API calls the app makes, in one namespace."""

    def __init__(self, addr: str, token: str | None, namespace: str = NAMESPACE, timeout: float = 15):
        self.addr, self.token, self.namespace, self.timeout = addr.rstrip("/"), token, namespace, timeout

    def request(self, method: str, path: str, body: dict | None = None, query: dict | None = None, raw: bool = False):
        """The decoded JSON answer, or the bytes when raw. Raises NomadError with the HTTP status, or None when
        Nomad is unreachable."""
        url = f"{self.addr}{path}" + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-Nomad-Token"] = self.token
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = resp.read()
        except urllib.error.HTTPError as e:
            raise NomadError(e.code, f"Nomad answered {e.code} to {method} {path}: "
                                     f"{e.read()[:300].decode('utf-8', 'replace').strip()}") from None
        except (urllib.error.URLError, OSError) as e:
            raise NomadError(None, f"Nomad at {self.addr} is not reachable: {getattr(e, 'reason', e)}") from None
        if raw:
            return payload
        try:
            return json.loads(payload.decode("utf-8") or "null")
        except ValueError:
            raise NomadError(None, f"Nomad sent something that is not JSON for {path}") from None

    def _job(self, job_id: str) -> str:
        return "/v1/job/" + urllib.parse.quote(job_id, safe="")

    def dispatch(self, job_id: str, meta: dict, token: str) -> dict:
        return self.request("POST", self._job(job_id) + "/dispatch", {"Meta": meta, "IdempotencyToken": token},
                            {"namespace": self.namespace})

    def allocations(self, job_id: str) -> list[dict]:
        return self.request("GET", self._job(job_id) + "/allocations", query={"namespace": self.namespace}) or []

    def evaluations(self, job_id: str) -> list[dict]:
        return self.request("GET", self._job(job_id) + "/evaluations", query={"namespace": self.namespace}) or []

    def nodes(self) -> list[dict]:
        return self.request("GET", "/v1/nodes") or []

    def node(self, node_id: str) -> dict:
        return self.request("GET", f"/v1/node/{urllib.parse.quote(node_id, safe='')}")

    def task_log(self, alloc_id: str, kind: str = "stderr", tail: int = TAIL_BYTES) -> str:
        data = self.request("GET", f"/v1/client/fs/logs/{urllib.parse.quote(alloc_id, safe='')}",
                            query={"task": "work", "type": kind, "origin": "end", "offset": str(tail), "plain": "true",
                                   "namespace": self.namespace}, raw=True)
        return data.decode("utf-8", "replace")


def worker_summary(node: dict) -> dict:
    """What the app shows and schedules on for one Nomad node."""
    meta = node.get("Meta") or {}
    classes = [c.strip() for c in str(meta.get("serial_audio") or "").split(",") if c.strip()]
    status = node.get("Status")
    eligible = node.get("SchedulingEligibility") == "eligible" and not node.get("Drain")
    busy = str(meta.get("busy", "false")).lower() != "false"
    out = {"name": node.get("Name"), "id": node.get("ID"), "status": status, "eligible": eligible, "busy": busy,
           "classes": classes, "gpu": meta.get("gpu"), "held": False, "until_back": False,
           "os": (node.get("Attributes") or {}).get("kernel.name")}
    return {**out, "ready": _ready(out)}


def _ready(n: dict) -> bool:
    """Whether a node's summary says the app can send it a job now."""
    return n["status"] == "ready" and n["eligible"] and not n["busy"] and not n.get("held")


def _why_not(n: dict) -> str:
    if n["status"] != "ready":
        return f"{n['name']} is {n['status']}"
    if n.get("held"):
        return f"{n['name']} is on hold"
    if not n["eligible"]:
        return f"{n['name']} is not taking jobs"
    return f"{n['name']} is busy"


def placement_wait(evals: list[dict]) -> str | None:
    """Why Nomad has not placed a dispatched job yet, from its evaluations, or None."""
    for ev in sorted(evals, key=lambda e: e.get("CreateIndex", 0), reverse=True):
        failed = ev.get("FailedTGAllocs") or {}
        metrics = failed.get("work") or next(iter(failed.values()), None)
        if not metrics:
            continue
        parts = []
        exhausted = metrics.get("DimensionExhausted") or {}
        if any("port" in k for k in exhausted):
            parts.append("every matching node is running another GPU job")
        elif exhausted:
            parts.append("matching nodes lack " + ", ".join(sorted(exhausted)))
        filtered = metrics.get("ConstraintFiltered") or {}
        if filtered and not parts:
            parts.append(f"{sum(filtered.values())} node(s) do not offer this class or are busy")
        if not parts:
            parts.append(f"{metrics.get('NodesEvaluated', 0)} node(s) evaluated, none fit")
        return "Nomad has no node for it yet: " + "; ".join(parts)
    return None


def _mins(seconds: float) -> int:
    return max(1, round(seconds / 60))


def _overhead(lines: int) -> float:
    """Seconds a render that is not costed part by part spends after its takes, joining and checking them."""
    return JOIN_ESTIMATE + CHECK_PER_TAKE * lines


def expected(samples, units: float, fixed: float, per: float) -> float:
    """Seconds a piece of work is expected to take on a node.

    samples: the node's recent [units, seconds] timings of the same kind of work, as placement.json holds them.
    units: the size of the work to estimate.
    fixed, per: the default line, fixed + per * units, which stands until TIMING_MIN samples exist.
    Returns the estimate, never below zero: the default line scaled by the samples' median ratio to it, so one
    job that ran long or short doesn't move it. Never raises, whatever samples is: what is not a timing of two
    finite numbers is passed over.
    """
    base = fixed + per * units
    ratios = [p[1] / (fixed + per * p[0]) for p in (samples if isinstance(samples, list) else [])
              if isinstance(p, (list, tuple)) and len(p) == 2
              and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in p)
              and p[0] >= 0 and p[1] >= 0 and fixed + per * p[0] > 0]
    return base * statistics.median(ratios) if len(ratios) >= TIMING_MIN else base


def _is_import(job: dict) -> bool:
    """Whether a job imports one saved chapter page. It writes only that chapter's files, on the app's machine."""
    return deps.is_import(job)


def _chapters(job: dict) -> set[int]:
    return set((job.get("meta") or {}).get("chapters") or [])


def _begun(n: dict) -> bool:
    """Whether a worker has run any of a job's stage: the app built the stage's bundle for a worker, and a worker
    sent back a part of the stage's log.

    n: the job's nomad record.
    """
    return bool(n.get("contact")) and bool(n.get("log_got"))


def _key_sha(key) -> str:
    """The hash a job's record keeps of a key that is no longer its key. Never raises."""
    return hashlib.sha256(str(key).encode("utf-8", "surrogateescape")).hexdigest()


def _unstarted(job: dict) -> bool:
    """Whether a running job was handed to a worker that never ran it, so it can be queued again.

    job: the job, with its nomad record.
    Returns False for a job that was asked to stop, and for one that was queued again TAKE_BACKS times already.
    """
    n = job["nomad"]
    return (bool(n.get("follows")) and not _begun(n) and not n.get("cancel")
            and job.get("taken_back", 0) < TAKE_BACKS)


def _left_behind(job: dict, status: str) -> bool:
    """Whether a running job's task ended because its node went away, so the job can be queued again.

    job: the job, with its nomad record.
    status: the client status of the task's allocation, which has ended.
    Returns True when Nomad calls the allocation lost, and when it failed after the app saw the node disconnected
    during this run of the stage. False for a job that was asked to stop, and for one that lost its node
    LOST_BACKS times in a row with no result between them.
    """
    n = job["nomad"]
    gone = status == "lost" or (status == "failed" and bool(n.get("cut_off")))
    return gone and not n.get("cancel") and job.get("lost_node", 0) < LOST_BACKS


def _share_chapter(a: set[int], b: set[int]) -> bool:
    """Whether two jobs with these chapters may work on one chapter. A job that names none may work on any."""
    return not a or not b or bool(a & b)


def _touches(job: dict) -> tuple[str | None, set[int] | None]:
    """The serial a job works on and its chapters, or None for chapters when it affects the whole serial."""
    if job["kind"] in SERIAL_WIDE and not _is_import(job):
        return job.get("slug"), None
    return job.get("slug"), _chapters(job)


def _reads_takes(job: dict) -> bool:
    """Whether a job reads its chapter's saved Breeze takes: a take check, and a Breeze render or join."""
    breeze = (job.get("meta") or {}).get("engine") == "breeze"
    return job["kind"] == "check-takes" or (job["kind"] == "render" and breeze)


def _starts_beside(job: dict) -> bool:
    """Whether a job can start beside a running chapter job of its serial."""
    return (job["kind"] in CONFIG_WRITERS or job["kind"] in LOOK_KINDS or job["kind"] == "character-pass"
            or _is_import(job))


def _look_conflict(job: dict, other: dict) -> bool:
    """conflicts() for two jobs on one serial of which one or both are LOOK_KINDS.

    job, other: as conflicts takes them.
    Returns True for two look passes, two draws and two image picks. An image pick and a draw wait for each
    other only when the draw names the pick's subject. A look pass and a character pass or an import wait for
    each other on a chapter that both work on. Every job and a reset of the bible wait for each other. Any
    other pair doesn't wait.
    """
    kinds = {job["kind"], other["kind"]}
    if "reset-bible" in kinds:
        return True
    if kinds == {"draw", "pick-image"}:
        pick, draw = (job, other) if job["kind"] == "pick-image" else (other, job)
        group, _, sid = str((pick.get("meta") or {}).get("subject") or "").partition("/")
        return not sid or sid in ((draw.get("meta") or {}).get(group) or [])
    if kinds <= LOOK_KINDS:
        return kinds == {"look-pass"} or "look-pass" not in kinds
    look, reader = (job, other) if job["kind"] == "look-pass" else (other, job)
    if look["kind"] == "look-pass" and (reader["kind"] == "character-pass" or _is_import(reader)):
        return _share_chapter(_chapters(look), _chapters(reader))
    return False


def _writes_styles(job: dict) -> bool:
    """Whether a job has a write of the library's styles file ahead of it: a style job, unless its meta says
    under "own" that it works on one serial's own text, and a draw that makes a style or sets a style's text, as
    its meta says under "styles", until its first stage has ended."""
    meta = job.get("meta") or {}
    if job["kind"] == "style":
        return not meta.get("own")
    n = job.get("nomad")
    return job["kind"] == "draw" and bool(meta.get("styles")) and not (n.get("stage") if isinstance(n, dict) else 0)


def _style_conflict(job: dict, other: dict) -> bool:
    """Whether two jobs wait for each other over the library's styles, whatever their serials.

    job, other: as conflicts takes them, of one serial or of two.
    Returns True for a job that renames a style beside a draw, an image pick or another style job, because the
    rename moves the folders they write to. True for two jobs that both have a write of the styles file ahead
    of them (_writes_styles), because each writes the file whole. Any other pair doesn't wait for the styles: a
    draw that only reads them has its copy with its bundle, and a serial's own text of a style is that serial's
    file.
    """
    kinds = {job["kind"], other["kind"]}
    if any(j["kind"] == "style" and (j.get("meta") or {}).get("rename") for j in (job, other)):
        return kinds <= {"style", "draw", "pick-image"}
    return _writes_styles(job) and _writes_styles(other)


def _over_styles(job: dict, other: dict) -> bool:
    """Whether two jobs that wait for each other do so over the library's styles, and not over a serial's files."""
    return job.get("slug") != other.get("slug") or any(
        j["kind"] == "style" and not (j.get("meta") or {}).get("own") for j in (job, other))


def _copy_conflict(job: dict, other: dict) -> bool:
    """Whether two jobs wait for each other over a voice that one of them copies out of the other's serial.

    job, other: as conflicts takes them, of one serial or of two.
    Returns True when one is a voice copy and the other is a VOICE_WRITERS job on the serial the copy reads,
    which names the copied voice among its characters and is not a cast that only writes briefs.
    """
    for copy, writer in ((job, other), (other, job)):
        meta, theirs = copy.get("meta"), writer.get("meta")
        if copy["kind"] != "copy-voice" or writer["kind"] not in VOICE_WRITERS:
            continue
        if not isinstance(meta, dict) or not isinstance(theirs, dict) or theirs.get("dry_run"):
            continue
        named = theirs.get("characters")
        if (meta.get("from") and meta["from"] == writer.get("slug") and isinstance(named, list)
                and meta.get("voice") in named):
            return True
    return False


def _name_conflict(job: dict, other: dict) -> bool:
    """Whether two jobs wait for each other over the names the serials go by, whatever their serials.

    job, other: as conflicts takes them, of one serial or of two.
    Returns True for two short-title jobs, because each checks its name against the other serials' names before
    it saves.
    """
    return job["kind"] == other["kind"] == "short-title"


def _shared(job: dict, other: dict) -> str | None:
    """What two jobs that wait for each other share when it is not the files of one serial, as a wait reason
    names it, or None."""
    if job.get("slug") != other.get("slug") and _copy_conflict(job, other):
        return "which works on the voice that is copied"
    if job.get("slug") != other.get("slug") and _name_conflict(job, other):
        return "which sets a name that two serials can't share"
    if _over_styles(job, other):
        return "which works with the library's styles"
    return None


def drew_nothing(job: dict, log: str) -> bool:
    """Whether the stage of a draw that just ended found nothing to draw, so its later stages have no work.

    job: the job.
    log: the end of the job's log.
    """
    return job.get("kind") == "draw" and "nothing to draw" in [line.strip() for line in log.splitlines()]


def conflicts(job: dict, other: dict) -> bool:
    """Whether job must wait for other.

    job: the job that would start, a record with kind, slug and meta.
    other: a job that runs or was queued ahead of it.
    Returns True when both work on one serial and either changes the whole serial or they share a chapter, with
    these exceptions. A SYNC_KIND job writes no library file, so it and any other job never wait for each other.
    A CONFIG_WRITERS job never waits for a CHAPTER_KINDS job. The two jobs of a NO_SHARED_FILE
    pair never wait for each other. The import of a saved page changes only its chapter, and it and a
    CONFIG_WRITERS job never wait for each other. A character pass and a CHAPTER_KINDS job or an import wait for
    each other only on a chapter that both work on, and one of them that names no chapter counts as working on
    every chapter. A screenplay never waits for a NO_SCRIPT_INPUT job. A VOICE_READERS job doesn't wait for a cast
    whose meta names a from_chapter after every chapter of the job. A pair with a LOOK_KINDS job waits as
    _look_conflict says. Also True, whatever the serials, for a pair that _style_conflict, _copy_conflict or
    _name_conflict names.
    Raises KeyError on a record without kind.
    """
    if _style_conflict(job, other) or _copy_conflict(job, other) or _name_conflict(job, other):
        return True
    slug, chapters = _touches(job)
    slug_other, chapters_other = _touches(other)
    if not slug or slug != slug_other:
        return False
    if SYNC_KIND in (job["kind"], other["kind"]):
        return False
    if job["kind"] in LOOK_KINDS or other["kind"] in LOOK_KINDS:
        return _look_conflict(job, other)
    if job["kind"] in CONFIG_WRITERS and other["kind"] in CHAPTER_KINDS:
        return False
    if job["kind"] in CHAPTER_KINDS and other["kind"] in NO_CHAPTER_INPUT:
        return False
    if job["kind"] == "screenplay" and other["kind"] in NO_SCRIPT_INPUT:
        return False
    if job["kind"] in VOICE_READERS and other["kind"] == "cast":
        meta = other.get("meta")
        first = meta.get("from_chapter") if isinstance(meta, dict) else None
        if isinstance(first, int) and chapters and max(chapters) < first:
            return False
    if frozenset({job["kind"], other["kind"]}) in NO_SHARED_FILE:
        return False
    if (_is_import(job) and other["kind"] in CONFIG_WRITERS) or (job["kind"] in CONFIG_WRITERS and _is_import(other)):
        return False
    if job["kind"] == "character-pass" and (other["kind"] in CHAPTER_KINDS or _is_import(other)):
        return _share_chapter(_chapters(job), chapters_other)
    if other["kind"] == "character-pass" and (job["kind"] in CHAPTER_KINDS or _is_import(job)):
        return _share_chapter(chapters, _chapters(other))
    return chapters is None or chapters_other is None or bool(chapters & chapters_other)


def _cast_units(meta: dict) -> int:
    """The candidates a cast is costed at: its candidates for each character it names. A cast for everyone counts
    as three characters, and one that follows a chapter's character pass as one."""
    who = len(meta.get("characters") or []) or (1 if meta.get("from_chapter") else 3)
    return (meta.get("candidates") or 3) * who


def _draw_units(meta: dict) -> int:
    """The images a draw is costed at: its candidates for each subject it names, or for each one that was counted
    when a draw for everyone was queued."""
    named = len(meta.get("characters") or []) + len(meta.get("settings") or [])
    who = named or meta.get("subjects")
    return (meta.get("candidates") or 2) * (who if isinstance(who, int) and who > 0 else DRAW_SUBJECTS)


def _int_flag(args: list, flag: str) -> int | None:
    """The integer that follows `flag` in args, or None when there is none."""
    if flag in args and args.index(flag) + 1 < len(args):
        try:
            return int(args[args.index(flag) + 1])
        except (TypeError, ValueError):
            return None
    return None


def job_stages(job: dict) -> list[dict] | None:
    """The Nomad dispatches a job runs as, in order, or None when it runs on the app's machine, as kinds.stages
    gives them."""
    return kinds.stages(job)


class NomadJobManager(JobManager):
    """JobManager that dispatches heavy jobs to the Nomad cluster. Worker requests arrive through worker_*()."""

    def __init__(self, nomad: NomadClient, prefix: str = PREFIX, **kwargs):
        self.nomad = nomad
        self.prefix = prefix
        self.workers: list[dict] = []
        self.nomad_state: dict = {"up": None, "error": None, "checked": None, "addr": nomad.addr}
        self._node_cache: dict[str, tuple[int, dict]] = {}
        self._last_nodes = 0.0
        self._local: dict[str, subprocess.Popen] = {}
        self._io_lock = threading.Lock()
        self._in_flight: set[str] = set()
        self._picked: dict[str, tuple[str, str]] = {}
        self._plan: dict[str, float] = {}
        self._takes_cache: dict[str, tuple[float, int]] = {}
        self._mirror_cache: dict[tuple[str, int], tuple[tuple, bool]] = {}
        self._work: dict[str, tuple[float, int, int]] = {}
        self._work_marks = 0
        self._applied: dict[str, int] = {}
        self._words_cache: dict[tuple[str, int], tuple[float, int]] = {}
        self._outlook: dict[str, dict] = {}
        self._outlook_at = 0.0
        self._outlook_cost = 0.0
        self._handing: dict | None = None
        super().__init__(**kwargs)
        self.media_dir = self.state_dir / "media"
        self.placement_file = self.state_dir / PLACEMENT_FILE
        self.placement = self._load_placement()

    # Routing

    @staticmethod
    def is_nomad(job: dict) -> bool:
        return bool(job.get("nomad")) or job_stages(job) is not None

    def stage(self, job: dict) -> dict | None:
        n = job.get("nomad")
        if n:
            return n["stages"][n["stage"]]
        stages = job_stages(job)
        return stages[0] if stages else None

    def lane(self, job: dict) -> str:
        st = self.stage(job)
        if st:
            return st["class"]
        return "local-heavy" if job["heavy"] else "local"

    def _build(self, kind, params, coming) -> dict:
        if kind != SYNC_KIND:
            return super()._build(kind, params, coming)
        if not isinstance(params, dict):
            raise ValueError("each job needs a kind and a params object")
        slug = _slug(params)
        node = str(params.get("node") or "")
        nodes = sorted(w["name"] for w in self.workers if GPU_CLASSES & set(w["classes"]))
        if node not in nodes:
            raise ValueError(f"{SYNC_KIND} needs a GPU node: {', '.join(nodes) or 'none is known yet'}")
        return {"args": [], "heavy": True, "gpu": False, "comfy": False, "title": f"Send audio to the app · {node}",
                "slug": slug, "meta": {"node": node}}

    # Persistence

    def _load(self) -> None:
        super()._load()
        for job in self.jobs.values():
            n = job.get("nomad")
            if job["status"] == "running" and n and not n.get("dispatched"):
                n["dispatching"] = True

    def _reconcile(self, job: dict, snap) -> None:
        if self.is_nomad(job):
            return
        self._reconcile_local(job, snap)

    def _load_placement(self) -> dict:
        data, note = read_state(self.placement_file)
        if note:
            self._tell(note)
        if note and data:
            # the unreadable file was moved aside, and the next start would take a folder without one for new
            try:
                write_state(self.placement_file, json.dumps(data, indent=1))
            except OSError as e:
                self._tell(f"{self.placement_file.name} could not be written again from its copy: {e}")
        return data or {}

    def _record_placement(self, job: dict, node: str | None, report: dict, success: bool) -> None:
        """Remembers the node that ran a chapter's render or take check as the node that holds its takes."""
        slug = job.get("slug")
        if not node or not slug:
            return
        touched = set(report.get("applied") or []) | set(report.get("unchanged") or [])
        chapters = self.placement.setdefault("chapters", {}).setdefault(slug, {})
        for n in (job.get("meta") or {}).get("chapters") or []:
            takes = f"chapters/{int(n):04d}/breeze_takes.json"
            if job["kind"] in ("render", "check-takes") and (success or takes in touched):
                chapters[str(n)] = node
            if success and job["kind"] == "render" and f"chapters/{int(n):04d}/chapter.yaml" in touched:
                self._record_rate(slug, int(n), node)
        self._takes_cache.clear()
        self._mirror_cache.clear()
        self._save_placement()

    def _save_placement(self) -> None:
        write_state(self.placement_file, json.dumps(self.placement, indent=1))

    # Holds

    def _holds(self) -> dict[str, dict]:
        """The nodes the app sends no job, as {name: {"until_back", "away", "at"}}. Never raises, whatever
        placement.json holds under "held": an entry that is not a hold is dropped, and the others stand."""
        holds = self.placement.get("held")
        if not isinstance(holds, dict):
            holds = self.placement["held"] = {}
        for name in [name for name, hold in holds.items() if not isinstance(hold, dict)]:
            del holds[name]
        return holds

    def _with_holds(self, nodes: list[dict]) -> list[dict]:
        """The summaries of Nomad's nodes with the app's holds on them.

        nodes: the summaries of the serial_audio nodes Nomad knows now.
        Returns a summary for each, with "held" and "until_back" set and a held node not ready. Ends a hold that
        lasts until its node is back: when the node was not ready, or not known to Nomad, and is ready again.
        """
        holds = self._holds()
        status = {w["name"]: w["status"] for w in nodes}
        changed = False
        for name, hold in list(holds.items()):
            if not hold.get("until_back"):
                continue
            up = status.get(name) == "ready"
            if up and hold.get("away"):
                del holds[name]
                print(f"[jobs] {name} is back, so its hold has ended", file=sys.stderr)
            elif not up and not hold.get("away"):
                hold["away"] = True
            else:
                continue
            changed = True
        if changed:
            self._save_placement()
        out = []
        for w in nodes:
            hold = holds.get(w["name"])
            w = {**w, "held": hold is not None, "until_back": bool(hold and hold.get("until_back"))}
            out.append({**w, "ready": _ready(w)})
        return out

    def hold_node(self, name: str, held: bool, until_back: bool = False) -> dict:
        """Stops sending a node jobs, or sends it jobs again.

        name: the node, as Nomad names it.
        held: True holds the node. Its running job carries on to its end, and its worker is handed no next one.
        until_back: with held, the hold ends by itself once the node was away and is ready again.
        Returns the node's summary as the next snapshot has it. Raises KeyError when no serial_audio node has
        that name.
        """
        with self.lock:
            if not any(w["name"] == name for w in self.workers):
                raise KeyError(name)
            holds = self._holds()
            if held:
                holds[name] = {"until_back": bool(until_back), "away": False, "at": now_iso()}
            else:
                holds.pop(name, None)
            self._save_placement()
            self.workers = self._with_holds(self.workers)
            return next(w for w in self.workers if w["name"] == name)

    def _node_for_paths(self, paths: list[str]) -> str | None:
        """The one serial_audio node whose OS writes paths like these, or None when that is not one node."""
        for p in paths:
            kind = ("windows" if WINDOWS_PATH_RE.match(p) else "darwin" if p.startswith("/Users/")
                    else "linux" if p.startswith("/") else None)
            if kind:
                names = [w["name"] for w in self.workers if w.get("os") == kind]
                return names[0] if len(names) == 1 else None
        return None

    def holder(self, job: dict) -> tuple[str | None, bool]:
        """The node that holds the takes a job works on, or None, and whether the job must run there.

        A Breeze join and a take check must run there while the media mirror lacks a take of the chapter. With
        every take in the mirror they run on any node, and a render reuses its takes on any node. The holder is
        then only the node that need not fetch them. A Drama 3 decode reads no takes, so no node holds it. A
        SYNC_KIND job must run on the node it names.
        """
        slug, kind, meta = job.get("slug"), job["kind"], job.get("meta") or {}
        if kind in ("render", "check-takes") and meta.get("chapters"):
            n = int(meta["chapters"][0])
            node = ((self.placement.get("chapters") or {}).get(slug) or {}).get(str(n))
            if not node:
                node = self._node_for_paths(list(exchange.take_files(lib.chapter_dir(slug, n)).values())[:5])
            needs_takes = kind == "check-takes" or (bool(meta.get("decode_only")) and _reads_takes(job))
            return node, needs_takes and not self._mirrored(slug, n)
        if kind == SYNC_KIND:
            return meta.get("node"), True
        return None, False

    def _mirrored(self, slug: str | None, n: int) -> bool:
        """Whether the media mirror holds a file for every take the chapter's takes file names.

        slug, n: the serial and the chapter.
        Returns True for a chapter without a takes file. Cached until the takes file changes or a worker sends
        the mirror a file.
        """
        if not slug:
            return True
        folder = lib.chapter_dir(slug, n)
        try:
            st = (folder / exchange.TAKES_FILE).stat()
        except OSError:
            return True
        stamp = (st.st_mtime_ns, st.st_size)
        hit = self._mirror_cache.get((slug, n))
        if hit and hit[0] == stamp:
            return hit[1]
        rels = [exchange.mirror_rel(raw) for raw in exchange.take_files(folder).values()]
        held = all(rel and (self.media_dir / rel).is_file() for rel in rels)
        self._mirror_cache[(slug, n)] = (stamp, held)
        return held

    def _save(self) -> None:
        with self._io_lock:
            super()._save()

    # Requests

    def cancel(self, jid: str, requeue: bool = False) -> dict:
        """Cancels a queued job, asks a running worker to stop, or stops a local job.

        jid: the job.
        requeue: True asks a job that runs on the cluster to stop and to go back into the queue at once, in its
            place. The queued jobs that need it then stay queued.
        Returns the job. A job that is cancelled or stopped skips the queued jobs that need it, once it has
        ended. Until then they wait for it. Raises KeyError for an unknown job, and ValueError when requeue is
        asked for a job that doesn't run on the cluster or that is stopping already.
        """
        with self.lock:
            job = self.jobs.get(jid)
            if job is None:
                raise KeyError(jid)
            if requeue:
                self._ask_back(job, "now")
                return job
            if job["status"] != "running" or not self.is_nomad(job):
                local = job["status"] == "running"
            else:
                n = job["nomad"]
                if not n.get("contact"):
                    job.update({"status": "cancelled", "finished": now_iso(),
                                "note": "stopped before a node started it" + (
                                    f"; the worker on {n.get('target')} gets no bundle for it" if n.get("follows")
                                    else f"; Nomad job {n['dispatched']} exits as soon as a node starts it"
                                    if n.get("dispatched") else "")})
                    self._append_log(job, f"\n[web] {job['note']}\n")
                    self._settle_needs()
                elif not n.get("cancel"):
                    n["cancel"] = True
                    n["stop_at"] = time.time()
                    job["stopping"] = True
                    self._append_log(job, "\n[web] stop requested; the worker stops within a few seconds\n")
                elif n.get("requeue") or (n.get("evict") and not n.get("by_user")):
                    how = "on its way back into the queue" if n.pop("requeue", None) else "pausing for another"
                    n["by_user"] = bool(n.get("evict"))
                    self._append_log(job, f"\n[web] stop requested while the job was {how}, so it is not queued "
                                          f"again\n")
                self._save()
                return job
        if not local:
            return super().cancel(jid)
        if os.name == "nt":
            return super().cancel(jid)
        with self.lock:
            pid = job.get("pid")
            if pid:
                try:
                    os.killpg(pid, signal.SIGTERM)
                except OSError:
                    pass
            proc = self._local.pop(jid, None)
            if proc is not None:
                threading.Thread(target=proc.wait, name="reap", daemon=True).start()
            job.update({"status": "stopped", "finished": now_iso(), "note": "stopped from the web app"})
            self._append_log(job, f"\n[web] {job['note']}\n")
            self._settle_needs()
            self._save()
        return job

    # Reading

    def progress(self, job: dict, now: float | None = None) -> dict | None:
        if job["status"] != "running" or not job.get("nomad"):
            return super().progress(job, now)
        n = job["nomad"]
        if job.get("stopping") or n.get("cancel"):
            return {"phase": "stopping", "fraction": None, "eta": None, "detail": "stopping", "node": n.get("node")}
        if not n.get("contact"):
            node = n.get("node") or n.get("target")
            where = (n.get("wait") or ("dispatching to Nomad" if n.get("dispatching") else
                     f"starting on {node}" if node else "waiting for Nomad to place it"))
            return {"phase": "waiting", "fraction": None, "eta": None, "detail": where, "node": node}
        now = now or time.time()
        p = super().progress(job, now) or {"phase": "running", "fraction": None, "eta": None, "detail": ""}
        if n.get("wait"):
            p["detail"] = n["wait"]
        elif p.get("phase") in ("starting", "running", "briefs"):
            last = next((ln.strip() for ln in reversed(read_tail(self.log_path(job), 4000).splitlines()) if ln.strip()), "")
            if last.startswith("[worker] waiting:"):
                p.update({"phase": "waiting", "detail": last[len("[worker] "):], "eta": None, "fraction": None})
        st = n["stages"][n["stage"]]
        if p.get("phase") != "waiting":
            self._fill_eta(job, p, now)
        label = (f"{st.get('label') or 'stage'} ({n['stage'] + 1} of {len(n['stages'])})"
                 if len(n["stages"]) > 1 else "")
        p["detail"] = ", ".join(x for x in (n.get("node"), label, p.get("detail")) if x)
        p["node"] = n.get("node")
        return p

    def _fill_eta(self, job: dict, p: dict, now: float) -> None:
        """Gives a running cluster job's progress the seconds left to the end of the job.

        job: the running job.
        p: its progress, changed in place. An eta the log gave is kept, and one that is missing is the stage's
            expected length less the time since its step began. The stages still to come are added to both, and
            "ahead" then holds their share of the eta.
        now: the current time.
        Returns nothing. Leaves eta as None for a Breeze render whose takes nobody has counted yet.
        """
        n = job["nomad"]
        st, node = n["stages"][n["stage"]], n.get("node") or n.get("target") or ""
        if p.get("eta") is None and p.get("phase") != "done":
            if st["class"] != "llm" and self._is_breeze(job) and self._known_takes(job) is None:
                return
            began = (n.get("marks") or {}).get("step")
            # the way from the dispatch to the step is behind a step that has begun
            total = self._stage_seconds(job, st, node) - (PRE_STEP if began and st["class"] == "llm" else 0.0)
            spent = max(0.0, now - began) if began else 0.0
            p["eta"] = max(total - spent, OVERRUN_SHARE * total)
            if p.get("fraction") is None and began and spent + p["eta"] > 0:
                p["fraction"] = spent / (spent + p["eta"])
        ahead = sum(self._stage_best(job, later) for later in n["stages"][n["stage"] + 1:])
        if ahead and p.get("eta") is not None:
            began = _ts(job.get("started"))
            p["eta"] += ahead
            p["ahead"] = ahead
            p["fraction"] = (now - began) / (now - began + p["eta"]) if began and now > began else None

    def _render_timing(self, job: dict) -> dict:
        n = job.get("nomad") or {}
        if not n or not self._is_breeze(job):
            return {}
        node = n.get("node") or n.get("target") or ""
        make = self._known_takes(job)
        return {"marks": n.get("marks") or {}, "cost": self._cost(job, node), "make": make,
                "hear": None if make is None else make + self._known_unheard(job)}

    def minutes_per_line(self) -> float:
        """Minutes a line takes in a Breeze render of a whole chapter, on the breeze node that is fastest at it."""
        nodes = [w["name"] for w in self.workers if "breeze" in w["classes"]]
        if not nodes:
            return super().minutes_per_line()
        probe = {"kind": "render", "meta": {"engine": "breeze", "lines": DEFAULT_LINES}}
        return min(self._render_seconds(probe, node, DEFAULT_LINES) for node in nodes) / 60 / DEFAULT_LINES

    def snapshot(self) -> dict:
        snap = super().snapshot()
        with self.lock:
            age = max(0.0, snap["now"] - self._outlook_at)
            outlook = {jid: dict(o) for jid, o in self._outlook.items()}
        ends = []
        for item in snap["jobs"]:
            item["pausable"] = item["status"] == "running" and self._pausable(item)
            if item.get("nomad"):
                item["nomad"] = {k: v for k, v in item["nomad"].items() if k not in ("key", "marks")}
            item.pop("gave_way", None)
            if item["status"] not in ("queued", "running"):
                continue
            item.pop("estimate", None)
            o = outlook.get(item["id"]) or {}
            for key in ("estimate", "on"):
                if o.get(key) is not None:
                    item[key] = o[key]
            for key in ("start_in", "end_in"):
                if o.get(key) is not None:
                    item[key] = max(0.0, o[key] - age)
            ends.append(item.get("end_in"))
        snap.update({"executor": "nomad", "workers": self.workers, "nomad": self.nomad_state, "requeue": True,
                     "queue_end_in": max(ends) if ends and None not in ends else None})
        return snap

    # The loop

    def tick(self) -> None:
        now = time.time()
        if now - self._last_nodes >= NODE_POLL:
            self._last_nodes = now
            self._poll_nodes()
        self._poll_jobs(now)
        dispatch = []
        with self.lock:
            for job in [j for j in self.jobs.values() if j["status"] == "running"]:
                if self.is_nomad(job):
                    self._check_stop(job, now)
                    n = job.get("nomad") or {}
                    if (n.get("dispatching") and job["id"] not in self._in_flight
                            and now >= n.get("retry_at", 0)):
                        dispatch.append(job["id"])
                else:
                    self._reconcile_local(job, None)
                    if job["status"] != "running":
                        self._stale_work(job.get("slug"))
            changed = self._schedule(now, dispatch)
            if changed:
                self._save()
        for jid in dispatch:
            self._dispatch(jid)
        self._poll_work(now)
        if now - self._outlook_at >= OUTLOOK_REST * self._outlook_cost:
            with self.lock:
                began = time.time()
                # a forecast that fails leaves no old times behind
                self._outlook = {}
                self._outlook, self._outlook_at = self._forecast(now), now
                self._outlook_cost = time.time() - began

    def _poll_work(self, now: float) -> None:
        """Counts the takes that queued Breeze renders would make and hear, for the queue's estimates.

        now: the current time.
        Returns nothing. Counts WORK_PER_TICK renders a call, in queue order: the ones without a count or marked
        for another count first, then the ones whose count is older than TAKES_CACHE_SECONDS. Reads the library
        outside the lock. A chapter that can't be planned counts as all its lines to make. A count that was
        marked for another count while it was read stays marked. Forgets the counts of jobs that are no longer
        queued or running.
        """
        with self.lock:
            for jid in [k for k in self._work if (self.jobs.get(k) or {}).get("status") not in ("queued", "running")]:
                del self._work[jid]
            todo, marked = [], self._work_marks
            for j in self.jobs.values():
                meta = j.get("meta") or {}
                if (j["status"] != "queued" or not self._is_breeze(j) or meta.get("decode_only")
                        or not meta.get("chapters")):
                    continue
                at = self._work.get(j["id"], (None, 0, 0))[0]
                if at is None or now - at > TAKES_CACHE_SECONDS:
                    todo.append((at or 0.0, start_order(j), j["id"], j["slug"], int(meta["chapters"][0]),
                                 _int_flag(list(j.get("args") or []), "--seed"), meta.get("runner"),
                                 meta.get("lines") or DEFAULT_LINES))
        for _, _, jid, slug, number, seed, runner, lines in sorted(todo)[:WORK_PER_TICK]:
            try:
                changes = render_changes(slug, number, seed, runner, stored=True)
                needed, unheard = changes["make"] + changes["retake"], changes["unheard"]
            except Exception:
                needed, unheard = lines, 0
            with self.lock:
                self._work[jid] = (time.time() if marked == self._work_marks else 0.0, needed, unheard)

    def _stale_work(self, slug: str | None, chapters: set[int] | None = None) -> None:
        """Marks the counts of a serial's queued renders for counting again. They stand until then.

        slug: the serial.
        chapters: the chapters whose renders are marked, or None for every render of the serial.
        A count that _poll_work is reading at that moment is marked too, whatever its serial and chapter.
        """
        self._work_marks += 1
        for jid, (_, needed, unheard) in list(self._work.items()):
            other = self.jobs.get(jid) or {}
            if other.get("slug") == slug and (chapters is None or chapters & _chapters(other)):
                self._work[jid] = (0.0, needed, unheard)

    def _poll_nodes(self) -> None:
        try:
            stubs = self.nomad.nodes()
            out = []
            for stub in stubs:
                cached = self._node_cache.get(stub["ID"])
                if cached is None or cached[0] != stub.get("ModifyIndex"):
                    cached = (stub.get("ModifyIndex"), self.nomad.node(stub["ID"]))
                    self._node_cache[stub["ID"]] = cached
                full = {**cached[1], "Status": stub.get("Status"), "Drain": stub.get("Drain"),
                        "SchedulingEligibility": stub.get("SchedulingEligibility")}
                summary = worker_summary(full)
                if summary["classes"]:
                    out.append(summary)
            with self.lock:
                self.workers = sorted(self._with_holds(out), key=lambda n: n["name"] or "")
            self.nomad_state.update({"up": True, "error": None, "checked": time.time()})
        except NomadError as e:
            self.nomad_state.update({"up": False, "error": str(e), "checked": time.time()})

    def _poll_jobs(self, now: float) -> None:
        with self.lock:
            for key in [k for k in self.troubles if k.startswith("poll ")
                        and (self.jobs.get(k[5:]) or {}).get("status") != "running"]:
                del self.troubles[key]
            todo = [(j["id"], j["nomad"]["dispatched"], bool(j["nomad"].get("ended_seen")))
                    for j in self.jobs.values()
                    if j["status"] == "running" and j.get("nomad") and j["nomad"].get("dispatched")
                    and now - j["nomad"].get("polled", 0) >= JOB_POLL]
        for jid, dispatched, ended in todo:
            seen: dict = {"polled": now}
            try:
                allocs = self.nomad.allocations(dispatched)
                seen["allocs"] = allocs
                if not allocs:
                    seen["evals"] = self.nomad.evaluations(dispatched)
                elif ended:
                    alloc = max(allocs, key=lambda a: a.get("CreateTime", 0))
                    try:
                        seen["tail"] = self.nomad.task_log(alloc["ID"])
                    except NomadError:
                        seen["tail"] = ""
            except NomadError as e:
                seen["error"] = e
            with self.lock:
                job = self.jobs.get(jid)
                if job and job["status"] == "running" and job.get("nomad", {}).get("dispatched") == dispatched:
                    try:
                        self._apply_poll(job, seen, now)
                        self.troubles.pop(f"poll {jid}", None)
                    except Exception as e:
                        self.troubles[f"poll {jid}"] = self._trouble(f"what Nomad says of {job.get('title') or jid} "
                                                                     f"could not be read", e)

    def _apply_poll(self, job: dict, seen: dict, now: float) -> None:
        n = job["nomad"]
        n["polled"] = seen["polled"]
        err = seen.get("error")
        if err is not None:
            if err.status == 404 and _unstarted(job):
                self._take_back(job, f"Nomad no longer knows the task that was handed this job, {n['dispatched']}")
            elif err.status == 404 and n.get("cut_off") and _left_behind(job, "lost"):
                self._take_back(job, f"{n.get('node')} went away while it ran this job", lost=True)
            elif err.status == 404:
                self._finish(job, "lost", f"Nomad no longer knows job {n['dispatched']}")
            return
        allocs = seen.get("allocs") or []
        if not allocs:
            n["wait"] = placement_wait(seen.get("evals") or [])
            return
        alloc = max(allocs, key=lambda a: a.get("CreateTime", 0))
        n.update({"alloc": alloc["ID"], "node": alloc.get("NodeName") or n.get("node"),
                  "client_status": alloc.get("ClientStatus")})
        status = alloc.get("ClientStatus")
        if status == "unknown":
            n["cut_off"] = True
            n["wait"] = (f"{n['node']} is disconnected; the job carries on if it reconnects within "
                         f"{LOST_AFTER_MINUTES} minutes, and is queued again if it doesn't")
            return
        n["wait"] = None
        if status not in ("complete", "failed", "lost"):
            return
        if _unstarted(job):
            self._take_back(job, f"the task on {n['node']} that was handed this job ended before it ran it")
            return
        if not n.get("ended_seen"):
            n["ended_seen"] = now
            n["polled"] = 0
            return
        if now - n["ended_seen"] < END_GRACE or "tail" not in seen:
            return
        events = [e for t in (alloc.get("TaskStates") or {}).values() for e in (t.get("Events") or [])]
        last = next((e.get("DisplayMessage") or e.get("Type") for e in reversed(events)
                     if e.get("Type") not in ("Received", "Task Setup", "Started")), "")
        tail = seen.get("tail") or ""
        if tail.strip():
            self._append_log(job, "\n[web] the end of the task's stderr in Nomad:\n" + tail.rstrip() + "\n")
        if n.get("evict") and not n.get("by_user"):
            self._queue_evicted(job, answered=False)
            return
        if n.get("requeue"):
            self._queue_stopped(job, answered=False)
            return
        if _left_behind(job, status):
            self._take_back(job, f"{n['node']} went away while it ran this job", lost=True)
            return
        self._finish(job, "lost" if status == "lost" else "failed",
                     f"the Nomad allocation on {n['node']} ended {status} without a result" + (f": {last}" if last else ""))

    def _check_stop(self, job: dict, now: float) -> None:
        n = job["nomad"]
        if n.get("cancel") and now - n.get("stop_at", now) > STOP_GRACE:
            paused = n.get("evict") and not n.get("by_user")
            back = n.get("requeue")
            why = "the worker did not confirm the stop" + (" that paused it for another job" if paused else
                                                           " that was to put it back into the queue" if back else "")
            self._finish(job, "stopped", f"{why}; check Nomad job {n.get('dispatched')}")

    def _finish(self, job: dict, status: str, note: str, code: int | None = None) -> None:
        job.update({"status": status, "finished": now_iso(), "note": note, "exit_code": code})
        job.pop("stopping", None)
        self._takes_cache.clear()
        self._mirror_cache.clear()
        self._append_log(job, f"\n[web] {note}\n")
        if status != "done":
            self._settle_needs()
        self._save()

    # Scheduling

    def _schedule(self, now: float, dispatch: list[str]) -> bool:
        changed = bool(self._settle_needs())
        running = [j for j in self.jobs.values() if j["status"] == "running"]
        queued = sorted((j for j in self.jobs.values() if j["status"] == "queued"), key=start_order)
        self.wait_reasons = {}
        self._plan = {}
        blocked: dict[str, dict] = {}
        trouble = None
        for job in queued:
            try:
                changed = self._offer(job, running, blocked, dispatch) or changed
            except Exception as e:
                # one record that can't be read raises for every job that is weighed against it
                trouble = trouble or self._trouble(f"the pass could not place {job.get('title') or job.get('id')}", e)
                if job.get("status") == "queued":
                    self.wait_reasons[job.get("id") or ""] = f"the app could not work out whether it can start: {said(e)}"
                else:
                    changed = True
                    if job.get("status") == "running" and all(job is not other for other in running):
                        running.append(job)
        if trouble:
            self.troubles["schedule"] = trouble
        else:
            self.troubles.pop("schedule", None)
        return changed

    def _offer(self, job: dict, running: list[dict], blocked: dict[str, dict], dispatch: list[str]) -> bool:
        """Starts one queued job in a scheduling pass, or records why it waits.

        job: the queued job.
        running: the running jobs, which gets the job when it starts.
        blocked: the first job of each lane that waits in this pass, which gets the job when it is the first.
        dispatch: the ids of the jobs to dispatch after the pass, which gets the job's unless a worker was handed it.
        Returns whether the job's record changed: it started, or was skipped as done already.
        """
        lane = self.lane(job)
        first = blocked.get(lane)
        held = (backlog_wait(job, self.jobs.values()) if job.get("backlog") and not between_stages(job)
                else None)
        if held:
            reason = held
        elif first and lane not in CLASSES and (not _starts_beside(job) or conflicts(job, first)):
            reason = f"queued behind {first['title']}"
        else:
            reason = self._blocker_for(job, lane, running)
        if reason:
            self.wait_reasons[job["id"]] = reason
            blocked.setdefault(lane, job)
            return False
        job["needs"] = []
        if not job.get("nomad"):
            stale = self._already_done(job)
            if stale:
                job.update({"status": "skipped", "finished": now_iso(), "note": stale})
                return True
        if lane in CLASSES:
            node, cls = self._picked.pop(job["id"], (None, None))
            self._mark_dispatch(job, node, cls)
            if not self._handed(job, node):
                dispatch.append(job["id"])
        else:
            self._launch_local(job)
        if job["status"] == "running":
            running.append(job)
        return True

    def _handed(self, job: dict, node: str | None) -> bool:
        """Hands a job that a pass just marked for dispatch to the worker the pass runs for, if it is that worker's.

        job: the job, marked by _mark_dispatch.
        node: the node the pass picked for it, or None.
        Returns whether the job is now that worker's. It is when the pass runs for a worker (_hand_next), the
        worker has no job from this pass yet, and the job goes to the worker's node as the class its task was
        dispatched for. The job then counts as dispatched under the worker's Nomad job, so the app follows it by
        that task and doesn't dispatch a Nomad job for it.
        """
        handing = self._handing
        if (not handing or handing.get("got") or not node or node != handing["node"]
                or self.lane(job) != handing["class"]):
            return False
        job["nomad"].update({"dispatching": False, "dispatched": handing["dispatched"], "dispatched_at": now_iso(),
                             "follows": handing["from"]})
        handing["got"] = job["id"]
        self._append_log(job, f"[web] handed to the worker on {node} as it finished {handing['title']}, so it runs "
                              f"in that task, {handing['dispatched']}, and what the task has loaded stays up\n")
        return True

    def _take_back(self, job: dict, why: str, lost: bool = False) -> None:
        """Queues a job again that was handed to a worker which never ran it, or whose node went away.

        job: the job, running under a worker's task.
        why: what happened to the worker's task, for the job's log.
        lost: whether the node went away while it ran the job. The job then counts under lost_node, and its note
            says why it waits again.
        Returns nothing. The stage that did not end runs again, and the stages before it stand. The job's next
        worker gets another key, so that worker's key no longer fits the job.
        """
        n = job["nomad"]
        if n["stage"] == 0 and not n.get("reports"):
            job.pop("nomad")
            job["started"] = None
        else:
            n.update({"dispatched": None, "alloc": None, "follows": None, "dispatching": False, "contact": None,
                      "client_status": None, "ended_seen": None, "wait": None, "cut_off": None,
                      "key": secrets.token_urlsafe(24)})
        count = "lost_node" if lost else "taken_back"
        job.update({"status": "queued", "note": f"{why}, so it is queued again" if lost else None,
                    count: job.get(count, 0) + 1})
        self._append_log(job, f"[web] {why}, so the job is queued again\n")
        self._save()

    def _hand_next(self, job: dict, node: str | None, cls: str, dispatched: str | None, code: str,
                   report: dict) -> None:
        """Hands the worker that just finished a stage of job the queued job its node would get next.

        job: the job whose result the worker just sent, already finished or queued for its next stage.
        node: the worker's node.
        cls: the class the worker's task was dispatched for.
        dispatched: the id of the worker's Nomad job.
        code: the version of the code the worker runs.
        report: the report the worker gets, which receives the id of the handed job under "next".
        Doesn't hand a job when HAND_NEXT is off, when the class is not of HAND_CLASSES, or when the worker's code
        is not the app's. Else runs a scheduling pass now, and the first job it would dispatch to the node as that
        class becomes the worker's. The pass marks every other job it would start, and the next tick dispatches those.
        Never raises.
        """
        if not HAND_NEXT or not node or not dispatched or cls not in HAND_CLASSES:
            return
        handing = {"node": node, "class": cls, "dispatched": dispatched, "from": job["id"], "title": job["title"],
                   "got": None}
        try:
            if code != exchange.code_version():
                return
            self._handing = handing
            self._schedule(time.time(), [])
        except Exception as e:
            self._trouble(f"no next job handed after {job.get('id')}", e)
        finally:
            self._handing = None
            if handing["got"]:
                report["next"] = handing["got"]
            self._save()

    def _with_next(self, jid: str, report: dict) -> dict:
        """A stage's report as its worker gets it.

        jid: the job the report is for.
        report: the stored report, which names the job handed to the worker under "next", by id.
        Returns the report with "next" as {"job", "key"} while that job still waits for this worker, and without
        "next" otherwise.
        """
        handed = report.get("next")
        other = self.jobs.get(handed) if isinstance(handed, str) else None
        n = (other or {}).get("nomad") or {}
        if not other or other["status"] != "running" or n.get("follows") != jid or n.get("contact"):
            return {k: v for k, v in report.items() if k != "next"}
        return {**report, "next": {"job": handed, "key": n["key"]}}

    def _blocker_for(self, job: dict, lane: str, running: list[dict]) -> str | None:
        """Why the queued job cannot start now, or None."""
        if job.get("paused"):
            return PAUSED_WAIT
        if self.paused and (lane in CLASSES or job["heavy"]):
            return "the queue is on hold"
        needed = deps.waits_for(job, self.jobs)
        if needed:
            return needed
        # a job that is not backlog work never waits for backlog work that has not started, which waits for it.
        # Nor does a job wait for one that needs it, wherever the two are in the queue
        earlier = next((j for j in self.jobs.values() if j["status"] == "queued" and j["seq"] < job["seq"]
                        and conflicts(job, j)
                        and (job.get("backlog") or not j.get("backlog") or between_stages(j))
                        and not deps.leans_on(j, job, self.jobs)), None)
        if earlier:
            shared = _shared(job, earlier)
            return f"waiting for {earlier['title']}, queued ahead of it" + (
                f", {shared}" if shared else " on the same serial")
        for other in running:
            if conflicts(job, other):
                shared = _shared(job, other)
                if shared:
                    return f"waiting for {other['title']}, {shared}"
                if job["kind"] in LOOK_KINDS and other["kind"] in LOOK_KINDS:
                    return f"waiting for {other['title']}, which writes the same looks or images"
                wide = ((_touches(other)[1] is None or _touches(job)[1] is None)
                        and not _chapters(job) & _chapters(other))
                return f"waiting for {other['title']}" + (", which changes the whole serial" if wide else
                                                          ", which works on the same chapter")
            if not job.get("slug") or other.get("slug") != job["slug"]:
                continue
            n = other.get("nomad")
            # a chapter job reads the serial's files when it builds its bundle, not when it is dispatched
            if _starts_beside(job) and job["kind"] not in NO_CHAPTER_INPUT and not (n or {}).get("contact"):
                return f"waiting for {other['title']}" + (" to fetch its bundle" if n else "")
            # an import writes its files in place, so a job that builds a bundle starts after it
            if lane in CLASSES and _is_import(other):
                return f"waiting for {other['title']}"
        if lane not in CLASSES:
            return None
        if not self.nomad.token:
            return "the app has no Nomad dispatch token (see deploy/README.md)"
        if self.nomad_state["up"] is False:
            return f"waiting for Nomad: {self.nomad_state['error']}"
        if self.nomad_state["up"] is None:
            return "checking which Nomad nodes can take it"
        if lane in GPU_CLASSES:
            node, cls, reason = self._pick_node(job, lane, running)
            if reason:
                return reason
            self._picked[job["id"]] = (node, cls)
            return None
        offering = [n for n in self.workers if lane in n["classes"]]
        if not offering:
            return f"no Nomad node offers {lane} jobs yet (client meta serial_audio, see deploy/README.md)"
        ready = [n for n in offering if n["ready"]]
        if not ready:
            return f"no {lane} node is ready: " + ", ".join(_why_not(n) for n in offering)
        mine = [j for j in running if j.get("nomad") and self.lane(j) == lane]
        if len(mine) >= LLM_SLOTS:
            return f"waiting for a running Claude job to finish, {LLM_SLOTS} run at once"
        return None

    def _pick_node(self, job: dict, lane: str, running: list[dict]) -> tuple[str | None, str | None, str | None]:
        """The node and class a GPU job runs on, as (node, class, None), or (None, None, why it waits).

        A node runs one GPU job at a time. A job that needs a node's files, because the media mirror has no copy
        of them, gets that node. Any other job goes to the ready node where its estimated finish is earliest,
        counting the node's running job and the queued jobs already waiting for it, and waits for a busy node when
        that beats every free one by WAIT_MARGIN. A job that waits adds its estimate to the node's timeline for
        the rest of the pass. For a job that is not backlog work, a node counts as free after EVICT_SECONDS when
        _evictable allows its running job and that job has more than EVICT_SECONDS and WAIT_MARGIN left. When such
        a node is the choice, and no busy node that frees by itself ends the job within WAIT_MARGIN of it, that
        running job is asked to stop and this one waits for its node. A job asks one running job to stop.
        """
        on = {j["nomad"].get("target") or j["nomad"].get("node"): j for j in running
              if j.get("nomad") and self.lane(j) in GPU_CLASSES}
        busy = set(on)
        asked = next((j for j in running if job.get("id") and (j.get("nomad") or {}).get("evict") == job["id"]), None)
        stopping = (asked["nomad"].get("target") or asked["nomad"].get("node")) if asked else None
        gives = {} if job.get("backlog") or asked or job.get("asked_stop") else {
            name: j for name, j in on.items()
            if self._evictable(j) and self._remaining(j) > EVICT_SECONDS + WAIT_MARGIN}
        holder, required = self.holder(job)
        if required and holder:
            w = next((w for w in self.workers if w["name"] == holder), None)
            need = f"{holder}, which holds the files this job needs"
            if w is None:
                return None, None, f"waiting for {need}, to offer serial_audio jobs"
            if not w["ready"]:
                return None, None, f"waiting for {need}: {_why_not(w)}"
            if holder in busy:
                self._plan[holder] = self._plan.get(holder, 0.0) + self._duration(job, holder, holder)
                if holder in gives:
                    self._evict(gives[holder], job)
                if holder in gives or holder == stopping:
                    return None, None, f"waiting for {on[holder]['title']} to stop on {holder}, which is backlog work"
                return None, None, f"waiting for {need} and is running another GPU job"
            if lane not in w["classes"]:
                return None, None, f"{need}, does not offer {lane} jobs"
            return holder, lane, None
        offering = [w for w in self.workers if lane in w["classes"]]
        if not offering:
            return None, None, f"no Nomad node offers {lane} jobs yet (client meta serial_audio, see deploy/README.md)"
        ready = [w for w in offering if w["ready"]]
        if not ready:
            return None, None, f"no {lane} node is ready: " + ", ".join(_why_not(w) for w in offering)
        if stopping in {w["name"] for w in ready}:
            self._plan[stopping] = self._plan.get(stopping, 0.0) + self._duration(job, stopping, holder)
            return None, None, f"waiting for {asked['title']} to stop on {stopping}, which is backlog work"
        free = {w["name"]: self._free_at(w["name"], running) for w in ready}
        for name in gives:
            if name in free:
                free[name] = min(free[name], EVICT_SECONDS + self._plan.get(name, 0.0))
        est = {w["name"]: free[w["name"]] + self._duration(job, w["name"], holder) for w in ready}
        order = [w["name"] for w in sorted(ready, key=lambda w: (est[w["name"]], w.get("gpu") != "nvidia", w["name"]))]
        best = order[0]
        if best not in busy:
            return best, lane, None
        idle = [name for name in order if name not in busy]
        if idle and est[best] + WAIT_MARGIN > est[idle[0]]:
            return idle[0], lane, None
        if best in gives:
            own = next((name for name in order if name in busy and name not in gives), None)
            if own is not None and est[own] < est[best] + WAIT_MARGIN:
                best = own
                if idle and est[best] + WAIT_MARGIN > est[idle[0]]:
                    return idle[0], lane, None
        self._plan[best] = self._plan.get(best, 0.0) + self._duration(job, best, holder)
        if best in gives:
            self._evict(gives[best], job)
            return None, None, f"waiting for {on[best]['title']} to stop on {best}, which is backlog work"
        if idle:
            return None, None, (f"waiting for {best}, about {_mins(est[best])} min, instead of about "
                                f"{_mins(est[idle[0]])} min on {idle[0]} now")
        others = ", ".join(sorted(name for name in order if name in busy and name != best))
        return None, None, (f"waiting for {best}, about {_mins(est[best])} min"
                            + (f" ({others} busy too)" if others else ""))

    def _free_at(self, node: str, running: list[dict]) -> float:
        """Seconds until node can take a job: its running GPU job's remaining estimate, plus the queued jobs that
        chose to wait for it earlier in this pass. A job that was asked to stop counts EVICT_SECONDS at most."""
        mine = [min(self._remaining(j), EVICT_SECONDS) if j["nomad"].get("cancel") else self._remaining(j)
                for j in running if j.get("nomad") and self.lane(j) in GPU_CLASSES
                and (j["nomad"].get("target") or j["nomad"].get("node")) == node]
        return max(mine, default=0.0) + self._plan.get(node, 0.0)

    def _evictable(self, job: dict) -> bool:
        """Whether a running job gives its node to a job that is not backlog work.

        job: a running job.
        Returns True for a backlog Breeze render whose bundle a worker fetched, that has not started its join,
        that nobody asked to stop and that has not given way before. True as well for a backlog draw that is
        not a redraw, whose bundle a worker fetched on a GPU node and that nobody asked to stop. A draw gives way
        each time. False while EVICT is off.
        """
        if not (EVICT and job.get("backlog")) or not self._pausable(job):
            return False
        return job["kind"] == "draw" or not job.get("evicted")

    def _pausable(self, job: dict) -> bool:
        """Whether a running job keeps what it made when it stops and runs again.

        job: a running job, or the copy of one that the page gets.
        Returns True for a Breeze render whose bundle a worker fetched and that has not started its join, and for
        a draw that is not a redraw, in its images stage on a GPU node. False for a job that was asked to stop.
        A render keeps its takes and hears the new ones again, and a draw keeps the subjects it filed.
        """
        n = job.get("nomad") or {}
        if not n.get("contact") or n.get("cancel"):
            return False
        if job["kind"] == "draw":
            # a redraw that is queued again would paint the subjects it has filed once more
            return n["stages"][n["stage"]]["class"] != "llm" and "--redraw" not in job.get("args", [])
        return (self._is_breeze(job) and not (job.get("meta") or {}).get("decode_only")
                and "join" not in (n.get("marks") or {}))

    def _evict(self, job: dict, other: dict) -> None:
        """Asks the worker of a backlog render or draw to stop, so its node goes to a job that is not backlog work.

        job: the render or the draw, which _evictable allows.
        other: the job that gets the node.
        Returns nothing. The render is queued again when its worker confirms the stop, or when its task ends
        without a result. It ends as stopped when the worker does not confirm within STOP_GRACE.
        """
        job["nomad"].update({"cancel": True, "stop_at": time.time(), "evict": other.get("id") or True})
        job["stopping"] = True
        other["asked_stop"] = job["id"]
        self._append_log(job, f"\n[web] paused for {other.get('title')}: backlog work gives its node to a job "
                              f"that is not; the worker stops within a few seconds\n")
        self._save()

    def _queue_evicted(self, job: dict, answered: bool = True) -> None:
        """Queues a backlog render or draw again that was asked to stop for another job.

        job: the render or the draw.
        answered: whether its worker sent the stopped stage's result, which was just applied.
        Returns nothing. A render keeps the takes the app has, and it gives way once. A draw keeps the images it
        filed. A repeated upload of that result gets the report the first one got.
        """
        n = job.pop("nomad")
        other = self.jobs.get(n["evict"]) if isinstance(n.get("evict"), str) else None
        job.pop("stopping", None)
        job.update({"status": "queued", "started": None, "exit_code": None, "evicted": True,
                    "gave_way": {"key_sha": _key_sha(n.get("key")),
                                 "report": (n.get("reports") or {}).get(str(n.get("stage")))},
                    "note": f"paused for {other['title'] if other else 'another job'} and queued again"})
        self._takes_cache.clear()
        self._append_log(job, f"\n[web] {job['note']}, " + ("with what it made\n" if answered else
                                                            "after its task ended without a result\n"))
        self._save()

    def _ask_back(self, job: dict, how: str) -> None:
        """Asks a job that runs on the cluster to stop and to go back into the queue.

        job: the job.
        how: "hold" when the job then waits for resume(), "now" when it starts again by the scheduler's rules.
        Returns nothing. A job whose worker has its bundle is queued again when the worker confirms the stop, or
        when its task ends without a result. When the worker does not confirm within STOP_GRACE, the job ends as
        stopped and the jobs that need it are skipped, as for a stop. A job that no worker has started, or whose node is
        disconnected, is queued again at once. Raises ValueError for a job that doesn't run on the cluster or
        that was asked to stop already.
        """
        n = job.get("nomad") if job["status"] == "running" else None
        if not n:
            raise ValueError("only a job that runs on the cluster can go back into the queue")
        if n.get("cancel"):
            raise ValueError("the job is stopping already")
        n["requeue"] = how
        if not n.get("contact") or n.get("client_status") == "unknown":
            self._queue_stopped(job, answered=False)
            return
        n.update({"cancel": True, "stop_at": time.time()})
        job["stopping"] = True
        asked = "pause requested" if how == "hold" else "stop requested, and the job is queued again after it"
        self._append_log(job, f"\n[web] {asked}; the worker stops within a few seconds\n")
        self._save()

    def _queue_stopped(self, job: dict, answered: bool = True) -> None:
        """Queues a job again that _ask_back asked to stop.

        job: the job, with the mark of that request on its nomad record.
        answered: whether its worker sent the stopped stage's result, which was just applied.
        Returns nothing. The job keeps its place in the queue. The stage that was stopped runs again under another
        key, and the stages before it stand. A job that was paused waits for resume(). A repeated upload of the
        stopped stage's result gets the report the first one got.
        """
        n = job["nomad"]
        hold = n.get("requeue") == "hold"
        gave = {"key_sha": _key_sha(n.get("key")), "report": (n.get("reports") or {}).get(str(n["stage"]))}
        if n["stage"] == 0:
            job.pop("nomad")
            job["started"] = None
        else:
            # the stage's next run sends a result of its own, which the report of the stopped run would answer
            (n.get("reports") or {}).pop(str(n["stage"]), None)
            for mark in ("cancel", "stop_at", "requeue", "by_user"):
                n.pop(mark, None)
            n.update({"dispatched": None, "alloc": None, "follows": None, "dispatching": False, "contact": None,
                      "client_status": None, "ended_seen": None, "wait": None, "cut_off": None,
                      "key": secrets.token_urlsafe(24)})
        job.pop("stopping", None)
        what = "paused from the web app" if hold else "stopped and queued again"
        job.update({"status": "queued", "exit_code": None, "gave_way": gave, "paused": hold,
                    "note": None if hold else what})
        self._takes_cache.clear()
        self._append_log(job, f"\n[web] {what}, " + ("with what it made\n" if answered else
                                                     "and no worker sent a result for the stopped run\n"))
        self._save()

    def pause(self, jid: str) -> dict:
        """Asks a running job to stop where it is and to wait in the queue until resume().

        jid: the job.
        Returns the job. When its worker has stopped, the job is queued again in its place and marked as paused,
        and the queued jobs that need it stay queued. Raises KeyError for an unknown job, and ValueError for a
        job that is not running, that is stopping already, or that _pausable refuses.
        """
        with self.lock:
            job = self.jobs.get(jid)
            if job is None:
                raise KeyError(jid)
            if job["status"] != "running":
                raise ValueError("only a running job can be paused")
            if (job.get("nomad") or {}).get("cancel"):
                raise ValueError("the job is stopping already")
            if not self._pausable(job):
                raise ValueError("this job can't be paused without losing work, so stop it and queue it again")
            self._ask_back(job, "hold")
            return job

    def resume(self, jid: str) -> dict:
        """Lets a paused job start again by the scheduler's rules.

        jid: the job.
        Returns the job. Raises KeyError for an unknown job, and ValueError for a job that is not paused.
        """
        with self.lock:
            job = self.jobs.get(jid)
            if job is None:
                raise KeyError(jid)
            if job["status"] != "queued" or not job.get("paused"):
                raise ValueError("this job is not paused")
            job.update({"paused": False, "note": None})
            self._append_log(job, "[web] resumed from the web app\n")
            self._save()
            return job

    def _remaining(self, job: dict, count: bool = True) -> float:
        """Seconds a running job is estimated to keep its node.

        job: a running job record.
        count: False keeps it from counting a Breeze render's takes, which reads the library.
        Returns the seconds the job's progress gives for its current stage, the full estimate when it gives none
        yet, and a day when the log has not changed for STALE_LOG_SECONDS, so no job waits for a node that may be
        hung. With count False, a Breeze render that gives no time and that nobody has counted also gets a day. A
        render that is not Breeze also counts the check after its join.
        """
        n = job.get("nomad") or {}
        node = n.get("target") or n.get("node") or ""
        try:
            p = self.progress(job) if job.get("status") == "running" else None
        except OSError:
            p = None
        if not p or p.get("eta") is None:
            holder = self.holder(job)[0] if job["kind"] == "render" else None
            known = self._known_takes(job)
            if not count and known is None and self._is_breeze(job):
                return 86400.0
            return self._duration(job, node, holder, None if count else known)
        try:
            mtime = self.log_path(job).stat().st_mtime
        except (OSError, KeyError, TypeError):
            mtime = None
        if mtime and time.time() - mtime > STALE_LOG_SECONDS:
            return 86400.0
        eta = float(p["eta"]) - float(p.get("ahead") or 0.0)
        if (job["kind"] == "render" and not self._is_breeze(job) and p.get("phase") not in ("checking", "done")
                and not p.get("prechecked")):
            eta += 30 + CHECK_PER_TAKE * ((job.get("meta") or {}).get("lines") or DEFAULT_LINES)
        return eta

    @staticmethod
    def _is_breeze(job: dict) -> bool:
        return job["kind"] == "render" and (job.get("meta") or {}).get("engine") == "breeze"

    def _duration(self, job: dict, node: str, holder: str | None, needed: int | None = None) -> float:
        """Seconds a job's GPU stage is estimated to take on node.

        job: the job record, whose meta gives its lines, engine, candidates and characters.
        node: the node it would run on.
        holder: the node that holds its saved takes, or None.
        needed: the takes a Breeze render makes where its saved takes are at hand. None counts them.
        Returns the estimate. A Breeze render counts only the takes it has to make where the saved ones are at
        hand: on its holder, and on any node when the media mirror holds them. There it also counts the saved
        takes it hears, as last counted. A job on another node than its holder also counts fetching the takes and
        sending them back. The node's own timings of the same work scale each default once it has TIMING_MIN of
        them.
        """
        meta = job.get("meta") or {}
        lines = meta.get("lines") or DEFAULT_LINES
        rate = self._rate(node)
        kind = job["kind"]
        chapter = int(meta["chapters"][0]) if meta.get("chapters") else None
        move = MOVE_PER_TAKE * lines if holder and node != holder else 0.0
        if kind == "render":
            if meta.get("engine") != "breeze":
                return JOIN_ESTIMATE + move if meta.get("decode_only") else lines * rate + _overhead(lines)
            if meta.get("decode_only"):
                return self._render_seconds(job, node, 0) + move
            if node != holder and not (chapter is not None and self._mirrored(job.get("slug"), chapter)):
                return self._render_seconds(job, node, lines)
            if needed is None:
                needed = self._takes_needed(job, lines)
            return self._render_seconds(job, node, needed, self._known_unheard(job)) + move
        if kind == "check-takes":
            return self._timed(node, "check-takes/gpu", lines, 30.0, CHECK_PER_TAKE) + move
        if kind == "cast":
            return self._timed(node, "cast/gpu", _cast_units(meta), 60.0, CAST_TAKES * rate)
        if kind == "pick-voice":
            return 15.0
        if kind == "say-options":
            return self._timed(node, "say-options/gpu", 1, 60 + OPTION_TAKES * rate, 0.0)
        if kind == "draw":
            return self._timed(node, "draw/gpu", _draw_units(meta), *DRAW_COST)
        return OTHER_STAGE

    def _render_seconds(self, job: dict, node: str, needed: int, unheard: int = 0) -> float:
        """Seconds a Breeze render is estimated to take on node, from its dispatch.

        job: the render.
        node: the node it runs on.
        needed: the takes it makes or takes again.
        unheard: the saved takes it only hears before the join.
        Returns the estimate. A render that makes and hears nothing is a join.
        """
        cost = self._cost(job, node)
        heard = needed + unheard
        if heard <= 0:
            return PRE_STEP + min(cost("setup"), QUICK_SETUP_SECONDS) + cost("join") + cost("finish")
        takes = cost("takes", needed - 1) if needed > 0 else 0.0
        return PRE_STEP + cost("setup") + takes + cost("check", heard) + cost("join") + cost("finish", needed)

    def _cost(self, job: dict, node: str):
        """The cost(part, units) of a Breeze render of job on node, as breeze_progress takes it.

        job: the render, whose meta gives its lines and chapter.
        node: the node it runs on.
        Returns the function. A render that makes half of the chapter's lines or more is a whole chapter, and
        one that makes fewer is a touch-up. The takes of a whole chapter cost the node's take rate, and a check
        that hears half of the lines or more is costed from the node's whole chapters. A touch-up's takes and
        check are costed from the node's touch-ups. The join is costed by the chapter's words, whatever units it
        is given.
        """
        lines = (job.get("meta") or {}).get("lines") or DEFAULT_LINES
        words, rate = self._words(job), self._rate(node)

        def cost(part: str, units: float = 0.0) -> float:
            if part == "takes":
                # the units are the takes after the first
                whole = (units + 1) * 2 >= lines
                return units * rate if whole else self._timed(node, "touch", units, 0.0, rate * TOUCH_RATIO)
            if part == "check" and units * 2 >= lines:
                return self._timed(node, "check-whole", units, *WHOLE_CHECK)
            return self._timed(node, part, words if part == "join" else units, *RENDER_COST[part])

        return cost

    def _stage_seconds(self, job: dict, st: dict, node: str) -> float:
        """Seconds a stage of a job is estimated to take on node, from its dispatch to its result.

        job: the job.
        st: the stage, one of the job's stages.
        node: the node it runs on.
        Returns the estimate. Counts no take, so a Breeze render whose takes nobody has counted is costed at all
        its lines.
        """
        if st["class"] != "llm":
            holder = self.holder(job)[0] if job["kind"] in ("render", "check-takes") else None
            known = self._known_takes(job)
            lines = (job.get("meta") or {}).get("lines") or DEFAULT_LINES
            return self._duration(job, node, holder, lines if known is None else known)
        kind = job["kind"]
        fixed, per = LLM_COST.get(kind, (LLM_STAGE, 0.0))
        return PRE_STEP + self._timed(node, f"{kind}/llm", self._words(job) if kind in LLM_COST else 1, fixed, per)

    def _stage_best(self, job: dict, st: dict) -> float:
        """Seconds a stage is estimated to take on the node that offers its class and is fastest at it."""
        nodes = [w["name"] for w in self.workers if st["class"] in w["classes"]]
        return min((self._stage_seconds(job, st, node) for node in nodes), default=OTHER_STAGE)

    def _known_takes(self, job: dict) -> int | None:
        """The takes a Breeze render makes where its saved takes are at hand, by the newest count, or None."""
        if (job.get("meta") or {}).get("decode_only"):
            return 0
        jid = job.get("id") or ""
        hits = [hit for hit in (self._takes_cache.get(jid), self._work.get(jid)) if hit]
        return max(hits, key=lambda hit: hit[0])[1] if hits else None

    def _known_unheard(self, job: dict) -> int:
        """The saved takes a Breeze render only hears before its join, as last counted, or 0 when nobody did."""
        hit = self._work.get(job.get("id") or "")
        return hit[2] if hit and not (job.get("meta") or {}).get("decode_only") else 0

    def _words(self, job: dict) -> int:
        """The words of a job's chapters, from their records, or WORDS_PER_LINE a line where no record says."""
        meta = job.get("meta") or {}
        total, now = 0, time.time()
        for n in meta.get("chapters") or []:
            key = (job.get("slug") or "", int(n))
            hit = self._words_cache.get(key)
            if not hit or now - hit[0] > TAKES_CACHE_SECONDS:
                try:
                    record = lib.load_yaml(lib.chapter_dir(*key) / "chapter.yaml", {}) or {}
                    hit = (now, int(record.get("word_count") or 0))
                except Exception:
                    hit = (now, 0)
                self._words_cache[key] = hit
            total += hit[1]
        return total or (meta.get("lines") or DEFAULT_LINES) * WORDS_PER_LINE

    def _timed(self, node: str, key: str, units: float, fixed: float, per: float) -> float:
        """Seconds a piece of work is expected to take on node: expected() over the node's timings under key.

        Never raises, whatever placement.json holds under "timing".
        """
        timing = self.placement.get("timing")
        kept = timing.get(node) if isinstance(timing, dict) else None
        return expected(kept.get(key) if isinstance(kept, dict) else None, units, fixed, per)

    def _record_timing(self, job: dict, node: str | None, now: float) -> None:
        """Keeps how long each part of the stage a job just finished took on node, for later estimates.

        job: the job, whose stage succeeded. Its marks say when each part's first line arrived.
        node: the node that ran it.
        now: when the result arrived.
        Returns nothing. Keeps the last TIMING_KEEP timings of each part, as [units, seconds], in the units
        RENDER_COST names. A Breeze render adds its takes only when it is a touch-up, and it keeps a check that
        heard half of the chapter's lines or more apart from a touch-up's. A stage of another kind adds one
        timing from its step to its result. Records nothing for a stage whose step the app did not see start.
        Never raises, whatever placement.json holds under "timing".
        """
        try:
            n = job["nomad"]
            marks, st = n.get("marks") or {}, n["stages"][n["stage"]]
            step = marks.get("step")
            if not node or step is None:
                return
            if not isinstance(self.placement.get("timing"), dict):
                self.placement["timing"] = {}
            if not isinstance(self.placement["timing"].get(node), dict):
                self.placement["timing"][node] = {}
            kept = self.placement["timing"][node]

            def keep(key: str, units: float, seconds: float) -> None:
                # a mark is rounded to a tenth of a second, so two that came together can differ by that much
                if seconds > -0.2:
                    if not isinstance(kept.get(key), list):
                        kept[key] = []
                    kept[key].append([round(units, 1), round(max(0.0, seconds), 1)])
                    del kept[key][:-TIMING_KEEP]

            if not self._is_breeze(job):
                meta = job.get("meta") or {}
                units = {"check-takes": meta.get("lines") or DEFAULT_LINES, "cast": _cast_units(meta),
                         "draw": _draw_units(meta)}
                words = self._words(job) if job["kind"] in LLM_COST else 1
                gpu = st["class"] != "llm"
                keep(f"{job['kind']}/{'gpu' if gpu else 'llm'}", units.get(job["kind"], 1) if gpu else words,
                     now - step)
                return
            text = read_tail(self.log_path(job))
            seg = text[max(0, text.rfind("render: ")):]
            head, made, pre = RENDER_HEAD_RE.search(seg), TAKES_HEAD_RE.search(seg), PRECHECK_RE.search(seg)
            make = int(made.group(1)) if made else 0
            lines = int(head.group(2)) if head else (job.get("meta") or {}).get("lines") or DEFAULT_LINES
            first, after = marks.get("first"), marks.get("check") or marks.get("join")
            if first is not None:
                keep("setup", 0, first - step)
            if first is not None and after and make > 1 and make * 2 < lines:
                keep("touch", make - 1, after - first)
            if "check" in marks and "join" in marks and pre:
                heard = int(pre.group(1))
                keep("check-whole" if heard * 2 >= lines else "check", heard, marks["join"] - marks["check"])
            if "join" in marks and "joined" in marks:
                keep("join", self._words(job), marks["joined"] - marks["join"])
            post = CHECK_HEAD_RE.search(seg)
            # a check after the join that hears takes belongs to no part
            if "joined" in marks and not (post and int(post.group(1))):
                keep("finish", make, now - marks["joined"])
        except Exception as e:
            print(f"[jobs] timing of {job.get('id')} not kept: {e!r}", file=sys.stderr)

    def _forecast(self, now: float) -> dict[str, dict]:
        """When each running and queued job is expected to start and end, for the queue's display.

        now: the current time.
        Returns {job id: {"estimate", "start_in", "end_in", "on"}}, in seconds from now. estimate is the time the
        job's remaining stages take, and on is the GPU node it is expected to run on. start_in and end_in are
        missing for a job that can't be placed: the queue is on hold, no ready node offers its class, its takes
        are not counted yet, or it waits for such a job. A node whose running job has no end in sight takes no
        queued job. Follows the scheduler's rules in outline: one GPU job a node, LLM_SLOTS Claude jobs, a job
        after the jobs it needs and after the running and the earlier queued jobs it conflicts with, backlog work
        as backlog_wait holds it,
        a GPU job on the node where it ends first, and a backlog render that gives its node to a job that is not
        backlog work and goes on when every such job has ended. It does not start or stop a job, and it does not
        count a take.
        """
        running = [j for j in self.jobs.values() if j["status"] == "running"]
        queued = sorted((j for j in self.jobs.values() if j["status"] == "queued"), key=start_order)
        ready = {w["name"]: w for w in self.workers if w["ready"]}
        free: dict[str, float] = {}
        # the GPU nodes whose running job has no end in sight
        gone: set[str] = set()
        soft: dict[str, dict] = {}
        paused: list[tuple[dict, float]] = []
        last = 0.0
        slots: list[float] = []
        ends: dict[str, float | None] = {}
        out: dict[str, dict] = {}

        def place(job: dict, st: dict, t: float) -> tuple[float, float, str | None] | None:
            if st["class"] == "llm":
                node = next((name for name, w in ready.items() if "llm" in w["classes"]), None)
                if node is None:
                    return None
                start = t if len(slots) < LLM_SLOTS else max(t, heapq.heappop(slots))
                end = start + self._stage_seconds(job, st, node)
                heapq.heappush(slots, end)
                return None if math.isinf(end) else (start, end, None)
            if self._is_breeze(job) and self._known_takes(job) is None:
                return None
            holder, required = self.holder(job)
            names = [holder] if required and holder else list(ready)
            cost = {name: self._stage_seconds(job, st, name) for name in names
                    if name in ready and name not in gone and st["class"] in ready[name]["classes"]}
            if not cost:
                return None
            def at(name: str) -> float:
                wait = max(t, free.get(name, 0.0))
                return min(wait, t + EVICT_SECONDS) if name in soft and not job.get("backlog") else wait

            best = min(cost, key=lambda name: (at(name) + cost[name], ready[name].get("gpu") != "nvidia", name))
            start = at(best)
            end = start + cost[best]
            if start < max(t, free.get(best, 0.0)):
                rest = max(0.0, free[best] - t)
                paused.append((soft[best], rest))
                # a job that waits for the render gets a time before the render's own is known
                ends[soft[best]["id"]] = out[soft[best]["id"]]["end_in"] = end + EVICT_SECONDS + rest
            soft.pop(best, None)
            free[best] = end
            return start, end, best

        def run(job: dict, stages: list[dict], t: float | None) -> dict:
            first = on = None
            spent: float | None = 0.0
            counted = not self._is_breeze(job) or self._known_takes(job) is not None
            for st in stages:
                got = place(job, st, t) if t is not None else None
                if got is None:
                    t = None
                    spent = spent + self._stage_best(job, st) if counted and spent is not None else None
                    continue
                first, on = (got[0] if first is None else first), on or got[2]
                spent, t = (None if spent is None else spent + got[1] - got[0]), got[1]
            return {"start": first, "end": t, "on": on, "estimate": spent}

        # Running jobs keep their node, and their later stages follow
        for job in running:
            n = job.get("nomad")
            left = self._remaining(job, count=False) if n else LOCAL_SECONDS
            t = left if left < 86400.0 else None
            if n and n.get("cancel"):
                t = EVICT_SECONDS if t is None else min(t, EVICT_SECONDS)
            if n:
                st, node = n["stages"][n["stage"]], n.get("target") or n.get("node")
                if st["class"] == "llm":
                    heapq.heappush(slots, math.inf if t is None else t)
                elif node and t is None:
                    gone.add(node)
                elif node:
                    free[node] = max(free.get(node, 0.0), t)
                    if self._evictable(job) and t > EVICT_SECONDS + WAIT_MARGIN:
                        soft[node] = job
            ends[job["id"]] = run(job, n["stages"][n["stage"] + 1:] if n else [], t)["end"]
            out[job["id"]] = {"end_in": ends[job["id"]], "on": (n or {}).get("node")}

        # Queued jobs in the order they are offered a start
        done: list[dict] = list(running)
        for job in queued:
            n = job.get("nomad")
            stages = (n["stages"][n["stage"]:] if n else job_stages(job)) or []
            staged = between_stages(job)
            needed = set(job.get("needs") or ())
            waits = [o for o in done if o["id"] in needed
                     or (conflicts(job, o) and (o["status"] == "running" or job.get("backlog")
                                                or not o.get("backlog") or between_stages(o)))]
            if job.get("backlog") and not staged:
                beside = job["kind"] in BACKLOG_BESIDE
                waits += [o for o in done if not o.get("paused")
                          and not (beside and o.get("backlog") and o["kind"] in BACKLOG_BESIDE
                                   and not between_stages(o))]
            held = job.get("paused") or (self.paused and (bool(stages) or job["heavy"]))
            t = None if held or any(ends[o["id"]] is None for o in waits) else max(
                (ends[o["id"]] for o in waits), default=0.0)
            if stages:
                got = run(job, stages, t)
            else:
                # a job on the app's machine is quick, and nothing says how quick
                got = {"start": t, "end": None if t is None else t + LOCAL_SECONDS, "on": None, "estimate": None}
            ends[job["id"]] = got["end"]
            out[job["id"]] = {"estimate": got["estimate"] or None, "start_in": got["start"], "end_in": got["end"],
                              "on": got["on"]}
            if not job.get("backlog") and got["end"] is not None:
                last = max(last, got["end"])
            done.append(job)

        # A job that gave way goes on when the jobs that are not backlog work have ended
        for gave, rest in paused:
            cls = "comfyui" if gave["kind"] == "draw" else "breeze"
            names = [name for name, w in ready.items() if name not in gone and cls in w["classes"]]
            if names:
                node = min(names, key=lambda name: free.get(name, 0.0))
                free[node] = max(free.get(node, 0.0), last) + EVICT_SECONDS + rest
                out[gave["id"]]["end_in"] = free[node]
        return out

    def _takes_needed(self, job: dict, lines: int) -> int:
        """The takes a Breeze render would make on the node that holds its saved takes.

        job: the render job.
        lines: the chapter's line count, which is the answer when the count cannot be worked out, so an unknown
            reuse never sends a render to the slow node.
        Returns the count. A count made here stands until a job finishes or TAKES_CACHE_SECONDS pass. After that
        the count _poll_work keeps stands, also while it is marked for another count, so a pass counts here only
        the jobs that nobody has counted yet. A count made here is marked for another count by _poll_work, which
        also counts the saved takes the render only hears.
        """
        meta = job.get("meta") or {}
        if not meta.get("chapters"):
            return lines
        cached = self._takes_cache.get(job.get("id") or "")
        if cached and time.time() - cached[0] < TAKES_CACHE_SECONDS:
            return cached[1]
        kept = self._work.get(job.get("id") or "")
        if kept:
            return kept[1]
        try:
            seed = _int_flag(list(job.get("args") or []), "--seed")
            reused, spoken = reusable_takes(job["slug"], int(meta["chapters"][0]), seed, meta.get("runner"))
            needed = spoken - reused
        except Exception:
            needed = lines
        if job.get("id"):
            self._takes_cache[job["id"]] = (time.time(), needed)
            self._work[job["id"]] = (0.0, needed, self._known_unheard(job))
        return needed

    def _rate(self, node: str) -> float:
        """Seconds per Breeze take on node: the mean of the rates recorded for it, else RATE_DEFAULT for its GPU type."""
        recorded = [v for v in ((self.placement.get("rates") or {}).get(node) or [])
                    if isinstance(v, (int, float)) and v > 0]
        if recorded:
            return sum(recorded) / len(recorded)
        w = next((w for w in self.workers if w["name"] == node), None)
        return RATE_DEFAULT.get((w or {}).get("gpu") or "none", RATE_DEFAULT["none"])

    def _record_rate(self, slug: str, n: int, node: str) -> None:
        """Adds a finished render's seconds per take to the last RATE_KEEP recorded for node.

        slug: the serial.
        n: the chapter the render finished.
        node: the node that rendered it.
        Returns nothing. Records only a Breeze render under breeze-server that made RATE_MIN_TAKES takes or more
        and at least half of its chapter's lines. Never raises.
        """
        try:
            meta = lib.load_yaml(lib.chapter_dir(slug, n) / "chapter.yaml", {}) or {}
            r = meta.get("render") if isinstance(meta.get("render"), dict) else {}
            script = meta.get("script") if isinstance(meta.get("script"), dict) else {}
            takes, secs = int(r.get("generated_takes") or 0), float(r.get("generate_seconds") or 0)
            if r.get("engine") != "breeze" or r.get("runner") != "cpp" or takes < RATE_MIN_TAKES or secs <= 0:
                return
            # part of a chapter is a few voices' lines, whose lengths differ from the whole chapter's
            if takes * 2 < int(script.get("lines") or 0):
                return
        except Exception:
            return
        rates = self.placement.setdefault("rates", {}).setdefault(node, [])
        rates.append(round(secs / takes, 3))
        del rates[:-RATE_KEEP]

    # Dispatch

    def _mark_dispatch(self, job: dict, node: str | None = None, cls: str | None = None) -> None:
        n = job.get("nomad")
        if not n:
            n = job["nomad"] = {"key": secrets.token_urlsafe(24), "stage": 0, "stages": job_stages(job)}
        if cls:
            n["stages"][n["stage"]]["class"] = cls
        n.update({"dispatched": None, "alloc": None, "node": None, "target": node, "contact": None,
                  "client_status": None, "wait": None, "ended_seen": None, "polled": 0, "dispatching": True,
                  "retry_at": 0, "log_got": 0, "marks": {}, "follows": None, "cut_off": None,
                  "cancel": None, "requeue": None})
        job.update({"status": "running", "pid": None, "note": None})

    def dispatch_target(self, n: dict) -> str:
        """The registered job a stage dispatches: <prefix>-<class>, or <prefix>-<class>-<node> when pinned."""
        st = n["stages"][n["stage"]]
        return f"{self.prefix}-{st['class']}" + (f"-{n['target']}" if n.get("target") else "")

    def _dispatch(self, jid: str) -> None:
        # Request
        with self.lock:
            job = self.jobs.get(jid)
            if not job or job["status"] != "running" or not job["nomad"].get("dispatching") or jid in self._in_flight:
                return
            n = job["nomad"]
            target = self.dispatch_target(n)
            meta = {"job": jid, "key": n["key"], "stage": str(n["stage"])}
            # Nomad answers a token it has seen with the task of that time, so a job that starts again needs another
            token = f"{jid}-{n['stage']}-{_key_sha(n['key'])[:12]}"
            self._in_flight.add(jid)
        try:
            answer = self.nomad.dispatch(target, meta, token)
            error = None
        except NomadError as e:
            answer, error = None, e

        # Record
        with self.lock:
            self._in_flight.discard(jid)
            job = self.jobs.get(jid)
            # a job that was queued again during the request has another key, and this answer is not its own
            if not job or not job.get("nomad") or job["nomad"].get("key") != meta["key"]:
                return
            n = job["nomad"]
            if error is None:
                n["dispatching"] = False
                n["dispatched"] = answer.get("DispatchedJobID")
                if job["status"] == "running":
                    n["dispatched_at"] = now_iso()
                    n["polled"] = 0
                    n["wait"] = None
                    part = f" (stage {n['stage'] + 1} of {len(n['stages'])})" if len(n["stages"]) > 1 else ""
                    self._append_log(job, f"[web] dispatched{part} to Nomad as {n['dispatched']}\n")
                self._save()
            elif job["status"] != "running":
                n["dispatching"] = False
            elif error.status is None or error.status >= 500:
                n["retry_at"] = time.time() + DISPATCH_RETRY
                n["wait"] = f"retrying the dispatch of {target}: {error}"
            else:
                n["dispatching"] = False
                hint = (f"; register it with nomad job run -var class={n['stages'][n['stage']]['class']}"
                        f" -var node={n['target']} deploy/nomad/serial-audio.nomad.hcl"
                        if error.status == 404 and n.get("target") else "")
                self._finish(job, "failed", f"could not dispatch {target}: {error}{hint}")

    # Local jobs

    def _launch_local(self, job: dict) -> None:
        # the job's CLI inherits this, and a voice pick reads its candidates from the mirror
        os.environ[machine.MEDIA_MIRROR_ENV] = str(self.media_dir)
        if os.name == "nt":
            self._launch(job)
            return
        log = self.log_path(job)
        argv = [sys.executable, "-u", "-m", "serial_audio.web.runjob", str(log.with_suffix(".exit")), str(log), "--",
                sys.executable, "-u", "-m", "serial_audio.cli", *job["args"]]
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        env.update({"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"})
        try:
            proc = subprocess.Popen(argv, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        except OSError as e:
            job.update({"status": "failed", "finished": now_iso(), "note": f"could not start: {e}"})
            self._settle_needs()
            return
        self._local[job["id"]] = proc
        job.update({"status": "running", "pid": proc.pid, "started": now_iso(), "note": None})

    def _reconcile_local(self, job: dict, snap) -> None:
        if os.name == "nt":
            from . import procs
            super()._reconcile(job, snap if snap is not None else procs.snapshot())
            return
        exit_file = self.log_path(job).with_suffix(".exit")
        proc = self._local.get(job["id"])
        if proc is not None:
            if proc.poll() is None:
                return
            self._local.pop(job["id"], None)
        elif job.get("pid") and _alive(job["pid"], str(exit_file)):
            return
        if exit_file.exists():
            try:
                info = json.loads(exit_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                info = {"code": None}
            job.update({"exit_code": info.get("code"), "finished": info.get("at") or now_iso(),
                        "status": "done" if info.get("code") == 0 else "failed"})
        else:
            job.update({"status": "lost", "finished": now_iso(),
                        "note": "the job's process ended without recording an exit code"})
        if job["status"] != "done":
            self._settle_needs()
        self._save()

    # The worker API

    def _worker_job(self, jid: str, key: str, stage: str | None) -> dict:
        job = self.jobs.get(jid)
        if job is None:
            raise WorkerError(404, f"no job {jid}")
        n = job.get("nomad")
        if not n or not _key_ok(n, key):
            raise WorkerError(403, "wrong key for this job")
        if job["status"] in ("cancelled", "stopped", "skipped"):
            raise WorkerError(410, f"the job was {job['status']}")
        if job["status"] != "running":
            raise WorkerError(409, f"the job is {job['status']}")
        if stage not in (None, "") and str(stage) != str(n["stage"]):
            raise WorkerError(409, f"the job is at stage {n['stage']}, not {stage}")
        return job

    def worker_bundle(self, jid: str, key: str, node: str) -> bytes:
        """The bundle for the job's current stage.

        jid, key: the job and the key the app gave it.
        node: the name the worker reports for its node, recorded as where the job runs.
        Returns the zip bytes, built while no result changed the serial. Raises WorkerError when the key is wrong
        or the job no longer wants to run, and with status 503 when a result landed during each of BUNDLE_BUILDS
        builds.
        """
        # Check
        with self.lock:
            job = self._worker_job(jid, key, None)
            n = job["nomad"]
            if n.get("cancel"):
                raise WorkerError(410, "the job was stopped")
            st = n["stages"][n["stage"]]
            sync = job["kind"] == SYNC_KIND
            info = {"job": jid, "stage": n["stage"], "steps": [] if sync else [st["args"]], "class": st["class"],
                    "gpu": st["class"] in GPU_CLASSES and not sync, "sync": sync, "takes": _reads_takes(job),
                    "title": job["title"], "kind": job["kind"],
                    "chapters": (job.get("meta") or {}).get("chapters") or []}
            slug = job["slug"]

        # Build outside the lock, then check again
        fetched = now_iso()
        for _ in range(BUNDLE_BUILDS):
            with self.lock:
                seen = self._applied.get(slug, 0)
            data = exchange.build_bundle(slug, info)
            with self.lock:
                # a result applied during the build leaves the bundle with files of two states of the serial
                if self._applied.get(slug, 0) == seen:
                    break
        else:
            raise WorkerError(503, "results changed the serial during each build of the bundle, so fetch it again")
        with self.lock:
            job = self._worker_job(jid, key, str(info["stage"]))
            n = job["nomad"]
            if n.get("cancel"):
                raise WorkerError(410, "the job was stopped")
            n["contact"] = now_iso()
            n["log_got"] = 0
            if node:
                n["node"] = node
            if not job.get("started") or n["stage"] == 0:
                job["started"] = fetched
            self._append_log(job, f"[web] {n.get('node') or 'a node'} fetched the bundle ({len(data) / 1e6:.1f} MB)\n")
            self._save()
        return data

    def worker_log(self, jid: str, key: str, stage: str | None, offset: int, data: bytes) -> dict:
        """Appends the part of a worker's log chunk the app does not have yet.

        jid, key: the job and its key.
        stage: the stage the worker runs, as its header gives it.
        offset: where data starts in the worker's log.
        data: the chunk.
        Returns {"offset": the bytes of the worker's log the app now has, "cancel": the app asks the worker to stop}.
        Raises WorkerError on a wrong key, a job that is no longer running, or a negative offset.
        """
        if offset < 0:
            raise WorkerError(400, "the log offset is negative")
        with self.lock:
            job = self._worker_job(jid, key, stage)
            n = job["nomad"]
            got = int(n.get("log_got") or 0)
            if offset <= got < offset + len(data):
                fresh = data[got - offset:]
                try:
                    with self.log_path(job).open("ab") as fh:
                        fh.write(fresh)
                except OSError as e:
                    raise WorkerError(503, f"cannot write the log: {e}") from None
                got += len(fresh)
                n["log_got"] = got
                marks, arrived = n.setdefault("marks", {}), read_tail(self.log_path(job), len(fresh) + MARK_OVERLAP)
                for name, line in LOG_MARKS:
                    if name not in marks and line in arrived:
                        marks[name] = round(time.time(), 1)
                self._save()
            return {"offset": got, "cancel": bool(n.get("cancel"))}

    def _media_job(self, jid: str, key: str) -> None:
        """Raises WorkerError unless the key is the job's and the job runs or was stopped while its worker ran."""
        job = self.jobs.get(jid)
        if job is None:
            raise WorkerError(404, f"no job {jid}")
        n = job.get("nomad")
        if not n or not _key_ok(n, key):
            raise WorkerError(403, "wrong key for this job")
        if job["status"] != "running" and not (job["status"] == "stopped" and n.get("cancel")):
            raise WorkerError(410, f"the job is {job['status']}")

    def worker_media_have(self, jid: str, key: str, paths: list[str]) -> dict:
        """Tells a worker which media mirror files the app holds.

        jid, key: the job and its key.
        paths: mirror paths, as exchange.mirror_rel gives them.
        Returns {"have": {path: SHA-256}} for the paths that are files in the mirror. A path that is not a mirror
        path is left out. A file the worker is told of is dated as exchange.confirm_held does, so a prune leaves
        it for the result that names it. Raises WorkerError on a wrong key or a job that no longer runs.
        """
        with self.lock:
            self._media_job(jid, key)
        have = {}
        for rel in paths:
            if exchange.mirror_rel(rel) != rel:
                continue
            try:
                if (self.media_dir / rel).is_file():
                    have[rel] = exchange.confirm_held(self.media_dir / rel)
            except OSError:
                continue
        return {"have": have}

    def worker_media_target(self, jid: str, key: str, rel: str) -> Path:
        """Where the mirror keeps the file a worker is about to send.

        jid, key: the job and its key.
        rel: the file's mirror path.
        Returns the path inside the mirror. Raises WorkerError on a wrong key, a job that no longer runs, a path
        that is not a mirror path, or a file type the mirror does not keep.
        """
        with self.lock:
            self._media_job(jid, key)
        if exchange.mirror_rel(rel) != rel or os.path.splitext(rel)[1].lower() not in exchange.MIRROR_SUFFIXES:
            raise WorkerError(400, f"bad media path {rel!r}")
        return self.media_dir / rel

    def worker_media_stored(self) -> None:
        """Notes that a worker's file reached the mirror, so the next node choice looks at the mirror again."""
        self._mirror_cache.clear()

    def _result_job(self, jid: str, key: str, stage: str | None) -> tuple[dict, dict | None]:
        """The job a result belongs to and the report the app already gave for that stage, or None."""
        job = self.jobs.get(jid)
        if job is None:
            raise WorkerError(404, f"no job {jid}")
        n = job.get("nomad")
        last = job.get("gave_way") or {}
        if last.get("report") is not None and key and hmac.compare_digest(str(last.get("key_sha") or ""),
                                                                          _key_sha(key)):
            return job, last["report"]
        if not n or not _key_ok(n, key):
            raise WorkerError(403, "wrong key for this job")
        done = (n.get("reports") or {}).get(str(stage if stage not in (None, "") else n["stage"]))
        if done is None and not (job["status"] == "stopped" and n.get("cancel")):
            self._worker_job(jid, key, stage)
        return job, done

    def worker_result(self, jid: str, key: str, stage: str | None, data: bytes, next_code: str | None = None) -> dict:
        """Writes a worker's changed files into the library and finishes the stage.

        jid, key: the job and its key.
        stage: the stage the worker ran, as its header gives it.
        data: the result zip.
        next_code: the version of the code the worker runs, when it would take another job in the same task.
        Returns the apply report. After a stage that succeeded, a worker that sent next_code may get the job its
        node would get next, as {"job", "key"} under "next" (_hand_next). A repeated upload for a stage the app
        took returns that stage's report. A result
        that arrives after the app gave up on a stop writes back only resumable files. A failed Claude pass writes
        back the chapters it finished, because the passes save each chapter as it completes.
        Raises WorkerError on a wrong key, a job that no longer takes results, or a damaged upload.
        """
        # Check the job before reading the upload
        with self.lock:
            job, done = self._result_job(jid, key, stage)
            if done is not None:
                return self._with_next(jid, done)
        try:
            info, archive = exchange.read_result(data)
        except exchange.ExchangeError as e:
            raise WorkerError(400, str(e)) from None

        # Apply
        with self.lock:
            job, done = self._result_job(jid, key, stage)
            if done is not None:
                return self._with_next(jid, done)
            n = job["nomad"]
            late = job["status"] == "stopped"
            st = n["stages"][n["stage"]]
            task = n.get("dispatched")
            code = info.get("exit_code")
            paused = bool(n.get("evict")) and not n.get("by_user")
            back = n.get("requeue")
            # a job that ends by itself while it is asked to give way or to go back into the queue has finished
            cancelled = bool(info.get("cancelled")) or (bool(n.get("cancel")) and not paused and not back)
            success = code == 0 and not cancelled
            if success and back:
                # the next stage's worker would be refused its bundle while the request stands
                for mark in ("cancel", "stop_at", "requeue"):
                    n.pop(mark, None)
                job.pop("stopping", None)
            keep = success or (st["class"] == "llm" and not cancelled)
            self._applied[job["slug"]] = self._applied.get(job["slug"], 0) + 1
            try:
                report = exchange.apply_result(job["slug"], info, archive, success=keep,
                                               conflicts_dir=self.state_dir / "conflicts" / jid,
                                               media_dir=self.media_dir)
            except exchange.ExchangeError as e:
                raise WorkerError(400, str(e)) from None
            n.setdefault("reports", {})[str(n["stage"])] = report
            job.pop("lost_node", None)
            self._log_report(job, report)
            node = info.get("node") or n.get("node")
            if success and not late:
                self._record_timing(job, node, time.time())
            self._stale_work(job.get("slug"), _chapters(job) if job["kind"] in BACKLOG_BESIDE else None)
            self._record_placement(job, node, report, success)
            node = node or "the node"

            # Finish the stage
            if late:
                self._save()
            elif cancelled and paused:
                self._queue_evicted(job)
            elif cancelled and back:
                self._queue_stopped(job)
            elif cancelled:
                self._finish(job, "stopped", "stopped from the web app", code)
            elif not success:
                self._finish(job, "failed", f"exit {code} on {node}", code)
            elif n["stage"] + 1 < len(n["stages"]) and not drew_nothing(job, read_tail(self.log_path(job), 8000)):
                n["stage"] += 1
                job.update({"status": "queued", "paused": success and back == "hold"})
                self._append_log(job, f"[web] stage {n['stage']} of {len(n['stages'])} done on {node}\n")
                self._save()
            else:
                note = "nothing to draw, so the images stage did not run" if n["stage"] + 1 < len(n["stages"]) else None
                if report["conflicts"]:
                    note = (f"{len(report['conflicts'])} file(s) changed in the library while the job ran; the "
                            f"worker's copies are in {self.state_dir.name}/conflicts/{jid}")
                job.update({"status": "done", "finished": now_iso(), "exit_code": 0, "note": note})
                job.pop("stopping", None)
                self._save()
            if success and not late and next_code:
                self._hand_next(job, n.get("target") or info.get("node"), st["class"], task, next_code, report)
            return self._with_next(jid, report)

    def _log_report(self, job: dict, report: dict) -> None:
        lines = []
        for key, label in (("applied", "wrote"), ("conflicts", "kept aside, changed in the library meanwhile"),
                           ("held", "not written because the job did not succeed")):
            if report[key]:
                shown = ", ".join(report[key][:12]) + (f" and {len(report[key]) - 12} more" if len(report[key]) > 12 else "")
                lines.append(f"[web] {label}: {shown}")
        if not lines:
            lines.append("[web] no library files changed")
        if report.get("media"):
            lines.append(f"[web] mirrored {report['media']} audio file(s) from the node")
        self._append_log(job, "\n".join(lines) + "\n")


def _key_ok(n: dict, key: str | None) -> bool:
    """Whether key is the job's key. Never raises, whatever the header holds."""
    return bool(key) and hmac.compare_digest(str(n.get("key") or "").encode("utf-8"),
                                             str(key).encode("utf-8", "surrogateescape"))


def _alive(pid: int, marker: str) -> bool:
    """Whether pid is still the job's wrapper process."""
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        return marker in cmdline
    except OSError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_token(path: str | None) -> str | None:
    """The Nomad token from NOMAD_TOKEN or the first line of path, or None."""
    if os.environ.get("NOMAD_TOKEN"):
        return os.environ["NOMAD_TOKEN"].strip()
    if path:
        return Path(path).read_text(encoding="utf-8").strip() or None
    return None

