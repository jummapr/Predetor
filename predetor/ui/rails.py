"""The loop rail: the agent's cycle as a compact state machine.

The widget is mounted but visually removed from the shell. It stays available
so the turn path can keep writing stages and counters, and so tools/tests can
inspect the cycle without a sidebar taking width from the transcript.

It is a plain ``Static`` that ``update()``s a Rich ``Text`` — the same pattern
``HeaderBar``/``StatusBar`` use in ``widgets.py`` — so it adds no rendering
machinery. Deliberately *not* rain-aware: ``RainRichLog`` paints rain inside its
own blank cells because Textual's compositor does not blend widgets across
layers, so a lower layer would simply be hidden.

The rail is comprehension, not information. It tells the operator nothing they
could not read off the transcript; its job is to make the agent's cycle legible
at a glance.
"""

from __future__ import annotations

from collections import deque

from rich.text import Text
from textual.events import MouseDown, MouseMove, MouseUp
from textual.geometry import Offset
from textual.widgets import Static

from ..theme import Palette

# The cycle, in order. `idle` is the resting state between turns.
#
# `hacking` is the one stage that is not part of a turn. A `/bug-hunt` campaign
# is not a turn — it is a run of its own that outlives any single one, and it
# drives its workers itself rather than streaming them through the main agent.
# Without a stage of its own the rail had nothing to show for it and sat on
# IDLE for the whole engagement, which reads as "nothing is happening" while
# ten agents are in fact attacking the target. While it is lit, the per-call
# nodes below are dark — and that is the honest reading: the main agent's cycle
# is genuinely not the thing running.
STAGES: tuple[str, ...] = ("thinking", "calling", "observing", "hacking", "idle")
STAGE_LABEL = {
    "thinking": "THINK",
    "calling": "CALL",
    "observing": "OBSERVE",
    "hacking": "HACK",
    "idle": "IDLE",
}

class RailResizeMixin:
    """Drag a rail's inner border to resize it with the mouse.

    Kept on ``LoopRail`` so the hidden state machine can still be inspected and
    resized by tests; the shell itself no longer gives the rail any width.
    ``RESIZE_EDGE`` names the border carrying the handle. Subclasses call
    ``_init_resize()`` from their own ``__init__``.
    """

    RESIZE_EDGE = "right"
    MIN_WIDTH = 12
    MAX_WIDTH = 48
    DEFAULT_WIDTH = 14
    #: Columns along the inner edge that start a drag.
    RESIZE_GUTTER = 2

    def _init_resize(self) -> None:
        self._rail_width = self.DEFAULT_WIDTH
        self._rail_dragging = False
        self._rail_origin_x = 0
        self._rail_origin_width = self.DEFAULT_WIDTH

    def _rail_handle_at(self, offset: Offset) -> bool:
        """Is *offset* on the draggable edge of this rail?"""
        width = self.size.width or self._rail_width
        if self.RESIZE_EDGE == "right":
            return offset.x >= width - self.RESIZE_GUTTER
        return offset.x < self.RESIZE_GUTTER

    def _apply_rail_width(self, width: int) -> None:
        width = max(self.MIN_WIDTH, min(self.MAX_WIDTH, int(width)))
        self._rail_width = width
        self.styles.width = width

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button != 1 or not self._rail_handle_at(event.offset):
            return
        event.stop()
        # The screen arms a text selection on mouse-down *before* the widget
        # sees the event, so without this a resize drag would end in a
        # TextSelected that copies the whole rail to the clipboard.
        self.screen.clear_selection()
        self._rail_dragging = True
        self._rail_origin_x = event.screen_x
        self._rail_origin_width = self.size.width or self._rail_width
        self.add_class("-resizing")
        self.capture_mouse()

    def on_mouse_move(self, event: MouseMove) -> None:
        if not self._rail_dragging:
            return
        event.stop()
        delta = event.screen_x - self._rail_origin_x
        if self.RESIZE_EDGE == "left":
            delta = -delta
        self._apply_rail_width(self._rail_origin_width + delta)

    def on_mouse_up(self, event: MouseUp) -> None:
        if not self._rail_dragging:
            return
        event.stop()
        self._rail_dragging = False
        self.remove_class("-resizing")
        self.release_mouse()


