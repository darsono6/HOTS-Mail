"""A small cat that lives in the hint pill of the inbox toolbar (the drawing is in cat_art.py).

It shows up after a few minutes without keyboard or mouse input (measured by Windows), plays through a
mood-driven set of behaviours, reacts to the pointer and to what happens in the app (see notify), falls
asleep if the person stays away and leaves in one of several ways. It also makes short cameos while the
person is working.

Everything is a handful of numbers (see _PARAMS and cat_art.Pose) that glide towards goals; what the cat
does is written as small "scripts": lists of steps (seconds, goals). While the cat is away only a 5 s check
runs; the animation timer exists only while it is on screen.
"""
import ctypes
import math
import random
import time
from ctypes import wintypes

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from .cat_art import (DESIGN_HEIGHT, DESIGN_LEFT, DESIGN_RIGHT, TAIL_POINTS, Pose, draw_ball, draw_bowl, draw_cat,
                      draw_zzz)
from .constants import DARK, load_settings, setting_flag

STAY_ACTIVE = (45.0, 90.0)    # how long it stays once the person is back and working
DOZE_AFTER = 20.0             # idle seconds after which a cat that ran out of things to do dozes off
ROUNDS = (3, 6)               # how many things it does after arriving before it may doze
CAMEO_EVERY = (180.0, 540.0)  # seconds between surprise cameos (checked every WATCH_MS)
WATCH_MS = 5000               # how often an absent cat checks for idleness
AWAKE_MS = 40                 # animation tick while awake (25 fps)
SLEEP_MS = 150
HOME_SIDE = 0.72              # chance that a visit is on the left end of the pill (otherwise the right end)

# what the app can tell the cat -> seconds before the cat reacts to the same kind of news again
_NOTIFY_COOLDOWN = dict(new_mail=15.0, inbox_zero=30.0, deleted=3.0, flagged=3.0, read=4.0, snoozed=3.0,
                        moved=3.0, selected=7.0, sync=45.0)
_MINOR = ("selected", "sync")           # these never interrupt something the cat is already reacting to
SHOO_MINUTES = 30.0
OFF_EX = -80.0
APP_CAMEO_GAP = 25.0                    # seconds between two "the app woke the cat up" cameos

# where the picture is cut when the cat peeks over the bottom edge (design units above its feet)
EARS, EYES, HEAD = -43.0, -29.5, -22.5

BALL_R = 5.0                            # the ball of yarn, design units
PLAY_GAP = 21.0                         # how far from the ball the cat stands to bat it
DRINK_GAP = 22.0                        # and how far from the bowl it stands to drink

# name: (initial value, how fast it glides to its goal, per second)
_PARAMS = {
    "head_r": (0.0, 6.0), "head_y": (0.0, 5.0), "eye": (1.0, 14.0), "gx": (0.0, 9.0), "gy": (0.0, 9.0),
    "jaw": (0.0, 9.0), "lick": (0.0, 12.0), "paw": (0.0, 7.0), "wipe": (0.0, 9.0), "ear": (0.0, 8.0),
    "ear_l": (0.0, 8.0), "sleep": (0.0, 2.0), "tail_amp": (0.35, 3.0), "tail_hz": (0.45, 3.0),
    "breath_amp": (1.0, 2.0), "breath_hz": (0.28, 2.0),
    "slide": (1.0, 3.2),        # 0 = sitting on the pill's floor, 1 = completely hidden below it, <0 = above it
    "ex": (0.0, 4.0),           # sideways offset in design units (coming in from the side)
    "lift": (0.0, 10.0),        # jump height in design units
    "squash": (1.0, 10.0), "lean": (0.0, 8.0),
    "reach": (0.0, 9.0), "reach_x": (8.0, 12.0), "reach_y": (-28.0, 12.0),
    "buzz": (0.0, 10.0),
    "knead": (0.0, 4.0),
    "paw_l": (0.0, 7.0),
    "tail_up": (0.0, 3.5),      # 1 = the tail stands straight up: a happy cat
    "tail_low": (0.0, 2.5),     # 1 = the tail hangs low behind it in a relaxed J (strolling, drinking, stalking)
    "curl": (0.0, 3.0),         # 1 = curled up into a ball
    "stand": (0.0, 3.0), "lie": (0.0, 2.6), "stretch": (0.0, 3.0),    # the body poses (sitting is none of them)
    "face": (1.0, 3.2),         # which way the body faces: 1 = to the middle of the pill (profile), 0 = at you, -1 = away
    "yaw": (0.0, 8.0),          # how far the head is turned to the front, in addition to where the eyes look
    "roll": (0.0, 10.0),        # 1 = the ball rolls: it turns by as much as it travels sideways
}
_REST = dict(head_r=0.0, head_y=0.0, eye=1.0, jaw=0.0, lick=0.0, paw=0.0, wipe=0.0, ear=0.0, ear_l=0.0,
             sleep=0.0, tail_amp=0.35, tail_hz=0.45, breath_amp=1.0, breath_hz=0.28, slide=0.0, ex=0.0,
             lift=0.0, squash=1.0, lean=0.0, reach=0.0, buzz=0.0, knead=0.0, paw_l=0.0,
             tail_up=0.0, tail_low=0.0, curl=0.0, roll=0.0, stand=0.0, lie=0.0, stretch=0.0, yaw=0.0, face=1.0)

# what each mood likes to do (behaviour: weight)
_MOODS = {
    "curious": dict(watch=4, wash=2, yawn=1, flick=2, slowblink=2, chatter=1.5, sneeze=0.5, tilt=3,
                    knead=0.7, ghost=1.5, fly=1.5, pounce=1.0, sniff=1.5, reachup=1.0, meow=0.6, lie=0.5, stretch=1.0, stroll=1.2, turnround=0.5,
                    peekaboo=0.9, zoom=0.3, lookaround=1.2, ball=1.4, milk=0.9),
    "playful": dict(watch=2, wash=1.5, yawn=0.5, flick=2.5, slowblink=1, chatter=3, sneeze=0.5, tilt=2,
                    knead=0.3, ghost=2.5, fly=3, pounce=3.0, sniff=0.5, reachup=2.0, meow=0.8, lie=0.7, stretch=1.0, stroll=2.0, turnround=1.0,
                    peekaboo=1.6, zoom=2.0, lookaround=0.8, ball=3.2, milk=0.6),
    "sleepy": dict(watch=2, wash=3.5, yawn=3, flick=1, slowblink=3.5, chatter=0.3, sneeze=0.5, tilt=1,
                   knead=2.5, ghost=0.5, fly=0.3, pounce=0.2, sniff=1.0, reachup=0.2, meow=0.3, lie=3.0, stretch=2.0, stroll=0.5, turnround=0.2,
                   peekaboo=0.3, zoom=0.1, lookaround=1.0, ball=0.4, milk=2.6),
}


