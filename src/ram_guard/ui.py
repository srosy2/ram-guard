"""GTK windows: the list of applications and the settings dialog."""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import List

import gi
import psutil

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from ram_guard import config, memory, pause, style, swap  # noqa: E402
from ram_guard.apps import App, collect_apps  # noqa: E402
from ram_guard.killer import close_pids  # noqa: E402
from ram_guard.memory import format_bytes  # noqa: E402
from ram_guard.state import log  # noqa: E402

MARGIN = 12
WARN_BELOW = 10  # the RAM bar turns amber this many points below the limit
SWAP_WARN = 50.0
STATES = ("ok", "warn", "danger")
_theme = None


def theme(name: str) -> style.Theme:
    """The theme for `name`, switching the screen CSS when it changes."""
    global _theme
    wanted = style.get(name)
    if _theme != wanted:
        style.apply(wanted)
        _theme = wanted
    return _theme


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


class MemoryBar(Gtk.DrawingArea):
    """A horizontal bar: used memory, optionally the part ticked apps would free.

    Colors come from the theme CSS: @rg_track, @rg_ok, @rg_warn, @rg_danger, @rg_preview.
    """

    HEIGHT = 10

    def __init__(self) -> None:
        super().__init__()
        self.used = 0.0
        self.preview = 0.0
        self.state = "ok"
        self.set_size_request(120, self.HEIGHT)
        self.set_hexpand(True)
        self.set_valign(Gtk.Align.CENTER)
        self.get_style_context().add_class("memory-bar")
        self.connect("draw", self._on_draw)

    def set_values(self, used: float, preview: float, state: str) -> None:
        self.used = min(max(used, 0.0), 1.0)
        self.preview = min(max(preview, 0.0), self.used)
        self.state = state
        self.queue_draw()

    def _color(self, name: str, fallback: str) -> Gdk.RGBA:
        found, color = self.get_style_context().lookup_color(name)
        if found:
            return color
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
        box(0, width, self._color("rg_track", "#444"))
        used = width * self.used
        kept = width * (self.used - self.preview)
        box(0, kept, self._color(f"rg_{self.state}", "#888"))
        box(kept, used - kept, self._color("rg_preview", "#5cc8d7"))
        cr.restore()
        return False


class Meter:
    """Caption, bar, percent and amount for one kind of memory."""

    def __init__(self, grid: Gtk.Grid, row: int, caption: str) -> None:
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

    def show(self, percent: float, used: int, total: int, preview: int, state: str) -> None:
        for widget in self.widgets():
            widget.set_visible(True)
            _set_state(widget, state)
        self.value.set_text(f"{percent:.0f}%")
        self.detail.set_text(f"{format_bytes(used)} of {format_bytes(total)}")
        self.bar.set_values(used / total if total else 0.0, preview / total if total else 0.0, state)

    def hide(self) -> None:
        for widget in self.widgets():
            widget.set_visible(False)


