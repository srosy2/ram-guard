"""GTK windows: the list of applications and the settings dialog."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import replace
from typing import Dict, List, Optional, Tuple

import gi
import psutil

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from ram_guard import config, memory, pause, style, swap, trend  # noqa: E402
from ram_guard.apps import App, collect_apps  # noqa: E402
from ram_guard.killer import close_pids  # noqa: E402
from ram_guard.memory import format_bytes  # noqa: E402
from ram_guard.state import log  # noqa: E402

MARGIN = 12
WARN_BELOW = 10  # the RAM bar turns amber this many points below the limit
SWAP_WARN = 50.0
MIN_AUTO_REFRESH = 5  # seconds; collecting the list costs a few hundred ms of CPU
STATES = ("ok", "warn", "danger")

COL_TICK, COL_NAME, COL_PROCS, COL_MEM_TEXT, COL_SWAP_TEXT, COL_SHARE = range(6)
COL_MEM, COL_SWAP, COL_KEY, COL_ICON, COL_GROWTH = range(6, 11)


def theme(name: str) -> style.Theme:
    style.install()
    return style.get(name)


def _boxed(widget: Gtk.Widget, margin: int = MARGIN) -> None:
    widget.set_margin_top(margin)
    widget.set_margin_bottom(margin)
    widget.set_margin_start(margin)
    widget.set_margin_end(margin)


def _label(css_class: str, **kwargs) -> Gtk.Label:
    label = Gtk.Label(xalign=0, **kwargs)
    label.set_line_wrap(True)
    label.get_style_context().add_class(css_class)
    return label


def _set_state(widget: Gtk.Widget, state: str) -> None:
    context = widget.get_style_context()
    for name in STATES:
        if name == state:
            context.add_class(name)
        else:
            context.remove_class(name)


def _caps(text: str, look: style.Theme) -> str:
    return text.upper() if look.caps else text


def _theme_color(widget: Gtk.Widget, look: style.Theme, name: str) -> Optional[Gdk.RGBA]:
    found, color = widget.get_style_context().lookup_color(f"{look.name}_{name}")
    return color if found else None


def _fg(widget: Gtk.Widget, alpha: float = 1.0) -> Gdk.RGBA:
    context = widget.get_style_context()
    color = context.get_color(context.get_state())
    color.alpha *= alpha
    return color


def _hex(color: Gdk.RGBA) -> str:
    return "#{:02x}{:02x}{:02x}".format(
        int(color.red * 255), int(color.green * 255), int(color.blue * 255)
    )


_icons: Dict[Tuple[str, str], Gio.Icon] = {}


def app_icon(app: App) -> Gio.Icon:
    """The app's icon from its .desktop file, else one named like its process."""
    cache_key = (app.icon, app.key)
    icon = _icons.get(cache_key)
    if icon is not None:
        return icon
    if app.icon and os.path.isabs(app.icon) and os.path.isfile(app.icon):
        icon = Gio.FileIcon.new(Gio.File.new_for_path(app.icon))
    else:
        names = [app.icon] if app.icon and not os.path.isabs(app.icon) else []
        if app.key.startswith("name:"):
            names.append(app.key[len("name:"):].lower())
        names.append("application-x-executable")
        icon = Gio.ThemedIcon.new_from_names(names)
    _icons[cache_key] = icon
    return icon


class MemoryBar(Gtk.DrawingArea):
    """A horizontal bar: used memory, optionally the part ticked apps would free.

    Colors come from the theme CSS: @<theme>_track, _ok, _warn, _danger, _preview.
    """

    HEIGHT = 10

    def __init__(self) -> None:
        super().__init__()
        self.used = 0.0
        self.preview = 0.0
        self.state = "ok"
        self.look = style.get("")
        self.set_size_request(120, self.HEIGHT)
        self.set_hexpand(True)
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self._on_draw)

    def set_values(self, used: float, preview: float, state: str, look: style.Theme) -> None:
        self.used = min(max(used, 0.0), 1.0)
        self.preview = min(max(preview, 0.0), self.used)
        self.state = state
        self.look = look
        self.queue_draw()

    def _color(self, name: str, fallback: str) -> Gdk.RGBA:
        color = _theme_color(self, self.look, name)
        if color is None:
            color = Gdk.RGBA()
            color.parse(fallback)
        return color

    def _on_draw(self, widget: Gtk.Widget, cr) -> bool:
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        top = (height - self.HEIGHT) / 2
        radius = self.HEIGHT / 2

        def box(x: float, w: float, color: Gdk.RGBA) -> None:
            if w <= 0:
                return
            cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
            cr.rectangle(x, top, w, self.HEIGHT)
            cr.fill()

        cr.save()
        cr.new_sub_path()
        cr.arc(radius, top + radius, radius, 1.5708, 4.7124)
        cr.arc(width - radius, top + radius, radius, 4.7124, 1.5708)
        cr.close_path()
        cr.clip()
        box(0, width, self._color("track", "#444"))
        used = width * self.used
        kept = width * (self.used - self.preview)
        box(0, kept, self._color(self.state, "#888"))
        box(kept, used - kept, self._color("preview", "#5cc8d7"))
        cr.restore()
        return False


