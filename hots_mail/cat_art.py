"""Drawing of the toolbar cat: a calico cat painted with QPainter, thin dark outline, all vector.

draw_cat() paints one frame from a Pose (plain numbers); cat.py animates those numbers. The cat stands on
y = 0 (y grows downwards); the caller scales the design (about 50 units tall) to the pill and may mirror it.

The cat is a small 3D puppet that is drawn flat (orthographic projection), so it can turn like a real cat:
  * Torso: one soft silhouette, not a chain of circles. A spine runs through four anchor points (haunch, middle,
    chest, neck); cross-sections along it have a back line, a belly line with a tucked waist and a deep chest, and
    a width. The silhouette is the union of the hulls of neighbouring cross-sections, so it stays right while the
    body turns. The spine can bend sideways: the front half and the rear half turn about the vertical axis by
    different amounts (face / face_rear), so the head leads a turn and the rump follows.
  * Legs: four legs of two or three bones. The feet are given, the joints come from inverse kinematics. The near
    legs are drawn as one shape with the body (no seam, no ring at the hip): the thigh is part of the rump, and
    when the cat sits the same hind leg is simply folded (thigh forward, shin back, long foot flat on the floor).
  * Walking: a real gait. A foot on the ground slides back exactly as fast as the body goes forward, then it
    is lifted and carried forward through the air; the four feet step in turn (lateral sequence). When the body
    turns, the planted feet slide sideways along the arc instead, so the feet step round and never skate.
  * Head: the face is computed on a small ellipsoid that really turns (yaw): eyes, nose, mouth, cheeks,
    whiskers and ears move over its surface and are foreshortened, from looking at you over three
    quarters to a pure profile.
  * Tail: a chain of segments driven by cat.py (follow-through), drawn as a tapered tube.
"""
import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QTransform

DESIGN_HEIGHT = 51.0
DESIGN_LEFT = -27.0      # leftmost / rightmost points of the sitting design (tail, nose)
DESIGN_RIGHT = 21.0

_OUT = QColor("#3a2e39")
_TAILFILL = QColor("#faeadc")      # between the cream of the back and the belly colour: the tail root blends into the rump
_CREAM = QColor("#fff2e6")
_SHADE = QColor("#f1d8c6")
_BELLY = QColor("#f5e0cf")           # the underside of the body and the legs
_FAR = QColor("#e6cab6")             # the far legs are a little darker
_PINK = QColor("#f4a9b8")
_EAR = QColor("#f8c3cd")
_GINGER = QColor("#eaa879")
_MOUTH = QColor("#b8455f")
_TAG = QColor("#f6d27a")
_LINE = 1.4              # outline width in design units
TAIL_POINTS = 6          # points of the tail polyline; cat.py animates TAIL_POINTS - 1 bends


# ---------------------------------------------------------------------------------------- small helpers
def _lerp(a, b, t):
    return a + (b - a) * t