class ListWindow(Gtk.ApplicationWindow):
    def __init__(self, app) -> None:
        super().__init__(application=app, title="RAM Guard")
        self.app = app
        self.theme = theme(app.settings.theme)
        self.rows: List[App] = []
        self.busy = False
        self.snap = None
        self.set_default_size(680, 520)
        self.set_icon_name("dialog-warning")
        self.get_style_context().add_class("ram-guard")
        self.get_style_context().add_class(f"theme-{self.theme.name}")
        self.connect("delete-event", self._on_delete)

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
        header_inner.pack_start(self.summary, False, False, 0)

        meters = Gtk.Grid(column_spacing=12, row_spacing=6)
        meters.get_style_context().add_class("meters")
        meters.set_no_show_all(not self.theme.meters)
        self.ram_meter = Meter(meters, 0, "RAM")
        self.swap_meter = Meter(meters, 1, "SWAP" if self.theme.caps else "Swap")
        header_inner.pack_start(meters, False, False, 4)
        self.meters = meters

        self.preview_label = _label("preview")
        self.preview_label.set_no_show_all(True)
        header_inner.pack_start(self.preview_label, False, False, 0)

        self.pause_label = _label("hint")
        self.pause_label.set_no_show_all(True)
        header_inner.pack_start(self.pause_label, False, False, 0)

        self.swap_hint = _label("hint")
        self.swap_hint.set_no_show_all(True)
        header_inner.pack_start(self.swap_hint, False, False, 0)

        self.store = Gtk.ListStore(bool, str, int, str, str, int)
        tree = Gtk.TreeView(model=self.store)
        tree.get_style_context().add_class("app-list")
        tree.connect("button-press-event", self._on_tree_click)
        tree.connect("row-activated", lambda _t, path, _c: self._toggle(path))
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self._on_toggled)
        column = Gtk.TreeViewColumn("", toggle, active=0)
        column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        column.set_fixed_width(40)
        tree.append_column(column)

        def title(text: str) -> str:
            return text.upper() if self.theme.caps else text

        name_cell = Gtk.CellRendererText(ypad=6)
        name_column = Gtk.TreeViewColumn(title("Application"), name_cell, text=1)
        name_column.set_expand(True)
        tree.append_column(name_column)
        tree.append_column(Gtk.TreeViewColumn(title("Processes"), Gtk.CellRendererText(xalign=1), text=2))
        if self.theme.share:
            share = Gtk.CellRendererProgress(text="")
            share_column = Gtk.TreeViewColumn(title("Share"), share, value=5)
            share_column.set_min_width(110)
            tree.append_column(share_column)
        mem_column = Gtk.TreeViewColumn(title("Memory"), Gtk.CellRendererText(xalign=1), text=3)
        mem_column.set_alignment(1)
        tree.append_column(mem_column)
        swap_column = Gtk.TreeViewColumn(title("Swap"), Gtk.CellRendererText(xalign=1, xpad=8), text=4)
        swap_column.set_alignment(1)
        tree.append_column(swap_column)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(tree)
        outer.pack_start(scrolled, True, True, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        footer.set_name("footer")
        _boxed(footer)
        outer.pack_start(footer, False, False, 0)

        self.status = _label("status")
        footer.pack_start(self.status, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.settings_button = Gtk.Button.new_with_label("Settings")
        self.refresh_button = Gtk.Button.new_with_label("Refresh")
        self.later_button = Gtk.MenuButton(label="Pause")
        self.later_button.set_menu_model(self._pause_menu())
        self.close_button = Gtk.Button.new_with_label("Close selected")
        self.close_button.get_style_context().add_class("destructive-action")
        self.close_button.set_name("close-button")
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
        self._update_selection()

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
        self._update_swap(snap)
        self.update_pause()

    def _selected(self) -> List[App]:
        return [row for index, row in enumerate(self.rows) if index < len(self.store) and self.store[index][0]]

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
        self.ram_meter.show(snap.ram_percent, snap.ram_used, snap.ram_total, min(freed, snap.ram_used), state)
        if snap.swap_total:
            if memory.swap_is_risky(snap, self.app.settings) and snap.swap_percent > self.app.settings.swap_threshold:
                swap_state = "danger"
            elif snap.swap_percent > SWAP_WARN:
                swap_state = "warn"
            else:
                swap_state = "ok"
            self.swap_meter.show(snap.swap_percent, snap.swap_used, snap.swap_total, 0, swap_state)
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
        if self.theme.preview:
            if selected:
                self.preview_label.set_text(f"Closing them frees about {format_bytes(size)}.")
            self.preview_label.set_visible(bool(selected))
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

    def refresh(self) -> None:
        if self.busy:
            return
        self.rows = collect_apps()
        total = self.snap.ram_total if self.snap else psutil.virtual_memory().total
        self.store.clear()
        for row in self.rows:
            swapped = format_bytes(row.swap) if row.swap >= 1024 ** 2 else "—"
            share = min(100, round(row.memory * 100 / total)) if total else 0
            self.store.append([False, row.name, len(row.pids), format_bytes(row.memory), swapped, share])
        self.status.set_text("Tick the applications you can close.")
        self._update_selection()

    def _on_delete(self, _widget, _event) -> bool:
        self.app.later()
        return True

    def _on_toggled(self, _renderer, path: str) -> None:
        self._toggle(path)

    def _toggle(self, path) -> None:
        if not self.busy:
            self.store[path][0] = not self.store[path][0]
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
        snap = memory.snapshot()
        self.update_heading(snap, self._reasons(snap))
        self.refresh()
        self.status.set_text("List updated.")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for button in (self.refresh_button, self.later_button, self.free_swap_button):
            button.set_sensitive(not busy)
        self._update_selection()

    def _on_close(self, _button) -> None:
        selected = self._selected()
        if not selected:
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
        self.refresh()

    def _on_closed(self, names: str, closed: List[int], failed: List[int], freed: int) -> bool:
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
        snap = memory.snapshot()
        self.update_heading(snap, self._reasons(snap))
        self.refresh()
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
        self.get_style_context().add_class(f"theme-{look.name}")
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        save = self.add_button("Save", Gtk.ResponseType.OK)
        save.get_style_context().add_class("suggested-action")
        self.connect("response", self._on_response)
        self.total = psutil.virtual_memory().total
        current = app.settings

        grid = Gtk.Grid(column_spacing=16, row_spacing=10)
        _boxed(grid, 18)
        self.get_content_area().add(grid)

        row = 0
        caps = look.caps
        grid.attach(_label("section-title", label="WHEN TO WARN" if caps else "When to warn"), 0, row, 2, 1)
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
        timing = _label("section-title", label="TIMING" if caps else "Timing")
        timing.set_margin_top(10)
        grid.attach(timing, 0, row, 2, 1)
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
        appearance = _label("section-title", label="APPEARANCE" if caps else "Appearance")
        appearance.set_margin_top(10)
        grid.attach(appearance, 0, row, 2, 1)
        row += 1
        grid.attach(Gtk.Label(label="Theme", xalign=0), 0, row, 1, 1)
        self.theme_combo = Gtk.ComboBoxText()
        for item in style.THEMES.values():
            self.theme_combo.append(item.name, item.label)
        self.theme_combo.set_active_id(look.name)
        grid.attach(self.theme_combo, 1, row, 1, 1)

        self.show_all()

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
            else:
                log(f"settings saved to {path}")
                self.app.apply_settings(settings)
        self.destroy()
