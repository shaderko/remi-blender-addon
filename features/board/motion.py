"""Transient board feedback. No scene data, background tasks or preview loads."""

from dataclasses import dataclass
from functools import lru_cache
import math
import time

import gpu
from gpu_extras.batch import batch_for_shader


# Remi Cloud's generation-visual/arrival and GenerationActivity, in seconds.
CONNECTION = .480
ENTRANCE = .560
REVEAL = .680
TRAIL = .220
HOVER = .120
SURFACE = (28/255, 28/255, 31/255, 1)
TRAIL_COLORS = ((194, 214, 255), (145, 197, 247), (173, 129, 237),
                (184, 126, 202), (134, 112, 181))


def ease(t):
    t = min(1., max(0., t))
    return t*t*(3-2*t)


@dataclass
class Activity:
    updated: float
    transfer: int
    fill: float = 0.
    phase: float = 0.
    stage: float = 0.

    def advance(self, now, state, progress):
        # Moving the wave never changes the real progress bar or job state.
        dt = max(0., now-self.updated)
        amount = 1 - math.exp(-dt / (.16 if self.transfer else .24))
        self.fill += max(0., min(1., progress)-self.fill)*amount
        # Cross-fade stage palettes without restarting the shimmer clock.
        target = 0 if state == "QUEUED" else 1 if progress <= .02 else 2
        duration = (.84 if self.stage < 1 else 1.24) * (.5 if self.transfer else 1.)
        self.stage = max(self.stage, min(target, self.stage+dt/duration))
        self.phase += dt*(.58+.40*min(self.stage, 1.)+.30*max(0., self.stage-1.))
        self.updated = now


class Motion:
    def __init__(self):
        self.arrivals = {}
        self.reveals = {}
        self.working = {}
        self.fast = self.active = False
        self.enabled = True
        self.restoring = True
        self.field_available = True

    def arrive(self, key, *, linked=False):
        self.arrivals[key] = (time.monotonic(), linked)
        # A local job may finish before even the first link frame is painted.
        self.queue_reveal(key, generated=True)

    def queue_reveal(self, key, *, generated=False):
        self.reveals[key] = (None, generated)

    def forget(self, key):
        self.arrivals.pop(key, None)
        self.reveals.pop(key, None)
        self.working.pop(key, None)

    def begin(self, now, enabled):
        # Demand is renewed only by cards actually drawn in this region.
        self.fast = self.active = False
        self.enabled = enabled
        if not enabled:
            self.arrivals.clear()
            self.reveals.clear()
            self.working.clear()
            return
        for key, (start, linked) in list(self.arrivals.items()):
            if now-start >= ENTRANCE + (CONNECTION if linked else 0):
                del self.arrivals[key]
        for key, (started, generated) in list(self.reveals.items()):
            if started is not None and now-started >= (REVEAL if generated else ENTRANCE):
                del self.reveals[key]

    def entry(self, key, now):
        arrival = self.arrivals.get(key)
        if arrival is None:
            return 1., False
        start, linked = arrival
        self.fast = True
        return (now-start-(CONNECTION if linked else 0))/ENTRANCE, linked

    def reveal(self, key, now):
        self.working.pop(key, None)
        started, generated = self.reveals[key]
        if started is None:
            self.reveals[key] = (now, generated)
            started = now
        self.fast = True
        return (now-started)/(REVEAL if generated else ENTRANCE), generated

    def draw_activity(self, key, now, rect, state, progress, transfer, scale):
        entry, linked = self.entry(key, now)
        if entry < 0:
            return 0.
        activity = self.working.get(key)
        if activity is None or activity.transfer != transfer:
            activity = self.working[key] = Activity(now, transfer)
            self.queue_reveal(key, generated=True)
        activity.advance(now, state, progress)
        try:
            draw_field(rect, activity.phase, activity.stage, activity.fill, entry,
                       (0., .5) if linked else (.5, 0.), transfer, scale)
        except Exception as error:
            # Blender reports shader compilation failures as plain Exception.
            # Fall back once per board so progress and cancellation still work.
            self.field_available = False
            print(f"Remi board switched to static progress: {error}")
            return None
        self.active = True
        return ease((entry-.52)/.48)