def _clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def _line_pen(strength: float, width: float = _LINE) -> QPen:
    """The outline pen. strength 1 = the full dark silhouette line, less = a thinner, lighter line for
    details inside the silhouette."""
    colour = QColor(_OUT)
    colour.setAlpha(int(105 + 150 * strength))
    return QPen(colour, width * (0.62 + 0.38 * strength), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def _tube(p, path, width, fill, strength=1.0):
    """A line with a thin dark outline: the outline is a wider stroke underneath the coloured one."""
    outline = _line_pen(strength, width + 2 * _LINE)
    outline.setWidthF(width + 2 * _LINE * (0.62 + 0.38 * strength))
    p.setBrush(Qt.NoBrush)
    p.setPen(outline)
    p.drawPath(path)
    p.setPen(QPen(fill, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(path)


def _blob(p, path, fill, outline=True, strength=1.0):
    p.setBrush(fill)
    p.setPen(_line_pen(strength) if outline else Qt.NoPen)
    p.drawPath(path)


def _oval(cx, cy, rx, ry):
    path = QPainterPath()
    path.addEllipse(QPointF(cx, cy), rx, ry)
    return path


def _poly(points):
    path = QPainterPath(QPointF(*points[0]))
    for x, y in points[1:]:
        path.lineTo(x, y)
    path.closeSubpath()
    return path


def _spline(points, closed=True):
    """A smooth curve through the points (Catmull-Rom turned into cubic Beziers)."""
    n = len(points)
    path = QPainterPath(QPointF(*points[0]))
    last = n if closed else n - 1
    for i in range(last):
        if closed:
            p0, p1, p2, p3 = points[(i - 1) % n], points[i], points[(i + 1) % n], points[(i + 2) % n]
        else:
            p0, p1, p2, p3 = points[max(i - 1, 0)], points[i], points[i + 1], points[min(i + 2, n - 1)]
        path.cubicTo(p1[0] + (p2[0] - p0[0]) / 6.0, p1[1] + (p2[1] - p0[1]) / 6.0,
                     p2[0] - (p3[0] - p1[0]) / 6.0, p2[1] - (p3[1] - p1[1]) / 6.0, p2[0], p2[1])
    if closed:
        path.closeSubpath()
    return path


def _rot(x, y, degrees):
    a = math.radians(degrees)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)


def _ik(root, foot, l1, l2, bend, max_stretch=1.6):
    """Two bones from root to foot: -> (knee, foot actually reached). bend = +1 / -1: which way the knee points."""
    dx, dy = foot[0] - root[0], foot[1] - root[1]
    d = math.hypot(dx, dy)
    reach = l1 + l2 - 0.05
    if d > reach:                                    # rubber-hose legs: a cartoon cat's arm may stretch a little
        s = min(max_stretch, d / reach)
        l1, l2 = l1 * s, l2 * s
        reach = l1 + l2 - 0.05
        if d > reach:
            dx, dy, d = dx * reach / d, dy * reach / d, reach
            foot = (root[0] + dx, root[1] + dy)
    d = max(d, 0.5)
    a = (l1 * l1 - l2 * l2 + d * d) / (2.0 * d)
    h = math.sqrt(max(l1 * l1 - a * a, 0.0))
    ux, uy = dx / d, dy / d
    return (root[0] + ux * a - uy * h * bend, root[1] + uy * a + ux * h * bend), foot


def _combine(items):
    """items: [(weight, value)] with nested lists of numbers as values -> the weighted sum."""
    first = items[0][1]
    if isinstance(first, (int, float)):
        return sum(w * v for w, v in items)
    return [_combine([(w, v[i]) for w, v in items]) for i in range(len(first))]


# ---------------------------------------------------------------------------------------- the five poses
# 3D, in design units: x forward along the body, y down (the cat stands on y = 0), z towards the viewer.
# spheres: (x, y, radius) of haunch, middle, chest, neck.  A leg stands at z = +zf / -zf (near / far side).
_KEYS = {
    "sit": dict(
        head_scale=1.0,
        spheres=[(-8.0, -9.4, 9.6), (-3.0, -14.2, 8.3), (4.8, -15.2, 8.0), (4.2, -21.8, 5.5)],
        neck=(3.6, -24.0), head_off=(3.2, -8.2), head_roll=0.0,
        sh=(6.0, -15.5), hip=(-8.0, -9.5), zf=2.7, zh=5.4,
        f_n=(10.0, -2.3), f_f=(7.0, -2.3), h_n=(1.5, -1.6), h_f=(-1.0, -1.6),
        thigh=(-7.0, -8.0, 8.0, 9.0), hind_rx=5.2, legs=1.0, l_front=7.8, l_hind=8.0, yaw=0.0,
        tail=[(-14.0, -3.2, 0.0), (-13.0, -0.7, 3.5), (-5.0, 0.5, 6.5), (4.5, 0.5, 6.8), (11.5, -0.6, 6.2), (15.0, -3.0, 5.0)]),
    "stand": dict(
        head_scale=0.9,
        spheres=[(-14.5, -17.2, 7.4), (-4.5, -18.0, 7.3), (6.5, -17.6, 7.8), (11.8, -22.8, 5.2)],
        neck=(11.5, -23.2), head_off=(7.8, -5.0), head_roll=6.0,
        sh=(8.8, -14.5), hip=(-14.5, -14.5), zf=3.4, zh=3.8,
        f_n=(10.8, -2.3), f_f=(7.8, -2.3), h_n=(-15.5, -2.0), h_f=(-12.0, -2.0),
        thigh=(-14.5, -14.8, 6.2, 7.2), hind_rx=3.8, legs=1.0, l_front=6.7, l_hind=6.7, yaw=0.0,
        tail=[(-20.5, -19.8), (-26.0, -21.5), (-31.0, -25.5), (-33.5, -31.0), (-32.5, -36.0), (-29.0, -38.5)]),
    "lie": dict(
        head_scale=1.0,
        spheres=[(-11.0, -6.8, 6.6), (-3.0, -7.6, 6.6), (6.0, -7.6, 6.6), (9.5, -12.0, 4.8)],
        neck=(9.5, -12.5), head_off=(6.0, -1.8), head_roll=6.0,
        sh=(8.0, -6.5), hip=(-9.0, -6.5), zf=3.0, zh=4.0,
        f_n=(19.5, -2.3), f_f=(16.5, -2.3), h_n=(2.0, -1.6), h_f=(-0.5, -1.6),
        thigh=(-9.5, -6.0, 8.0, 6.0), hind_rx=5.2, legs=1.0, l_front=6.2, l_hind=6.0, yaw=0.0,
        tail=[(-18.5, -3.2, 0.0), (-19.5, -1.0, 3.0), (-12.0, 0.4, 6.0), (-2.0, 0.4, 6.8), (8.0, -0.2, 6.4), (13.5, -1.6, 5.4)]),
    "curl": dict(
        head_scale=1.0,
        spheres=[(-5.5, -9.5, 9.5), (-2.5, -17.0, 12.0), (5.5, -13.5, 10.5), (4.5, -19.5, 5.5)],
        neck=(5.0, -18.0), head_off=(4.0, 6.5), head_roll=16.0,
        sh=(7.0, -8.0), hip=(-6.0, -6.0), zf=3.0, zh=4.0,
        f_n=(14.0, -4.0), f_f=(11.0, -3.5), h_n=(4.0, -2.0), h_f=(2.0, -2.0),
        thigh=(-6.0, -8.0, 0.1, 0.1), hind_rx=4.0, legs=0.0, l_front=6.0, l_hind=6.0, yaw=0.3,
        tail=[(-14.0, -5.0, 0.0), (-9.0, 0.3, 3.0), (2.0, 0.8, 6.0), (13.0, 0.0, 7.0), (20.0, -4.5, 6.0), (21.5, -10.5, 5.0)]),
    "stretch": dict(
        head_scale=0.95,
        spheres=[(-15.0, -25.0, 7.4), (-6.0, -23.5, 7.2), (8.0, -13.5, 7.8), (13.5, -13.0, 4.6)],
        neck=(13.5, -14.0), head_off=(7.5, -3.5), head_roll=14.0,
        sh=(15.0, -9.5), hip=(-14.5, -20.5), zf=3.0, zh=3.6,
        f_n=(25.0, -2.3), f_f=(21.0, -2.3), h_n=(-19.5, -2.0), h_f=(-15.5, -2.0),
        thigh=(-15.0, -20.5, 6.5, 8.5), hind_rx=4.2, legs=1.0, l_front=6.8, l_hind=9.8, yaw=0.0,
        tail=[(-21.5, -22.0), (-26.5, -27.0), (-29.0, -34.0), (-27.0, -41.0), (-23.0, -44.0), (-19.0, -43.5)]),
}
for _k in _KEYS.values():
    _k["tail"] = [q if len(q) == 3 else (q[0], q[1], 0.0) for q in _k["tail"]]
_TAIL_LOW = [(0.0, 0.0), (-4.4, 1.6), (-8.8, 4.4), (-12.2, 8.6), (-14.2, 12.8), (-17.4, 15.6)]   # hanging behind in a relaxed J, the tip curling outwards (away from the body)
_TAIL_UP = [(0.0, 0.0), (-4.0, -4.0), (-7.5, -9.5), (-9.5, -15.5), (-8.5, -21.0), (-4.5, -24.0)]    # a relaxed hook, not a pole   # relative to the root


# anatomy that goes with each pose: tuck = how much the waist is drawn up, meta = the long bone of the hind foot,
# foot_th = its lean from the vertical (90 = lying flat), hip_w / knee_w = thickness of the thigh at the hip / knee
_EXTRA = {
    "sit": dict(arch=0.12, tuck=0.04, meta=9.5, foot_th=88.0, hip_w=12.5, knee_w=6.6),
    "stand": dict(arch=0.03, tuck=0.17, meta=5.4, foot_th=20.0, hip_w=9.2, knee_w=5.2),
    "lie": dict(arch=0.06, tuck=0.06, meta=8.8, foot_th=88.0, hip_w=10.0, knee_w=6.0),
    "curl": dict(arch=0.0, tuck=0.0, meta=6.0, foot_th=80.0, hip_w=8.0, knee_w=5.0),
    "stretch": dict(arch=-0.02, tuck=0.2, meta=5.4, foot_th=20.0, hip_w=8.6, knee_w=5.0),
}
for _k, _v in _EXTRA.items():
    _KEYS[_k].update(_v)


class Pose:
    """All the numbers that describe one frame of the cat."""
    __slots__ = ("breath", "head_r", "head_y", "eye", "gx", "gy", "jaw", "tongue", "paw", "wipe",
                 "ear", "sleep", "squash", "lean", "ear_l", "knead", "reach", "reach_x", "reach_y", "paw_l",
                 "tail_up", "curl", "stand", "lie", "stretch", "walk", "walk_ph", "yaw", "tail_bend", "tail_side",
                 "face", "face_rear", "turn", "walk_stride", "roll", "tail_low")

    def __init__(self):
        self.breath = 0.0   # -1..1, chest rising and falling
        self.head_r = 0.0   # head tilt in degrees, positive = nose down (clockwise)
        self.head_y = 0.0   # head drop in design units, positive = down
        self.eye = 1.0      # 0 shut .. 1 wide open
        self.gx = 0.0       # where the eyes look, -1 (back) .. 1 (forward)
        self.gy = 0.0       # -1 (up) .. 1 (down); also nods the head
        self.jaw = 0.0      # 0..1 mouth opening (yawn)
        self.tongue = 0.0   # 0..1 tongue out of a closed mouth (licking)
        self.paw = 0.0      # 0 = paw on the ground .. 1 = raised to the face
        self.wipe = 0.0     # raised paw: 0 = at the mouth .. 1 = over the ear
        self.ear = 0.0      # extra angle of the far ear in degrees (twitching, drooping)
        self.sleep = 0.0    # 0..1 how deeply asleep
        self.squash = 1.0   # <1 crouched (wider), >1 stretched (taller); around the feet
        self.lean = 0.0     # whole body tilt in degrees around the feet (or the middle of a ball)
        self.ear_l = 0.0    # extra angle of the near ear, negative = droops
        self.knead = 0.0    # -1..1 front paws pushing up and down alternately ("making biscuits")
        self.reach = 0.0    # 0..1 raised paw goes to (reach_x, reach_y) instead of the face
        self.reach_x = 14.0
        self.reach_y = -30.0
        self.paw_l = 0.0    # 0..1 the other front paw is raised too
        self.tail_up = 0.0  # 0..1 the tail stands up (happy)
        self.curl = 0.0     # 0..1 curled up into a ball
        self.stand = 0.0    # 0..1 standing on four legs (also what walking does)
        self.lie = 0.0      # 0..1 lying down, paws forward
        self.stretch = 0.0  # 0..1 the bow: front low, behind high
        self.walk = 0.0     # 0..1 how much the legs walk
        self.walk_ph = 0.0  # phase of the walk cycle in radians (one cycle = 2 pi = four steps)
        self.yaw = 0.0      # which way the head faces: 0 = at you, 1 = right (profile), -1 = left
        self.tail_bend = [0.0] * (TAIL_POINTS - 1)   # radians the tail bends at each joint, in the picture plane
        self.tail_side = [0.0] * (TAIL_POINTS - 1)   # sideways (towards / away from the viewer) offset of each point
        self.walk_stride = 4.8  # half the length of a step, in design units (smaller when the cat goes slowly)
        self.face = 1.0     # which way the front of the body faces: 1 = right (profile), 0 = at you, -1 = left
        self.face_rear = 1.0  # the same for the rear half of the body (it follows the front when the cat turns)
        self.tail_low = 0.0  # 0..1 the tail is carried low and relaxed, trailing behind (walking, drinking, stalking)
        self.roll = 0.0     # 0..1 rolling along as a ball (a little smaller, lifted so it does not dig into the floor)
        self.turn = 0.0     # -1..1 share of the stepping that is turning on the spot (sign = direction of the turn)

def _raise_pose(key, dy):
    """Lifts a whole pose (everything but the feet) by dy design units: longer legs."""
    key["spheres"] = [(x, y + dy, r) for x, y, r in key["spheres"]]
    for name in ("neck", "sh", "hip"):
        key[name] = (key[name][0], key[name][1] + dy)
    key["tail"] = [(x, y + dy, z) for x, y, z in key["tail"]]
    t = key["thigh"]
    key["thigh"] = (t[0], t[1] + dy, t[2], t[3])


_raise_pose(_KEYS["stand"], -2.5)
_KEYS["stand"]["l_front"] = 7.6
# ---------------------------------------------------------------------------------------- the head
_AX, _AY, _AZ = 12.6, 10.3, 10.5          # semi-axes of the skull ellipsoid


def _skull_z(x, y):
    t = 1.0 - (x / _AX) ** 2 - (y / _AY) ** 2
    return _AZ * math.sqrt(t) if t > 0.0 else 0.0


def _head_outline(sx):
    path = QPainterPath(QPointF(-12.6 * sx, 0.3))
    path.cubicTo(-12.6 * sx, -7.7, -7.0 * sx, -10.3, 0.0, -10.3)
    path.cubicTo(7.0 * sx, -10.3, 12.6 * sx, -7.7, 12.6 * sx, 0.3)
    path.cubicTo(12.6 * sx, 7.1, 6.8 * sx, 10.3, 0.0, 10.3)
    path.cubicTo(-6.8 * sx, 10.3, -12.6 * sx, 7.1, -12.6 * sx, 0.3)
    path.closeSubpath()
    return path


# ear: (outer triangle, inner triangle), each vertex (x, y, z) for the right ear (side = +1); z puts the base
# of the ear diagonally on the skull, so in profile the ear is a triangle and not a sliver
_EAR_OUTER = [(12.2, -1.7, -6.8), (11.4, -17.1, -3.0), (2.8, -9.3, 6.2)]
_EAR_INNER = [(10.4, -5.7, -5.4), (10.0, -13.7, -3.0), (5.2, -8.7, 4.4)]


def _draw_ear(p, side, twitch, fill, cph, sph, profile_shift):
    def proj(v):
        x, y, z = side * v[0], v[1], v[2]
        return x * cph + z * sph + profile_shift, y
    outer = [proj(v) for v in _EAR_OUTER]
    inner = [proj(v) for v in _EAR_INNER]
    cx, cy = proj((7.6, -7.7, 0.0))
    if twitch:
        def spin(pt):
            dx, dy = _rot(pt[0] - cx, pt[1] - cy, -twitch * side)
            return cx + dx, cy + dy
        outer = [spin(q) for q in outer]
        inner = [spin(q) for q in inner]
    _blob(p, _poly(outer), fill)
    show = _clamp(cph * 0.9 + 0.3, 0.0, 1.0)          # the pink inside is seen less and less from the side
    if show > 0.05:
        p.setPen(Qt.NoPen)
        colour = QColor(_EAR)
        colour.setAlphaF(show)
        p.setBrush(colour)
        p.drawPath(_poly(inner))


def _draw_head(p, pose, yaw, sleepy):
    """The head at the origin of the painter, looking to the right; yaw < 0 looks to the left."""
    phi = yaw * math.pi / 2.0                      # signed: the face turns to the right (+) or to the left (-)
    cph, sph = math.cos(phi), math.sin(phi)
    sgx = pose.gx

    def proj(x, y, z):
        return x * cph + z * sph, y

    def facing(x, y):
        """0..1 how much the skull surface at (x, y) looks at the viewer (relative to the front view)."""
        z = max(_skull_z(x, y), 0.5)
        nx, ny, nz = x / _AX ** 2, y / _AY ** 2, z / _AZ ** 2
        n = math.sqrt(nx * nx + ny * ny + nz * nz)
        return max(0.0, (-nx * sph + nz * cph) / n) / (nz / n)

    # ears (the far one first); in profile the far ear peeks out a little behind the near one
    shift_far = -3.4 * sph
    ears = {1: (pose.ear, _CREAM), -1: (pose.ear * 0.5 + pose.ear_l, _GINGER)}      # the right ear is cream, the left one ginger
    far = 1 if sph >= 0.0 else -1                                                  # the ear on the side we cannot see
    for side in (far, -far):
        _draw_ear(p, side, ears[side][0], ears[side][1], cph, sph, shift_far if side == far else 0.0)

    # skull and muzzle: both outlined first, then both filled, so that they make one silhouette
    sx = math.sqrt(cph * cph + (_AZ / _AX) ** 2 * sph * sph)
    skull = _head_outline(sx)
    mx, _my = proj(0.0, 3.8, 8.6)
    muzzle = _oval(mx, 3.8, math.sqrt((4.7 * cph) ** 2 + (5.4 * sph) ** 2), 3.7)
    outline = QColor(_OUT)
    pen = QPen(outline, _LINE * 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setBrush(Qt.NoBrush)
    p.setPen(pen)
    p.drawPath(skull)
    p.drawPath(muzzle)
    grad = QLinearGradient(0, -10.3, 0, 10.3)
    grad.setColorAt(0.0, _CREAM)
    grad.setColorAt(1.0, QColor("#f8e3d3"))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(grad))
    p.drawPath(skull)
    p.drawPath(muzzle)

    # the ginger patch (forehead and round the near eye), lifted onto the skull and turned with it
    patch = QPainterPath(QPointF(-13.0, -8.7))
    patch.cubicTo(-7.0, -12.7, 0.0, -11.7, 0.5, -7.2)
    patch.cubicTo(-2.5, -6.0, -5.0, -1.5, -8.5, 0.3)
    patch.cubicTo(-11.0, 1.3, -13.5, 0.0, -13.0, -8.7)
    pts = []
    for i in range(41):
        q = patch.pointAtPercent(i / 40.0)
        z = _skull_z(q.x(), q.y()) + 0.4
        pts.append(proj(q.x(), q.y(), z))
    patch2 = []
    for i in range(14):                              # a small spot by the right ear
        a_ = 2.0 * math.pi * i / 14.0
        qx, qy = 9.2 + 3.4 * math.cos(a_), -6.2 + 2.8 * math.sin(a_)
        patch2.append(proj(qx, qy, _skull_z(qx, qy) + 0.4))
    p.save()
    p.setClipPath(skull)
    p.setPen(Qt.NoPen)
    p.setBrush(_GINGER)
    p.drawPath(_poly(pts))
    p.drawPath(_poly(patch2))
    p.restore()

    # cheeks
    blush = QColor(_PINK)
    p.setPen(Qt.NoPen)
    for side in (-1, 1):
        f = facing(side * 8.6, 3.9)
        if f > 0.12:
            blush.setAlpha(int(125 * _clamp((f - 0.12) / 0.3, 0.0, 1.0)))
            p.setBrush(blush)
            bx, by = proj(side * 8.6, 3.9, 4.0)
            p.drawEllipse(QPointF(bx, by), 2.8 * (0.5 + 0.5 * f), 1.7)

    # whiskers
    for side in (-1, 1):
        f = facing(side * 8.0, 4.0)
        if f <= 0.12:
            continue
        colour = QColor(58, 46, 57, int(120 * _clamp((f - 0.12) / 0.3, 0.0, 1.0)))
        p.setPen(QPen(colour, 0.6, Qt.SolidLine, Qt.RoundCap))
        for sy, ex, ey in ((2.9, 16.4, 1.1), (4.1, 17.0, 3.7), (5.3, 16.2, 6.3)):
            ax, ay = proj(side * 6.8, sy, 7.5)
            bx, by = proj(side * ex, ey, 15.0)
            p.drawLine(QPointF(ax, ay), QPointF(bx, by))

    # eyes
    for side in (-1, 1):
        f = facing(side * 5.4, -0.7)
        if f <= 0.1:
            continue
        a = _clamp((f - 0.1) / 0.2, 0.0, 1.0)                  # the far eye narrows to nothing at the edge
        ex, ey = proj(side * 5.4, -0.7, 5.0)
        rx = 1.9 * (0.55 + 0.45 * f) * a
        ex, ey = ex + sgx * 0.7 * (1.0 - 0.6 * abs(yaw)), ey + pose.gy * 0.6
        if pose.eye < 0.16:
            half = 2.1 * (0.55 + 0.45 * f) * a
            shut = QPainterPath(QPointF(ex - half, -0.7))
            bulge = 1.7 if sleepy else -1.7
            shut.quadTo(ex, -0.7 + bulge, ex + half, -0.7)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(_OUT, 1.0, Qt.SolidLine, Qt.RoundCap))
            p.drawPath(shut)
        else:
            ry = 2.7 * pose.eye
            p.setPen(Qt.NoPen)
            p.setBrush(_OUT)
            p.drawEllipse(QPointF(ex, ey + (2.7 - ry) * 0.4), rx, ry)
            if pose.eye > 0.55:
                p.setBrush(QColor(255, 255, 255, 235))
                p.drawEllipse(QPointF(ex + 0.65 * rx / 1.9, ey - 0.9), 0.62 * a, 0.62)

    # nose: a triangle that points down in front view and forwards in profile
    nx, ny = proj(0.0, 3.4, 12.6)
    front_tri = [(-1.5, -0.7), (1.5, -0.7), (0.0, 1.0)]
    side_tri = [(-1.0, -1.1), (1.5, 0.2), (-1.0, 1.2)]
    turn_ = abs(sph)
    way = 1.0 if sph >= 0.0 else -1.0
    tri = [(nx + _lerp(a[0], b[0] * way, turn_), ny + _lerp(a[1], b[1], turn_)) for a, b in zip(front_tri, side_tri)]
    p.setPen(Qt.NoPen)
    p.setBrush(_PINK)
    p.drawPath(_poly(tri))

    # mouth: closed (a small "w", a smile line in profile), open, or with the tongue out
    jaw = pose.jaw
    m = [proj(-3.0, 5.1, 6.0), proj(-1.5, 6.8, 9.0), proj(0.0, 4.9, 11.2), proj(1.5, 6.8, 9.0), proj(3.0, 5.1, 6.0)]
    if jaw > 0.03:
        ox, oy = proj(0.0, 4.9, 10.0)
        w = (1.9 + 2.5 * jaw) * (0.5 + 0.5 * cph)
        mouth = _oval(ox, oy + 2.0 * jaw, w, 0.5 + 3.9 * jaw)
        _blob(p, mouth, _MOUTH)
        p.setPen(Qt.NoPen)
        p.setBrush(_PINK)
        p.drawEllipse(QPointF(ox, oy + 2.0 * jaw + 3.9 * jaw * 0.55), w * 0.6, 0.4 + 1.6 * jaw)
    else:
        path = QPainterPath(QPointF(*m[0]))
        path.quadTo(QPointF(*m[1]), QPointF(*m[2]))
        path.quadTo(QPointF(*m[3]), QPointF(*m[4]))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_OUT, 0.9, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)
        if pose.tongue > 0.02:
            t = pose.tongue
            tx, ty = proj(1.0, 6.5, 10.0)
            _blob(p, _oval(tx, ty + 0.8 * t, 1.5 * (0.5 + 0.5 * cph), 0.6 + 1.5 * t), _PINK)