class _LastInput(ctypes.Structure):
    _fields_ = (("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD))


def _input_tick():
    """Windows tick count of the last keyboard/mouse input anywhere; None when it cannot be read."""
    try:
        info = _LastInput(ctypes.sizeof(_LastInput), 0)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return info.dwTime
    except Exception:
        pass
    return None


def _idle_seconds():
    tick = _input_tick()
    if tick is None:
        return None
    try:
        return ((ctypes.windll.kernel32.GetTickCount() - tick) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return None


def _clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def _initial():
    values = {k: v[0] for k, v in _PARAMS.items()}
    return values


def _pick_idle():
    """Seconds without input before the cat shows up: usually 1-2 minutes, sometimes it cannot wait."""
    r = random.random()
    if r < 0.12:
        return random.uniform(25.0, 45.0)
    if r < 0.27:
        return random.uniform(150.0, 260.0)
    return random.uniform(60.0, 120.0)


def _pick(table):
    names = list(table)
    return random.choices(names, [table[n] for n in names])[0]


def _step(duration, **goals):
    """One step of a script. A goal is a number (glides there at the usual speed) or (number, speed).
    Keys starting with an underscore are events: _ear, _ear_l, _slowblink, _presence, _look, _snap, _fall."""
    return (duration, goals)


class HintCat(QWidget):
    """Transparent overlay on the toolbar hint pill (give it the pill as parent and keep its geometry
    equal to the pill's). The cat sits at one end of the pill (side() says which: 1 = left, -1 = right);
    presence(bool) says when it settles there and when it starts to leave, so the pill can make room
    for it, and inset() says how much."""

    presence = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self._st = None                     # None = away, else intro/awake/doze/sleep/wake/outro/cameo
        self._v = _initial()
        self._g = dict(self._v)
        self._boost = {}
        self._pose = Pose()
        self._t = 0.0
        self._steps, self._si, self._stt, self._sdur, self._then = [], 0, 0.0, 0.0, None
        self._look_mode = "auto"            # auto (pointer / wander) | hold (the script decides) | fly
        self._act = ""
        self._last = ""
        self._mood = "curious"
        self._rounds = 0
        self._active = 0.0                  # seconds the person has been working while the cat is awake
        self._stay = 60.0
        self._phase = 0.0
        self._tail_ph = 0.0
        self._blink_in = 3.0
        self._blink_u = None
        self._slow_u = None
        self._ear_u = None
        self._ear_l_u = None
        self._gaze_t = 0.0
        self._glance = 0.0
        self._side = 1
        self._top = False
        self._present = False
        self._falling = False
        self._fall_v = 0.0
        self._sleep_pose = None
        self._props_clear()
        self._ex_v = 0.0
        self._face_v = 0.0
        self._rear = 1.0
        self._rear_v = 0.0
        self._turn = 0.0
        self._hold_ex = False
        self._pitch = 0.0
        self._acc_s = 0.0
        self._tb = [0.0] * (TAIL_POINTS - 1)
        self._tw = [0.0] * (TAIL_POINTS - 1)
        self._ts = [0.0] * (TAIL_POINTS - 1)
        self._tsv = [0.0] * (TAIL_POINTS - 1)
        self._prev_exv = 0.0
        self._walk = 0.0
        self._walk_ph = 0.0
        self._lap = 0.0
        self._lap_amt = 0.0
        self._flick_in = 3.0
        self._speed = 0.0
        self._stride = 4.8
        self._prev_ex = 0.0
        self._prev_face = 1.0
        self._bounced = False
        self._lift = 0.0
        self._dream_in = 5.0
        self._dream_fx = 0.0
        self._sleep_dir = 1.0
        self._react_cd = 0.0
        self._cool = {}                     # kind of news -> time it may be reacted to again
        self._app_cameo_at = 0.0
        self._welcome = False
        self._hide_until = 0.0
        self._cursor = None
        self._fly_seed = 0.0
        self._last_intro = ""
        self._last_outro = ""
        self._tick = None
        self._clock = time.monotonic()
        self._threshold = _pick_idle()
        self._next_cameo = self._clock + random.uniform(*CAMEO_EVERY)

        self._watch = QTimer(self)
        self._watch.setInterval(WATCH_MS)
        self._watch.timeout.connect(self._check)
        self._watch.start()
        self._anim = QTimer(self)
        self._anim.setInterval(AWAKE_MS)
        self._anim.timeout.connect(self._tick_frame)

    # ------------------------------------------------------------------ geometry
    def _metrics(self):
        height = self.height() if self.height() > 20 else 48
        k = (height - 7.0) / DESIGN_HEIGHT
        return height, k, 6.0 - DESIGN_LEFT * k

    def _cx(self):
        """x (in pixels) of the cat's centre line; the cat is mirrored when it sits on the right end."""
        _h, k, ox = self._metrics()
        if self._side > 0:
            return ox
        return (self.width() if self.width() > 40 else 160) - 6.0 + DESIGN_LEFT * k

    def inset(self) -> int:
        """Pixels from the pill's end that the cat needs; the hint text should stay clear of them."""
        _h, k, ox = self._metrics()
        return int(round(ox + DESIGN_RIGHT * k)) + 8

    def side(self) -> int:
        """1 = the cat sits on the left end of the pill, -1 = on the right end."""
        return self._side

    def _peek(self, y_limit):
        """The `slide` value at which only the part of the cat above y_limit (design units) is visible."""
        _h, k, _ox = self._metrics()
        return (3.0 / k - y_limit) / (DESIGN_HEIGHT + 6.0)

    # ------------------------------------------------------------------ when to show up
    def _can_run(self) -> bool:
        parent = self.parentWidget()
        return parent is not None and parent.isVisible() and not self.window().isMinimized()

    def _enabled(self) -> bool:
        if time.monotonic() < self._hide_until:
            return False
        settings = load_settings()      # the cat does not exist until it is found (Support page easter egg)
        return setting_flag(settings, "cat_found", False) and setting_flag(settings, "inbox_cat", True)

    def welcome(self):
        """The cat has just been found: it pops up briefly as soon as the inbox is on screen."""
        self._welcome = True

    def _check(self):
        if self._st is not None or not self._can_run():
            return
        if self._welcome:
            self._welcome = False
            if self._enabled():
                self._begin()
                self._go("cameo", self._c_inbox_zero(1), self._vanish)
                return
        idle = _idle_seconds()
        if idle is None:
            return
        if idle >= self._threshold:
            if not self._enabled():
                self._threshold = idle + 120.0
                return
            self._visit()
        elif time.monotonic() >= self._next_cameo:
            self._next_cameo = time.monotonic() + random.uniform(*CAMEO_EVERY)
            if self._enabled() and idle < self._threshold - 10.0:
                self._cameo()

    def _begin(self):
        self._props_clear()
        self._v = _initial()
        self._g = dict(self._v)
        self._boost = {}
        self._steps, self._then = [], None
        self._look_mode = "auto"
        self._falling = False
        self._top = False
        self._ex_v = self._face_v = self._rear_v = 0.0
        self._rear = 1.0
        self._turn = 0.0
        self._tb = [0.0] * (TAIL_POINTS - 1)
        self._tw = [0.0] * (TAIL_POINTS - 1)
        self._ts = [0.0] * (TAIL_POINTS - 1)
        self._tsv = [0.0] * (TAIL_POINTS - 1)
        self._prev_exv = 0.0
        self._speed = 0.0
        self._stride = 4.8
        self._walk = 0.0
        self._prev_ex = 0.0
        self._prev_face = 1.0
        self._lift = 0.0
        self._blink_in = random.uniform(1.0, 3.0)
        self._blink_u = self._slow_u = self._ear_u = self._ear_l_u = None
        self._glance = 0.0
        self._react_cd = 3.0
        self._cursor = None
        self._tick = _input_tick()
        self._clock = time.monotonic()
        self._side = 1 if random.random() < HOME_SIDE else -1
        self.raise_()
        self.show()

    def _fsign(self):
        """+1 while the body looks to the right, -1 while it looks to the left (forward is where it faces)."""
        return 1.0 if self._v["face"] >= 0.0 else -1.0

    def _rest(self):
        return dict(_REST)

    def _visit(self):
        self._begin()
        self._mood = random.choice(list(_MOODS))
        self._rounds = random.randint(*ROUNDS)
        self._active = 0.0
        self._stay = random.uniform(*STAY_ACTIVE)
        self._last = ""
        steps, snap = self._intro()
        self._v.update(snap)
        self._g.update(snap)
        self._ex_v = self._face_v = 0.0
        self._prev_ex, self._prev_face = self._v["ex"], self._v["face"]      # a start position is not a move
        self._go("intro", steps, lambda: self._go("awake"))

    def _cameo(self):
        self._begin()
        steps = self._cameo_script()
        self._go("cameo", steps, self._vanish)

    def _vanish(self):
        self._anim.stop()
        self._props_clear()
        self.hide()
        self._st = None
        self._steps, self._then = [], None
        self._falling = False
        self._set_present(False)
        self._threshold = _pick_idle()
        self._next_cameo = time.monotonic() + random.uniform(*CAMEO_EVERY)

    def _set_present(self, flag: bool):
        if flag != self._present:
            self._present = flag
            self.presence.emit(flag)

    # ------------------------------------------------------------------ scripts and state machine
    def _play(self, steps, then=None):
        self._steps = list(steps)
        self._si = -1
        self._then = then
        self._next_step()

    def _next_step(self):
        self._si += 1
        if self._si >= len(self._steps):
            self._steps = []
            then, self._then = self._then, None
            if then:
                then()
            return
        dur, goals = self._steps[self._si]
        if callable(goals):
            goals = goals()
        self._sdur = dur
        self._stt = 0.0
        self._boost = {}
        self._until = None
        for key, val in goals.items():
            if key[0] == "_":
                self._event(key, val)
            elif isinstance(val, tuple):
                self._g[key] = val[0]
                self._boost[key] = val[1]
            else:
                self._g[key] = val

    def _event(self, key, val):
        if key == "_ear":
            if self._ear_u is None:
                self._ear_u = 0.0
        elif key == "_ear_l":
            if self._ear_l_u is None:
                self._ear_l_u = 0.0
        elif key == "_slowblink":
            self._slow_u = 0.0
        elif key == "_presence":
            self._set_present(bool(val))
        elif key == "_look":
            self._look_mode = val
        elif key == "_snap":
            self._v.update(val)
            self._g.update(val)
            if "ex" in val:
                self._ex_v = 0.0
            if "face" in val:
                self._face_v = self._rear_v = 0.0
                self._rear = val["face"]
            self._prev_ex, self._prev_face = self._v["ex"], self._v["face"]
        elif key == "_fall":
            self._falling, self._fall_v, self._bounced = True, 0.0, False
        elif key == "_until":
            self._until = val
        elif key == "_chase":
            self._chase = val
        elif key == "_drink":
            self._drink = bool(val)
        elif key == "_ball_in":
            self._ball_in(*val)
        elif key == "_kick":
            self._kick(*val)
        elif key == "_ball_off":
            self._ball_fade()
        elif key == "_bowl_in":
            self._bowl = dict(x=val, y=30.0, vy=0.0, level=1.0, rip=0.0, a=0.0, fade=False)
        elif key == "_bowl_off":
            self._bowl_fade()
        # unknown events are ignored on purpose (a typo must not break the animation timer)

    def _go(self, state, steps=(), then=None):
        self._props_off()
        self._st = state
        self._t = 0.0
        self._anim.setInterval(SLEEP_MS if state == "sleep" else AWAKE_MS)
        if not self._anim.isActive():
            self._anim.start()
        if state == "awake":
            self._start_behaviour()
        elif state == "sleep":
            self._steps, self._then = [], None
            self._sleep_dir = random.choice((-1.0, 1.0))
            self._dream_in = random.uniform(3.0, 7.0)
            self._dream_fx = 0.0
            self._look_mode = "hold"
            self._g.update(head_r=0.0, head_y=3.5, eye=0.0, sleep=1.0, tail_amp=0.05,
                           tail_hz=0.2, breath_amp=1.6, breath_hz=0.2, ear=-10.0, ear_l=-8.0, paw=0.0, paw_l=0.0,
                           jaw=0.0, lick=0.0, wipe=0.0, squash=0.93, lean=0.0, knead=0.0, buzz=0.0, reach=0.0,
                           tail_up=0.0, tail_low=0.0)
            pose = "lie"
            self._sleep_pose = None
            self._g.update(head_r=0.0, head_y=2.5, yaw=0.0)
            if pose == "lie":
                self._g.update(lie=1.0, head_y=1.0, tail_amp=0.03)
            elif pose == "ball":
                self._g.update(curl=1.0, head_y=0.0, tail_amp=0.03)
            self._boost = {"lean": 1.8, "lift": 2.0, "ex": 2.0, "squash": 2.0, "head_y": 2.0, "curl": 1.8,
                           "lie": 1.6, "stand": 2.0, "stretch": 2.0}
        else:
            self._play(steps, then)

    def _on_input(self):
        if self._st in ("sleep", "doze"):
            self._wake()
        elif self._st == "awake" and self._ear_u is None and random.random() < 0.5:
            self._ear_u = 0.0

    def poke(self):
        """A toolbar button was hovered (its hint appears): the cat perks an ear and glances at the hint."""
        if self._st in ("intro", "awake"):
            if self._ear_u is None:
                self._ear_u = 0.0
            self._glance = 1.2

    # ------------------------------------------------------------------ the cat arrives
    def _intro(self):
        """-> (steps, values the cat starts from). Never the same one twice in a row."""
        name = _pick({n: w for n, w in dict(sneak=2.6, run=2.2, bound=1.8, peek=2.4, sidepeek=1.8, climb=2.4,
                                            tailpeek=1.6, pawpeek=1.6).items()
                      if n != self._last_intro})
        self._last_intro = name
        return getattr(self, "_in_" + name)()

    def _walk_in_steps(self, fast=False):
        run = dict(ex=(0.0, 3.0), lean=(3.0, 4.0), head_y=1.5, tail_amp=0.7, tail_hz=1.1) if fast else dict(ex=0.0)
        return [
            _step(0.2, _presence=True, _look="hold", gx=0.0, gy=0.1, yaw=1.0, head_y=0.6, tail_amp=0.5, tail_hz=0.8,
                  tail_up=0.7, stand=1.0),
            _step(2.6 if fast else 3.6, **run),
            _step(0.7, stand=(0.0, 2.6), yaw=0.0, tail_up=0.0, tail_amp=0.35, tail_hz=0.45, head_y=0.0, lean=(0.0, 5.0),
                  _ear=True),
            _step(0.9, _look="auto"),
        ]

    def _in_peek(self):
        pk = self._peek
        steps = [
            _step(0.2, _look="hold", gx=0.0, gy=0.3),
            _step(1.3, slide=(pk(EARS), 2.2)),
            _step(0.5, _ear=True),
            _step(1.0, slide=(pk(EYES), 2.5), gx=-0.9, gy=0.0),
            _step(0.9, gx=0.9, gy=-0.1),
            _step(0.5, gx=0.0, gy=0.2, _slowblink=True),
            _step(0.35, slide=(1.0, 8.0)),
            _step(random.uniform(1.2, 2.2)),
            _step(0.0, _snap=dict(slide=0.0, ex=-50.0, stand=1.0, yaw=1.0, face=1.0, head_y=0.6, tail_up=1.0)),
        ]
        return steps + self._walk_in_steps(fast=random.random() < 0.4), {}

    def _in_sidepeek(self):
        steps = [
            _step(0.3, _look="hold", gx=0.0, gy=0.1, yaw=0.0),
            _step(2.0, ex=-42.0),
            _step(0.7, yaw=0.45, gy=0.0, _ear=True),
            _step(0.8, yaw=0.0, _slowblink=True),
            _step(0.5, yaw=0.5),
            _step(1.2, ex=(-66.0, 2.5), yaw=0.0),
            _step(random.uniform(0.8, 1.6)),
            _step(0.0, _snap=dict(slide=0.0, ex=-50.0, stand=1.0, yaw=1.0, face=1.0, head_y=0.6, tail_up=1.0)),
        ]
        return steps + self._walk_in_steps(fast=random.random() < 0.5), dict(slide=0.0, ex=-66.0, stand=1.0, yaw=0.0, tail_up=1.0, face=1.0)

    def _in_bound(self):
        return [
            _step(0.2, _look="hold", gx=0.0, gy=0.0),
            _step(0.24, ex=(-22.0, 9.0), lift=(10.0, 16.0), squash=(1.1, 14.0), lean=(-8.0, 10.0), stand=(1.0, 20.0), yaw=1.0),
            _step(0.26, lift=(0.0, 14.0), squash=(0.84, 16.0), lean=(0.0, 10.0)),
            _step(0.24, _presence=True, ex=(-5.0, 9.0), lift=(9.0, 16.0), squash=(1.1, 14.0), lean=(-6.0, 10.0)),
            _step(0.28, ex=(0.0, 10.0), lift=(0.0, 14.0), squash=(0.82, 16.0), lean=(0.0, 10.0)),
            _step(0.5, squash=1.0, stand=(0.0, 4.0), yaw=0.0, _ear=True),
            _step(0.8, _look="auto"),
        ], dict(slide=0.0, ex=-50.0, stand=1.0, yaw=1.0, face=1.0)

    def _in_sneak(self):
        return self._walk_in_steps(), dict(slide=0.0, ex=-50.0, stand=1.0, yaw=1.0, face=1.0)

    def _in_run(self):
        return self._walk_in_steps(fast=True), dict(slide=0.0, ex=-50.0, stand=1.0, yaw=1.0, face=1.0)

    def _in_climb(self):
        pk = self._peek
        return [
            _step(0.2, _look="hold", gx=0.0, gy=0.2, paw=1.0, paw_l=1.0, reach=1.0, reach_x=13.0, reach_y=-26.0),
            _step(1.1, slide=(pk(-26.0), 2.0)),
            _step(0.4, _ear=True),
            _step(random.uniform(0.5, 0.9), gx=0.9, gy=0.0),
            _step(0.6, gx=-0.5),
            _step(0.5, gx=0.0, gy=-0.4, head_y=-1.0),
            _step(0.2, _presence=True),
            _step(0.8, slide=(0.0, 2.8), head_y=1.0, squash=0.96),
            _step(0.5, paw=(0.0, 6.0), paw_l=(0.0, 6.0), reach=(0.0, 6.0), squash=(0.9, 14.0), head_y=1.5),
            _step(0.4, squash=1.0, head_y=0.0),
            _step(0.8, _look="auto", _slowblink=True),
        ], {}

    def _in_tailpeek(self):
        snap = dict(slide=0.0, ex=-62.0, stand=1.0, yaw=-1.0, face=-1.0, tail_up=1.0, head_y=0.6)
        steps = [
            _step(0.1, _look="hold", gx=0.0, gy=0.1, tail_amp=0.6, tail_hz=0.9),
            _step(1.3, ex=(-52.0, 1.4)),
            _step(random.uniform(1.4, 2.2), tail_amp=1.0, tail_hz=2.0),
            _step(0.9, ex=(-64.0, 1.8), tail_amp=0.4, tail_hz=0.6),
            _step(random.uniform(0.8, 1.6)),
            _step(0.0, _snap=dict(ex=-50.0, face=1.0, yaw=1.0, tail_up=1.0)),
        ]
        return steps + self._walk_in_steps(fast=random.random() < 0.3), snap

    def _in_pawpeek(self):
        steps = [
            _step(0.3, _look="hold", gx=0.0, gy=0.1, yaw=0.0),
            _step(1.6, ex=-43.0),
            _step(0.4, paw=1.0, reach=1.0, reach_x=23.0, reach_y=-12.0, yaw=0.3),
            _step(0.25, reach_y=(-8.0, 12.0)),
            _step(0.3, reach_y=(-15.0, 12.0)),
            _step(0.25, reach_y=(-8.0, 12.0)),
            _step(0.5, reach_y=(-14.0, 8.0), _ear=True),
            _step(0.6, paw=0.0, reach=0.0, yaw=0.0, _slowblink=True),
            _step(1.0, ex=(-66.0, 2.5)),
            _step(random.uniform(0.6, 1.2)),
            _step(0.0, _snap=dict(slide=0.0, ex=-50.0, stand=1.0, yaw=1.0, face=1.0, head_y=0.6, tail_up=1.0)),
        ]
        return steps + self._walk_in_steps(fast=random.random() < 0.5), dict(slide=0.0, ex=-66.0, stand=1.0, yaw=0.0, tail_up=1.0, face=1.0)

    # ------------------------------------------------------------------ the cat leaves
    def hit(self, pos) -> bool:
        """Is the point (in the pill's coordinates) on the cat? Only while it sits on the pill."""
        if self._st not in ("awake", "doze", "sleep", "wake") or not self.isVisible():
            return False
        _h, k, _ox = self._metrics()
        centre = self._cx() + self._side * (self._v["ex"] + (DESIGN_LEFT + DESIGN_RIGHT) / 2.0) * k
        return abs(pos.x() - centre) <= (DESIGN_RIGHT - DESIGN_LEFT) / 2.0 * k + 6.0

    def shoo(self):
        """Double click on the cat: it leaves at once (even if it was asleep) and hides for SHOO_MINUTES."""
        if self._st not in ("awake", "doze", "sleep", "wake"):
            return
        self._hide_until = time.monotonic() + SHOO_MINUTES * 60.0
        self._g.update(self._rest(), sleep=0.0, eye=1.0)
        self._leave(("bolt", "run", "sneak"))

    def _leave(self, only=None):
        table = dict(sneak=2.4, run=2.0, wave=1.4, sink=2.2, bolt=1.2)
        if only:
            table = {n: table[n] for n in only}
        name = _pick({n: w for n, w in table.items() if n != self._last_outro} or table)
        self._last_outro = name
        steps = getattr(self, "_out_" + name)()
        self._go("outro", [_step(0.0, _presence=False)] + steps, self._vanish)

    def _out_sneak(self):
        return [
            _step(0.4, _look="hold", gx=0.0, gy=0.1, stand=(1.0, 3.0), tail_up=0.7, tail_amp=0.5, tail_hz=0.8),
            _step(0.5, yaw=(-0.2, 4.0)),
            _step(1.6, face=-1.0, yaw=(-1.0, 3.0)),
            _step(8.0, ex=OFF_EX, _until="ex"),
        ]

    def _out_run(self):
        return [
            _step(0.3, _look="hold", gx=0.0, gy=0.1, stand=(1.0, 3.0), tail_up=0.7, tail_amp=0.7, tail_hz=1.1),
            _step(0.4, yaw=(-0.2, 4.0)),
            _step(1.4, face=-1.0, yaw=(-1.0, 3.0)),
            _step(8.0, ex=(OFF_EX, 3.0), lean=(3.0, 4.0), head_y=1.5, _until="ex"),
        ]

    def _out_wave(self):
        steps = [_step(0.4, _look="hold", gx=0.2, gy=0.1, paw=1.0, reach=1.0, reach_x=16.0, reach_y=-34.0,
                       eye=1.0, head_r=-3.0)]
        for i in range(3):
            steps += [_step(0.22, reach_x=(21.0, 20.0)), _step(0.22, reach_x=(15.0, 20.0))]
        steps += [_step(0.4, paw=0.0, reach=0.0, head_r=0.0)]
        return steps + self._out_sneak()

    def _out_sink(self):
        pk = self._peek
        return [
            _step(0.4, _look="hold", gx=0.0, gy=0.2, eye=0.85),
            _step(1.5, slide=(pk(-16.0), 0.9)),
            _step(0.9, slide=(pk(EYES), 1.6), gx=0.4),
            _step(0.7, gx=0.0, _slowblink=True),
            _step(0.6, slide=(pk(EARS), 2.4)),
            _step(0.6, _ear=True),
            _step(0.7, slide=(1.0, 3.5)),
        ]

    def _out_bolt(self):
        return [
            _step(0.35, _look="hold", gx=0.9, gy=0.0, squash=(0.86, 10.0), head_y=1.5, stand=(1.0, 5.0), tail_up=1.0, tail_amp=0.9, tail_hz=1.4),
            _step(0.25, squash=(0.84, 10.0), lean=(4.0, 12.0)),
            _step(0.6, face=(-1.0, 7.0), yaw=(-1.0, 8.0), squash=1.0, lean=0.0),
            _step(8.0, ex=(OFF_EX, 6.0), lean=(3.0, 4.0), head_y=1.5, _until="ex"),
        ]

    # ------------------------------------------------------------------ cameos
    def _cameo_script(self):
        pk = self._peek
        name = _pick(dict(eyes=2.6, jack=2.6, top=1.1, sidepeek=2.2, dash=1.6, climb=2.4, swipe=2.0, radar=1.8, tail=1.8,
                          pawpeek=1.6))
        if name == "eyes":
            return [
                _step(0.2, _look="hold", gx=0.0, gy=0.3),
                _step(1.2, slide=(pk(EARS), 2.0)),
                _step(0.4, _ear=True),
                _step(0.9, slide=(pk(EYES), 2.5), gx=random.choice((-0.9, 0.9)), gy=0.0),
                _step(0.8, gx=random.choice((-0.5, 0.5))),
                _step(0.7, gx=0.0, _slowblink=True),
                _step(1.2, slide=(1.0, 3.0)),
            ]
        if name == "jack":
            return [
                _step(0.2, _look="auto"),
                _step(0.3, slide=(pk(HEAD), 12.0), _ear=True),
                _step(random.uniform(1.0, 1.6)),
                _step(0.35, slide=(1.0, 10.0)),
                _step(0.2),
            ]
        if name == "sidepeek":
            return [
                _step(0.0, _snap=dict(slide=0.0, ex=-66.0, stand=1.0, yaw=0.0, face=1.0, tail_up=1.0)),
                _step(0.3, _look="hold", gx=0.0, gy=0.1),
                _step(2.0, ex=-42.0),
                _step(0.7, yaw=0.45, _ear=True),
                _step(0.8, yaw=0.0, _slowblink=True),
                _step(1.0, ex=(-66.0, 2.5)),
                _step(0.3),
            ]
        if name == "dash":
            _h, k, _ox = self._metrics()
            far = (self.width() if self.width() > 40 else 160) / k + 45.0
            return [
                _step(0.0, _snap=dict(slide=0.0, ex=-50.0, stand=1.0, yaw=1.0, face=1.0, tail_up=1.0)),
                _step(0.1, _look="hold", gx=0.0, gy=0.1, head_y=1.5, tail_amp=0.7, tail_hz=1.1, lean=(3.0, 4.0)),
                _step((far + 50.0) / 80.0 + 1.0, ex=(far, 7.0)),
            ]
        if name == "climb":
            return [
                _step(0.2, _look="hold", gx=0.0, gy=0.2, paw=1.0, paw_l=1.0, reach=1.0, reach_x=13.0, reach_y=-26.0),
                _step(1.0, slide=(pk(-26.0), 2.2)),
                _step(0.4, _ear=True),
                _step(0.8, gx=random.choice((-0.9, 0.9))),
                _step(0.6, gx=0.0, _slowblink=True),
                _step(0.8, slide=(1.0, 3.2)),
            ]
        if name == "swipe":
            return [
                _step(0.0, _snap=dict(slide=0.0, ex=-66.0, stand=1.0, yaw=0.0, face=1.0, tail_up=1.0)),
                _step(0.3, _look="hold", gx=0.0, gy=0.1),
                _step(1.5, ex=-43.0),
                _step(0.35, paw=1.0, reach=1.0, reach_x=23.0, reach_y=-12.0),
                _step(0.22, reach_y=(-7.0, 14.0)),
                _step(0.25, reach_y=(-16.0, 14.0)),
                _step(0.22, reach_y=(-7.0, 14.0)),
                _step(0.4, paw=0.0, reach=0.0, _ear=True),
                _step(1.0, ex=(-66.0, 2.5)),
                _step(0.3),
            ]
        if name == "radar":
            steps = [_step(0.2, _look="hold", gx=0.0, gy=0.2), _step(1.0, slide=(pk(EARS), 2.0))]
            for _ in range(random.randint(2, 4)):
                goals = dict(ear=(random.uniform(-14.0, 10.0), 9.0), ear_l=(random.uniform(-12.0, 12.0), 9.0))
                if random.random() < 0.5:
                    goals["_ear"] = True
                steps.append(_step(random.uniform(0.3, 0.7), **goals))
            return steps + [_step(0.4, ear=0.0, ear_l=0.0), _step(0.8, slide=(1.0, 3.0))]
        if name == "tail":
            return [
                _step(0.0, _snap=dict(slide=0.0, ex=-62.0, stand=1.0, yaw=-1.0, face=-1.0, tail_up=1.0, head_y=0.6)),
                _step(0.1, _look="hold", gx=0.0, gy=0.1, tail_amp=0.6, tail_hz=0.9),
                _step(1.2, ex=(-55.5, 1.4)),
                _step(random.uniform(1.4, 2.2), tail_amp=1.0, tail_hz=2.0),
                _step(0.9, ex=(-66.0, 1.8)),
            ]
        if name == "pawpeek":
            return [
                _step(0.0, _snap=dict(slide=0.0, ex=-66.0, stand=1.0, yaw=0.0, face=1.0, tail_up=1.0)),
                _step(0.3, _look="hold", gx=0.0, gy=0.1),
                _step(1.5, ex=-43.0),
                _step(0.4, paw=1.0, reach=1.0, reach_x=23.0, reach_y=-11.0, yaw=0.3),
                _step(0.6, reach_y=(-15.0, 3.0)),
                _step(0.5, paw=0.0, reach=0.0, yaw=0.0, _slowblink=True),
                _step(1.0, ex=(-66.0, 2.5)),
                _step(0.3),
            ]
        self._top = True
        return [
            _step(0.2, _look="hold", gx=0.0, gy=0.0),
            _step(0.9, slide=(pk(EYES), 3.0)),
            _step(0.8, gx=-0.8),
            _step(0.8, gx=0.8, _ear=True),
            _step(0.5, gx=0.0, _slowblink=True),
            _step(0.9, slide=(1.0, 4.0)),
        ]

    # ------------------------------------------------------------------ behaviours while it is on the pill
    def _start_behaviour(self):
        self._props_off()
        pool = {n: w for n, w in _MOODS[self._mood].items() if n != self._last}
        self._act = self._last = _pick(pool)
        self._g.update(self._rest())
        self._play(getattr(self, "_b_" + self._act)(), self._next_behaviour)

    def _next_behaviour(self, consume=True):
        if self._active >= self._stay:
            self._leave()
            return
        idle = _idle_seconds()
        if self._rounds <= 0 and idle is not None and idle >= DOZE_AFTER:
            self._g.update(self._rest())
            self._doze()
        else:
            if consume:
                self._rounds = max(0, self._rounds - 1)
            self._start_behaviour()

    def _b_watch(self):
        return [_step(random.uniform(4.0, 8.0), _look="auto")]

    def _b_wash(self):
        steps = [_step(0.7, _look="hold", paw=1.0, wipe=0.0, head_r=6.0, eye=0.8, gx=0.4, gy=0.5)]
        for _ in range(random.randint(2, 3)):
            steps += [_step(random.uniform(1.2, 1.7), wipe=0.0, head_r=6.0, eye=0.7, lick=1.0),
                      _step(0.6, wipe=1.0, head_r=9.5, eye=0.08, lick=0.0),
                      _step(0.45, wipe=0.0, head_r=6.0, eye=0.7)]
        steps.append(_step(0.9, paw=0.0, lick=0.0, wipe=0.0, head_r=0.0, eye=1.0, gx=0.0, gy=0.0))
        return steps

    def _b_yawn(self):
        stretch = 1.09 if random.random() < 0.5 else 1.0
        return [
            _step(0.3, _look="hold", eye=0.6, head_r=-2.0),
            _step(1.8, jaw=1.0, eye=0.05, head_r=-4.0, head_y=-0.5, ear=-7.0, gy=-0.5, squash=stretch),
            _step(0.9, jaw=0.0, eye=1.0, head_r=0.0, head_y=0.0, ear=0.0, gy=0.0, squash=1.0),
        ]

    def _b_flick(self):
        return [
            _step(0.15, _look="hold", _ear=True, gx=-0.9, gy=0.2, tail_amp=1.0, tail_hz=2.6),
            _step(0.85),
            _step(0.3, gx=0.0, tail_amp=0.35, tail_hz=0.45),
            _step(0.5),
        ]

    def _b_slowblink(self):
        steps = [_step(0.8, _look="auto", _slowblink=True, tail_up=1.0), _step(1.0)]
        if random.random() < 0.5:
            steps += [_step(0.9, _slowblink=True), _step(0.8)]
        return steps + [_step(0.2, tail_up=0.0)]

    def _b_chatter(self):
        side = random.choice((-0.9, 0.9))
        return [
            _step(0.35, _look="hold", gx=side, gy=-1.0, eye=1.0, head_y=-1.0, head_r=-3.0, tail_amp=0.8,
                  tail_hz=1.8, _ear=True),
            _step(random.uniform(2.2, 3.4), buzz=1.0),
            _step(0.6, buzz=0.0, gy=0.1, tail_amp=0.35, tail_hz=0.45, head_y=0.0, head_r=0.0),
            _step(0.8, _slowblink=True, gx=0.0, gy=0.0),
        ]

    def _b_sneeze(self):
        return [
            _step(0.8, _look="hold", head_y=-1.6, head_r=-3.0, eye=0.35, jaw=0.3, gy=-0.4),
            _step(0.16, head_y=(4.0, 22.0), head_r=(4.0, 22.0), eye=(0.0, 30.0), jaw=(0.9, 24.0),
                  ear=(-9.0, 20.0), squash=(0.94, 24.0)),
            _step(0.5, head_y=0.0, head_r=0.0, jaw=0.0, ear=0.0, eye=0.5, squash=1.0),
            _step(0.4, head_r=(-9.0, 14.0), eye=0.9),
            _step(0.25, head_r=(9.0, 14.0)),
            _step(0.25, head_r=(-5.0, 14.0)),
            _step(0.5, head_r=0.0, eye=1.0, gy=0.0),
        ]

    def _b_tilt(self):
        s = random.choice((-1.0, 1.0))
        return [
            _step(0.4, _look="hold", head_r=14.0 * s, gx=0.2, gy=0.1, eye=1.0, _ear=True),
            _step(random.uniform(1.4, 2.0)),
            _step(0.35, head_r=-9.0 * s, _ear_l=True),
            _step(1.0),
            _step(0.4, head_r=0.0, gx=0.0, gy=0.0),
        ]

    def _b_knead(self):
        return [
            _step(0.8, _look="hold", gx=0.0, gy=0.3, eye=0.45, head_y=1.5, head_r=-3.0, breath_amp=1.3,
                  breath_hz=0.6, tail_amp=0.5, tail_hz=0.6, knead=(1.0, 3.0)),
            _step(random.uniform(4.0, 6.5)),
            _step(1.0, knead=0.0, eye=1.0, head_y=0.0, head_r=0.0, breath_amp=1.0, breath_hz=0.28,
                  tail_amp=0.35, tail_hz=0.45, gy=0.0),
        ]

    def _b_pounce(self):
        s = random.choice((-1.0, 1.0))
        steps = [_step(random.uniform(0.4, 1.0), _look="hold", gx=0.6 * s, gy=0.5, eye=1.0, _ear=True),
                 _step(0.55, squash=0.86, head_y=2.2, head_r=3.0 * s, tail_amp=0.9, tail_hz=1.0)]
        for i in range(random.randint(3, 5)):
            steps.append(_step(0.13, lean=(4.0 * (1 if i % 2 else -1), 22.0), squash=0.83))
        steps += [
            _step(0.16, lean=(0.0, 20.0), lift=(10.0, 18.0), squash=(1.12, 20.0), head_y=-1.0, paw=(1.0, 16.0),
                  reach=(1.0, 18.0), reach_x=(14.0, 20.0), reach_y=(-6.0, 20.0)),
            _step(0.22, lift=(0.0, 16.0), squash=(0.82, 18.0)),
            _step(0.5, squash=1.0, paw=0.0, reach=0.0, head_y=0.0, head_r=0.0, tail_amp=0.35, tail_hz=0.45,
                  gx=-0.5 * s, gy=0.0),
            _step(0.5, gx=0.5 * s),
            _step(0.8, gx=0.0, _slowblink=True),
        ]
        return steps

    def _b_sniff(self):
        steps = [_step(0.4, _look="hold", gx=0.5, gy=-0.5, eye=0.85, head_r=2.0)]
        for i in range(random.randint(5, 8)):
            steps.append(_step(0.17, head_y=(-0.9 if i % 2 == 0 else 0.3, 18.0)))
        steps += [_step(0.5, head_y=0.0, gx=0.0, gy=0.0, head_r=0.0, eye=1.0)]
        return steps

    def _b_reachup(self):
        return [
            _step(0.5, _look="hold", gx=0.0, gy=-1.0, eye=1.0, head_y=-1.5, squash=1.08, paw=1.0, paw_l=1.0,
                  reach=1.0, reach_x=18.0, reach_y=-36.0, tail_amp=0.7, tail_hz=1.1, tail_up=1.0, _ear=True),
            _step(0.4, reach_y=(-40.0, 12.0)),
            _step(0.4, reach_y=(-33.0, 12.0)),
            _step(0.4, reach_y=(-41.0, 12.0)),
            _step(random.uniform(0.6, 1.2), reach_y=-37.0),
            _step(0.6, paw=0.0, paw_l=0.0, reach=0.0, squash=1.0, head_y=0.0, gy=0.0, tail_amp=0.35, tail_hz=0.45,
                  tail_up=0.0),
            _step(0.8, _slowblink=True),
        ]

    def _b_meow(self):
        steps = [_step(0.3, _look="hold", gx=0.0, gy=-0.2, ear=-11.0, ear_l=-11.0, eye=0.8, head_y=-1.5,
                       tail_amp=0.7, tail_hz=1.0)]
        for _ in range(random.randint(2, 3)):
            steps += [_step(0.3, jaw=(1.0, 18.0), head_y=-2.2), _step(0.22, jaw=(0.0, 18.0), head_y=-1.2)]
        steps += [_step(0.5, ear=0.0, ear_l=0.0, eye=1.0, head_y=0.0, tail_amp=0.35, tail_hz=0.45),
                  _step(0.7, _slowblink=True)]
        return steps

    def _b_curl(self):
        d = random.choice((-1.0, 1.0))
        return [
            _step(0.5, _look="hold", gx=0.0, gy=0.5, eye=0.55, head_y=1.0, tail_amp=0.2),
            _step(1.3, curl=(1.0, 2.6), eye=0.25, head_r=-12.0 * d, ear=-6.0, ear_l=-6.0, head_y=0.0,
                  tail_amp=0.03, breath_amp=1.6, breath_hz=0.22),
            _step(random.uniform(3.5, 7.0)),
            _step(0.8, eye=0.6, _ear=True),
            _step(1.2, curl=(0.0, 2.6), eye=0.7, head_r=0.0, ear=0.0, ear_l=0.0, tail_amp=0.35,
                  breath_amp=1.0, breath_hz=0.28),
            _step(0.9, jaw=1.0, eye=0.05, squash=1.07),
            _step(0.7, jaw=0.0, eye=1.0, squash=1.0),
        ]

    def _b_lie(self):
        return [
            _step(0.5, _look="hold", gx=0.0, gy=0.3, eye=0.7, head_y=0.8, tail_amp=0.2),
            _step(1.4, lie=(1.0, 2.4), eye=0.45, head_y=1.0),
            _step(random.uniform(2.5, 4.5), breath_amp=1.4, breath_hz=0.5),
            _step(0.8, _slowblink=True, _ear=True),
            _step(random.uniform(1.0, 2.0)),
            _step(1.2, lie=(0.0, 2.4), eye=0.9, head_y=0.0, breath_amp=1.0, breath_hz=0.28),
            _step(0.5, _slowblink=True),
        ]

    def _b_stretch(self):
        return [
            _step(0.5, _look="hold", gx=0.2, gy=0.2, eye=0.6),
            _step(1.0, stretch=(1.0, 3.2), tail_up=1.0, tail_amp=0.4, eye=0.2, head_r=4.0),
            _step(0.9, jaw=1.0, eye=0.05, head_r=-6.0),
            _step(random.uniform(0.6, 1.2), jaw=0.0, head_r=2.0, eye=0.15),
            _step(1.1, stretch=(0.0, 3.2), tail_up=0.0, tail_amp=0.35, eye=0.8, head_r=0.0),
            _step(0.6, _slowblink=True),
        ]

    def _b_ball(self):
        room = self._room()
        if room < 75.0:
            return self._b_watch()
        stop = _clamp(room * 0.5, 50.0, 80.0)
        steps = [
            _step(0.4, _look="prop", eye=1.0, gx=0.0, gy=0.2),
            _step(3.0, _ball_in=(room - 4.0, stop), _until="still", _ear=True, tail_amp=0.5, tail_hz=0.9),
            _step(0.5, _slowblink=True, head_r=4.0),
            _step(0.6, stand=(1.0, 3.0), yaw=(1.0, 5.0), squash=0.9, head_y=1.8, tail_amp=0.9, tail_hz=1.0, tail_up=0.0),
            _step(6.0, _chase=1.1, _until="caught"),
            _step(0.1, _chase=0.0),
        ]
        for i in range(random.randint(3, 5)):
            steps.append(_step(0.13, lean=(4.0 * (1 if i % 2 else -1), 22.0), squash=0.83))
        for n in range(random.randint(2, 3)):
            big = random.random() < 0.4
            steps += [
                _step(0.14, lean=(0.0, 20.0), squash=0.8, paw=(1.0, 14.0), reach=(1.0, 14.0), reach_x=(15.0, 18.0),
                      reach_y=(-8.0, 18.0), head_y=2.5),
                _step(0.1, lift=((7.0 if big else 2.0), 18.0), squash=(1.1, 20.0), reach_x=(20.0, 28.0),
                      reach_y=(-5.0, 28.0), _kick=((75.0, 70.0) if big else (62.0, 28.0))),
                _step(0.25, lift=(0.0, 16.0), squash=(0.88, 18.0), paw=0.0, reach=0.0, head_y=0.0),
                _step(7.0, _chase=2.6, squash=0.95, tail_amp=1.0, tail_hz=1.3, _until="caught"),
                _step(0.1, _chase=0.0),
                _step(random.uniform(0.2, 0.5), squash=0.88, head_y=2.0, tail_amp=0.9),
            ]
        steps += [
            _step(0.5, head_y=2.4, gy=0.9),
            _step(0.4, paw=(1.0, 10.0), reach=(1.0, 10.0), reach_x=(15.0, 10.0), reach_y=(-6.0, 10.0), _kick=(14.0, 0.0)),
            _step(0.4, paw=0.0, reach=0.0, head_y=0.0),
            _step(1.2, _ball_off=True, squash=1.0, gy=0.0, head_y=0.0, tail_amp=0.35, tail_hz=0.45,
                  tail_up=0.0, _look="hold", eye=0.7),
            _step(6.0, ex=(0.0, 2.2), face=1.0, yaw=1.0, stand=1.0, _until="ex"),
            _step(0.9, stand=(0.0, 2.4), face=1.0, yaw=0.0),
            _step(0.6, jaw=1.0, eye=0.05, head_r=-5.0),
            _step(0.8, jaw=0.0, eye=0.9, head_r=0.0),
        ]
        return steps + self._b_wash()[:3] + [_step(0.8, paw=0.0, lick=0.0, wipe=0.0, head_r=0.0, eye=1.0)]

    def _b_milk(self):
        room = self._room()
        if room < 70.0:
            return self._b_watch()
        bx = _clamp(room - 16.0, 45.0, 66.0)
        stop = bx - DRINK_GAP
        half = stop * random.uniform(0.45, 0.6)
        crouch = random.uniform(0.4, 0.5)                   # how far the front end goes down (0 = standing)
        steps = [
            _step(0.3, _look="hold", gx=0.0, gy=0.1, eye=1.0),
            _step(0.5, _bowl_in=bx, eye=1.0, _ear=True, _ear_l=True, squash=0.95),
            _step(1.0, _look="prop", squash=1.0, head_r=5.0),
            _step(0.6, _slowblink=True, head_r=0.0),
            _step(0.7, stand=(1.0, 3.0), yaw=(1.0, 5.0), tail_up=0.9, tail_amp=0.5, tail_hz=0.8),
            _step(6.0, ex=(half, 1.1), tail_up=0.55, tail_amp=0.4, tail_hz=0.7, _until="ex"),
            _step(0.5, _look="hold", gx=0.5, gy=-0.55, head_y=-1.2, head_r=-6.0, eye=1.0, _ear=True, tail_up=0.3),
            _step(random.uniform(0.7, 1.1), gx=0.8, gy=-0.35, head_y=-0.6, head_r=-3.0, _ear_l=True),
            _step(0.5, gx=0.9, gy=0.3, head_y=1.5, head_r=3.0, tail_up=0.0, tail_low=0.6),
            _step(6.0, ex=(stop, 0.6), head_y=3.0, head_r=8.0, gy=0.7, tail_low=1.0, tail_amp=0.3, tail_hz=0.5,
                  squash=0.97, _until="ex"),
            _step(0.5, stand=1.0, head_y=4.5, head_r=12.0, gy=0.9),
            _step(0.55, stretch=(crouch * 0.6, 2.0), head_y=8.0, head_r=15.0, lick=1.0, eye=0.7),
            _step(0.45, lick=0.0, head_y=3.0, head_r=8.0, eye=1.0),
            _step(0.6, _slowblink=True, head_y=2.5),
            _step(0.9, stretch=(crouch, 1.6), squash=(0.98, 3.0), head_y=4.5, head_r=17.0, gy=1.0, eye=0.55,
                  tail_low=1.0, tail_amp=0.25, tail_hz=0.4),
        ]
        for n in range(random.randint(3, 5)):
            steps.append(_step(random.uniform(1.4, 2.8), _drink=True, lick=1.0, eye=0.4, head_y=(4.7, 6.0), head_r=17.0,
                               stretch=crouch + 0.03, tail_amp=0.3))
            if random.random() < 0.5:
                steps.append(_step(0.01, _ear=True))
            steps.append(_step(random.uniform(0.35, 0.5), _drink=False, lick=0.0, head_y=2.0, head_r=9.0, eye=0.85,
                               jaw=0.22, stretch=crouch * 0.9))
            steps.append(_step(0.2, jaw=0.0, head_y=2.2))
            pick = random.random()
            if pick < 0.4:
                steps.append(_step(random.uniform(0.8, 1.2), lick=1.0, eye=0.3, head_y=1.0, head_r=4.0))
                steps.append(_step(0.25, lick=0.0, eye=0.9))
            elif pick < 0.75:
                s = random.choice((-0.6, 0.6, 0.9))
                steps.append(_step(0.55, _look="hold", gx=s, gy=-0.3, head_y=-0.5, head_r=-2.0, eye=1.0, _ear=True,
                                   stretch=crouch * 0.6))
                steps.append(_step(random.uniform(0.5, 0.9), gx=-s * 0.5, gy=0.0))
            else:
                steps.append(_step(random.uniform(0.5, 0.8), tail_amp=0.9, tail_hz=1.3, eye=0.8))
                steps.append(_step(0.1, tail_amp=0.3, tail_hz=0.4))
            steps.append(_step(0.5, stretch=(crouch, 2.0), head_y=4.5, head_r=17.0, gy=1.0, eye=0.5, gx=0.0))
        steps += [
            _step(0.9, _drink=False, lick=0.0, stretch=(0.0, 2.2), head_y=0.5, head_r=0.0, gy=0.0, eye=1.0,
                  squash=1.0, tail_low=0.4),
            _step(1.3, lick=1.0, eye=0.35, head_y=0.5),
            _step(0.4, lick=0.0, eye=0.9),
            _step(0.6, stand=(0.0, 2.4), tail_amp=0.35, tail_hz=0.45, tail_low=0.0, yaw=0.0, head_y=0.0,
                  _bowl_off=True),
        ]
        steps += self._b_wash()
        steps += [
            _step(1.0, jaw=1.0, eye=0.05, head_r=-5.0, squash=1.06),
            _step(0.8, jaw=0.0, eye=0.5, head_r=0.0, squash=1.0),
            _step(1.4, lie=(1.0, 2.4), eye=0.35, head_y=1.0, _slowblink=True),
            _step(1.6, eye=0.0, sleep=1.0, head_y=1.2, breath_amp=1.6, breath_hz=0.2, ear=-10.0, ear_l=-8.0,
                  tail_amp=0.05, tail_hz=0.2, squash=0.95),
            _step(random.uniform(9.0, 14.0)),
            _step(0.5, eye=0.3, sleep=0.0, _ear=True, head_y=2.0, ear=0.0, ear_l=0.0),
            _step(0.6, eye=0.7, head_y=1.0),
            _step(1.2, lie=(0.0, 2.4), eye=1.0, head_y=0.0, breath_amp=1.0, breath_hz=0.28, tail_amp=0.35, tail_hz=0.45,
                  squash=1.0),
            _step(0.5, _slowblink=True),
        ]
        return steps

    _WALK_STYLES = {
        "relaxed": dict(tail=dict(tail_up=0.35, tail_low=0.0, tail_amp=0.7, tail_hz=0.6), body=dict(head_y=0.0), pace=None),
        "proud": dict(tail=dict(tail_up=1.0, tail_low=0.0, tail_amp=0.3, tail_hz=0.9),
                      body=dict(head_y=-0.6, squash=1.015), pace=1.2),
        "hangtail": dict(tail=dict(tail_up=0.0, tail_low=1.0, tail_amp=0.8, tail_hz=0.5), body=dict(head_y=0.6), pace=0.9),
        "sniffy": dict(tail=dict(tail_up=0.1, tail_low=0.55, tail_amp=0.55, tail_hz=0.6),
                       body=dict(head_y=2.6, head_r=6.0, gy=0.8), pace=0.8),
        "stalk": dict(tail=dict(tail_up=0.0, tail_low=1.0, tail_amp=0.15, tail_hz=0.5),
                      body=dict(head_y=3.2, head_r=6.0, squash=0.93, ear=-6.0, ear_l=-6.0, gy=0.3), pace=0.45),
    }

    def _b_stroll(self):
        name = _pick(dict(relaxed=3.0, proud=2.2, hangtail=1.6, sniffy=1.8, stalk=1.1))
        style = self._WALK_STYLES[name]
        tail, body, pace = style["tail"], style["body"], style["pace"]
        far = random.uniform(14.0, 30.0)
        far = _clamp(far, 8.0, max(8.0, self._room() - 30.0))
        leg = far * random.uniform(0.4, 0.6)

        def go(x):
            return _step(8.0, ex=(x, pace) if pace else x, _until="ex", **body)

        steps = [
            _step(0.4, _look="hold", gx=0.0, gy=0.1, eye=1.0),
            _step(0.7, stand=(1.0, 3.0), yaw=(1.0, 5.0), **tail),
            go(leg),
        ]
        if name == "sniffy":
            steps += [_step(0.5, head_y=5.5, head_r=13.0, gy=1.0, tail_amp=0.2),
                      _step(random.uniform(0.7, 1.1), head_y=6.2),
                      _step(0.4, head_y=2.6, head_r=6.0, gy=0.8, tail_amp=0.4)]
        elif name == "stalk":
            steps += [_step(0.5, ex=leg, squash=0.88, head_y=3.8, gy=0.2, eye=1.0, tail_amp=0.12),
                      _step(random.uniform(0.6, 1.0)),
                      _step(0.18, lean=-2.2, tail_amp=1.3, tail_hz=3.2, squash=0.86),
                      _step(0.18, lean=2.2), _step(0.18, lean=-2.2), _step(0.18, lean=2.2),
                      _step(0.15, lean=0.0, squash=0.84),
                      _step(0.35, ex=(leg + 9.0, 3.2), squash=(1.02, 10.0), tail_low=0.6, tail_amp=0.7, tail_hz=1.6, head_y=1.0),
                      _step(0.4, squash=0.96, tail_amp=0.3, tail_hz=0.5, ear=0.0, ear_l=0.0, head_y=0.0, gy=0.0)]
            leg += 9.0
        else:
            gx = random.choice((-0.5, 0.5, 0.9))
            steps += [_step(0.5, ex=leg, head_y=0.0, head_r=0.0, gx=gx, gy=-0.2, _ear=True),
                      _step(random.uniform(0.5, 0.9), gx=-gx * 0.5, gy=0.3, head_y=1.2),
                      _step(0.4, gx=0.0, gy=0.1, head_y=0.0)]
        if far - leg > 3.0:
            steps.append(go(far))
        steps += [
            _step(0.7, head_y=2.0, gy=0.8),
            _step(0.5, head_y=0.6),
            _step(0.5, head_y=0.0, gy=0.1, yaw=(-0.3, 4.0)),
            _step(1.7, face=-1.0, yaw=(-1.0, 3.0)),
            go(0.0),
            _step(0.5, yaw=(0.3, 4.0)),
            _step(1.7, face=1.0, yaw=(1.0, 3.0)),
            _step(0.9, stand=(0.0, 2.6), yaw=(0.0, 4.0), squash=1.0, ear=0.0, ear_l=0.0, tail_up=0.0, tail_low=0.0,
                  tail_amp=0.35, tail_hz=0.45, head_r=0.0, head_y=0.0, gy=0.1),
        ]
        return steps

    def _b_turnround(self):
        return [
            _step(0.4, _look="hold", gx=0.0, gy=0.0, stand=(1.0, 3.0)),
            _step(0.5, yaw=(-0.2, 4.0)),
            _step(1.7, face=-1.0, yaw=(-1.0, 3.0)),
            _step(random.uniform(1.4, 2.4), tail_amp=0.7, tail_hz=1.2),
            _step(0.5, yaw=(0.2, 4.0)),
            _step(1.7, face=1.0, yaw=(1.0, 3.0)),
            _step(0.8, stand=(0.0, 2.6), yaw=(0.0, 4.0), tail_amp=0.35, tail_hz=0.45, _slowblink=True),
        ]

    def _b_ghost(self):
        s = random.choice((-1.0, 1.0))
        return [
            _step(random.uniform(0.6, 1.4), _look="hold"),
            _step(0.14, gx=(s, 30.0), gy=(-0.3, 30.0), head_y=(-1.5, 20.0), head_r=(5.0 * s, 20.0), eye=1.0,
                  _ear=True, _ear_l=True, squash=1.04),
            _step(1.3),
            _step(0.5, gx=-0.5 * s, gy=0.0, head_r=0.0),
            _step(0.5, gx=0.0, head_y=0.0, squash=1.0, _slowblink=True),
            _step(0.6),
        ]

    def _b_fly(self):
        self._fly_seed = random.uniform(0.0, 6.0)

        def swat():
            gx, gy = self._fly()
            return dict(_look="hold", gx=(gx, 20.0), gy=(gy, 20.0), paw=(1.0, 16.0), reach=(1.0, 18.0),
                        reach_x=(8.0 + gx * 16.0, 20.0), reach_y=(-30.0 + gy * 14.0, 20.0), squash=(1.06, 20.0))

        return [
            _step(0.5, _look="hold", gx=0.0, gy=-0.3, eye=1.0, tail_amp=0.7, tail_hz=1.1),
            _step(random.uniform(2.0, 3.0), _look="fly"),
            (0.18, swat),
            _step(0.35),
            _step(0.45, paw=0.0, reach=0.0, squash=1.0, tail_amp=0.35, tail_hz=0.45, gx=0.6, gy=-0.4),
            _step(0.6, gx=-0.6, gy=-0.2),
            _step(0.5, gx=0.0, gy=0.0, _slowblink=True),
        ]

    def _b_peekaboo(self):
        pk = self._peek
        return [
            _step(0.4, _look="hold", gx=0.0, gy=0.3),
            _step(1.0, slide=(pk(EYES), 2.6)),
            _step(random.uniform(0.9, 1.8), gx=random.choice((-0.8, 0.8))),
            _step(0.5, gx=0.0, gy=0.1),
            _step(0.3, slide=(pk(HEAD), 12.0), _ear=True, _ear_l=True),
            _step(0.4),
            _step(0.8, slide=(0.0, 4.0), gx=0.0),
            _step(0.6, _slowblink=True),
        ]

    def _b_zoom(self):
        far = random.uniform(30.0, 40.0)
        return [
            _step(0.35, _look="hold", gx=0.8, gy=0.0, squash=(0.86, 10.0), head_y=1.5, stand=(1.0, 6.0), yaw=(1.0, 6.0),
                  tail_amp=0.9, tail_hz=1.4),
            _step(1.3, ex=(far, 6.0), squash=1.0, lean=(3.0, 5.0)),
            _step(0.5, face=(-1.0, 7.0), yaw=(-1.0, 8.0), lean=0.0),
            _step(1.4, ex=(-1.0, 6.0), lean=(3.0, 5.0)),
            _step(0.5, face=(1.0, 7.0), yaw=(1.0, 8.0), lean=0.0),
            _step(0.4, ex=(0.0, 4.0), squash=(0.92, 8.0)),
            _step(0.9, stand=(0.0, 2.6), yaw=(0.0, 4.0), squash=1.0, head_y=0.0, tail_amp=0.35, tail_hz=0.45, _slowblink=True),
        ]

    def _b_lookaround(self):
        far = random.uniform(8.0, 22.0)
        s = random.choice((-1.0, 1.0))
        return [
            _step(0.4, _look="hold", gx=0.0, gy=0.1, eye=1.0),
            _step(0.6, stand=(1.0, 3.0), yaw=(1.0, 5.0), tail_up=0.7, tail_amp=0.5, tail_hz=0.8),
            _step(far / 8.0 + 1.0, ex=far),
            _step(0.7, stand=(0.0, 2.6), yaw=(0.0, 4.0), tail_up=0.0, tail_amp=0.35, tail_hz=0.45),
            _step(0.9, gx=0.9 * s, gy=-0.3, head_r=4.0 * s),
            _step(1.1, gx=-0.8 * s, gy=0.1, head_r=-3.0 * s, _ear=True),
            _step(0.8, gx=0.2, gy=0.8, head_r=0.0),
            _step(0.6, gx=0.0, gy=0.0, _slowblink=True),
            _step(0.4, stand=(1.0, 3.0), yaw=(-0.2, 4.0), tail_up=0.7, tail_amp=0.5, tail_hz=0.8),
            _step(1.7, face=-1.0, yaw=(-1.0, 3.0)),
            _step(far / 8.0 + 1.0, ex=0.0),
            _step(0.5, yaw=(0.3, 4.0)),
            _step(1.7, face=1.0, yaw=(1.0, 3.0)),
            _step(0.8, stand=(0.0, 2.6), yaw=(0.0, 4.0), tail_up=0.0, tail_amp=0.35, tail_hz=0.45, _slowblink=True),
        ]

    def _fly(self):
        t = self._phase + self._fly_seed
        return _clamp(math.sin(t * 2.3) * 0.95, -1.0, 1.0), -0.3 + 0.5 * math.sin(t * 3.1 + 1.0)

    # ------------------------------------------------------------------ reactions to the mouse pointer
    def _react(self, dt):
        cursor = self.mapFromGlobal(QCursor.pos())
        last, self._cursor = self._cursor, cursor
        self._react_cd -= dt
        if last is None or self._react_cd > 0.0:
            return
        height, k, _ox = self._metrics()
        cx = self._cx()
        dist = math.hypot(cursor.x() - cx, cursor.y() - (height - 3 - 33 * k))
        speed = math.hypot(cursor.x() - last.x(), cursor.y() - last.y()) / max(dt, 1e-3)
        if dist > 85.0 or speed < 80.0:
            return
        if self._st == "cameo":
            v = self._v
            if v["slide"] < 0.95 and abs(v["ex"]) < 1.0:
                self._react_cd = 99.0
                self._go("cameo", [_step(0.3, _look="hold", slide=(1.0, 9.0)), _step(0.2)], self._vanish)
            return
        if self._st != "awake" or self._act in ("ball", "milk") or random.random() > 2.0 * dt:
            return
        self._react_cd = random.uniform(8.0, 14.0)
        dx = self._side * self._fsign() * (cursor.x() - cx) / k
        dy = (cursor.y() - (height - 3)) / k
        gx, gy = _clamp(dx / 40.0, -1.0, 1.0), _clamp((dy + 33.0) / 25.0, -1.0, 1.0)
        if speed > 250.0 and random.random() < 0.45:
            steps = [
                _step(0.3, _look="hold", gx=gx, gy=gy, eye=1.0, squash=0.93, head_y=1.0, tail_amp=0.9,
                      tail_hz=2.2, reach_x=_clamp(dx, -8.0, 26.0), reach_y=_clamp(dy, -44.0, -8.0)),
                _step(0.16, paw=(1.0, 16.0), reach=(1.0, 18.0), squash=(1.06, 20.0), head_y=-0.5),
                _step(0.35),
                _step(0.45, paw=0.0, reach=0.0, squash=1.0, head_y=0.0, tail_amp=0.35, tail_hz=0.45),
                _step(0.6, gx=0.0, gy=0.0, _slowblink=True),
            ]
        else:
            tilt = random.choice((-1.0, 1.0))
            steps = [
                _step(0.4, _look="hold", gx=gx, gy=gy, head_r=7.0 * tilt, _ear=True, eye=1.0, tail_up=1.0),
                _step(0.9, _slowblink=True),
                _step(0.8, head_r=0.0, gx=0.0, gy=0.0, tail_up=0.0),
            ]
        self._act = "react"
        self._g.update(self._rest())
        self._play(steps, lambda: self._next_behaviour(False))


    # ------------------------------------------------------------------ the props: a ball of yarn and a saucer of milk
    def _props_clear(self):
        self._ball = None
        self._bowl = None
        self._chase = 0.0
        self._drink = False
        self._until = None

    def _props_off(self):
        self._chase = 0.0
        self._drink = False
        self._until = None
        self._ball_fade()
        self._bowl_fade()

    def _ball_fade(self):
        if self._ball:
            self._ball["fade"] = True

    def _bowl_fade(self):
        if self._bowl:
            self._bowl["fade"] = True

    def _room(self):
        """How far ahead of the cat (design units) the pill goes on."""
        _h, k, _ox = self._metrics()
        w = self.width() if self.width() > 40 else 160
        cx = self._cx()
        return min((w - cx if self._side > 0 else cx) / k - 10.0, 140.0)

    def _ball_in(self, x, stop):
        vx = -math.sqrt(2.0 * 40.0 * max(x - stop, 1.0))
        self._ball = dict(x=x, y=BALL_R + 3.0, vx=vx, vy=30.0, ang=0.0, a=0.0, fade=False)

    def _kick(self, vx, vy):
        b = self._ball
        fs = self._fsign()
        if not b or b["fade"]:
            return
        ahead = (b["x"] - self._v["ex"]) * fs
        if 4.0 < ahead < 38.0:
            b["vx"], b["vy"] = fs * vx, vy

    def _prop_gaze(self):
        v = self._v
        fs = self._fsign()
        t = self._ball or self._bowl
        if not t:
            return 0.0, 0.0
        dx = (t["x"] - v["ex"]) * fs
        return _clamp(dx / 40.0, -1.0, 1.0), (0.45 if self._ball else 0.7)

    def _ball_still(self):
        b = self._ball
        return b is None or (abs(b["vx"]) < 3.0 and abs(b["vy"]) < 6.0 and b["y"] < BALL_R + 0.3)

    def _until_done(self):
        v = self._v
        if self._until == "ex":
            return abs(v["ex"] - self._g["ex"]) < 0.4 and abs(self._ex_v) < 1.0 and not self._hold_ex
        if not self._ball_still():
            return False
        if self._until == "still":
            return True
        d = self._ball["x"] - v["ex"]
        return abs(abs(d) - PLAY_GAP) < 3.0 and abs(self._ex_v) < 2.0 and v["face"] * d > 0.6 * abs(d)

    def _chase_ball(self):
        b = self._ball
        if not self._chase or not b or b["fade"] or self._st != "awake":
            return
        v, g = self._v, self._g
        d = b["x"] - v["ex"]
        way = 1.0 if d > 0.0 else -1.0
        goal = b["x"] - way * PLAY_GAP
        if (goal - v["ex"]) * way < 0.0:
            goal = v["ex"]
        g["ex"] = _clamp(goal, -22.0, max(self._room() - 12.0, 0.0))
        g["face"] = g["yaw"] = way
        self._boost["ex"] = self._chase

    def _props_step(self, dt):
        b = self._ball
        if b:
            b["a"] += ((0.0 if b["fade"] else 1.0) - b["a"]) * (1.0 - math.exp(-7.0 * dt))
            if b["fade"] and b["a"] < 0.03:
                self._ball = None
            else:
                b["vy"] -= 300.0 * dt
                b["x"] += b["vx"] * dt
                b["y"] += b["vy"] * dt
                if b["y"] <= BALL_R:
                    b["y"] = BALL_R
                    if b["vy"] < -30.0:
                        b["vy"] *= -0.5
                    else:
                        b["vy"] = 0.0
                    if b["vy"] == 0.0:
                        b["vx"] -= math.copysign(min(abs(b["vx"]), 40.0 * dt), b["vx"])
                lo, hi = -22.0, self._room() - BALL_R
                if b["x"] > hi:
                    b["x"], b["vx"] = hi, -abs(b["vx"]) * 0.6
                elif b["x"] < lo:
                    b["x"], b["vx"] = lo, abs(b["vx"]) * 0.6
                b["ang"] += math.degrees(b["vx"] * dt / BALL_R)
        w = self._bowl
        if w:
            w["a"] += ((0.0 if w["fade"] else 1.0) - w["a"]) * (1.0 - math.exp(-9.0 * dt))
            if w["fade"] and w["a"] < 0.03:
                self._bowl = None
                return
            if w["y"] > 0.0 or w["vy"] > 0.0:
                w["vy"] -= 320.0 * dt
                w["y"] += w["vy"] * dt
                if w["y"] <= 0.0:
                    w["y"] = 0.0
                    if w["vy"] < -40.0:
                        w["vy"] *= -0.28
                        w["rip"] = 1.0
                    else:
                        w["vy"] = 0.0
            if self._drink:
                w["level"] = max(0.25, w["level"] - 0.07 * dt)
                w["rip"] = max(w["rip"], 0.45 + 0.4 * max(0.0, math.sin(self._lap)))
            w["rip"] *= math.exp(-1.6 * dt)

    # ------------------------------------------------------------------ reactions to what happens in the app
    def notify(self, kind: str, n: int = 1):
        """The app tells the cat what just happened: new_mail (n = how many), inbox_zero, deleted, flagged,
        read, snoozed, moved, selected, sync. Cheap to call; the cat decides if and how it reacts."""
        now = time.monotonic()
        if now < self._cool.get(kind, 0.0) or not self._can_run():
            return
        self._cool[kind] = now + _NOTIFY_COOLDOWN.get(kind, 3.0)
        if self._st is None:                                    # away: only big news wakes it up
            if kind in ("new_mail", "inbox_zero") and now >= self._app_cameo_at and self._enabled():
                self._app_cameo_at = now + APP_CAMEO_GAP
                self._begin()
                self._go("cameo", getattr(self, "_c_" + kind)(n), self._vanish)
            return
        if self._st in ("sleep", "doze"):
            if kind == "new_mail" and self._ear_u is None:
                self._ear_u = 0.0
            return
        make = getattr(self, "_n_" + kind, None)
        if self._st != "awake" or make is None or (kind in _MINOR and self._act == "react"):
            return
        steps = make(n)
        if not steps:
            return
        self._act = "react"
        self._g.update(self._rest())
        self._play(steps, lambda: self._next_behaviour(False))

    def _n_new_mail(self, n):
        s = random.choice((-1.0, 1.0))
        steps = [_step(0.12, _look="hold", gx=(0.3, 30.0), gy=(1.0, 30.0), eye=1.0, head_y=(-1.2, 20.0),
                       squash=1.04, tail_amp=0.1, tail_up=1.0, _ear=True, _ear_l=True),
                 _step(random.uniform(0.9, 1.4))]
        if n >= 3:
            steps += [_step(0.2, lift=(8.0, 16.0), squash=(1.1, 16.0), tail_amp=1.0, tail_hz=2.4),
                      _step(0.25, lift=(0.0, 14.0), squash=(0.85, 16.0)),
                      _step(0.2, lift=(8.0, 16.0), squash=(1.1, 16.0)),
                      _step(0.25, lift=(0.0, 14.0), squash=(0.85, 16.0))]
        elif random.random() < 0.5:
            steps += [_step(0.4, head_r=12.0 * s, gx=0.1, gy=0.7, head_y=0.0, squash=1.0), _step(0.9)]
        steps += [_step(0.5, squash=1.0, head_y=0.0, head_r=0.0, tail_amp=0.35, tail_hz=0.45, gx=0.0, gy=0.0),
                  _step(0.8, _slowblink=True)]
        return steps

    def _n_inbox_zero(self, _n):
        steps = [_step(0.15, _look="hold", gx=0.0, gy=-0.3, eye=1.0, tail_amp=1.0, tail_hz=2.2, tail_up=1.0,
                       _ear=True)]
        for _ in range(2):
            steps += [_step(0.2, lift=(9.0, 16.0), squash=(1.1, 16.0)),
                      _step(0.25, lift=(0.0, 14.0), squash=(0.84, 16.0))]
        steps += [_step(0.4, squash=1.0, tail_amp=0.6, tail_hz=0.8),
                  _step(0.6, eye=0.35, head_y=1.0, head_r=-2.0, breath_amp=1.3, breath_hz=0.6, knead=(1.0, 3.0)),
                  _step(random.uniform(2.0, 3.0)),
                  _step(0.9, knead=0.0, eye=1.0, head_y=0.0, head_r=0.0, breath_amp=1.0, breath_hz=0.28,
                        tail_amp=0.35, tail_hz=0.45, _slowblink=True)]
        return steps

    def _n_deleted(self, _n):
        return [_step(0.12, _look="hold", ear=(-12.0, 22.0), ear_l=(-12.0, 22.0), eye=(0.3, 22.0),
                      head_y=(1.5, 20.0), squash=(0.94, 20.0)),
                _step(0.4),
                _step(0.3, ear=0.0, ear_l=0.0, eye=1.0, head_y=0.0, squash=1.0),
                _step(0.3, head_r=(-7.0, 16.0)), _step(0.25, head_r=(7.0, 16.0)), _step(0.4, head_r=0.0)]

    def _n_flagged(self, _n):
        s = random.choice((-1.0, 1.0))
        return [_step(0.3, _look="hold", gx=0.2, gy=0.8, head_r=6.0 * s, _ear=True, eye=1.0, tail_up=1.0),
                _step(0.8, _slowblink=True),
                _step(0.5, head_r=0.0, gx=0.0, gy=0.0, tail_up=0.0)]

    def _n_read(self, _n):
        return [_step(0.5, _look="hold", gx=0.0, gy=0.5, eye=0.4, head_y=1.0, head_r=-2.0, breath_amp=1.3,
                      breath_hz=0.6, knead=(1.0, 3.0)),
                _step(random.uniform(1.8, 2.6)),
                _step(0.8, knead=0.0, eye=1.0, head_y=0.0, head_r=0.0, breath_amp=1.0, breath_hz=0.28, gy=0.0)]

    def _n_snoozed(self, _n):
        return self._b_yawn()

    def _n_moved(self, _n):
        return [_step(0.15, _look="hold", gx=0.3, gy=1.0, _ear=True),
                _step(0.9, tail_amp=1.0, tail_hz=2.4),
                _step(0.4, tail_amp=0.35, tail_hz=0.45, gx=0.0, gy=0.0)]

    def _n_selected(self, _n):
        if random.random() > 0.4:
            return None
        return [_step(0.2, _look="hold", gx=0.2, gy=(0.9, 14.0)), _step(0.6), _step(0.3, gx=0.0, gy=0.0)]

    def _n_sync(self, _n):
        return [_step(0.15, _look="hold", _ear=True, gx=0.7, gy=-0.2), _step(0.7), _step(0.3, gx=0.0, gy=0.0)]

    # the same big news when the cat is away: it comes up just for that (a cameo, it does not stay)
    def _c_new_mail(self, _n):
        pk = self._peek
        if random.random() < 0.5:
            return [_step(0.2, _look="hold", gx=0.3, gy=0.6),
                    _step(0.9, slide=(pk(EARS), 3.0)),
                    _step(0.3, _ear=True),
                    _step(0.7, slide=(pk(EYES), 3.0), gx=0.3, gy=1.0),
                    _step(1.8),
                    _step(0.5, gx=0.0, gy=0.2, _slowblink=True),
                    _step(1.0, slide=(1.0, 3.5))]
        return [_step(0.2, _look="hold", gx=0.3, gy=0.9),
                _step(0.3, slide=(pk(HEAD), 12.0), _ear=True, _ear_l=True),
                _step(1.8),
                _step(0.35, slide=(1.0, 10.0)),
                _step(0.2)]

    def _c_inbox_zero(self, _n):
        steps = [_step(0.0, _snap=dict(slide=0.0, ex=-50.0, stand=1.0, yaw=1.0, face=1.0)),
                 _step(0.2, _look="hold", gx=0.0, gy=0.0, tail_up=1.0),
                 _step(0.24, ex=(-22.0, 9.0), lift=(10.0, 16.0), squash=(1.1, 14.0), lean=(-8.0, 10.0)),
                 _step(0.26, lift=(0.0, 14.0), squash=(0.84, 16.0), lean=(0.0, 10.0)),
                 _step(0.24, ex=(-5.0, 9.0), lift=(9.0, 16.0), squash=(1.1, 14.0), lean=(-6.0, 10.0)),
                 _step(0.28, ex=(0.0, 10.0), lift=(0.0, 14.0), squash=(0.82, 16.0), lean=(0.0, 10.0)),
                 _step(0.5, squash=1.0, stand=(0.0, 3.0), yaw=0.0, _ear=True),
                 _step(0.3, paw=1.0, reach=1.0, reach_x=16.0, reach_y=-34.0, head_r=-3.0)]
        for _ in range(3):
            steps += [_step(0.22, reach_x=(21.0, 20.0)), _step(0.22, reach_x=(15.0, 20.0))]
        steps += [_step(0.4, paw=0.0, reach=0.0, head_r=0.0)]
        return steps + self._out_sneak()

    # ------------------------------------------------------------------ dozing, sleeping, waking up
    def _doze(self):
        d = random.uniform(0.8, 1.4)
        s = self._sleep_dir = random.choice((-1.0, 1.0))
        self._go("doze", [
            _step(d, _look="hold", eye=0.45, head_r=-4.0 * s, head_y=1.0, tail_amp=0.12, gx=0.0, gy=0.5),
            _step(0.7, eye=0.12, head_r=-11.0 * s, head_y=4.0),
            _step(0.6, eye=0.7, head_r=0.0, head_y=0.0),
            _step(1.5, eye=0.2, head_r=-9.0 * s, head_y=2.5),
        ], lambda: self._go("sleep"))

    def _dream(self, dt):
        if self._dream_fx > 0.0:
            self._dream_fx -= dt
            if self._dream_fx <= 0.0:
                self._g.update(tail_amp=0.05, tail_hz=0.2, jaw=0.0, breath_amp=1.6, breath_hz=0.2)
        self._dream_in -= dt
        if self._dream_in > 0.0:
            return
        self._dream_in = random.uniform(4.0, 10.0)
        r = random.random()
        if r < 0.5:
            self._ear_u = 0.0 if self._ear_u is None else self._ear_u
        elif r < 0.75:
            self._g.update(tail_amp=0.5, tail_hz=1.4)
            self._dream_fx = 1.0
        elif r < 0.9:
            self._g.update(jaw=0.22)
            self._dream_fx = 0.5
        else:
            self._g.update(breath_amp=2.1, breath_hz=0.55)
            self._dream_fx = 2.0

    def _wake(self):
        self._g.update(self._rest(), head_y=3.0)
        name = _pick(dict(stretch=3, startle=1.6, lazy=1.6))
        if name == "stretch":
            steps = [
                _step(0.7, _look="hold", eye=0.3, sleep=0.0, ear=0.0, head_y=3.0, tail_amp=0.2, tail_hz=0.5,
                      breath_amp=1.0, lean=(0.0, 3.5), lift=(0.0, 5.0), ex=(0.0, 5.0), squash=(1.0, 4.0)),
                _step(0.6, eye=1.0, head_r=0.0, head_y=0.0, sleep=0.0),
                _step(1.4, stretch=(1.0, 3.5), jaw=1.0, eye=0.05, head_r=-4.0, ear=-7.0, gy=-0.5, tail_up=1.0, tail_amp=0.35,
                      tail_hz=0.45),
                _step(0.6, stretch=(0.0, 3.0), jaw=0.0, eye=1.0, head_r=0.0, ear=0.0, gy=0.0, tail_up=0.0),
            ]
        elif name == "startle":
            steps = [
                _step(0.25, _look="hold", eye=(1.0, 22.0), sleep=(0.0, 9.0), head_y=0.0, head_r=0.0, lift=(7.0, 16.0),
                      squash=(1.08, 16.0), tail_amp=1.0, tail_hz=2.4, lean=(0.0, 8.0), ex=(0.0, 8.0),
                      _ear=True, _ear_l=True),
                _step(0.3, lift=(0.0, 14.0), squash=(0.88, 16.0)),
                _step(0.5, squash=1.0, gx=-0.8, gy=0.0, tail_amp=0.5, tail_hz=0.8),
                _step(0.6, gx=0.8),
                _step(0.9, gx=0.0, head_y=1.0, tail_amp=0.35, tail_hz=0.45, _slowblink=True),
                _step(0.4, head_y=0.0),
            ]
        else:
            steps = [
                _step(1.0, _look="hold", eye=0.25, sleep=0.0, ear=0.0, head_y=2.0, tail_amp=0.15, tail_hz=0.4,
                      breath_amp=1.0, breath_hz=0.28, lean=(0.0, 3.5), lift=(0.0, 5.0), ex=(0.0, 5.0),
                      squash=(1.0, 4.0)),
                _step(1.0, eye=0.6, head_y=1.0),
                _step(1.0, eye=0.05, jaw=0.5, head_r=-3.0, squash=1.07),
                _step(0.5, eye=1.0, jaw=0.0, head_r=0.0, head_y=0.0, squash=1.0, tail_amp=0.35, tail_hz=0.45),
            ]
        self._go("wake", steps, self._after_wake)

    def _after_wake(self):
        self._mood = random.choice([m for m in _MOODS if m != "sleepy"])
        self._rounds = random.randint(1, 3)
        self._active = 0.0
        self._stay = random.uniform(*STAY_ACTIVE)
        self._go("awake")

    # ------------------------------------------------------------------ what the eyes do
    def _aim(self, gx, gy):
        self._g.update(gx=gx, gy=gy, head_r=0.0)

    def _look(self, dt, idle):
        height, k, _ox = self._metrics()
        if self._glance > 0.0:
            self._glance -= dt
            self._aim(0.9, -0.1)
            return
        if idle is not None and idle < 5.0:
            c = self.mapFromGlobal(QCursor.pos())
            gx = _clamp(self._side * self._fsign() * (c.x() - self._cx()) / 70.0, -1.0, 1.0)
            gy = _clamp((c.y() - (height - 3 - 33 * k)) / 40.0, -1.0, 1.0)
            self._aim(gx, gy)
            return
        self._gaze_t -= dt
        if self._gaze_t <= 0.0:
            self._gaze_t = random.uniform(1.2, 3.2)
            self._aim(random.choice((-0.9, -0.4, 0.0, 0.5, 1.0)), random.uniform(-0.7, 0.6))

    # ------------------------------------------------------------------ the animation tick
    def _tick_frame(self):
        now = time.monotonic()
        dt = min(now - self._clock, 0.1)
        self._clock = now
        if not self._can_run():
            self._vanish()
            return
        idle = _idle_seconds()
        tick = _input_tick()
        if tick is not None and tick != self._tick:
            self._tick = tick
            self._on_input()
        self._t += dt
        self._phase += dt
        if self._st in ("intro", "awake", "wake") and idle is not None and idle < 8.0:
            self._active += dt
        if self._look_mode == "auto" and self._st not in ("sleep", "doze"):
            self._look(dt, idle)
        elif self._look_mode == "fly":
            self._aim(*self._fly())
        elif self._look_mode == "prop":
            self._aim(*self._prop_gaze())
        if self._st in ("awake", "cameo"):
            self._react(dt)
        self._props_step(dt)
        if self._steps:
            self._stt += dt
            if self._until and self._stt > 0.3 and self._until_done():
                self._stt = self._sdur
            if self._stt >= self._sdur:
                self._next_step()
        if self._st is None:
            return
        if self._st == "sleep":
            self._dream(dt)

        v, g = self._v, self._g
        for name, (_start, rate) in _PARAMS.items():
            if (name == "slide" and self._falling) or name in ("ex", "face"):
                continue
            v[name] += (g[name] - v[name]) * (1.0 - math.exp(-self._boost.get(name, rate) * dt))
        self._chase_ball()
        self._auto_face()
        self._move_ex(dt)
        self._move_face(dt)
        self._move_rear(dt)
        if self._falling:
            self._fall(dt)

        pose = self._pose
        awake = 1.0 - v["sleep"]
        dex = v["ex"] - self._prev_ex
        dface = v["face"] - self._prev_face
        self._prev_ex, self._prev_face = v["ex"], v["face"]
        rolling = max(v["roll"], v["curl"])                     # a ball rolls, it does not walk
        stepping = (abs(dex) / max(dt, 1e-3) > 3.0) or (abs(dface) / max(dt, 1e-3) > 0.3)
        moving = 1.0 if (stepping and rolling < 0.5 and v["lie"] < 0.5) else 0.0
        self._walk += (moving - self._walk) * (1.0 - math.exp(-8.0 * dt))
        # a foot that is on the ground slides back as fast as the body goes. One cycle of four steps covers
        # 2 * stride / stance units; the stride is short while the cat sets off or brakes (quick little steps) and
        # longer at full pace. When the body turns on the spot the feet shuffle round.
        self._speed += (abs(dex) / max(dt, 1e-3) - self._speed) * (1.0 - math.exp(-6.0 * dt))
        sp = self._speed
        goal_stride = 4.8 * _clamp(0.5 + 0.5 * sp / 16.0, 0.5, 1.0) if sp <= 16.0 else 4.8 + 1.2 * _clamp((sp - 16.0) / 20.0, 0.0, 1.0)
        self._stride += (goal_stride - self._stride) * (1.0 - math.exp(-8.0 * dt))
        stance = 0.6 - 0.12 * _clamp((self._stride - 4.8) / 1.2, 0.0, 1.0)
        ph_move = abs(dex) * stance / (2.0 * self._stride)
        ph_turn = abs(dface) * 1.18
        share = ph_turn / (ph_move + ph_turn) if ph_turn > 1e-6 else 0.0
        self._turn += ((-math.copysign(share, dface) if share > 0.0 else 0.0) - self._turn) * (1.0 - math.exp(-10.0 * dt))
        self._walk_ph += 2.0 * math.pi * (ph_move + ph_turn) * (1.0 - rolling)
        pose.walk, pose.walk_ph, pose.walk_stride = self._walk, self._walk_ph, self._stride
        pose.face = v["face"]
        pose.face_rear = self._rear
        pose.turn = self._turn * self._walk
        pose.stand, pose.lie, pose.stretch = v["stand"], v["lie"], v["stretch"]
        fs = self._fsign()
        pose.yaw = _clamp(v["yaw"] + v["gx"] * 0.75 * fs, -1.0, 1.0)
        # the tail swings with the gait: while it walks its phase is locked to the steps (one swing per stride, the
        # hips swing the other way), at rest it waves by itself
        gait_ph = (ph_move + ph_turn) * 2.0 * math.pi * (1.0 - rolling)
        lock = _clamp(self._walk * 1.3, 0.0, 1.0)
        self._tail_ph += dt * 2.0 * math.pi * min(v["tail_hz"], 0.75) * (1.0 - lock) + gait_ph * lock
        self._tail_step(dt, dface)
        goal = _clamp(self._acc_s * 0.035, -3.0, 3.0) * (1.0 - v["curl"]) * (1.0 - v["lie"])
        self._pitch += (goal - self._pitch) * (1.0 - math.exp(-7.0 * dt))
        pose.tail_bend, pose.tail_side = self._tb, self._ts
        pose.breath = math.sin(self._phase * 2.0 * math.pi * v["breath_hz"]) * v["breath_amp"]
        pose.head_r = v["head_r"] + awake * 0.7 * math.sin(self._phase * 0.9)
        self._lap_amt += ((1.0 if self._drink else 0.0) - self._lap_amt) * (1.0 - math.exp(-9.0 * dt))
        self._lap += dt * 2.0 * math.pi * (3.1 + 0.5 * math.sin(self._phase * 0.7)) * self._lap_amt
        lap = self._lap_amt
        pose.head_y = v["head_y"] + lap * 1.3 * max(0.0, math.sin(self._lap - 0.4))
        pose.gx, pose.gy = v["gx"] * fs, v["gy"]
        pose.jaw = v["jaw"] + 0.33 * v["buzz"] * (0.5 + 0.5 * math.sin(self._phase * 2.0 * math.pi * 7.0))
        lick_wave = 0.575 + 0.425 * math.sin(self._phase * 14.0)
        lap_wave = 0.5 + 0.5 * math.sin(self._lap + 0.6)
        pose.tongue = v["lick"] * (lick_wave * (1.0 - lap) + lap_wave * lap)
        pose.paw, pose.wipe, pose.sleep = v["paw"], v["wipe"], v["sleep"]
        pose.squash = v["squash"]
        roll = v["roll"]
        pose.roll = roll
        pose.lean = v["lean"] + roll * 3.6 * v["ex"] + self._pitch
        pose.knead = v["knead"] * math.sin(self._phase * 2.0 * math.pi * 1.1)
        pose.reach, pose.reach_x, pose.reach_y = v["reach"], v["reach_x"], v["reach_y"]
        pose.paw_l, pose.tail_up, pose.tail_low = v["paw_l"], v["tail_up"], v["tail_low"]
        pose.curl = v["curl"]
        self._lift = v["lift"]

        eye = v["eye"]
        if eye > 0.5:
            self._blink_in -= dt
            if self._blink_in <= 0.0 and self._blink_u is None:
                self._blink_u = 0.0
                self._blink_in = 0.22 if random.random() < 0.15 else random.uniform(2.2, 6.0)
        if self._blink_u is not None:
            self._blink_u += dt / 0.16
            if self._blink_u >= 1.0:
                self._blink_u = None
            else:
                eye *= 1.0 - 0.97 * math.sin(math.pi * self._blink_u)
        if self._slow_u is not None:
            self._slow_u += dt / 1.0
            if self._slow_u >= 1.0:
                self._slow_u = None
            else:
                eye *= 1.0 - math.sin(math.pi * self._slow_u)
        pose.eye = eye

        pose.ear, self._ear_u = v["ear"] + self._twitch(self._ear_u, dt), self._advance(self._ear_u, dt)
        pose.ear_l, self._ear_l_u = v["ear_l"] + self._twitch(self._ear_l_u, dt), self._advance(self._ear_l_u, dt)
        self.update()

    @staticmethod
    def _twitch(u, _dt):
        if u is None:
            return 0.0
        return math.sin(u * math.pi * 4.0) * (1.0 - u) * 14.0

    @staticmethod
    def _advance(u, dt):
        if u is None:
            return None
        u += dt / 0.45
        return None if u >= 1.0 else u

    def _move_ex(self, dt):
        """Sideways travel: it sets off gently, goes at a steady pace and brakes before the goal (no sudden jerks).
        A step that gives a speed (hops, rolling) moves faster."""
        v = self._v
        boost = self._boost.get("ex")
        if boost is None:
            vmax, acc = (22.0 if v["roll"] > 0.5 else 16.0), 34.0
        else:
            vmax, acc = boost * 12.0, boost * 60.0
        if self._hold_ex:
            self._ex_v += _clamp(-self._ex_v, -acc * dt, acc * dt)
            v["ex"] += self._ex_v * dt
            return
        d = self._g["ex"] - v["ex"]
        if abs(d) < 0.02 and abs(self._ex_v) < 0.3:
            v["ex"], self._ex_v = self._g["ex"], 0.0
            return
        wanted = math.copysign(min(vmax, math.sqrt(2.0 * acc * abs(d))), d)
        self._ex_v += _clamp(wanted - self._ex_v, -acc * dt, acc * dt)
        step = self._ex_v * dt
        if abs(step) >= abs(d):
            v["ex"], self._ex_v = self._g["ex"], 0.0
        else:
            v["ex"] += step

    def _move_face(self, dt):
        """Turning of the body: a critically damped spring - it starts slowly, turns, and settles without overshoot."""
        v, g = self._v, self._g
        k = self._boost.get("face", _PARAMS["face"][1])
        a = v["face"] - g["face"]
        b = self._face_v + k * a
        e = math.exp(-k * dt)
        v["face"] = g["face"] + (a + b * dt) * e
        self._face_v = (b - k * (a + b * dt)) * e
        if abs(a) < 1e-4 and abs(self._face_v) < 1e-3:
            v["face"], self._face_v = g["face"], 0.0

    def _auto_face(self):
        """A walking cat goes forward: if a script wants it to walk the other way, it turns round first (the head
        leads) and sets off only when the body has come round."""
        v, g = self._v, self._g
        d = g["ex"] - v["ex"]
        self._hold_ex = False
        if (abs(d) < 2.0 or self._st not in ("awake", "outro", "intro") or v["ex"] < -36.0 or v["roll"] > 0.3
                or v["curl"] > 0.3 or v["lie"] > 0.3 or v["lift"] > 1.0 or self._falling):
            return
        want = 1.0 if d > 0.0 else -1.0
        if g["face"] * want <= 0.0:
            g["face"], g["yaw"] = want, want
        if v["face"] * want < 0.45:
            self._hold_ex = True

    def _move_rear(self, dt):
        k = 2.1
        a = self._rear - self._v["face"]
        b = self._rear_v + k * a
        e = math.exp(-k * dt)
        self._rear = self._v["face"] + (a + b * dt) * e
        self._rear_v = (b - k * (a + b * dt)) * e
        if abs(a) < 1e-4 and abs(self._rear_v) < 1e-3:
            self._rear, self._rear_v = self._v["face"], 0.0

    def _tail_step(self, dt, dface):
        """The tail is a chain of springs: it waves by itself and, because it has weight, it also lags behind when
        the cat sets off, brakes, jumps or turns and swings through afterwards."""
        v = self._v
        accel = (self._ex_v - self._prev_exv) / max(dt, 1e-3)
        self._prev_exv = self._ex_v
        self._acc_s = _clamp(accel, -300.0, 300.0)
        accel = self._acc_s * (1.0 if v["face"] >= 0.0 else -1.0)
        spin = _clamp(dface / max(dt, 1e-3), -6.0, 6.0)
        amp, ph = min(v["tail_amp"], 0.55) * (1.0 + 0.8 * self._walk), self._tail_ph
        n = len(self._tb)
        self._flick_in -= dt
        if self._flick_in <= 0.0:
            self._flick_in = random.uniform(2.5, 7.0)
            if v["sleep"] < 0.3 and v["curl"] < 0.5:
                d = random.choice((-1.0, 1.0))
                self._tw[-1] += 5.0 * d
                self._tw[-2] += 2.5 * d
                self._tsv[-1] += 7.0 * d
        steps = max(1, int(dt / 0.008) + 1)
        h = dt / steps
        for _ in range(steps):
            for i in range(n):
                grow = (i + 1.0) / n
                bend_goal = amp * 0.17 * math.sin(ph - 0.9 * (i + 1)) * (0.15 + 0.85 * grow * grow)
                side_goal = amp * 2.2 * math.sin(ph - 0.9 * (i + 1) + 1.1) * grow
                self._tw[i] += (70.0 * (bend_goal - self._tb[i]) - 9.0 * self._tw[i] - 0.004 * accel * (1.0 + 0.3 * i)) * h
                self._tb[i] += self._tw[i] * h
                self._tsv[i] += (60.0 * (side_goal - self._ts[i]) - 8.0 * self._tsv[i] + 0.9 * spin * grow) * h
                self._ts[i] += self._tsv[i] * h
                self._tb[i] = _clamp(self._tb[i], -0.7, 0.7)
                self._ts[i] = _clamp(self._ts[i], -5.0, 5.0)

    def _fall(self, dt):
        """Gravity for the drop-in: it accelerates, lands with a squash and bounces once."""
        self._fall_v += 14.0 * dt
        self._v["slide"] += self._fall_v * dt
        if self._v["slide"] >= 0.0:
            self._v["slide"] = 0.0
            self._g["slide"] = 0.0
            self._v["squash"] = 0.78 if not self._bounced else 0.9
            self._v["head_y"] = 2.0
            if not self._bounced and self._fall_v > 2.0:
                self._bounced = True
                self._fall_v = -self._fall_v * 0.2
            else:
                self._falling = False

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _event):
        if self._st is None:
            return
        height, k, _ox = self._metrics()
        cx = self._cx()
        v = self._v
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        p.setClipPath(clip)
        accent = QColor(DARK["accent"])
        shift = v["slide"] * (DESIGN_HEIGHT + 6.0) * k
        ground = (3.0 - shift) if self._top else (height - 3.0 + shift)
        if v["sleep"] > 0.5:
            head_x = 12.0 + 9.0 * v["lie"] + 4.0 * v["curl"] + v["ex"]
            head_h = v["lift"] + 44.0 - 22.0 * v["lie"] - 26.0 * v["curl"] - v["head_y"]
            p.setOpacity(_clamp((v["sleep"] - 0.5) * 2.0, 0.0, 1.0))
            draw_zzz(p, accent, self._phase, cx + self._side * self._fsign() * head_x * k,
                     ground - head_h * k, 9.0, float(self._side * self._fsign()))
            p.setOpacity(1.0)
        p.save()
        p.translate(cx, ground)
        if self._side < 0:
            p.scale(-1.0, 1.0)
        if self._top:
            p.rotate(180.0)
        p.save()
        p.translate(v["ex"] * k, -self._lift * k)
        draw_cat(p, self._pose, k, accent)
        p.restore()
        if self._ball:
            b = self._ball
            draw_ball(p, k, b["x"], b["y"], b["ang"], b["a"])
        if self._bowl:
            w = self._bowl
            draw_bowl(p, k, w["x"], w["y"], w["level"], w["rip"], w["a"], self._phase, accent)
        p.restore()
        p.end()