class Sparkline(Gtk.DrawingArea):
    """RAM percent over the last minutes, with the warning limit dashed."""

    HEIGHT = 36
    HEADROOM = 5.0  # percent below the lowest reading kept visible

    def __init__(self) -> None:
        super().__init__()
        self.points: List[Tuple[float, float, int]] = []
        self.limit = 90.0
        self.look = style.get("")
        self.set_size_request(120, self.HEIGHT)
        self.set_hexpand(True)
        self.connect("draw", self._on_draw)

    def set_data(self, points, limit: float, look: style.Theme) -> None:
        self.points = list(points)
        self.limit = limit
        self.look = look
        self.queue_draw()

    def _on_draw(self, widget: Gtk.Widget, cr) -> bool:
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        pad = 2
        lowest = min([self.limit] + [percent for _t, percent, _u in self.points])
        floor = max(0.0, lowest - self.HEADROOM)

        def y(percent: float) -> float:
            share = (min(max(percent, floor), 100.0) - floor) / (100.0 - floor)
            return pad + (height - 2 * pad) * (1 - share)

        limit = _theme_color(self, self.look, "limit") or _fg(self, 0.5)
        cr.set_source_rgba(limit.red, limit.green, limit.blue, limit.alpha)
        cr.set_line_width(1)
        cr.set_dash([3, 3])
        cr.move_to(0, round(y(self.limit)) + 0.5)
        cr.line_to(width, round(y(self.limit)) + 0.5)
        cr.stroke()
        cr.set_dash([])
        if len(self.points) < 2:
            return False
        end = self.points[-1][0]
        span = trend.HISTORY_SECONDS

        def x(moment: float) -> float:
            return width * (1 - (end - moment) / span)

        line = _theme_color(self, self.look, "spark") or _fg(self)
        cr.set_source_rgba(line.red, line.green, line.blue, line.alpha)
        cr.set_line_width(1.5)
        first = True
        for moment, percent, _used in self.points:
            if first:
                cr.move_to(x(moment), y(percent))
                first = False
            else:
                cr.line_to(x(moment), y(percent))
        cr.stroke()
        return False


class Meter:
    """Caption, bar, percent and amount for one kind of memory."""

    def __init__(self, grid: Gtk.Grid, row: int, caption: str) -> None:
        self.text = caption
        self.caption = _label("meter-caption", label=caption)
        self.caption.set_line_wrap(False)
        self.bar = MemoryBar()
        self.value = _label("meter-value")
        self.value.set_line_wrap(False)
        self.value.set_xalign(1)
        self.value.set_width_chars(4)
        self.detail = _label("meter-detail")
        self.detail.set_line_wrap(False)
        self.detail.set_xalign(1)
        for column, widget in enumerate((self.caption, self.value, self.bar, self.detail)):
            grid.attach(widget, column, row, 1, 1)

    def widgets(self):
        return (self.caption, self.value, self.bar, self.detail)

    def set_theme(self, look: style.Theme) -> None:
        self.caption.set_text(_caps(self.text, look))

    def show(self, percent: float, used: int, total: int, preview: int, state: str, look: style.Theme) -> None:
        for widget in self.widgets():
            widget.set_visible(True)
            _set_state(widget, state)
        self.value.set_text(f"{percent:.0f}%")
        self.detail.set_text(f"{format_bytes(used)} of {format_bytes(total)}")
        self.bar.set_values(used / total if total else 0.0, preview / total if total else 0.0, state, look)

    def hide(self) -> None:
        for widget in self.widgets():
            widget.set_visible(False)