# ---------------------------------------------------------------------------------------- tail, legs, body parts
def _tail_points(base, up, bend, side, low=0.0):
    """The tail as (x, y, z) points: the rest shape (or the raised hook), bent at each joint by the angles cat.py
    gives (so the tip lags behind the root and swings through), and pushed sideways for the third dimension."""
    pts = [list(q) for q in base]
    if up > 0.0:
        x0, y0 = base[0][0], base[0][1]
        pts = [[_lerp(q[0], x0 + o[0], up), _lerp(q[1], y0 + o[1], up), q[2] * (1.0 - up)] for q, o in zip(base, _TAIL_UP)]
    if low > 0.0:                                   # carried low: trailing behind the body, the tip curling up a little
        x0, y0 = pts[0][0], pts[0][1]
        pts = [[_lerp(q[0], x0 + o[0], low), _lerp(q[1], y0 + o[1], low), q[2] * (1.0 - low)] for q, o in zip(pts, _TAIL_LOW)]
    out = [(pts[0][0], pts[0][1], pts[0][2])]
    x, y, ang = pts[0][0], pts[0][1], 0.0
    for i in range(1, len(pts)):
        ang += bend[i - 1]
        dx, dy = _rot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1], math.degrees(ang))
        x, y = x + dx, y + dy
        out.append((x, y, pts[i][2] + side[i - 1]))
    return out