class LoopRail(RailResizeMixin, Static):
    """The agent's cycle as a four-node state machine, with the active node lit."""

    RESIZE_EDGE = "right"
    MIN_WIDTH = 12
    MAX_WIDTH = 44
    DEFAULT_WIDTH = 14

    DEFAULT_CSS = """
    LoopRail {
        /* Kept mounted so the loop state machine and its callers keep working,
           but kept out of the layout: the shell shows the transcript without
           the left loop sidebar. */
        display: none;
        width: 14;
        height: 100%;
        padding: 0 1;
        border-right: heavy $secondary;
    }
    /* Light the edge while it is being dragged, so the handle is discoverable. */
    LoopRail.-resizing {
        border-right: heavy $accent;
    }
    """

    def __init__(self, palette: Palette, **kwargs) -> None:
        super().__init__(**kwargs)
        self.palette = palette
        self.stage = "idle"
        self.turn = 0
        self.iteration = 0
        self.pulse = False
        #: Live campaign progress, while one is running. ``None`` when no hunt
        #: is up, which is what makes the counter block fall back to turn/iter.
        self.hunt: dict | None = None
        #: Last few stages, newest last — a short breadcrumb of the cycle.
        self.trail: deque[str] = deque(maxlen=6)
        #: Set when the turn stopped at a round cap rather than finishing. A
        #: capped turn and a finished one both end with the stage at ``idle``,
        #: so without this they render identically — which is how a long task
        #: that ran out of rounds looked exactly like one that was done. Held
        #: as a dict so the rail can say which cap and how far it got.
        self.cap: dict | None = None
        self._init_resize()

    def set_stage(self, stage: str) -> None:
        if stage not in STAGE_LABEL:
            return
        if stage != self.stage:
            self.trail.append(stage)
        self.stage = stage
        self.render_rail()

    def set_capped(self, rounds: int, limit: int, hard: bool = False) -> None:
        """Record that the turn stopped at a round cap, and repaint.

        Deliberately *not* cleared by ``set_stage("idle")``: the whole point is
        to outlive the idle transition, so the rail still says the turn was cut
        short after it has gone quiet. Cleared at the start of the next turn.
        """
        self.cap = {"rounds": rounds, "limit": limit, "hard": hard}
        self.render_rail()

    def clear_cap(self) -> None:
        """Forget a previous turn's cap — called when a new turn starts."""
        if self.cap is not None:
            self.cap = None
            self.render_rail()

    def set_counters(self, turn: int, iteration: int) -> None:
        self.turn = turn
        self.iteration = iteration
        self.render_rail()

    def set_hunt(self, wave: int | None = 0, agents: int = 0,
                 done: int = 0) -> None:
        """Show live campaign progress, or clear it by passing ``wave=None``.

        A hunt has no turn and no iteration to report — those belong to the main
        agent, which is not the thing running. What the operator wants from the
        rail mid-campaign is how far in it is and how many agents are working.
        """
        if wave is None:
            self.hunt = None
        else:
            self.hunt = {"wave": wave, "agents": agents, "done": done}
        self.render_rail()

    def tick_pulse(self) -> None:
        """Called on a timer; makes the active node breathe."""
        self.pulse = not self.pulse
        self.render_rail()

    def render_rail(self) -> None:
        self.update(self.rail_text())

    def rail_text(self) -> Text:
        """Build the rail's content, without touching the widget.

        Split out of :meth:`render_rail` so the layout can be asserted without
        a running app: ``update()`` reaches for ``self.app.console``, which
        raises ``NoActiveAppError`` outside one, and the stage list is exactly
        the thing worth testing.
        """
        p = self.palette
        t = Text()
        t.append("LOOP\n\n", style=f"bold {p.accent}")

        for i, stage in enumerate(STAGES):
            active = stage == self.stage
            last = i == len(STAGES) - 1
            # A capped turn is sitting at `idle` but is NOT finished, so the
            # idle node must not read as the resting state. Rendered amber with
            # its own label rather than the dim IDLE, because the two are
            # otherwise indistinguishable — the failure this exists to fix.
            capped_idle = stage == "idle" and self.cap is not None
            if capped_idle:
                mark = "◼"
                style = f"bold {p.amber}"
            elif active:
                # The lit node alternates between two marks so it reads as alive
                # without needing a colour Textual would blend off-palette.
                mark = "◉" if self.pulse else "◎"
                style = f"bold {p.accent}"
            else:
                mark = "○"
                style = p.dim
            t.append(f" {mark} ", style=style)
            t.append("CAPPED" if capped_idle else STAGE_LABEL[stage], style=style)
            t.append("\n")
            if not last:
                # Connector: bright only up to the active node.
                below = STAGES[i + 1] == self.stage
                t.append("  │\n", style=p.accent if below else p.dim)

        t.append("\n")
        if self.hunt is None:
            t.append("turn ", style=p.dim)
            t.append(f"{self.turn}\n", style=p.primary)
            if self.cap is not None:
                # The round count replaces the iteration readout: after a cap
                # the iteration number is the same thing, and what matters is
                # that it hit a limit. `/continue` is named because that is the
                # command that picks the work back up.
                t.append("rounds ", style=p.dim)
                t.append(f"{self.cap['rounds']}\n", style=f"bold {p.amber}")
                t.append("cap ", style=p.dim)
                t.append(f"{self.cap['limit']}\n", style=f"bold {p.amber}")
            else:
                t.append("iter ", style=p.dim)
                t.append(f"{self.iteration}\n", style=p.primary)
        else:
            # A campaign has no turn or iteration to report, so showing the
            # main agent's would be a lie about what is running. Wave and agent
            # count are what is actually moving.
            wave = self.hunt.get("wave") or 0
            agents = self.hunt.get("agents") or 0
            done = self.hunt.get("done") or 0
            t.append("wave ", style=p.dim)
            t.append(f"{wave}\n", style=f"bold {p.accent}")
            t.append("agent ", style=p.dim)
            t.append(f"{done}/{agents}\n" if agents else "-\n", style=p.primary)

        if self.trail:
            t.append("\n")
            t.append("│", style=p.dim)
            t.append("".join(_glyph_for(s) for s in self.trail), style=p.dim)

        return t

    def apply_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.render_rail()

    def on_mount(self) -> None:
        self.render_rail()


def _glyph_for(stage: str) -> str:
    return {"thinking": "▪", "calling": "▸", "observing": "▪",
            "hacking": "◈", "idle": "·"}.get(stage, "·")