# Instanced tiles let the vertex shader evaluate the web field at most 56x56
# times per corner, even for a full-screen card. No CPU particle buffers.
_FIELD_VERTEX = """
float noiseAt(vec2 cell) {
    return fract(sin(dot(cell, vec2(127.1, 311.7))) * 43758.5453);
}
vec4 tileColor(vec3 rgb, float light, float surface) {
    float alpha = mix(surface,1.0,light);
    vec3 srgb = mix(vec3(28,28,31)/255.0,rgb,light/max(alpha,.00001));
    // All web palette channels are above the sRGB linear segment. Convert at
    // tile vertices so zooming in only increases the cost of a color select.
    return vec4(pow((srgb+.055)/1.055,vec3(2.4)),alpha);
}
vec3 palette(float hue, float stage, bool transfer) {
    if (transfer) {
        float k = hue*3.0;
        return mix(mix(vec3(64,113,223), vec3(87,154,244), min(1.0,k)),
                   mix(vec3(112,194,252), vec3(162,222,255), max(0.0,k-2.0)), clamp(k-1.0,0.0,1.0));
    }
    if (stage < 0.5)
        return mix(mix(vec3(148,105,224), vec3(113,141,229), min(1.0,hue*2.0)),
                   vec3(96,182,203), max(0.0,hue*2.0-1.0));
    if (stage < 1.5) {
        float k = hue*3.0;
        return mix(mix(vec3(171,120,236), vec3(117,153,244), min(1.0,k)),
                   mix(vec3(104,221,223), vec3(152,222,203), max(0.0,k-2.0)), clamp(k-1.0,0.0,1.0));
    }
    float k = hue*4.0;
    vec3 orange = vec3(250,163,91);
    if (k < 2.0)
        return mix(mix(vec3(199,101,240),vec3(244,107,171),min(k,1.0)),orange,max(k-1.0,0.0));
    return mix(mix(orange,vec3(111,153,251),min(k-2.0,1.0)),vec3(85,226,205),max(k-3.0,0.0));
}
float wave(float x, float y, float phase) {
    float drift = x*6.4-phase*1.37;
    vec3 lobes = vec3(.52,.72,.27) - (x-.5)*vec3(.27,.36,.32)
        + vec3(.18,.16,.10)*sin(vec3(drift,drift+1.76,drift*.91-1.6));
    vec3 d = (y-lobes)/vec3(.1,.1,.09);
    float ripple = .69+.18*sin(x*13.0+y*9.0-phase*2.2)+.12*sin(x*29.0-y*15.0+phase*1.8);
    return min(1.0, ripple*dot(exp(-d*d),vec3(.92,.64,.43)));
}
void main() {
    float count = grid.x;
    vec2 cell = vec2(mod(float(gl_InstanceID),count),floor(float(gl_InstanceID)/count));
    vec2 uv = (cell+pos)/count;
    gl_Position = matrix*vec4(rect.xy+rect.zw*uv,0.0,1.0);
    tile = pos;
    vec2 p = (cell+.5)/count;
    float x = p.x;
    float y = grid.w < 0.0 ? p.y : 1.0-p.y;
    bool transfer = grid.w != 0.0;
    float grain = noiseAt(cell);
    float seed = noiseAt(cell+vec2(93,26));
    float cluster = noiseAt(floor(cell/3.0)+vec2(71,48));
    float threshold = .8*grain+.2*cluster;
    float stage = activity.y;
    float phase = activity.x;
    float fill = activity.z;
    float entry = activity.w;
    float shimmer = sin(phase*(.85+2.0*noiseAt(cell+vec2(56,89)))+6.28*seed);
    float hue = .12+x*.55+y*.2+(grain-.5)*.17;
    hue += .26*sin(phase*1.04+x*3.9-y*3.4+(cluster-.5)*1.2)+.075*cos(phase*.67+hue*6.2);
    hue = clamp(hue,0.0,1.0);
    float startup = smoothstep(0.0,1.0,stage);
    vec3 rgb = mix(palette(hue,0.0,transfer),palette(hue,1.0,transfer),startup);
    float cycle = fract(phase/2.3);
    float sweep = transfer ? y*.64+x*.36 : x*.64+(1.0-y)*.36;
    float pulse = smoothstep(0.0,.4,cycle*1.35-sweep+.1)*(1.0-smoothstep(.71,1.0,cycle));
    float density = mix(.26,.3+.26*pulse,startup);
    float brightness = mix(.31,.36+.14*pulse,startup);
    if (stage > 1.0) {
        float blend = smoothstep(1.0,2.0,stage);
        float across = transfer ? x : y;
        float along = transfer ? y : x;
        float bend = .045*sin(across*8.6-phase*1.16)+.021*cos(across*17.5+phase*.64)+.036*(threshold-.5);
        float depth = fill+bend*smoothstep(0.0,.14,fill)-along;
        if (transfer) depth += .1*smoothstep(.96,1.0,fill);
        float coverage = smoothstep(0.0,.082,depth)*smoothstep(0.0,.034,fill);
        float crest = (1.0-smoothstep(0.0,.14,depth))*coverage;
        pulse = transfer ? .42+.28*sin(x*16.0+y*9.0-phase*2.7) : wave(x,y,phase);
        density = mix(density,mix(.17,.25+.61*pulse,coverage)+.21*crest,blend);
        brightness = mix(brightness,mix(.17,.36+.48*pulse,coverage)+.17*crest,blend);
        vec3 waiting = transfer ? vec3(72,94,135) : vec3(105,107,121);
        rgb = mix(rgb,mix(waiting,palette(hue,2.0,transfer),coverage),blend);
    }
    density += .036*sin(phase*2.8-1.2);
    float light = brightness*smoothstep(0.0,1.0,(density-threshold+shimmer*.14)/.22+.22)*(.72+.28*shimmer);
    float surface = 1.0;
    if (entry < 1.0) {
        vec2 delta = abs(p-grid.yz);
        float distanceToPort = grid.y == .5 ? .74*delta.y+.52*delta.x : .74*delta.x+.52*delta.y;
        float age = entry-.59*distanceToPort-(.26*seed+.09*cluster)*smoothstep(0.0,.23,distanceToPort);
        float contact = (1.0-smoothstep(0.0,.085,distanceToPort))*(1.0-smoothstep(0.0,.23,entry));
        surface = smoothstep(0.0,.19,age);
        float glint = (.1+.19*(1.0-distanceToPort))*(.3+.7*grain)
            *smoothstep(-.095,.025,age)*(1.0-smoothstep(.025,.205,age))*(1.0-smoothstep(.76,1.0,entry));
        light = min(1.0,light*smoothstep(-.06,.16,age)+glint+contact*.71);
        rgb = mix(rgb,vec3(194,214,255),min(1.0,contact*1.35));
    }
    rgb = mix(rgb,vec3(250,247,255),.4*smoothstep(.41,.8,light))/255.0;
    dotColor = tileColor(rgb,light,surface);
    glowColor = tileColor(rgb,max(0.0,light-.3)*.35,surface);
    dotEdge = seed < .18 ? .5 : .75;
}
"""