def _draw_tail_root(p, pts, fill):
    """Drawn over the body: the first part of the tail, without an outline, starting inside the body, so the tail grows
    out of the rump instead of being stuck on to it (the body's outline does not cut across it)."""
    ux, uy = pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]
    norm = math.hypot(ux, uy) or 1.0
    start = (pts[0][0] + ux / norm * 3.6, pts[0][1] + uy / norm * 3.6)
    path = _spline([start] + [tuple(q) for q in pts[:3]], closed=False)
    n = 10
    samples = [path.pointAtPercent(i / n) for i in range(n + 1)]
    p.setBrush(Qt.NoBrush)
    for i in range(n):
        w = _lerp(4.0, 3.4, i / n)
        c = QColor(fill)
        c.setAlpha(int(255 * min(1.0, i / 2.5)))            # fades in inside the body, so no pale end shows
        p.setPen(QPen(c, w, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(samples[i], samples[i + 1])


def _draw_tail(p, pts):
    path = _spline([(q[0], q[1]) for q in pts], closed=False)
    n = 26
    samples = [path.pointAtPercent(i / n) for i in range(n + 1)]
    widths = [_lerp(4.0, 2.5, (i / n) ** 0.8) for i in range(n + 1)]
    p.setBrush(Qt.NoBrush)
    for i in range(n):
        p.setPen(QPen(_OUT, widths[i] + 2 * _LINE * 0.8, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(samples[i], samples[i + 1])
    for i in range(n):
        p.setPen(QPen(_GINGER if i >= int(n * 0.78) else _CREAM, widths[i], Qt.SolidLine, Qt.RoundCap))
        p.drawLine(samples[i], samples[i + 1])


def _paw_path(x, y, rx, ry, angle):
    path = QPainterPath()
    path.addEllipse(QPointF(0.0, 0.0), rx, ry)
    t = QTransform()
    t.translate(x, y)
    t.rotate(angle)
    return t.map(path)


def _paw_outline(p, path, strength=1.0):
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(_line_pen(strength).color(), 2 * _LINE * (0.62 + 0.38 * strength), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(path)


def _paw_fill(p, path, fill):
    p.setPen(Qt.NoPen)
    p.setBrush(fill)
    p.drawPath(path)


def _limb_geo(pts, widths, n=18):
    """A limb: a smooth curve through the joints, thick at the top (thigh, shoulder), thin at the ankle."""
    path = _spline(pts, closed=False)
    samples = [path.pointAtPercent(i / n) for i in range(n + 1)]
    m = len(widths) - 1
    ws = []
    for i in range(n + 1):
        t = i / n * m
        k = min(int(t), m - 1)
        ws.append(_lerp(widths[k], widths[k + 1], t - k))
    return samples, ws


def _limb_outline(p, samples, ws, strength=1.0):
    edge = _line_pen(strength).color()
    extra = 2 * _LINE * (0.62 + 0.38 * strength)
    p.setBrush(Qt.NoBrush)
    for i in range(len(samples) - 1):
        p.setPen(QPen(edge, 0.5 * (ws[i] + ws[i + 1]) + extra, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(samples[i], samples[i + 1])


def _limb_fill(p, samples, ws, fill):
    p.setBrush(Qt.NoBrush)
    for i in range(len(samples) - 1):
        p.setPen(QPen(fill, 0.5 * (ws[i] + ws[i + 1]), Qt.SolidLine, Qt.RoundCap))
        p.drawLine(samples[i], samples[i + 1])


def _limb_edge(p, samples, ws, i0, i1, towards, alpha):
    """A soft inner contour along one side of a limb (the fold of the thigh, the back of the upper arm): the side
    that points most towards `towards`, fading in and out over the samples i0..i1."""
    a, b = samples[i0], samples[i1]
    tx, ty = b.x() - a.x(), b.y() - a.y()
    d = math.hypot(tx, ty) or 1.0
    nx, ny = -ty / d, tx / d
    if nx * towards[0] + ny * towards[1] < 0.0:
        nx, ny = -nx, -ny
    pts = []
    for i in range(i0, i1 + 1):
        c, e = samples[max(i - 1, 0)], samples[min(i + 1, len(samples) - 1)]
        sx, sy = e.x() - c.x(), e.y() - c.y()
        dd = math.hypot(sx, sy) or 1.0
        mx, my = -sy / dd, sx / dd
        if mx * nx + my * ny < 0.0:
            mx, my = -mx, -my
        pts.append((samples[i].x() + mx * 0.5 * ws[i], samples[i].y() + my * 0.5 * ws[i]))
    if len(pts) < 3:
        return
    grad = QLinearGradient(QPointF(*pts[0]), QPointF(*pts[-1]))
    for pos, a_ in ((0.0, 0.0), (0.3, alpha), (0.7, alpha), (1.0, 0.0)):
        colour = QColor(_OUT)
        colour.setAlpha(int(a_))
        grad.setColorAt(pos, colour)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QBrush(grad), _LINE * 0.85, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(_spline(pts, closed=False))


def _hull(points):
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower = []
    for q in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0.0:
            lower.pop()
        lower.append(q)
    upper = []
    for q in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0.0:
            upper.pop()
        upper.append(q)
    return lower[:-1] + upper[:-1]


def _cr(p0, p1, p2, p3, t):
    t2, t3 = t * t, t * t * t
    return 0.5 * (2.0 * p1 + (p2 - p0) * t + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2 + (3.0 * p1 - p0 - 3.0 * p2 + p3) * t3)


def _bump(x, centre, width):
    return math.exp(-((x - centre) / width) ** 2)


_SECTION = 10
_TH = [(math.cos(2.0 * math.pi * k / _SECTION), math.sin(2.0 * math.pi * k / _SECTION)) for k in range(_SECTION)]
_CAP = (0.55, 1.0, 1.28, 1.43)
_STEPS = 12                       # cross-sections between the first and the last anchor (anchors are every 4th one)


def _body_stations(spheres, tuck, arch, psi_r, psi_f, scap, sway):
    """Cross-sections of the torso from the rump to the neck -> (stations, anchors).
    station: (x on the screen, depth, centre y, half height above, half height below, half width, yaw, position 0..1)
    anchor: (x along the body, x on the screen, depth, yaw) at each of the four spheres."""
    xs, ys, rs = [s[0] for s in spheres], [s[1] for s in spheres], [s[2] for s in spheres]
    raw = []
    ax, ay = xs[0] - xs[1], ys[0] - ys[1]
    d = math.hypot(ax, ay) or 1.0
    ax, ay = ax / d, ay / d
    for a in reversed(_CAP):
        raw.append((xs[0] + ax * rs[0] * math.sin(a), ys[0] + ay * rs[0] * math.sin(a), rs[0] * math.cos(a), 0.0))
    for j in range(_STEPS + 1):
        u = 3.0 * j / _STEPS
        k = min(int(u), 2)
        t = u - k
        i0, i1, i2, i3 = max(k - 1, 0), k, k + 1, min(k + 2, 3)
        raw.append((_cr(xs[i0], xs[i1], xs[i2], xs[i3], t), _cr(ys[i0], ys[i1], ys[i2], ys[i3], t),
                    _cr(rs[i0], rs[i1], rs[i2], rs[i3], t), u / 3.0))
    bx, by = xs[3] - xs[2], ys[3] - ys[2]
    d = math.hypot(bx, by) or 1.0
    bx, by = bx / d, by / d
    for a in _CAP:
        raw.append((xs[3] + bx * rs[3] * math.sin(a), ys[3] + by * rs[3] * math.sin(a), rs[3] * math.cos(a), 1.0))
    psis = [_lerp(psi_r, psi_f, _smooth(0.0, 1.0, q[3])) for q in raw]
    xx, dd = [0.0], [0.0]
    for i in range(1, len(raw)):
        dx = raw[i][0] - raw[i - 1][0]
        pm = 0.5 * (psis[i] + psis[i - 1])
        xx.append(xx[-1] + dx * math.cos(pm))
        dd.append(dd[-1] + dx * math.sin(pm))
    mid = len(_CAP) + _STEPS // 2
    shift_x = raw[mid][0] * math.cos(psis[mid]) - xx[mid]
    shift_d = raw[mid][0] * math.sin(psis[mid]) - dd[mid]
    stations = []
    for i, (x, y, r, s) in enumerate(raw):
        fb = 1.0 - tuck * _bump(s, 0.40, 0.17) + 0.06 * _bump(s, 0.82, 0.14)
        ft = 1.0 + 0.035 * _bump(s, 0.08, 0.12) - 0.03 * _bump(s, 0.56, 0.14) + arch * _bump(s, 0.5, 0.3)
        rz = r * (0.9 - 0.1 * _smooth(0.0, 1.0, s))
        stations.append((xx[i] + shift_x - sway * math.sin(psis[i]), dd[i] + shift_d + sway * math.cos(psis[i]), y,
                         r * ft + 0.9 * scap * _bump(s, 0.72, 0.1), r * fb, rz, psis[i], s))
    anchors = []
    for k in range(4):
        i = len(_CAP) + k * _STEPS // 3
        anchors.append((xs[k], xx[i] + shift_x, dd[i] + shift_d, psis[i]))
    return stations, anchors


def _body_path(stations):
    path = QPainterPath()
    path.setFillRule(Qt.WindingFill)
    sections = []
    top, bottom = 1e9, -1e9
    for X, _D, yc, ry_t, ry_b, rz, psi, _s in stations:
        sn = math.sin(psi)
        pts = []
        for c, s in _TH:
            y = yc + (ry_t if s < 0.0 else ry_b) * s
            pts.append((X - rz * c * sn, y))
            top, bottom = min(top, y), max(bottom, y)
        sections.append(pts)
    for a, b in zip(sections, sections[1:]):
        hull = _hull(a + b)
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in hull]))
        path.closeSubpath()
    return path, top, bottom

def _smooth(a, b, x):
    t = _clamp((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _keys(x, keys):
    """Smooth interpolation through (x, value) keys."""
    if x <= keys[0][0]:
        return keys[0][1]
    for (x0, v0), (x1, v1) in zip(keys, keys[1:]):
        if x <= x1:
            return _lerp(v0, v1, _smooth(x0, x1, x))
    return keys[-1][1]


def _foot_cycle(u, stride, lift, stance=0.6):
    """One foot over one walking cycle (u in 0..1) -> (ahead, up, swing, stance_progress).
    ahead: how far ahead of its rest place the foot is; up: how high it is lifted.
    On the ground (stance) the foot slides back at a constant speed - exactly the speed of the body, so it does not
    slip - and at the end the heel comes up (toe-off). Then the foot is lifted, thrown forward quickly and put down
    softly (swing). swing / stance_progress: 0..1 progress in that phase, -1 when the foot is in the other one."""
    u %= 1.0
    if u < stance:
        s = u / stance
        heel = max(0.0, (s - 0.8) / 0.2)
        return stride - 2.0 * stride * s, lift * 0.25 * heel * heel, -1.0, s
    s = (u - stance) / (1.0 - stance)
    e = s * s * s * (s * (6.0 * s - 15.0) + 10.0)              # smootherstep: starts and ends gently
    arc = math.sin(math.pi * min(1.0, s * 1.1)) ** 0.8           # lifts quickly, comes down a little later
    return -stride + 2.0 * stride * e, lift * arc, s, -1.0


def _front_paw_angle(sw, st):
    """Degrees, toes down. The paw hangs from the wrist while the leg is carried forward and snaps out just before it
    lands (the little flick of a cat's paw)."""
    if sw < 0.0:
        return 22.0 * max(0.0, (st - 0.8) / 0.2)
    return 72.0 * _smooth(0.0, 0.22, sw) * (1.0 - _smooth(0.55, 0.95, sw))


def _hind_foot_angle(sw, st):
    """Degrees the long bone of the hind foot leans forward from the vertical. At toe-off the foot trails behind the
    hock (the hock folds the foot up towards the buttock), then it swings forward and is put down."""
    if sw < 0.0:
        return 20.0 - 18.0 * max(0.0, (st - 0.75) / 0.25)
    return _keys(sw, [(0.0, 2.0), (0.18, -26.0), (0.5, -8.0), (0.78, 44.0), (1.0, 20.0)])



_FEMUR, _TIBIA = 6.2, 6.8     # hind leg: thigh, shin (the long bone of the foot depends on the pose)
_PATCHES = (                  # position along the spine, side (+1 = right flank), height, half width, half height, seed
    (0.50, 1.0, -1.6, 6.6, 4.2, 0.3),
    (0.12, -1.0, -3.6, 5.8, 5.0, 1.7),
    (0.14, 1.0, 0.5, 3.4, 2.8, 4.1),
)


# ---------------------------------------------------------------------------------------- the cat
def draw_cat(p: QPainter, pose: Pose, scale: float, accent: QColor):
    """Paints the cat at the painter's origin (on the ground, in the middle), `scale` px per design unit."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(scale, scale)
    curl = _clamp(pose.curl, 0.0, 1.0)
    if pose.lean:                                    # a curled-up cat turns round the middle of its ball
        p.translate(-1.0 * curl, -14.5 * curl)
        p.rotate(pose.lean)
        p.translate(1.0 * curl, 14.5 * curl)
    if pose.squash != 1.0:
        p.scale(1.0 + (1.0 - pose.squash) * 0.5, pose.squash)

    walk = _clamp(pose.walk, 0.0, 1.0)
    raw = dict(curl=curl, stand=max(_clamp(pose.stand, 0, 1), min(1.0, walk * 1.5)), lie=_clamp(pose.lie, 0, 1),
               stretch=_clamp(pose.stretch, 0, 1))
    raw["sit"] = max(0.0, 1.0 - sum(raw.values()))
    total = sum(raw.values()) or 1.0
    wts = [(raw[k] / total, k) for k in raw if raw[k] > 1e-4]

    def mix(name):
        return _combine([(w, _KEYS[k][name]) for w, k in wts])

    spheres = [tuple(s) for s in mix("spheres")]
    neck, head_off, sh, hip = mix("neck"), mix("head_off"), mix("sh"), mix("hip")
    zf, zh = mix("zf"), mix("zh")
    f_n, f_f, h_n, h_f = list(mix("f_n")), list(mix("f_f")), list(mix("h_n")), list(mix("h_f"))
    hind_rx, legs = mix("hind_rx"), mix("legs")
    l_front, pose_yaw, pose_roll = mix("l_front"), mix("yaw"), mix("head_roll")
    head_scale = mix("head_scale")
    tuck, arch, meta, foot_th, hip_w, knee_w = (mix("tuck"), mix("arch"), mix("meta"), mix("foot_th"), mix("hip_w"),
                                                mix("knee_w"))
    tail_base = [tuple(q) for q in mix("tail")]

    # --- walking: a lateral sequence (hind near, front near, hind far, front far). The spine rocks like a see-saw: the
    #     pelvis goes down when a hind foot lands, the chest when a front foot lands; head and ears are a little late.
    bob = head_bob = sway = nod = scap = 0.0
    sph_bob = [0.0, 0.0, 0.0, 0.0]
    gait = dict(h_n=(20.0, 0.0, 0.0), f_n=(0.0, 0.0, 0.0), h_f=(20.0, 0.0, 0.0), f_f=(0.0, 0.0, 0.0))   # angle, shoulder dx, dy
    zoff = dict(h_n=0.0, f_n=0.0, h_f=0.0, f_f=0.0)
    stride = _clamp(pose.walk_stride, 1.5, 6.0)
    turn = _clamp(pose.turn, -1.0, 1.0)
    tmag = abs(turn)
    if walk > 0.001:
        u = pose.walk_ph / (2.0 * math.pi)
        reach = 0.55 + 0.45 * _clamp(stride / 4.8, 0.0, 1.0)         # short steps are lifted less
        run = _clamp((stride - 4.8) / 1.2, 0.0, 1.0)                 # 0 = walking, 1 = running: the diagonal pairs
        stance = _lerp(0.6, 0.48, run)                               # step together and the foot is on the ground less
        reach *= 1.0 + 0.5 * run
        for key, foot, off, lift in (("h_n", h_n, 0.0, 3.4), ("f_n", f_n, _lerp(0.25, 0.5, run), 3.4), ("h_f", h_f, 0.5, 3.4),
                                     ("f_f", f_f, _lerp(0.75, 1.0, run), 3.4)):
            ahead, up, sw, st = _foot_cycle(u + off, stride, lift * reach, stance)
            rest_x = foot[0]
            foot[0] += ahead * walk * (1.0 - 0.85 * tmag)
            foot[1] -= up * walk * (1.0 - 0.3 * tmag)
            zoff[key] = _clamp(0.4 * turn * rest_x * ahead / stride, -4.8, 4.8) * walk
            if key[0] == "f":
                gait[key] = (_lerp(0.0, _front_paw_angle(sw, st), walk), 0.18 * ahead * walk, -0.7 * (up / (lift * reach)) * walk)
                if key == "f_n":
                    scap = -_clamp(ahead / stride, -1.0, 1.0) * walk
            else:
                gait[key] = (_lerp(20.0, _hind_foot_angle(sw, st), walk), 0.0, 0.0)
        pel = 1.2 * math.cos(4.0 * math.pi * u) * walk
        sph_bob = [pel, 0.35 * pel, _lerp(-0.8, 0.8, run) * pel, _lerp(-1.1, 1.1, run) * pel]    # running: the whole body bounces
        bob = sph_bob[2]
        head_bob = -1.3 * math.cos(4.0 * math.pi * (u - 0.07)) * walk
        nod = 1.6 * math.sin(4.0 * math.pi * (u - 0.07)) * walk
        sway = 1.1 * math.sin(2.0 * math.pi * u) * walk
    f_n[1] -= 2.6 * max(0.0, pose.knead)                  # kneading: the front paws push up and down in turn
    f_f[1] -= 2.6 * max(0.0, -pose.knead)

    # --- turning: the front and the rear half of the body turn about the vertical axis; x' is where a point is on the
    #     screen, depth how near. Each half has its own yaw, so the spine bends and the rump follows the head.
    psi_f = math.radians(90.0 * (1.0 - _clamp(pose.face, -1.0, 1.0)))
    psi_r = math.radians(90.0 * (1.0 - _clamp(pose.face_rear, -1.0, 1.0)))
    bumped = [(x, y + sph_bob[i], r * (1.0 + 0.016 * pose.breath * (1.0 + 0.8 * curl))) for i, (x, y, r) in enumerate(spheres)]
    stations, anchors = _body_stations(bumped, tuck, arch, psi_r, psi_f, scap * 0.9, sway)

    def girdle(a):
        ax, aX, aD, psi = anchors[a]
        c, s = math.cos(psi), math.sin(psi)
        return (lambda x, y, z: (aX + (x - ax) * c - z * s, y, aD + (x - ax) * s + z * c)), c, s

    proj_h, cs_h, sn_h = girdle(0)
    proj_f, cs_f, sn_f = girdle(2)
    proj_n, cs_n, sn_n = girdle(3)

    # --- the head: where it is (in the plane of the body), and where its mouth and ear are (for a paw that washes it)
    yaw = _clamp(pose.yaw + pose_yaw, -1.0, 1.0)
    roll = pose_roll + pose.head_r + 7.0 * pose.gy + nod
    pivot = (neck[0], neck[1] + pose.head_y + head_bob - 0.5 * pose.breath)
    dx, dy = _rot(head_off[0], head_off[1], roll)
    head_c = (pivot[0] + dx, pivot[1] + dy)

    def head_pt(lx, ly):
        sgn = -1.0 if yaw < 0 else 1.0
        x, y = _rot(lx * sgn, ly, roll)
        return (head_c[0] + x, head_c[1] + y)

    # --- the paws that go up
    near_goal, far_goal = f_n, f_f
    if pose.paw > 0.01 or pose.reach > 0.01:
        lick, wipe = head_pt(5.0 + 4.0 * abs(yaw), 6.0), head_pt(-1.0, -7.0)
        goal = (_lerp(lick[0], wipe[0], pose.wipe), _lerp(lick[1], wipe[1], pose.wipe))
        goal = (_lerp(goal[0], pose.reach_x, pose.reach), _lerp(goal[1], pose.reach_y, pose.reach))
        near_goal = [_lerp(f_n[0], goal[0], pose.paw), _lerp(f_n[1], goal[1], pose.paw)]
    if pose.paw_l > 0.01:
        far_goal = [_lerp(f_f[0], pose.reach_x - 3.0, pose.paw_l), _lerp(f_f[1], pose.reach_y + 1.5, pose.paw_l)]
    paw_up = pose.paw >= 0.3
    far_up = pose.paw_l >= 0.3

    # =================================================================== the legs: (depth, samples, widths, paw)
    def front_leg(root, foot, z, dz, g, raised=False, widths=(5.4, 3.5, 2.9)):
        """Front leg: the elbow points back and moves fast at contact and release; the paw hangs from the wrist while
        the leg is carried forward and snaps out before it lands; the shoulder slides with the leg."""
        ang, sdx, sdy = g
        rx0, ry0 = root[0] + sdx, root[1] + bob + sdy
        knee, foot2 = _ik((rx0, ry0), foot, l_front, l_front, 1.0, 1.6 if raised else 1.25)
        pr, pk, pf = proj_f(rx0, ry0, z + sway), proj_f(knee[0], knee[1], z + sway), proj_f(foot2[0], foot2[1], z + dz)
        if raised:                                                   # lifted to the face: the paw follows the arm
            angle = math.degrees(math.atan2(pf[1] - pk[1], pf[0] - pk[0])) - 90.0
        else:
            angle = ang * (1.0 if cs_f >= 0.0 else -1.0)
        rx_h = math.sqrt((3.2 * cs_f) ** 2 + (2.3 * sn_f) ** 2)
        samples, ws = _limb_geo([(pr[0], pr[1]), (pk[0], pk[1]), (pf[0], pf[1])], widths)
        return pf[2] + 0.5 * pr[2], samples, ws, _paw_path(pf[0], pf[1], rx_h, 2.1, angle)

    def hind_leg(root, toe, z, dz, g):
        """Hind leg of a cat: three bones. The thigh goes forward to the knee, the shin back to the hock, and the
        foot forward again to the toes: a "Z". Standing, the cat is on its toes and the hock is well off the ground;
        sitting, the same leg is folded: the thigh is a big mass, the hock and the long foot lie on the floor."""
        th = math.radians(foot_th + g[0] - 20.0)
        ankle = (toe[0] - meta * math.sin(th), toe[1] - meta * math.cos(th))
        hip_y = root[1] + sph_bob[0]
        knee, ankle2 = _ik((root[0], hip_y), ankle, _FEMUR, _TIBIA, -1.0, 1.2)
        toe2 = (ankle2[0] + meta * math.sin(th), ankle2[1] + meta * math.cos(th))
        ph, pk = proj_h(root[0], hip_y, z + sway), proj_h(knee[0], knee[1], z + sway + 0.5 * dz)
        pa, pt = proj_h(ankle2[0], ankle2[1], z + dz), proj_h(toe2[0], toe2[1], z + dz)
        rx_h = math.sqrt((hind_rx * 0.8 * cs_h) ** 2 + (2.4 * sn_h) ** 2)
        samples, ws = _limb_geo([(ph[0], ph[1]), (pk[0], pk[1]), (pa[0], pa[1]), (pt[0], pt[1])],
                                (hip_w, knee_w, 3.4, 2.8))
        angle = 0.55 * (g[0] - 20.0) * (1.0 if cs_h >= 0.0 else -1.0)
        return pt[2] + 0.5 * ph[2], samples, ws, _paw_path(pt[0], pt[1], rx_h, 2.1, angle)

    parts = []
    near = []                                        # legs in front of the body: drawn as one shape with it
    leg_alpha = min(1.0, legs * 1.5)

    def separate(leg, fill, strength):
        def draw():
            _limb_outline(p, leg[1], leg[2], strength)
            _paw_outline(p, leg[3], strength)
            _limb_fill(p, leg[1], leg[2], fill)
            _paw_fill(p, leg[3], fill)
        return draw

    def place(leg, kind):
        if leg[0] >= 0.0 and leg_alpha >= 0.99:
            near.append((kind, leg))
        elif leg_alpha >= 0.99:
            parts.append((leg[0], 1.0, separate(leg, _FAR, 0.7)))
        elif leg_alpha > 0.4:                       # tucking the legs away: they thin out instead of fading
            shrunk = (leg[0], leg[1], [w * leg_alpha ** 2 for w in leg[2]], leg[3])
            parts.append((leg[0], 1.0, separate(shrunk, _FAR, 0.7)))

    if legs > 0.02:
        place(hind_leg(hip, h_f, -zh, zoff["h_f"], gait["h_f"]), "hind")
        place(hind_leg(hip, h_n, zh, zoff["h_n"], gait["h_n"]), "hind")
        if far_up:
            leg = front_leg(sh, far_goal, -zf, 0.0, (0.0, 0.0, 0.0), True, (5.0, 3.6, 3.0))
            parts.append((998.0, 1.0, separate(leg, _FAR, 0.9)))
        else:
            place(front_leg(sh, far_goal, -zf, zoff["f_f"], gait["f_f"]), "front")
        if paw_up:
            leg = front_leg(sh, near_goal, zf, 0.0, (0.0, 0.0, 0.0), True, (5.0, 3.6, 3.0))
            parts.append((1600.0, 1.0, separate(leg, _CREAM, 0.9)))
        else:
            place(front_leg(sh, near_goal, zf, zoff["f_n"], gait["f_n"]), "front")

    # --- the body and the legs in front of it: outlines first, then fills, so that they are one shape
    body, top, bottom = _body_path(stations)
    mid_stations = stations[len(_CAP):len(stations) - len(_CAP)]

    def draw_body():
        grad = QLinearGradient(0, top, 0, bottom)
        grad.setColorAt(0.0, _CREAM)
        grad.setColorAt(1.0, _BELLY)
        brush = QBrush(grad)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_OUT, 2.0 * _LINE, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(body)
        for _kind, leg in near:
            _limb_outline(p, leg[1], leg[2])
            _paw_outline(p, leg[3])
        p.setPen(Qt.NoPen)
        p.setBrush(brush)
        p.drawPath(body)
        p.save()                                    # the ginger patches, on the side that is turned to us
        p.setClipPath(body)
        p.setPen(Qt.NoPen)
        p.setBrush(_GINGER)
        for s_pos, side, dy_, rx_, ry_, seed in _PATCHES:
            st = min(mid_stations, key=lambda q: abs(q[7] - s_pos))
            X, D, yc, _rt, _rb, rz, psi, _s = st
            c, s = math.cos(psi), math.sin(psi)
            zc = side * rz * 0.85
            vis = _clamp((D + zc * c + 1.0) / 4.0, 0.0, 1.0)
            if vis < 0.02:
                continue
            rxe = max(0.3, rx_ * abs(c) + 2.0 * abs(s)) * vis
            cx, cy = X - zc * s, yc + dy_
            poly = []
            for k in range(11):
                a = 2.0 * math.pi * k / 11.0
                m = 1.0 + 0.17 * math.sin(2.0 * a + seed) + 0.1 * math.sin(3.0 * a + 2.0 * seed)
                poly.append((cx + rxe * math.cos(a) * m, cy + ry_ * math.sin(a) * m))
            p.drawPath(_spline(poly))
        p.restore()
        for _kind, leg in near:
            _limb_fill(p, leg[1], leg[2], brush)
            _paw_fill(p, leg[3], brush)
        for kind, leg in near:                      # the fold of the thigh and the back of the upper arm
            if kind == "hind":
                _limb_edge(p, leg[1], leg[2], 0, 8, (1.0, -0.3), 175)
            else:
                _limb_edge(p, leg[1], leg[2], 2, 9, (-1.0, 0.2), 120)
    parts.append((0.0, 1.0, draw_body))

    # --- the tail: behind the body, or (curled up, wrapped round the front) in front of it
    standing = _clamp((raw.get("stand", 0.0) + raw.get("stretch", 0.0)) / total, 0.0, 1.0)
    tail3 = _tail_points(tail_base, pose.tail_up * standing * (1.0 - curl), pose.tail_bend, pose.tail_side,
                         _clamp(pose.tail_low, 0.0, 1.0) * standing * (1.0 - curl))
    tail_pts, tail_depths = [], []
    for tx, ty, tz in tail3:
        px_, py_, pd_ = proj_h(tx, ty + bob, tz + sway)
        tail_pts.append((px_, py_))
        tail_depths.append(pd_)
    tail_depth = _lerp(sum(tail_depths) / len(tail_depths), min(-0.5, tail_depths[0] - 0.5), standing)
    if curl > 0.5:
        tail_depth = 0.6
    parts.append((tail_depth, min(1.0, (curl - 0.5) * 3.0) if curl > 0.5 else 1.0, lambda: _draw_tail(p, tail_pts)))
    if tail_depth < 0.0 and curl < 0.5:                # the tail is behind the body: blend its root into the rump
        parts.append((0.3, 1.0, lambda: _draw_tail_root(p, tail_pts, _TAILFILL)))

    # --- collar: a ring round the neck; only the half that is turned to us is seen, the tag hangs in front
    ncx, ncy, _nd = proj_n(neck[0], neck[1] + pose.head_y + head_bob, sway)

    def draw_collar():
        ring = QPainterPath()
        steps = 14
        for i in range(steps + 1):
            u = math.pi * i / steps
            q = QPointF(ncx + 5.6 * math.cos(u), ncy + 1.2 + 2.2 * math.sin(u))
            ring.moveTo(q) if i == 0 else ring.lineTo(q)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_OUT, 2.4 + 2 * 0.7, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(ring)
        p.setPen(QPen(accent, 2.4, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(ring)
        if sn_n > 0.15:                             # the tag is on the front of the neck
            _blob(p, _oval(ncx + 5.6 * cs_n, ncy + 1.2 + 2.2 * sn_n + 1.6, 1.5, 1.5), _TAG)
    parts.append((999.0, 1.0, draw_collar))

    # --- the head
    hx, hy, _hd = proj_n(head_c[0], head_c[1], sway)
    facing_way = 1.0 - 2.0 * _smooth(0.1, 0.6, -yaw)               # nose down is clockwise facing right, the other way round facing left
    screen_roll = roll * abs(cs_n) * facing_way

    def draw_head():
        p.save()
        p.translate(hx, hy)
        p.rotate(screen_roll)
        p.scale(head_scale, head_scale)
        _draw_head(p, pose, yaw, pose.sleep > 0.3)
        p.restore()
    parts.append((1000.0, 1.0, draw_head))

    # =================================================================== draw far to near
    parts.sort(key=lambda t: t[0])
    for _depth, alpha, fn in parts:
        p.setOpacity(alpha)
        fn()
    p.setOpacity(1.0)
    p.restore()


# ---------------------------------------------------------------------------------------- small extras
def draw_zzz(p: QPainter, colour: QColor, phase: float, x: float, y: float, size: float, direction: float = 1.0):
    """Three little z's floating up from (x, y). Plain pixel coordinates (no cat scale)."""
    font = QFont()
    font.setBold(True)
    for i in range(3):
        t = (phase * 0.4 + i / 3.0) % 1.0
        font.setPixelSize(max(5, int(size * (0.6 + 0.6 * t))))
        p.setFont(font)
        c = QColor(colour)
        c.setAlphaF(max(0.0, math.sin(math.pi * t)) * 0.9)
        p.setPen(c)
        p.drawText(QPointF(x + direction * t * size * 0.9, y - t * size * 1.6), "z")


# ---------------------------------------------------------------------------------------- the props
def draw_ball(p: QPainter, k: float, x: float, y: float, ang: float, alpha: float):
    """A ball of yarn, centre at (x, y) design units above the ground."""
    r = 5.0
    p.save()
    p.setOpacity(alpha)
    p.setRenderHint(QPainter.Antialiasing)
    h = _clamp(y - r, 0.0, 22.0)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, int(70 * (1.0 - h / 26.0))))
    p.drawEllipse(QPointF(x * k, -0.5 * k), r * (1.25 - h / 40.0) * k, 1.2 * k)
    p.translate(x * k, -y * k)
    p.scale(k, k)
    p.rotate(ang)
    clip = QPainterPath()
    clip.addEllipse(QPointF(0.0, 0.0), r, r)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#e0566e"))
    p.drawPath(clip)
    p.save()
    p.setClipPath(clip)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#f59ab0"), 0.8, Qt.SolidLine, Qt.RoundCap))
    for dy in (-2.6, 0.0, 2.6):
        arc = QPainterPath(QPointF(-r, dy - 2.2))
        arc.cubicTo(-2.0, dy + 1.8, 2.0, dy - 1.8, r, dy + 2.2)
        p.drawPath(arc)
    p.setPen(QPen(QColor("#b83c56"), 0.7, Qt.SolidLine, Qt.RoundCap))
    for dx in (-2.4, 2.4):
        arc = QPainterPath(QPointF(dx - 2.2, -r))
        arc.cubicTo(dx + 1.8, -2.0, dx - 1.8, 2.0, dx + 2.2, r)
        p.drawPath(arc)
    p.restore()
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#9c2f47"), 0.9))
    p.drawEllipse(QPointF(0.0, 0.0), r, r)
    thread = QPainterPath(QPointF(r - 0.4, 1.2))
    thread.cubicTo(r + 3.0, 2.2, r + 3.5, -0.8, r + 6.0, 1.0)
    p.setPen(QPen(QColor("#e0566e"), 0.9, Qt.SolidLine, Qt.RoundCap))
    p.drawPath(thread)
    p.restore()


def draw_bowl(p: QPainter, k: float, x: float, y: float, level: float, ripple: float, alpha: float, phase: float,
              accent: QColor):
    """A saucer of milk standing on the ground at x; `level` 1 = full, 0 = empty; y lifts it (dropping in)."""
    p.save()
    p.setOpacity(alpha)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 55))
    p.drawEllipse(QPointF(x * k, -0.4 * k), 10.5 * k, 1.4 * k)
    p.translate(x * k, -(y + 0.0) * k)
    p.scale(k, k)
    outline = QPen(QColor("#5b6b94"), 0.9)
    body = QPainterPath(QPointF(-10.5, -6.5))
    body.cubicTo(-10.0, -1.5, -6.5, 0.0, -4.5, 0.0)
    body.lineTo(4.5, 0.0)
    body.cubicTo(6.5, 0.0, 10.0, -1.5, 10.5, -6.5)
    body.closeSubpath()
    p.setPen(outline)
    p.setBrush(QColor("#dfe7fb"))
    p.drawPath(body)
    p.setPen(QPen(accent, 1.3, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(-9.2, -3.6), QPointF(9.2, -3.6))
    p.setPen(outline)
    p.setBrush(QColor("#b9c6e6"))
    p.drawEllipse(QPointF(0.0, -6.5), 10.5, 2.7)
    milk_y = -6.4 + (1.0 - level) * 1.1
    shrink = 1.0 - 0.18 * (1.0 - level)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#fffaf1"))
    p.drawEllipse(QPointF(0.0, milk_y), 8.6 * shrink, 1.95 * shrink)
    if ripple > 0.02:
        for i in range(2):
            u = (phase * 1.6 + i * 0.5) % 1.0
            c = QColor(190, 200, 225, int(150 * ripple * (1.0 - u)))
            p.setPen(QPen(c, 0.6))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(3.2 * shrink, milk_y), (1.0 + 4.6 * u) * shrink, (0.35 + 1.0 * u) * shrink)
    p.restore()
