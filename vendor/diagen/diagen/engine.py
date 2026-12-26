"""Glue: netlist text -> layout -> routing -> a `Drawing` plus a quality report."""

from __future__ import annotations

import itertools
import math
from collections import defaultdict
from dataclasses import dataclass, field

from .geom import DIRS, Circle, Drawing, Line, Text, Transform, apply, prim_box, union
from .layout import Layout
from .netlist import Circuit, parse
from .router import Router


@dataclass
class Report:
    components: int = 0
    nets: int = 0
    width: float = 0
    height: float = 0
    wire_length: int = 0
    bends: int = 0
    crossings: int = 0
    junctions: int = 0
    unrouted: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.unrouted

    def text(self):
        lines = [
            f"{'OK' if self.ok else 'INCOMPLETE'}: {self.components} parts, {self.nets} wired nets, "
            f"{self.width:.0f}x{self.height:.0f} grid units",
            f"wire length {self.wire_length}, bends {self.bends}, crossings {self.crossings}, "
            f"junctions {self.junctions}",
        ]
        for n in self.unrouted:
            lines.append(f"UNROUTED net '{n}' (drawn as a dashed red air wire)")
        for w in self.warnings:
            lines.append(f"warning: {w}")
        return "\n".join(lines)

    def as_dict(self):
        d = dict(self.__dict__)
        d["ok"] = self.ok
        return d


BODY_CLEARANCE = 0.3  # grid points closer than this to a symbol body are off limits


def _grid_points(box, eps):
    x0, y0, x1, y1 = box
    for x in range(math.ceil(x0 - eps), math.floor(x1 + eps) + 1):
        for y in range(math.ceil(y0 - eps), math.floor(y1 + eps) + 1):
            yield (x, y)


# Layout-search budget per render, counted in trials (each one a full place
# + route) so the same netlist always gives the same drawing on any machine.
# Bigger circuits get fewer, slower trials. There is deliberately no
# wall-clock cutoff: output must not depend on machine speed.
SEARCH_TRIALS = 3000


