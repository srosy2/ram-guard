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

from ram_guard import config, memory, pause, swap  # noqa: E402
from ram_guard.apps import App, collect_apps  # noqa: E402
from ram_guard.killer import close_pids  # noqa: E402
from ram_guard.memory import format_bytes  # noqa: E402
from ram_guard.state import log  # noqa: E402

MARGIN = 12


def _boxed(widget: Gtk.Widget) -> None:
    widget.set_margin_top(MARGIN)
    widget.set_margin_bottom(MARGIN)
    widget.set_margin_start(MARGIN)
    widget.set_margin_end(MARGIN)


class ListWindow(Gtk.ApplicationWindow):
    def __init__(self, app) -> None:
        super().__init__(application=app, title="RAM Guard")
        self.app = app
        self.rows: List[App] = []
        self.busy = False
        self.set_default_size(640, 480)
        self.set_icon_name("dialog-warning")
        self.connect("delete-event", self._on_delete)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        _boxed(outer)
        self.add(outer)

        self.heading = Gtk.Label(xalign=0)
        self.heading.set_line_wrap(True)
        outer.pack_start(self.heading, False, False, 0)

        self.pause_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.pause_bar.set_no_show_all(True)
        self.pause_label = Gtk.Label(xalign=0)
        self.pause_label.show()
        resume = Gtk.Button.new_with_label("Resume warnings")
        resume.get_style_context().add_class("suggested-action")
        resume.connect("clicked", lambda _b: self.app.resume())
        resume.show()
        self.pause_bar.pack_start(self.pause_label, True, True, 0)
        self.pause_bar.pack_end(resume, False, False, 0)
        outer.pack_start(self.pause_bar, False, False, 0)

        self.swap_hint = Gtk.Label(xalign=0)
        self.swap_hint.set_line_wrap(True)
        self.swap_hint.set_no_show_all(True)
        outer.pack_start(self.swap_hint, False, False, 0)

        self.store = Gtk.ListStore(bool, str, int, str, str)
        tree = Gtk.TreeView(model=self.store)
        tree.connect("button-press-event", self._on_tree_click)
        tree.connect("row-activated", lambda _t, path, _c: self._toggle(path))
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self._on_toggled)
        column = Gtk.TreeViewColumn("", toggle, active=0)
        column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        column.set_fixed_width(36)
        tree.append_column(column)
        name_column = Gtk.TreeViewColumn("Application", Gtk.CellRendererText(), text=1)
        name_column.set_expand(True)
        tree.append_column(name_column)
        tree.append_column(Gtk.TreeViewColumn("Processes", Gtk.CellRendererText(), text=2))
        mem_column = Gtk.TreeViewColumn("Memory", Gtk.CellRendererText(xalign=1), text=3)
        mem_column.set_alignment(1)
        tree.append_column(mem_column)
        swap_column = Gtk.TreeViewColumn("Swap", Gtk.CellRendererText(xalign=1), text=4)
        swap_column.set_alignment(1)
        tree.append_column(swap_column)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(tree)
        outer.pack_start(scrolled, True, True, 0)

        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        outer.pack_start(self.status, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.settings_button = Gtk.Button.new_with_label("Settings")
        self.refresh_button = Gtk.Button.new_with_label("Refresh")
        self.later_button = Gtk.MenuButton(label="Pause")
        self.later_button.set_menu_model(self._pause_menu())
        self.close_button = Gtk.Button.new_with_label("Close selected")
        self.close_button.get_style_context().add_class("destructive-action")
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
        outer.pack_start(buttons, False, False, 0)

        outer.show_all()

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

    def update_pause(self) -> None:
        text = pause.describe(self.app.paused_until)
        if text and self.app.paused_until == pause.FOREVER:
            text += " RAM Guard keeps running; you can still open this list."
        self.pause_label.set_text(text or "")
        self.pause_bar.set_visible(bool(text))
        self.later_button.set_visible(not text)

    def update_heading(self, snap: memory.Snapshot, reasons: List[str]) -> None:
        title = "; ".join(reasons) if reasons else "Memory is OK"
        self.heading.set_markup(
            f"<b>{GLib.markup_escape_text(title)}</b>\n"
            f"{GLib.markup_escape_text(memory.summary(snap))}"
        )
        self.set_title(f"RAM Guard — {title}")
        self._update_swap(snap)
        self.update_pause()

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
        self.store.clear()
        for row in self.rows:
            swapped = format_bytes(row.swap) if row.swap >= 1024 ** 2 else "—"
            self.store.append([False, row.name, len(row.pids), format_bytes(row.memory), swapped])
        self.status.set_text("Tick the applications you can close.")

    def _on_delete(self, _widget, _event) -> bool:
        self.app.later()
        return True

    def _on_toggled(self, _renderer, path: str) -> None:
        self._toggle(path)

    def _toggle(self, path) -> None:
        if not self.busy:
            self.store[path][0] = not self.store[path][0]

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
        self.update_heading(snap, memory.alert_reasons(snap, self.app.settings))
        self.refresh()
        self.status.set_text("List updated.")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for button in (self.close_button, self.refresh_button, self.later_button, self.free_swap_button):
            button.set_sensitive(not busy)

    def _on_close(self, _button) -> None:
        selected = [row for index, row in enumerate(self.rows) if self.store[index][0]]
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
        self.update_heading(snap, memory.alert_reasons(snap, self.app.settings))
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
        self.update_heading(snap, memory.alert_reasons(snap, self.app.settings))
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
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        save = self.add_button("Save", Gtk.ResponseType.OK)
        save.get_style_context().add_class("suggested-action")
        self.connect("response", self._on_response)
        self.total = psutil.virtual_memory().total
        current = app.settings

        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        _boxed(grid)
        self.get_content_area().add(grid)

        row = 0
        grid.attach(Gtk.Label(label="Warn when RAM is above", xalign=0), 0, row, 2, 1)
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
        self.ram_label = Gtk.Label(xalign=0)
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
        grid.attach(Gtk.Label(label="Check every, seconds", xalign=0), 0, row, 1, 1)
        self.interval_spin = _spin("interval", current.interval)
        grid.attach(self.interval_spin, 1, row, 1, 1)

        row += 1
        grid.attach(Gtk.Label(label="“Later” hides the warning for, minutes", xalign=0), 0, row, 1, 1)
        low, high = config.RANGES["snooze"]
        self.snooze_spin = Gtk.SpinButton.new_with_range(low / 60, high / 60, 1)
        self.snooze_spin.set_value(round(current.snooze / 60))
        grid.attach(self.snooze_spin, 1, row, 1, 1)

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