class ListWindow(Gtk.ApplicationWindow):
    def __init__(self, app) -> None:
        super().__init__(application=app, title="RAM Guard")
        self.app = app
        self.theme = theme(app.settings.theme)
        self.rows: List[App] = []
        self.by_key: Dict[str, App] = {}
        self.growth = trend.Growth()
        self.busy = False
        self.loading = False
        self.loaded = False
        self.generation = 0
        self.destroyed = False
        self.timer_id: Optional[int] = None
        self.snap = None
        self.growing_color = "#f2a33a"
        self.set_default_size(700, 560)
        self.set_icon_name("dialog-warning")
        self.get_style_context().add_class("ram-guard")
        self.connect("delete-event", self._on_delete)
        self.connect("destroy", self._on_destroy)
        self.connect("map", lambda _w: self._start_timer())
        self.connect("unmap", lambda _w: self._stop_timer())
        self.connect("key-press-event", self._on_key)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(outer)

        self.header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.header.set_name("header")
        outer.pack_start(self.header, False, False, 0)
        header_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        _boxed(header_inner, 16)
        self.header.pack_start(header_inner, False, False, 0)

        self.heading = _label("title")
        header_inner.pack_start(self.heading, False, False, 0)
        self.summary = _label("summary")
        self.summary.set_no_show_all(True)
        header_inner.pack_start(self.summary, False, False, 0)

        self.meters = Gtk.Grid(column_spacing=12, row_spacing=6)
        self.meters.get_style_context().add_class("meters")
        self.meters.set_no_show_all(True)
        self.ram_meter = Meter(self.meters, 0, "RAM")
        self.swap_meter = Meter(self.meters, 1, "Swap")
        header_inner.pack_start(self.meters, False, False, 4)

        spark_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.spark = Sparkline()
        self.spark.set_tooltip_text("RAM use over the last 10 minutes; the dashed line is your warning limit.")
        self.spark_label = _label("spark-label")
        self.spark_label.set_line_wrap(False)
        self.spark_label.set_xalign(1)
        self.spark_label.set_width_chars(18)
        spark_row.pack_start(self.spark, True, True, 0)
        spark_row.pack_start(self.spark_label, False, False, 0)
        header_inner.pack_start(spark_row, False, False, 0)

        self.preview_label = _label("preview")
        self.preview_label.set_no_show_all(True)
        header_inner.pack_start(self.preview_label, False, False, 0)

        self.pause_label = _label("hint")
        self.pause_label.set_no_show_all(True)
        header_inner.pack_start(self.pause_label, False, False, 0)

        self.swap_hint = _label("hint")
        self.swap_hint.set_no_show_all(True)
        header_inner.pack_start(self.swap_hint, False, False, 0)

        self.store = Gtk.ListStore(
            bool, str, int, str, str, int,
            GObject.TYPE_INT64, GObject.TYPE_INT64, str, Gio.Icon, str,
        )
        self.store.set_sort_column_id(COL_MEM, Gtk.SortType.DESCENDING)
        tree = Gtk.TreeView(model=self.store)
        self.tree = tree
        tree.get_style_context().add_class("app-list")
        tree.connect("button-press-event", self._on_tree_click)
        tree.connect("row-activated", lambda _t, path, _c: self._toggle(path))
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self._on_toggled)
        column = Gtk.TreeViewColumn("", toggle, active=COL_TICK)
        column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        column.set_fixed_width(40)
        tree.append_column(column)

        self.titled: List[Tuple[Gtk.TreeViewColumn, str]] = []

        def add_column(title: str, renderer, sort: Optional[int], xalign: float = 0, **attrs) -> Gtk.TreeViewColumn:
            col = Gtk.TreeViewColumn(title, renderer, **attrs)
            if sort is not None:
                col.set_sort_column_id(sort)
            col.set_alignment(xalign)
            tree.append_column(col)
            self.titled.append((col, title))
            return col

        name_column = Gtk.TreeViewColumn("Application")
        icon_cell = Gtk.CellRendererPixbuf(stock_size=int(Gtk.IconSize.LARGE_TOOLBAR), xpad=2)
        name_column.pack_start(icon_cell, False)
        name_column.add_attribute(icon_cell, "gicon", COL_ICON)
        name_cell = Gtk.CellRendererText(ypad=6)
        name_column.pack_start(name_cell, True)
        name_column.set_cell_data_func(name_cell, self._name_data)
        name_column.set_sort_column_id(COL_NAME)
        name_column.set_expand(True)
        tree.append_column(name_column)
        self.titled.append((name_column, "Application"))
        add_column("Processes", Gtk.CellRendererText(xalign=1), COL_PROCS, 1, text=COL_PROCS)
        self.share_column = add_column("Share", Gtk.CellRendererProgress(text=""), None, 0, value=COL_SHARE)
        self.share_column.set_min_width(110)
        add_column("Memory", Gtk.CellRendererText(xalign=1), COL_MEM, 1, text=COL_MEM_TEXT)
        add_column("Swap", Gtk.CellRendererText(xalign=1, xpad=8), COL_SWAP, 1, text=COL_SWAP_TEXT)

        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.add(tree)
        outer.pack_start(self.scrolled, True, True, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        footer.set_name("footer")
        _boxed(footer)
        outer.pack_start(footer, False, False, 0)

        self.status = _label("status")
        footer.pack_start(self.status, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.settings_button = Gtk.Button.new_with_label("Settings")
        self.refresh_button = Gtk.Button.new_with_label("Refresh")
        self.refresh_button.set_tooltip_text("Reload the list (Ctrl+R or F5). It also updates by itself.")
        self.later_button = Gtk.MenuButton(label="Pause")
        self.later_button.set_menu_model(self._pause_menu())
        self.later_button.set_tooltip_text("Hide warnings for a while. Esc hides the window until later.")
        self.close_button = Gtk.Button.new_with_label("Close selected")
        self.close_button.get_style_context().add_class("destructive-action")
        self.close_button.set_name("close-button")
        self.close_button.set_tooltip_text("Close the ticked apps (Delete). Space ticks the current row.")
        self.free_swap_button = Gtk.Button.new_with_label("Free swap")
        self.free_swap_button.set_no_show_all(True)
        self.free_swap_button.connect("clicked", self._on_free_swap)
        self.settings_button.connect("clicked", lambda _b: self.app.show_settings())
        self.refresh_button.connect("clicked", self._on_refresh)
        self.close_button.connect("clicked", self._on_close)
        buttons.pack_start(self.settings_button, False, False, 0)
        buttons.pack_start(self.free_swap_button, False, False, 0)
        for button in (self.close_button, self.later_button, self.refresh_button):
            buttons.pack_end(button, False, False, 0)
        footer.pack_start(buttons, False, False, 0)

        outer.show_all()
        self.set_theme(self.theme)

    # theme

    def set_theme(self, look: style.Theme) -> None:
        """Switch the look in place: a style class and a few visibility changes."""
        self.theme = look
        style.set_class(self, look)
        for column, title in self.titled:
            column.set_title(_caps(title, look))
        self.share_column.set_visible(look.share)
        self.ram_meter.set_theme(look)
        self.swap_meter.set_theme(look)
        self.meters.set_visible(look.meters)
        self.summary.set_visible(not look.meters)
        growing = _theme_color(self, look, "growing")
        if growing is not None:
            self.growing_color = _hex(growing)
        self._update_meters()
        self._update_selection()
        self._update_spark()
        self.tree.queue_draw()

    def _name_data(self, _column, cell, model, it, _data) -> None:
        text = GLib.markup_escape_text(model[it][COL_NAME])
        growth = model[it][COL_GROWTH]
        if growth:
            text += f"  <span foreground='{self.growing_color}' size='small'>{GLib.markup_escape_text(growth)}</span>"
        cell.set_property("markup", text)

    # header

    def _pause_menu(self) -> Gio.Menu:
        menu = Gio.Menu()
        minutes = max(1, round(self.app.settings.snooze / 60))
        menu.append(f"Later ({minutes} min)", "app.later")
        for hours in (1, 3, 8):
            item = Gio.MenuItem.new(f"{hours} hour" + ("s" if hours > 1 else ""), None)
            item.set_action_and_target_value("app.pause", GLib.Variant("x", hours * 3600))
            menu.append_item(item)
        forever = Gio.MenuItem.new("Don't warn again", None)
        forever.set_action_and_target_value("app.pause", GLib.Variant("x", pause.FOREVER_SECONDS))
        menu.append_item(forever)
        return menu

    def _reasons(self, snap: memory.Snapshot) -> List[str]:
        return memory.alert_reasons(snap, self.app.settings, alerting=getattr(self.app, "alerting", False))

    def update_pause(self) -> None:
        text = pause.describe(self.app.paused_until)
        self.pause_label.set_text(text or "")
        self.pause_label.set_visible(bool(text))

    def update_heading(self, snap: memory.Snapshot, reasons: List[str]) -> None:
        self.snap = snap
        title = "; ".join(reasons) if reasons else "Memory is OK"
        self.heading.set_text(title)
        self.summary.set_text(memory.summary(snap))
        self.summary.set_visible(not self.theme.meters)
        _set_state(self.header, "danger" if reasons else "ok")
        self.set_title(f"RAM Guard — {title}")
        self._update_meters()
        self._update_spark()
        self._update_swap(snap)
        self.update_pause()

    def _update_spark(self) -> None:
        history = getattr(self.app, "history", None)
        points = history.points if history is not None else []
        self.spark.set_data(points, self.app.settings.ram_threshold, self.theme)
        self.spark_label.set_text(history.describe() if history is not None else "")

    def _selected(self) -> List[App]:
        return [
            self.by_key[row[COL_KEY]]
            for row in self.store
            if row[COL_TICK] and row[COL_KEY] in self.by_key
        ]

    def _update_meters(self) -> None:
        snap = self.snap
        if snap is None or not self.theme.meters:
            return
        limit = self.app.settings.ram_threshold
        if snap.ram_percent > limit:
            state = "danger"
        elif snap.ram_percent > limit - WARN_BELOW:
            state = "warn"
        else:
            state = "ok"
        freed = sum(row.memory for row in self._selected()) if self.theme.preview else 0
        self.ram_meter.show(
            snap.ram_percent, snap.ram_used, snap.ram_total, min(freed, snap.ram_used), state, self.theme
        )
        if snap.swap_total:
            if memory.swap_is_risky(snap, self.app.settings) and snap.swap_percent > self.app.settings.swap_threshold:
                swap_state = "danger"
            elif snap.swap_percent > SWAP_WARN:
                swap_state = "warn"
            else:
                swap_state = "ok"
            self.swap_meter.show(snap.swap_percent, snap.swap_used, snap.swap_total, 0, swap_state, self.theme)
        else:
            self.swap_meter.hide()

    def _update_selection(self) -> None:
        selected = self._selected()
        size = sum(row.memory for row in selected)
        if selected:
            noun = "app" if len(selected) == 1 else "apps"
            self.close_button.set_label(f"Close {len(selected)} {noun} ({format_bytes(size)})")
        else:
            self.close_button.set_label("Close selected")
        self.close_button.set_sensitive(bool(selected) and not self.busy)
        if selected and self.theme.preview:
            self.preview_label.set_text(f"Closing them frees about {format_bytes(size)}.")
        self.preview_label.set_visible(bool(selected) and self.theme.preview)
        self._update_meters()

    def _update_swap(self, snap: memory.Snapshot) -> None:
        if not snap.swap_total or snap.swap_used == 0:
            self.free_swap_button.hide()
            self.swap_hint.hide()
            return
        free = swap.plan(swap_used=snap.swap_used)
        hints = []
        if swap.pkexec() is None:
            hints.append(f"To move swap back to RAM, run: {swap.manual_command()}")
        elif free.possible:
            self.free_swap_button.set_tooltip_text(
                f"Moves {format_bytes(free.swap_used)} from swap back to RAM. Asks for your password."
            )
        else:
            hints.append(
                f"To free swap, first close apps to free {format_bytes(free.shortfall)} more RAM, "
                "then press “Free swap”."
            )
            self.free_swap_button.set_tooltip_text(
                f"Needs {format_bytes(free.needed)} of free RAM, "
                f"{format_bytes(free.available)} is free now."
            )
        advice = swap.advice(snap.swap_total, snap.swap_percent)
        if advice:
            hints.append(advice)
        self.free_swap_button.set_sensitive(not self.busy and free.possible and swap.pkexec() is not None)
        self.free_swap_button.show()
        self.swap_hint.set_text("\n".join(hints))
        self.swap_hint.set_visible(bool(hints))

    # the list

    def start_refresh(self, force: bool = False, announce: bool = False) -> None:
        """Collect the apps in a thread; reading PSS for every process takes a few hundred ms."""
        if self.busy or (self.loading and not force):
            return
        self.generation += 1
        generation = self.generation
        self.loading = True
        if not self.loaded:
            self.status.set_text("Loading apps…")

        def work() -> None:
            try:
                rows = collect_apps()
            except Exception as exc:  # psutil races with exiting processes
                log(f"cannot list apps: {exc!r}")
                rows = None
            GLib.idle_add(self._apply_rows, generation, rows, announce)

        threading.Thread(target=work, name="ram-guard-list", daemon=True).start()

    def _apply_rows(self, generation: int, rows: Optional[List[App]], announce: bool) -> bool:
        if self.destroyed or generation != self.generation:
            return GLib.SOURCE_REMOVE
        self.loading = False
        if rows is None:
            self.status.set_text("Could not read the list of apps.")
            return GLib.SOURCE_REMOVE
        if self.busy:
            return GLib.SOURCE_REMOVE
        ticked = {row[COL_KEY] for row in self.store if row[COL_TICK]}
        current = None
        model, it = self.tree.get_selection().get_selected()
        if it is not None:
            current = model[it][COL_KEY]
        adjustment = self.scrolled.get_vadjustment()
        position = adjustment.get_value()

        self.rows = rows
        self.by_key = {row.key: row for row in rows}
        self.growth.update(((row.key, row.memory) for row in rows), time.time())
        total = self.snap.ram_total if self.snap else psutil.virtual_memory().total
        self.store.clear()
        for row in rows:
            swapped = format_bytes(row.swap) if row.swap >= 1024 ** 2 else "—"
            share = min(100, round(row.memory * 100 / total)) if total else 0
            rate = self.growth.growing(row.key)
            it = self.store.append([
                row.key in ticked, row.name, len(row.pids), format_bytes(row.memory), swapped, share,
                row.memory, row.swap, row.key, app_icon(row), trend.describe_rate(rate) if rate else "",
            ])
            if row.key == current:
                self.tree.get_selection().select_iter(it)
        def restore_scroll() -> bool:
            adjustment.set_value(position)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(restore_scroll)

        if announce:
            self.status.set_text("List updated.")
        elif not self.loaded:
            self.status.set_text("Tick the applications you can close.")
        self.loaded = True
        self._update_selection()
        return GLib.SOURCE_REMOVE

    def _start_timer(self) -> None:
        self._stop_timer()
        seconds = max(int(self.app.settings.interval), MIN_AUTO_REFRESH)
        self.timer_id = GLib.timeout_add_seconds(seconds, self._on_timer)

    def _stop_timer(self) -> None:
        if self.timer_id is not None:
            GLib.source_remove(self.timer_id)
            self.timer_id = None

    def _on_timer(self) -> bool:
        self.start_refresh()
        return GLib.SOURCE_CONTINUE

    def _on_destroy(self, _widget) -> None:
        self.destroyed = True
        self._stop_timer()

    def _on_delete(self, _widget, _event) -> bool:
        self.app.later()
        return True

    def _on_key(self, _widget, event) -> bool:
        key = event.keyval
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if key in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete):
            if self.close_button.get_sensitive():
                self._on_close(None)
            return True
        if key == Gdk.KEY_F5 or (ctrl and key in (Gdk.KEY_r, Gdk.KEY_R)):
            self._on_refresh(None)
            return True
        if key == Gdk.KEY_Escape:
            self.app.later()
            return True
        if key == Gdk.KEY_space and self.tree.is_focus():
            path, _column = self.tree.get_cursor()
            if path is not None:
                self._toggle(path)
            return True
        return False

    def _on_toggled(self, _renderer, path: str) -> None:
        self._toggle(path)

    def _toggle(self, path) -> None:
        if not self.busy:
            self.store[path][COL_TICK] = not self.store[path][COL_TICK]
            self._update_selection()

    def _on_tree_click(self, tree: Gtk.TreeView, event) -> bool:
        """A click anywhere on a row ticks it, not only on the check box."""
        if event.button != 1 or event.window != tree.get_bin_window():
            return False
        if event.type == Gdk.EventType._2BUTTON_PRESS:
            return True  # two clicks are two toggles; keep the double click from toggling a third time
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        hit = tree.get_path_at_pos(int(event.x), int(event.y))
        if hit is None:
            return False
        path = hit[0]
        tree.grab_focus()
        tree.set_cursor(path, None, False)
        self._toggle(path)
        return True

    def _on_refresh(self, _button) -> None:
        if self.busy:
            return
        snap = memory.snapshot()
        self.update_heading(snap, self._reasons(snap))
        self.start_refresh(force=True, announce=True)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for button in (self.refresh_button, self.later_button, self.free_swap_button):
            button.set_sensitive(not busy)
        self._update_selection()

    def _on_close(self, _button) -> None:
        selected = self._selected()
        if not selected or self.busy:
            self.status.set_text("Nothing selected.")
            return
        self._set_busy(True)
        self.status.set_text("Closing selected applications…")
        names = ", ".join(row.name for row in selected)
        pids = [pid for row in selected for pid in row.pids]
        estimate = sum(row.memory for row in selected)
        before = psutil.virtual_memory().available

        def work() -> None:
            closed, failed = close_pids(pids)
            freed = max(0, psutil.virtual_memory().available - before)
            if freed < 1024 * 1024:
                freed = estimate if closed else 0
            GLib.idle_add(self._on_closed, names, closed, failed, freed)

        threading.Thread(target=work, name="ram-guard-close", daemon=True).start()

    def _on_free_swap(self, _button) -> None:
        free = swap.plan()
        if not free.possible:
            self._refresh_all()
            return
        self._set_busy(True)
        self.status.set_text(
            f"Moving {format_bytes(free.swap_used)} from swap back to RAM… This can take a minute."
        )

        def work() -> None:
            ok, message = swap.free_swap()
            GLib.idle_add(self._on_swap_freed, ok, message)

        threading.Thread(target=work, name="ram-guard-swap", daemon=True).start()

    def _on_swap_freed(self, ok: bool, message: str) -> bool:
        log(message)
        self._set_busy(False)
        self._refresh_all()
        self.status.set_text(message)
        return GLib.SOURCE_REMOVE

    def _refresh_all(self) -> None:
        snap = memory.snapshot()
        self.update_heading(snap, self._reasons(snap))
        self.start_refresh(force=True)

    def _on_closed(self, names: str, closed: List[int], failed: List[int], freed: int) -> bool:
        if self.destroyed:
            return GLib.SOURCE_REMOVE
        if closed and not failed:
            message = "Closed: {names}. Freed {size}.".format(names=names, size=format_bytes(freed))
        elif closed:
            message = "Closed: {names}. Freed {size}. Some processes could not be stopped.".format(
                names=names, size=format_bytes(freed)
            )
        else:
            message = "Could not close: {names}.".format(names=names)
        log(message)
        self._set_busy(False)
        self._refresh_all()
        self.status.set_text(message)
        return GLib.SOURCE_REMOVE


def _spin(key: str, value: float, step: float = 1) -> Gtk.SpinButton:
    low, high = config.RANGES[key]
    spin = Gtk.SpinButton.new_with_range(low, high, step)
    spin.set_value(value)
    return spin


class SettingsDialog(Gtk.Dialog):
    def __init__(self, app, parent=None) -> None:
        super().__init__(title="RAM Guard settings", transient_for=parent, modal=False)
        self.app = app
        self.set_icon_name("preferences-system")
        look = theme(app.settings.theme)
        self.get_style_context().add_class("ram-guard")
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        save = self.add_button("Save", Gtk.ResponseType.OK)
        save.get_style_context().add_class("suggested-action")
        self.connect("response", self._on_response)
        self.total = psutil.virtual_memory().total
        current = app.settings
        self.sections: List[Tuple[Gtk.Label, str]] = []

        grid = Gtk.Grid(column_spacing=16, row_spacing=10)
        _boxed(grid, 18)
        self.get_content_area().add(grid)

        def section(row: int, text: str, first: bool = False) -> None:
            label = _label("section-title", label=text)
            if not first:
                label.set_margin_top(10)
            grid.attach(label, 0, row, 2, 1)
            self.sections.append((label, text))

        row = 0
        section(row, "When to warn", first=True)
        row += 1
        grid.attach(Gtk.Label(label="RAM is above", xalign=0), 0, row, 2, 1)
        row += 1
        low, high = config.RANGES["ram_threshold"]
        self.ram_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, 1)
        self.ram_scale.set_value(current.ram_threshold)
        self.ram_scale.set_digits(0)
        self.ram_scale.set_hexpand(True)
        for mark in (60, 70, 80, 90):
            self.ram_scale.add_mark(mark, Gtk.PositionType.BOTTOM, f"{mark}%")
        self.ram_scale.connect("value-changed", self._update_ram_label)
        grid.attach(self.ram_scale, 0, row, 2, 1)
        row += 1
        self.ram_label = _label("hint")
        grid.attach(self.ram_label, 0, row, 2, 1)
        self._update_ram_label(self.ram_scale)

        row += 1
        self.swap_check = Gtk.CheckButton.new_with_label("Also warn when swap is above, %")
        self.swap_check.set_active(current.swap_enabled)
        self.swap_spin = _spin("swap_threshold", current.swap_threshold)
        self.swap_check.connect("toggled", lambda b: self.swap_spin.set_sensitive(b.get_active()))
        self.swap_spin.set_sensitive(current.swap_enabled)
        grid.attach(self.swap_check, 0, row, 1, 1)
        grid.attach(self.swap_spin, 1, row, 1, 1)

        row += 1
        self.psi_check = Gtk.CheckButton.new_with_label(
            "Also warn when the system waits for memory more than, % of time"
        )
        self.psi_check.set_active(current.psi_enabled)
        self.psi_spin = _spin("psi_threshold", current.psi_threshold)
        self.psi_check.connect("toggled", lambda b: self.psi_spin.set_sensitive(b.get_active()))
        self.psi_spin.set_sensitive(current.psi_enabled)
        if memory.read_psi() is None:
            self.psi_check.set_tooltip_text("This kernel does not report memory pressure (PSI).")
        grid.attach(self.psi_check, 0, row, 1, 1)
        grid.attach(self.psi_spin, 1, row, 1, 1)

        row += 1
        section(row, "Timing")
        row += 1
        grid.attach(Gtk.Label(label="Check every, seconds", xalign=0), 0, row, 1, 1)
        self.interval_spin = _spin("interval", current.interval)
        grid.attach(self.interval_spin, 1, row, 1, 1)

        row += 1
        grid.attach(Gtk.Label(label="“Later” hides the warning for, minutes", xalign=0), 0, row, 1, 1)
        low, high = config.RANGES["snooze"]
        self.snooze_spin = Gtk.SpinButton.new_with_range(low / 60, high / 60, 1)
        self.snooze_spin.set_value(round(current.snooze / 60))
        grid.attach(self.snooze_spin, 1, row, 1, 1)

        row += 1
        section(row, "Appearance")
        row += 1
        grid.attach(Gtk.Label(label="Theme", xalign=0), 0, row, 1, 1)
        self.theme_combo = Gtk.ComboBoxText()
        self.theme_combo.set_tooltip_text("Takes effect right away; Cancel goes back to the saved theme.")
        for item in style.THEMES.values():
            self.theme_combo.append(item.name, item.label)
        self.theme_combo.set_active_id(look.name)
        self.theme_combo.connect("changed", self._on_theme_changed)
        grid.attach(self.theme_combo, 1, row, 1, 1)

        self.set_theme(look)
        self.show_all()

    def set_theme(self, look: style.Theme) -> None:
        style.set_class(self, look)
        for label, text in self.sections:
            label.set_text(_caps(text, look))

    def _on_theme_changed(self, combo: Gtk.ComboBoxText) -> None:
        name = combo.get_active_id()
        if not name:
            return
        if hasattr(self.app, "preview_theme"):
            self.app.preview_theme(name)
        else:
            self.set_theme(style.get(name))

    def _update_ram_label(self, scale: Gtk.Scale) -> None:
        percent = scale.get_value()
        self.ram_label.set_text(
            "{percent:.0f}% = {used} of {total}".format(
                percent=percent,
                used=format_bytes(int(self.total * percent / 100)),
                total=format_bytes(self.total),
            )
        )

    def collect(self) -> config.Settings:
        return replace(
            self.app.settings,
            ram_threshold=round(self.ram_scale.get_value()),
            swap_enabled=self.swap_check.get_active(),
            swap_threshold=self.swap_spin.get_value(),
            psi_enabled=self.psi_check.get_active(),
            psi_threshold=self.psi_spin.get_value(),
            interval=int(self.interval_spin.get_value()),
            snooze=int(self.snooze_spin.get_value()) * 60,
            theme=self.theme_combo.get_active_id() or self.app.settings.theme,
        )

    def _on_response(self, _dialog, response: int) -> None:
        if response == Gtk.ResponseType.OK:
            settings = self.collect()
            try:
                path = config.save(settings)
            except OSError as exc:
                log(f"cannot save settings: {exc}")
                self._revert_theme()
            else:
                log(f"settings saved to {path}")
                self.app.apply_settings(settings)
        else:
            self._revert_theme()
        self.destroy()

    def _revert_theme(self) -> None:
        if hasattr(self.app, "preview_theme"):
            self.app.preview_theme(self.app.settings.theme)