def search_budget(ckt):
    parts = sum(1 for c in ckt.components if c.type not in ("input", "output"))
    return max(40, min(300, SEARCH_TRIALS // max(parts, 1)))


START_SLACK = 1.5  # starting layouts worse than this times the best are not searched
NEAR_MARGIN = 0.9  # ports next to their parts must beat edge ports by 10% to win
COMMUTATIVE = ("and", "or", "nand", "nor", "xor", "xnor")


def score(report):
    """Lower is better: what makes a schematic hard to read.

    Readability dominates: bends are expensive and area is only a tie-break
    that keeps the layout from growing without bound. Unrouted nets always
    lose. This ordering is owned by the schematic layout-quality plan (TD-1).
    """
    return (
        report.wire_length
        + 30 * report.crossings
        + 8 * report.bends
        + 0.005 * report.width * report.height
        + 1000 * len(report.unrouted)
    )


def build_with_layout(ckt: Circuit, opts=None):
    """Lay out and route.

    Several starting layouts are built: with ports=auto (the default) ports
    on the outer edges (conventional) and ports next to the parts they
    connect to, and for each, columns ordered by barycentre alone or with
    crossing reduction on top. Each start is improved by local search with a
    fair share of the budget (a local search ends up somewhere quite
    different depending on where it starts), the best one wins (near ports
    only when clearly better), and the rest of the budget goes to it.
    """
    opts = dict(opts or {})
    # Row alignment is evaluated on the winning layout only, as a
    # routability- and score-guarded variant: searching inside every start
    # would change the column order the search explores.
    raw_align = opts.get("align_rows", ckt.options.get("align_rows"))
    align_rows = raw_align is True or (
        isinstance(raw_align, str) and raw_align.lower() in ("1", "true", "yes", "on")
    )
    opts["align_rows"] = False
    # Declared bias nets are a guarded re-route variant (below), not a search
    # move: searching with the trunk would change the layout the search explores.
    raw_bus = ckt.options.get("bus_nets")
    opts["bus_nets"] = ""
    budget = [search_budget(ckt)]
    mode = opts.get("ports") or ckt.options.get("ports") or "auto"
    has_ports = any(c.type in ("input", "output") for c in ckt.components)
    modes = (["edge", "near"] if has_ports else ["edge"]) if mode == "auto" else [mode]
    searches = []
    for m in modes:
        plain = _start(ckt, dict(opts, ports=m))
        xmin = _start(ckt, dict(opts, ports=m, xmin=True))
        searches.append(_Search(ckt, plain, budget))
        if _signature(xmin[2]) != _signature(plain[2]):
            searches.append(_Search(ckt, xmin, budget))
    # a start far behind the best rarely catches up: don't spend budget on it
    top = min(score(x.best[1]) for x in searches)
    searches = [x for x in searches if score(x.best[1]) <= START_SLACK * top]
    share = max(1, budget[0] // len(searches))
    for srch in searches:
        srch.run(cap=share, pairs=False)

    def best_of(m):
        return min(
            (x for x in searches if x.opts["ports"] == m),
            key=lambda x: score(x.best[1]),
            default=None,
        )

    win = best_of("edge") or best_of(modes[-1])
    near = best_of("near") if len(modes) == 2 else None
    if near and near is not win and score(near.best[1]) < NEAR_MARGIN * score(win.best[1]):
        win = near
    win.run()
    if align_rows:
        aligned = _build_once(
            ckt,
            dict(
                win.opts,
                swaps=win.state[0],
                pinswaps=win.state[1],
                flips=win.state[2],
                align_rows=True,
                _rounds=6,
            ),
        )
        # Accept only a completely routed alignment that is not worse. This is
        # the TD-5 guard for the alignment variant.
        if aligned[1].ok and score(aligned[1]) <= score(win.best[1]):
            win.best = aligned
    if raw_bus:
        # Bias-bus variant (L4): same placement, one trunk with orthogonal taps.
        # Accept only when it routes completely, does not score worse, and adds
        # no crossings (TD-5 guard).
        biased = _build_once(
            ckt,
            dict(
                win.opts,
                swaps=win.state[0],
                pinswaps=win.state[1],
                flips=win.state[2],
                align_rows=align_rows,
                bus_nets=raw_bus,
                _rounds=6,
            ),
        )
        if (
            biased[1].ok
            and score(biased[1]) <= score(win.best[1])
            and biased[1].crossings <= win.best[1].crossings
        ):
            win.best = biased
    win.best = _cleanup_variant(ckt, win, align_rows)
    return win.best


def _cleanup_variant(ckt, win, align_rows):
    """L5: re-route the winning placement, clean it, and keep the result only
    when every net still routes and the score and crossing count do not rise."""
    cleaned = _build_once(
        ckt,
        dict(
            win.opts,
            swaps=win.state[0],
            pinswaps=win.state[1],
            flips=win.state[2],
            align_rows=align_rows,
            _cleanup=True,
            _rounds=6,
        ),
    )
    if (
        cleaned[1].ok
        and score(cleaned[1]) <= score(win.best[1])
        and cleaned[1].crossings <= win.best[1].crossings
    ):
        return cleaned
    return win.best


def build(ckt: Circuit, opts=None):
    """Return the resolved drawing and quality report (layout is kept private)."""
    drawing, report, _ = build_with_layout(ckt, opts)
    return drawing, report


def build_once(ckt: Circuit, opts=None, layout_cls=None):
    """Place and route once, with no trial search.

    ``layout_cls`` defaults to :class:`Layout`. The harness deterministic
    schematic placement passes its own ``Layout`` subclass so the production
    path never runs ``build_with_layout``. Existing internal callers keep the
    default and are unchanged.
    """
    return _build_once(ckt, opts, layout_cls)


def _signature(lay):
    """What a starting layout is: its column order."""
    return [[n.id for n in col] for col in lay.cols]


def _start(ckt: Circuit, opts):
    """Tight layout first; if a net cannot be routed, widen the channels."""
    best = None
    for extra in (0, 2, 5):
        result = _build_once(ckt, dict(opts, spacing=extra))
        if best is None or len(result[1].unrouted) < len(best[1].unrouted):
            best = result
        if best[1].ok:
            break
    return best


class _Search:
    """Local search from one starting layout. Moves: swap two neighbours in
    a column, two inputs of a commutative gate, or mirror an op-amp (which
    puts its feedback on the other side). Every move is a full place and
    route, kept when the routed drawing scores better."""

    def __init__(self, ckt, start, budget):
        self.ckt = ckt
        self.budget = budget  # [trials left], shared
        self.best = start
        self.opts = dict(start[2].opts, spacing=start[2].opts.get("spacing", 0))
        self.state = ([], [], [])  # (column swaps, pin swaps, flips) applied so far
        lay = start[2]
        # In repeated stages only the template stage gets moves of its own;
        # the layout (swaps) and the move itself (pins) repeat them in every
        # stage, so the stages stay alike.
        copies = {
            n.id
            for n in lay.nodes
            if n.id in lay.node_stage
            and lay.node_stage[n.id][1] != lay.template[lay.node_stage[n.id][0]]
        }
        # a gate fed only from bus trunks taps them in the order written:
        # swapping its inputs changes nothing but the regular look
        bus = {net for nets in lay.bus.values() for net in nets}
        self.gate_moves = []
        for c in ckt.components:
            if getattr(c.spec, "base", None) in COMMUTATIVE and lay.node_of[c.id].id not in copies:
                ins = [p for p in c.spec.order if p != "y" and p in c.pins]
                if bus and all(c.pins[p] in bus for p in ins):
                    continue
                self.gate_moves += [
                    ("pin", tuple((o, a, b) for o in [c.id] + lay.peers.get(c.id, [])))
                    for a, b in zip(ins, ins[1:])
                ]
        # Mirroring an op-amp swaps '+' and '-', and its feedback part follows
        # the '-' input to the other side. Which side reads best depends on the
        # neighbours (two op-amps with their feedback facing each other, e.g.),
        # so it is left to the search rather than decided locally. A part the
        # netlist flips itself keeps its orientation.
        self.flip_moves = [
            ("flip", tuple([c.id] + lay.peers.get(c.id, [])))
            for c in ckt.components
            if c.type in ("opamp", "op", "oa", "comparator")
            and lay.node_of[c.id].id not in copies
            and "flip" not in c.attrs
        ]
        # The move list never changes (swaps keep every column's size), so
        # single moves are scanned round-robin: after an improvement the scan
        # carries on with the next move instead of re-trying the ones that
        # just failed.
        # the gates of a bus column keep the netlist's order (y0, y1, ...):
        # they all tap the same trunks, so the order is the reader's, not the wiring's
        self.moves = (
            [
                ("col", l, i)
                for l, col in enumerate(lay.cols)
                for i in range(len(col) - 1)
                if not (col[i].id in copies and col[i + 1].id in copies) and l not in lay.bus
            ]
            + self.gate_moves
            + self.flip_moves
        )
        self.k = 0
        self.stuck = False  # no single move helps any more

    def _spent(self):
        return self.budget[0] <= 0

    @staticmethod
    def _apply(st, move):
        swaps, pins, flips = st
        if move[0] == "col":
            return (swaps + [move[1:]], pins, flips)
        if move[0] == "flip":
            for m in move[1]:
                flips = _toggle(flips, m)
            return (swaps, pins, flips)
        for m in move[1]:
            pins = _toggle(pins, m)
        return (swaps, pins, flips)

    def _try(self, st):
        self.budget[0] -= 1
        self.used += 1
        # A candidate that does not route in two tries will not beat the best;
        # when the best routes completely, one unroutable net already loses.
        cand = _build_once(
            self.ckt,
            dict(
                self.opts,
                swaps=st[0],
                pinswaps=st[1],
                flips=st[2],
                _rounds=2,
                _give_up=self.best[1].ok,
            ),
        )
        if score(cand[1]) < score(self.best[1]) - 1e-9:
            self.best, self.state = cand, st
            return True
        return False

    def run(self, cap=None, pairs=True):
        """Climb until no move helps, the shared budget runs out, or `cap`
        trials were spent here. Pairs of moves (to escape a local optimum)
        are tried only when `pairs` is set."""
        self.used = 0
        stop = lambda: self._spent() or (cap is not None and self.used >= cap)
        moves = self.moves
        while moves and not stop():
            found = False
            if not self.stuck:
                for _ in range(len(moves)):
                    if stop():
                        return self
                    m = moves[self.k]
                    self.k = (self.k + 1) % len(moves)
                    if self._try(self._apply(self.state, m)):
                        found = True
                        break
                self.stuck = not found
            if not found and pairs:
                for i, m1 in enumerate(moves):
                    for m2 in moves[i + 1 :]:
                        if stop():
                            return self
                        if self._try(self._apply(self._apply(self.state, m1), m2)):
                            found = True
                            self.stuck = False
                            break
                    if found:
                        break
            if not found:
                break
        return self


def _toggle(moves, move):
    """Swapping the same two pins (or flipping a part) twice cancels out."""
    return [m for m in moves if m != move] if move in moves else moves + [move]


def _build_once(ckt: Circuit, opts, layout_cls=None):
    lay = (layout_cls or Layout)(ckt, opts).run()
    prims = []
    blocked = set()
    pins = {}
    stubs = {}
    nets = defaultdict(list)
    hollow = {}  # centre -> radius of open circles; wires stop at their rim
    joined = []  # (point, net, dir, dir) where two pins of one net coincide
    port_x = {"in": [], "out": []}
    report = Report(components=sum(1 for c in ckt.components if c.type not in ("input", "output")))
    report.warnings += ckt.warnings

    for node in lay.nodes:
        for inst in node.members:
            t = inst.moved(node.x, node.y)
            for p in inst.sym.prims:
                q = apply(t, p)
                if isinstance(q, Circle) and q.fill == "none":
                    hollow[(round(q.c[0], 6), round(q.c[1], 6))] = q.r
                prims.append(q)
                eps = 0.2 if isinstance(q, Text) else 0.05
                blocked.update(_grid_points(prim_box(q, lay.char_w, lay.line_h), eps))
            # wires keep clear of a body: none may graze it on a row a hair away
            # (an inverter's tip sits 0.1 from the rows above and below it)
            blocked.update(
                _grid_points(prim_box(apply(t, _box_line(inst.sym.body))), BODY_CLEARANCE)
            )
            shift = Transform(0, False, node.x, node.y)
            for p in inst.decor:
                q = apply(shift, p)
                prims.append(q)
                eps = 0.2 if isinstance(q, Text) else 0.05
                blocked.update(_grid_points(prim_box(q, lay.char_w, lay.line_h), eps))
            for pn, net in inst.comp.pins.items():
                if pn not in inst.sym.pins:
                    continue
                pos = t.pt((inst.sym.pins[pn].x, inst.sym.pins[pn].y))
                pos = (round(pos[0]), round(pos[1]))
                if not lay.is_signal(net):
                    blocked.add(pos)
                    continue
                d = t.dir(inst.sym.pins[pn].dir)
                if inst.comp.type == "input":
                    port_x["in"].append(pos[0])
                elif inst.comp.type == "output":
                    port_x["out"].append(pos[0])
                if pos in pins and pins[pos][0] == net:
                    # two pins of one net meet (a part stacked right on a
                    # transistor pin): they are joined already
                    joined.append((pos, net, pins[pos][1], d))
                    continue
                pins[pos] = (net, d)
                nets[net].append(pos)
                sp = (pos[0] + DIRS[d][0], pos[1] + DIRS[d][1])
                if sp in stubs and stubs[sp] != net:
                    report.warnings.append(f"pins of nets '{net}' and '{stubs[sp]}' touch at {sp}")
                stubs[sp] = net
    # a net that is nothing but pins meeting needs no wire, and the exits of
    # those pins point into the other part: drop them
    for pos, net, *dirs in joined:
        if len(nets[net]) == 1:
            for d in dirs:
                sp = (pos[0] + DIRS[d][0], pos[1] + DIRS[d][1])
                if stubs.get(sp) == net:
                    del stubs[sp]
    for p in pins:
        blocked.discard(p)
    for p in stubs:
        blocked.discard(p)

    # Two decoupling parts stacked on one IC rail pin can each emit the same
    # power symbol at the coincident point; keep one copy.
    seen_text = set()
    unique_prims = []
    for prim in prims:
        if isinstance(prim, Text):
            key = (
                prim.s,
                round(prim.pos[0], 6),
                round(prim.pos[1], 6),
                prim.anchor,
                prim.size,
            )
            if key in seen_text:
                continue
            seen_text.add(key)
        unique_prims.append(prim)
    prims = unique_prims

    box = union(
        [prim_box(p, lay.char_w, lay.line_h) for p in prims] + [(x, y, x, y) for x, y in pins]
    )
    margin = 4
    x0, x1 = math.floor(box[0]) - margin, math.ceil(box[2]) + margin
    # no wire runs outside the input or output port columns
    if port_x["in"]:
        x0 = max(x0, min(port_x["in"]))
    if port_x["out"]:
        x1 = min(x1, max(port_x["out"]))
    bounds = (x0, math.floor(box[1]) - margin, x1, math.ceil(box[3]) + margin)
    wired = {n: pts for n, pts in nets.items() if len(pts) >= 2}
    router = Router(bounds, blocked, pins, stubs)
    paths, failed = router.route(
        wired,
        max_rounds=opts.get("_rounds", 6),
        seeds=_bus_trunks(lay, pins, blocked, stubs),
        give_up=opts.get("_give_up", False),
    )
    paths = _apply_cleanup(paths, pins, blocked, stubs, opts)

    report.nets = len(wired)
    wires = {}
    junctions = []
    for net, edges in paths.items():
        segments = _wire_prims(edges, hollow, pins)
        prims += segments
        wires[net] = [list(segment.pts) for segment in segments]
        deg = defaultdict(int)
        for a, b in edges:
            deg[a] += 1
            deg[b] += 1
        for p, k in deg.items():
            if k + (1 if p in pins else 0) >= 3:
                prims.append(Circle(p, 0.14, "black"))
                junctions.append(p)
                report.junctions += 1
        report.wire_length += len(edges)
        report.bends += _bends(edges)
    report.crossings = sum(1 for p, d in router.occ.items() if len(d) >= 2)
    for net, missing in failed.items():
        report.unrouted.append(net)
        pts = nets[net]
        for m in missing:
            other = min(
                (q for q in pts if q != m), key=lambda q: abs(q[0] - m[0]) + abs(q[1] - m[1])
            )
            prims.append(Line([m, other], dashed=True, color="red"))

    bbox = union([prim_box(p, lay.char_w, lay.line_h) for p in prims])
    pad = 0.6
    bbox = (bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad)
    report.width = bbox[2] - bbox[0]
    report.height = bbox[3] - bbox[1]
    return (
        Drawing(prims, bbox, ckt.title, wires, junctions, tuple(sorted(pins))),
        report,
        lay,
    )


def _bus_trunks(lay, pins, blocked=(), stubs=None):
    """Vertical trunks for the bus nets of each column (see Layout._bus_nets):
    one track each, right of the channel, spanning every pin of the net that
    reaches it from either side. Tracks are ordered to cross as few source
    wires (coming from the left) and taps (from the right) as possible."""
    seeds = {}
    for l, nets in sorted(lay.bus.items()):
        col = [n for n in lay.nodes if n.layer == l]
        xs = [
            p[0]
            for p, (net, d) in pins.items()
            if d == "L"
            and any(
                n.x + n.box[0] - 1 <= p[0] <= n.x + n.box[2] + 1
                and n.y + n.box[1] <= p[1] <= n.y + n.box[3]
                for n in col
            )
        ]
        if not xs:
            continue
        edge = min(xs)
        span, taps, srcs = {}, {}, {}
        for net in nets:
            pts = [p for p, (n, d) in pins.items() if n == net]
            taps[net] = [p[1] for p in pts if p[0] >= edge]
            srcs[net] = [p[1] for p in pts if p[0] < edge]
            ys = taps[net] + srcs[net]
            span[net] = (min(ys), max(ys))

        def cost(y, lo, hi):
            # crossing a trunk is fine; meeting its end (a corner) forces a detour
            return 1 if lo < y < hi else 6 if y in (lo, hi) else 0

        def crossings(order):
            # order[0] is nearest the column; later trunks lie further left
            c = 0
            for j, net in enumerate(order):
                for k, other in enumerate(order):
                    lo, hi = span[other]
                    if k < j:
                        c += sum(cost(y, lo, hi) for y in taps[net])
                    elif k > j:
                        c += sum(cost(y, lo, hi) for y in srcs[net])
            return c

        if len(nets) <= 6:
            best = min(itertools.permutations(nets), key=lambda o: (crossings(o), o))
        else:
            best = sorted(nets, key=lambda n: (sum(span[n]), n))
        for j, net in enumerate(best):
            x = edge - 2 - j
            lo, hi = span[net]
            seeds[net] = [(x, y) for y in range(lo, hi + 1)]
    seeds.update(_bias_trunks(lay, pins, blocked, stubs or {}))
    return seeds


def _bias_trunks(lay, pins, blocked, stubs):
    """One trunk for a declared bias net that otherwise becomes a point-to-point
    detour across regions (board ``bus_nets``).

    The trunk is an L: a run along the row that most pins share, then a run down
    the column of the sink, so every pin taps it orthogonally and the net reads
    as one bus instead of a staircase. Only a fully clear trunk is used; the
    router falls back to its normal tree otherwise.
    """
    seeds = {}
    for net in sorted(getattr(lay, "declared_bus", ())):
        pts = [(p, d) for p, (n, d) in pins.items() if n == net]
        if len(pts) < 3:
            continue
        att = [(p[0] + DIRS[d][0], p[1] + DIRS[d][1]) for p, d in pts]
        trunk = _bias_backbone(net, att, blocked, pins, stubs)
        if trunk:
            seeds[net] = trunk
    return seeds


def _bias_backbone(net, att, blocked, pins, stubs):
    """Pick the cheapest clear L-shaped trunk through the net's attachment
    points. A point is usable when no body, pin or foreign stub sits on it."""

    def clear(q):
        return q not in blocked and q not in pins and stubs.get(q) in (None, net)

    xs = sorted({a[0] for a in att})
    ys = sorted({a[1] for a in att})
    xlo = xs[0]
    xhi = xs[-1]
    yhi = ys[-1]
    cand_x = sorted({x + d for x in xs for d in (-1, 0, 1) if xlo <= x + d <= xhi})
    cand_y = sorted({y + d for y in ys for d in (-1, 0, 1)})
    best = None
    for bx in cand_x:
        for by in cand_y:
            hx0, hx1 = sorted((xlo, bx))
            vy0, vy1 = sorted((by, yhi))
            path = [(x, by) for x in range(hx0, hx1 + 1)]
            path += [(bx, y) for y in range(vy0, vy1 + 1) if y != by or bx != hx1]
            if len(path) < 2 or any(not clear(q) for q in path):
                continue
            cost = sum(min(abs(a[0] - q[0]) + abs(a[1] - q[1]) for q in path) for a in att)
            corners = 0
            prev_dir = None
            for a, b in zip(path, path[1:]):
                step = (b[0] - a[0], b[1] - a[1])
                direction = (
                    (step[0] > 0) - (step[0] < 0),
                    (step[1] > 0) - (step[1] < 0),
                )
                if prev_dir is not None and direction != prev_dir:
                    corners += 1
                prev_dir = direction
            key = (cost + 8 * corners, len(path), by, bx)
            if best is None or key < best[0]:
                best = (key, path)
    return best[1] if best else None


def _apply_cleanup(paths, pins, blocked, stubs, opts):
    if not opts.get("_cleanup"):
        return paths
    return _clean_paths(paths, pins, blocked, stubs)


def _clean_paths(paths, pins, blocked, stubs):
    """Routability-guarded cleanup of the routed trees (L5).

    Collinear runs merge, overlapping parallel duplicates collapse, and a
    one-grid step between two runs is straightened into a single bend when the
    new span is clear. Each net is only replaced when all its pins stay
    connected; otherwise its routed edges are kept untouched. This removes
    JOG/U-turn clutter without ever breaking a net."""
    pin_by_net = defaultdict(set)
    for point, (net, _d) in pins.items():
        pin_by_net[net].add(point)
    foreign_h = set()
    foreign_v = set()
    for edges in paths.values():
        for a, b in edges:
            target = foreign_h if a[1] == b[1] else foreign_v
            target.update(_span(a, b))
    out = {}
    for net, edges in paths.items():
        own_h = set()
        own_v = set()
        for a, b in edges:
            target = own_h if a[1] == b[1] else own_v
            target.update(_span(a, b))
        cleaned = _clean_net(
            net,
            edges,
            pin_by_net.get(net, set()),
            blocked,
            pins,
            stubs,
            foreign_h - own_h,
            foreign_v - own_v,
        )
        out[net] = cleaned if cleaned is not None else edges
    return out


def _clean_net(net, edges, net_pins, blocked, pins, stubs, foreign_h, foreign_v):
    segments = _segments(edges)
    segments = _merge_runs(segments)
    segments = _straighten_steps(
        net, segments, net_pins, blocked, pins, stubs, foreign_h, foreign_v
    )
    segments = _lengthen_t_stems(
        net, segments, net_pins, blocked, pins, stubs, foreign_h, foreign_v
    )
    segments = _prune_dangling(segments, net_pins)
    cleaned = _segments_to_edges(segments)
    if not _pins_connected(cleaned, net_pins):
        return None
    return cleaned


def _segments(edges):
    return _merge_runs([(tuple(a), tuple(b)) for a, b in edges])


def _segments_to_edges(segments):
    edges = []
    for a, b in segments:
        edges.extend(zip(_span(a, b), _span(a, b)[1:], strict=False))
    return edges


def _span(a, b):
    """Every integer point from a to b inclusive."""
    dx = (b[0] > a[0]) - (b[0] < a[0])
    dy = (b[1] > a[1]) - (b[1] < a[1])
    x, y = a
    points = [(x, y)]
    while (x, y) != b:
        x += dx
        y += dy
        points.append((x, y))
    return points


def _merge_runs(segments):
    """Union collinear segments that touch or overlap into maximal runs."""
    horizontal = defaultdict(list)
    vertical = defaultdict(list)
    for a, b in segments:
        if a[1] == b[1]:
            horizontal[a[1]].append(sorted((a[0], b[0])))
        elif a[0] == b[0]:
            vertical[a[0]].append(sorted((a[1], b[1])))
    merged = []
    for y, spans in horizontal.items():
        for lo, hi in _union(spans):
            merged.append(((lo, y), (hi, y)))
    for x, spans in vertical.items():
        for lo, hi in _union(spans):
            merged.append(((x, lo), (x, hi)))
    return merged


def _union(spans):
    spans = sorted(spans)
    runs = []
    for lo, hi in spans:
        if runs and lo <= runs[-1][1]:
            runs[-1][1] = max(runs[-1][1], hi)
        else:
            runs.append([lo, hi])
    return [(lo, hi) for lo, hi in runs]


def _avoidable_short(segments, net_pins):
    return sum(
        1
        for a, b in segments
        if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 2 and a not in net_pins and b not in net_pins
    )


def _prune_dangling(segments, net_pins):
    """Drop dead-end branches that touch neither a pin nor another wire."""
    edges = {
        tuple(sorted((a, b)))
        for seg_a, seg_b in segments
        for a, b in zip(_span(seg_a, seg_b), _span(seg_a, seg_b)[1:], strict=False)
    }
    changed = True
    while changed:
        changed = False
        coverage = defaultdict(int)
        for a, b in edges:
            coverage[a] += 1
            coverage[b] += 1
        kept = set()
        for a, b in edges:
            if (a not in net_pins and coverage[a] == 1) or (b not in net_pins and coverage[b] == 1):
                changed = True
                continue
            kept.add((a, b))
        edges = kept
    degree = defaultdict(int)
    for a, b in edges:
        degree[a] += 1
        degree[b] += 1
    horizontal = defaultdict(list)
    vertical = defaultdict(list)
    for a, b in edges:
        if a[1] == b[1]:
            horizontal[a[1]].append((min(a[0], b[0]), max(a[0], b[0])))
        else:
            vertical[a[0]].append((min(a[1], b[1]), max(a[1], b[1])))
    out = []
    for y, spans in horizontal.items():
        spans.sort()
        start = prev = spans[0][0]
        prev = spans[0][1]
        for lo, hi in spans[1:]:
            point = (lo, y)
            if lo == prev and point not in net_pins and degree[point] == 2:
                prev = hi
                continue
            out.append(((start, y), (prev, y)))
            start, prev = lo, hi
        out.append(((start, y), (prev, y)))
    for x, spans in vertical.items():
        spans.sort()
        start = spans[0][0]
        prev = spans[0][1]
        for lo, hi in spans[1:]:
            point = (x, lo)
            if lo == prev and point not in net_pins and degree[point] == 2:
                prev = hi
                continue
            out.append(((x, start), (x, prev)))
            start, prev = lo, hi
        out.append(((x, start), (x, prev)))
    return out


def _jog_rewrites(a, b, oa, ob):
    if a[0] == b[0]:
        bends = [(ob[0], a[1]), (oa[0], b[1])]
        for bend in bends:
            yield [(oa, bend), (bend, ob)]
        for row in range(min(a[1], b[1]) - 4, max(a[1], b[1]) + 5):
            if row in (a[1], b[1]):
                continue
            yield [(oa, (oa[0], row)), ((oa[0], row), (ob[0], row)), ((ob[0], row), ob)]
    else:
        bends = [(a[0], ob[1]), (b[0], oa[1])]
        for bend in bends:
            yield [(oa, bend), (bend, ob)]
        for col in range(min(a[0], b[0]) - 4, max(a[0], b[0]) + 5):
            if col in (a[0], b[0]):
                continue
            yield [(oa, (col, oa[1])), ((col, oa[1]), (col, ob[1])), ((col, ob[1]), ob)]


def _straighten_steps(net, segments, net_pins, blocked, pins, stubs, foreign_h, foreign_v):
    """Replace a one-grid H(1)V(1)H(1) step with a clear single-bend or detour."""
    for _ in range(len(segments) + 1):
        current = (_avoidable_short(segments, net_pins), len(segments))
        best = None
        for index, (a, b) in enumerate(segments):
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) != 1:
                continue
            others = segments[:index] + segments[index + 1 :]
            ja = [seg for seg in others if _perpendicular(seg, (a, b)) and a in seg]
            jb = [seg for seg in others if _perpendicular(seg, (a, b)) and b in seg]
            if len(ja) != 1 or len(jb) != 1:
                continue
            ha, hb = ja[0], jb[0]
            oa = ha[1] if ha[0] == a else ha[0]
            ob = hb[1] if hb[0] == b else hb[0]
            base = [seg for seg in segments if seg not in (ha, hb, (a, b))]
            for spans in _jog_rewrites(a, b, oa, ob):
                if any(_degenerate(span) for span in spans):
                    continue
                if not _clear_spans(
                    spans, {a, b, oa, ob}, net, blocked, pins, stubs, foreign_h, foreign_v
                ):
                    continue
                candidate = _prune_dangling(base + spans, net_pins)
                if not _pins_connected(_segments_to_edges(candidate), net_pins):
                    continue
                key = (_avoidable_short(candidate, net_pins), len(candidate))
                if key < current and (best is None or key < best[0]):
                    best = (key, candidate)
        if best is None:
            break
        segments = best[1]
    return segments


def _on_segment(point, seg):
    (x0, y0), (x1, y1) = seg
    x, y = point
    if x0 == x1 == x:
        return min(y0, y1) <= y <= max(y0, y1)
    if y0 == y1 == y:
        return min(x0, x1) <= x <= max(x0, x1)
    return False


def _lengthen_t_stems(net, segments, net_pins, blocked, pins, stubs, foreign_h, foreign_v):
    """Move the corner of a one-grid T-branch one grid outward.

    A one-grid stem leaving the interior of a vertical/horizontal run and
    turning into a parallel run is legal geometry but an avoidable short
    segment (SEG-01). Sliding the corner run one grid along the stem lengthens
    the stem, while the run's far end stays on the perpendicular wire it
    already joined; pruning trims the released end.
    """
    for _ in range(len(segments) + 1):
        current = (_avoidable_short(segments, net_pins), len(segments))
        best = None
        for index, seg in enumerate(segments):
            a, b = seg
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) != 1:
                continue
            if a in net_pins or b in net_pins:
                continue
            others = segments[:index] + segments[index + 1 :]
            for end, anchor in ((a, b), (b, a)):
                attached = [
                    j
                    for j, other in enumerate(others)
                    if _perpendicular(other, seg) and end in other
                ]
                if len(attached) != 1:
                    continue
                h_index = attached[0]
                foot = others[h_index]
                cross = [
                    other
                    for other in others
                    if other is not foot
                    and _perpendicular(other, seg)
                    and anchor not in other
                    and _on_segment(anchor, other)
                ]
                if len(cross) != 1:
                    continue
                dx, dy = end[0] - anchor[0], end[1] - anchor[1]
                end2 = (end[0] + dx, end[1] + dy)
                stem = (anchor, end2)
                moved = (
                    (foot[0][0] + dx, foot[0][1] + dy),
                    (foot[1][0] + dx, foot[1][1] + dy),
                )
                base = [other for j, other in enumerate(others) if j != h_index]
                if not _clear_spans(
                    [stem, moved], {a, b}, net, blocked, pins, stubs, foreign_h, foreign_v
                ):
                    continue
                candidate = _prune_dangling(_merge_runs(base + [stem, moved]), net_pins)
                if not _pins_connected(_segments_to_edges(candidate), net_pins):
                    continue
                key = (_avoidable_short(candidate, net_pins), len(candidate))
                if key < current and (best is None or key < best[0]):
                    best = (key, candidate)
        if best is None:
            break
        segments = best[1]
    return segments


def _perpendicular(seg, jog):
    return (seg[0][0] == seg[1][0]) != (jog[0][0] == jog[1][0])


def _degenerate(seg):
    return seg[0] == seg[1]


def _clear_spans(spans, ends, net, blocked, pins, stubs, foreign_h, foreign_v):
    """The new spans are clear of bodies, foreign pins, stubs and parallel
    foreign wires. Endpoints that already carried the net stay allowed, and
    crossing another pin of the same net keeps that net's connectivity intact;
    a perpendicular wire crossing stays a plain crossing (no junction)."""
    for seg in spans:
        horizontal = seg[0][1] == seg[1][1]
        blocked_parallel = foreign_h if horizontal else foreign_v
        for q in _span(*seg):
            if q in ends:
                continue
            if q in pins:
                if pins[q][0] != net:
                    return False
                continue
            if q in blocked or q in blocked_parallel:
                return False
            if stubs.get(q) not in (None, net):
                return False
    return True


def _pins_connected(edges, net_pins):
    if len(net_pins) < 2:
        return True
    adjacency = defaultdict(set)
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    pins = list(net_pins)
    if any(p not in adjacency for p in pins):
        return False
    seen = {pins[0]}
    stack = [pins[0]]
    while stack:
        for nxt in adjacency[stack.pop()]:
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return all(p in seen for p in pins)


def _box_line(body):
    x0, y0, x1, y1 = body
    return Line([(x0, y0), (x1, y1)])


def _wire_prims(edges, hollow=None, pins=None):
    """Merge unit edges into maximal straight segments, stopping short of the
    rim of any open terminal circle a segment ends in and splitting at any pin
    the run passes through (a wire never runs through a pin interior)."""
    horiz = defaultdict(set)
    vert = defaultdict(set)
    for a, b in edges:
        if a[1] == b[1]:
            horiz[a[1]].add(min(a[0], b[0]))
        else:
            vert[a[0]].add(min(a[1], b[1]))
    pin_points = set(pins or ())
    out = []
    hollow = hollow or {}
    for y, xs in horiz.items():
        for s, e in _runs(xs):
            a, b = s, e + 1
            cuts = sorted(q for q in range(a + 1, b) if (q, y) in pin_points)
            for lo, hi in _cut_run(a, b, cuts):
                lo += hollow.get((lo, y), 0)
                hi -= hollow.get((hi, y), 0)
                out.append(Line([(lo, y), (hi, y)]))
    for x, ys in vert.items():
        for s, e in _runs(ys):
            a, b = s, e + 1
            cuts = sorted(q for q in range(a + 1, b) if (x, q) in pin_points)
            for lo, hi in _cut_run(a, b, cuts):
                lo += hollow.get((x, lo), 0)
                hi -= hollow.get((x, hi), 0)
                out.append(Line([(x, lo), (x, hi)]))
    return out


def _cut_run(a, b, cuts):
    edges = [a, *cuts, b]
    return list(zip(edges, edges[1:], strict=False))


def _runs(vals):
    vals = sorted(vals)
    runs = []
    for v in vals:
        if runs and runs[-1][1] == v - 1:
            runs[-1][1] = v
        else:
            runs.append([v, v])
    return runs


def _bends(edges):
    dirs = defaultdict(set)
    for a, b in edges:
        o = "h" if a[1] == b[1] else "v"
        dirs[a].add(o)
        dirs[b].add(o)
    return sum(1 for d in dirs.values() if len(d) == 2)


def compile_netlist(text: str, opts=None):
    return build(parse(text), opts)