_FIELD_FRAGMENT = """
void main() {
    bool center = min(tile.x,tile.y) >= .25 && max(tile.x,tile.y) < dotEdge;
    fragColor = center ? dotColor : glowColor;
}
"""


@lru_cache(maxsize=1)
def _field():
    interface = gpu.types.GPUStageInterfaceInfo("remi_generation")
    interface.smooth("VEC2", "tile")
    interface.flat("VEC4", "dotColor")
    interface.flat("VEC4", "glowColor")
    interface.flat("FLOAT", "dotEdge")
    info = gpu.types.GPUShaderCreateInfo()
    info.vertex_in(0, "VEC2", "pos")
    info.vertex_out(interface)
    info.push_constant("MAT4", "matrix")
    for name in ("rect", "activity", "grid"):
        info.push_constant("VEC4", name)
    info.fragment_out(0, "VEC4", "fragColor")
    info.vertex_source(_FIELD_VERTEX)
    info.fragment_source(_FIELD_FRAGMENT)
    shader = gpu.shader.create_from_info(info)
    batch = batch_for_shader(shader, "TRI_STRIP", {"pos": [(0, 0), (1, 0), (0, 1), (1, 1)]})
    return shader, batch


def draw_field(rect, phase, stage, fill, entry=1., port=(.5, 0.), transfer=0, scale=1.):
    shader, batch = _field()
    count = max(1, min(56, round(rect[2]*scale/4)))
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("matrix", gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix())
    shader.uniform_float("rect", rect)
    shader.uniform_float("activity", (phase, stage, fill, entry))
    shader.uniform_float("grid", (count, *port, transfer))
    batch.draw_instanced(shader, instance_count=count*count)
