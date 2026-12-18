"""The background monitor: Gtk.Application, notifications, optional tray icon."""

from __future__ import annotations

import os
import signal
import time
from typing import Optional

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from ram_guard import APP_ID, autostart, memory, pause, trend  # noqa: E402
from ram_guard.config import Settings  # noqa: E402
from ram_guard.state import log, pid_path  # noqa: E402

NOTIFICATION_ID = "memory"
HOUR = 3600
REMIND_AFTER = 30 * 60


def _load_indicator():
    for name in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(name, "0.1")
            module = __import__("gi.repository", fromlist=[name])
            return getattr(module, name)
        except (ValueError, ImportError, AttributeError):
            continue
    return None


class RamGuardApp(Gtk.Application):
    def __init__(self, settings: Settings, background: bool = False, open_settings: bool = False):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.settings = settings
        self.background = background
        self.open_settings = open_settings
        self.paused_until = pause.load()
        self.renotify_at = 0.0
        self.notified = False
        self.alerting = False
        self.first_activation = True
        self.window = None
        self.settings_dialog = None
        self.indicator = None
        self.tray_pause_items = []
        self.timer_id: Optional[int] = None
        self.history = trend.History()

    # lifecycle

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        self.hold()
        for name, handler in (
            ("show", lambda *_a: self.show_window()),
            ("settings", lambda *_a: self.show_settings()),
            ("later", lambda *_a: self.later()),
            ("reload", lambda *_a: self.reload_settings()),
            ("quit", lambda *_a: self.quit()),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
        # Parameter: seconds to pause, pause.FOREVER_SECONDS for "don't warn again".
        pause_action = Gio.SimpleAction.new("pause", GLib.VariantType.new("x"))
        pause_action.connect("activate", lambda _a, value: self.pause(value.get_int64()))
        self.add_action(pause_action)
        for signum in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, self._on_signal)
        try:
            autostart.ensure_application_entry()
        except OSError as exc:
            log(f"cannot write desktop entry: {exc}")
        self._write_pid()
        self._setup_indicator()
        s = self.settings
        log(
            f"start pid={os.getpid()} ram>{s.ram_threshold}% "
            f"swap>{s.swap_threshold if s.swap_enabled else 'off'} "
            f"psi>{s.psi_threshold if s.psi_enabled else 'off'} "
            f"interval={s.interval}s snooze={s.snooze}s"
        )
        paused = pause.describe(self.paused_until)
        if paused:
            log(paused)
        self._schedule()
        self.check()

    def do_activate(self) -> None:
        first = self.first_activation
        self.first_activation = False
        if first and self.open_settings:
            self.show_settings()
        elif first and self.background:
            return
        else:
            self.show_window()

    def do_shutdown(self) -> None:
        try:
            with open(pid_path(), encoding="ascii") as handle:
                if handle.read().strip() == str(os.getpid()):
                    os.remove(pid_path())
        except OSError:
            pass
        log("stop")
        Gtk.Application.do_shutdown(self)

    def _on_signal(self) -> bool:
        self.quit()
        return GLib.SOURCE_REMOVE

    def _write_pid(self) -> None:
        try:
            os.makedirs(os.path.dirname(pid_path()), exist_ok=True)
            with open(pid_path(), "w", encoding="ascii") as handle:
                handle.write(str(os.getpid()))
        except OSError as exc:
            log(f"cannot write pid file: {exc}")

    # monitoring

    def _schedule(self) -> None:
        if self.timer_id is not None:
            GLib.source_remove(self.timer_id)
        self.timer_id = GLib.timeout_add_seconds(self.settings.interval, self._tick)

    def _tick(self) -> bool:
        self.check()
        return GLib.SOURCE_CONTINUE

    def check(self) -> None:
        try:
            self._check()
        except Exception as exc:  # keep the monitor alive whatever happens
            log(f"check failed: {exc!r}")

    def _check(self) -> None:
        snap = memory.snapshot()
        self.history.add(time.time(), snap.ram_percent, snap.ram_used)
        reasons = memory.alert_reasons(snap, self.settings, alerting=self.alerting)
        window_visible = self.window is not None and self.window.get_visible()
        if window_visible:
            self.window.update_heading(snap, reasons)
        if not reasons:
            # The notification stays until the user picks an option in it.
            if self.alerting:
                self.alerting = False
                log("memory back to normal")
            return
        if not self.alerting:
            log("alert: " + "; ".join(reasons) + f" ({memory.summary(snap)})")
            self.alerting = True
        now = time.time()
        if window_visible or now < self.paused_until:
            return
        if self.notified and now < self.renotify_at:
            return
        self._notify(snap, reasons)
        self.notified = True
        # GNOME does not report a dismissed notification; remind rarely in case it was.
        self.renotify_at = now + REMIND_AFTER

    def _notify(self, snap: memory.Snapshot, reasons) -> None:
        notification = Gio.Notification.new("Memory is running low")
        body = "\n".join(reasons + [memory.summary(snap), "Choose apps to close before the system freezes."])
        notification.set_body(body)
        notification.set_icon(Gio.ThemedIcon.new("dialog-warning"))
        notification.set_priority(Gio.NotificationPriority.URGENT)
        notification.set_default_action("app.show")
        # GNOME shows at most three buttons.
        notification.add_button("Show apps", "app.show")
        notification.add_button_with_target("Pause 1 hour", "app.pause", GLib.Variant("x", HOUR))
        notification.add_button_with_target(
            "Don't warn again", "app.pause", GLib.Variant("x", pause.FOREVER_SECONDS)
        )
        self.send_notification(NOTIFICATION_ID, notification)

    def pause(self, seconds: int) -> None:
        """Pause warnings; seconds < 0 means until resumed."""
        self.paused_until = pause.pause_for(seconds)
        self._withdraw()
        self.alerting = False
        if self.window is not None:
            self.window.hide()
        self._update_indicator()

    def later(self) -> None:
        """Hide the warning for the snooze period, without shortening a longer pause."""
        if self.paused_until - time.time() > self.settings.snooze:
            if self.window is not None:
                self.window.hide()
            return
        self.pause(self.settings.snooze)

    def is_paused(self) -> bool:
        return time.time() < self.paused_until

    def _withdraw(self) -> None:
        self.withdraw_notification(NOTIFICATION_ID)
        self.notified = False

    # windows

    def show_window(self) -> None:
        from ram_guard.ui import ListWindow

        self._withdraw()
        if self.window is None:
            self.window = ListWindow(self)
        snap = memory.snapshot()
        self.window.update_heading(snap, memory.alert_reasons(snap, self.settings, alerting=self.alerting))
        self.window.start_refresh()
        self.window.set_keep_above(True)  # honoured on X11 only
        self.window.present()

    def show_settings(self) -> None:
        from ram_guard.ui import SettingsDialog

        if self.settings_dialog is None:
            parent = self.window if self.window is not None and self.window.get_visible() else None
            self.settings_dialog = SettingsDialog(self, parent)
            self.settings_dialog.connect("destroy", self._on_settings_closed)
        self.settings_dialog.present()

    def _on_settings_closed(self, _dialog) -> None:
        self.settings_dialog = None

    def apply_settings(self, settings: Settings) -> None:
        interval_changed = settings.interval != self.settings.interval
        theme_changed = settings.theme != self.settings.theme
        self.settings = settings
        if interval_changed:
            self._schedule()
            if self.window is not None and self.window.get_mapped():
                self.window._start_timer()
        if theme_changed:
            self.preview_theme(settings.theme)
        log("settings applied")
        self.check()

    def preview_theme(self, name: str) -> None:
        """Show open windows in theme `name` without saving it."""
        from ram_guard import style

        theme = style.get(name)
        if self.window is not None:
            self.window.set_theme(theme)
        if self.settings_dialog is not None:
            self.settings_dialog.set_theme(theme)

    def reload_settings(self) -> None:
        """Re-read settings and the pause state (the CLI changes both on disk)."""
        from ram_guard import config

        self.paused_until = pause.load()
        if self.is_paused():
            self._withdraw()
            self.alerting = False
        self._update_indicator()
        if self.window is not None and self.window.get_visible():
            self.window.update_pause()
        self.apply_settings(config.load())

    # tray

    def _setup_indicator(self) -> None:
        module = _load_indicator()
        if module is None:
            return
        menu = Gtk.Menu()
        self.tray_pause_items = []
        for label, action, value in (
            ("Show apps", "show", None),
            ("Settings", "settings", None),
            ("Pause 1 hour", "pause", GLib.Variant("x", HOUR)),
            ("Don't warn again", "pause", GLib.Variant("x", pause.FOREVER_SECONDS)),
            ("Quit", "quit", None),
        ):
            item = Gtk.MenuItem.new_with_label(label)
            item.connect("activate", lambda _item, name=action, v=value: self.activate_action(name, v))
            menu.append(item)
            if action == "pause":
                self.tray_pause_items.append(item)
        menu.show_all()
        indicator = module.Indicator.new(
            APP_ID, "utilities-system-monitor", module.IndicatorCategory.APPLICATION_STATUS
        )
        indicator.set_status(module.IndicatorStatus.ACTIVE)
        indicator.set_title("RAM Guard")
        indicator.set_menu(menu)
        self.indicator = indicator
        self._update_indicator()

    def _update_indicator(self) -> None:
        if self.indicator is None:
            return
        paused = self.is_paused()
        for item in self.tray_pause_items:
            item.set_visible(not paused)


def is_running() -> bool:
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (APP_ID,)),
            GLib.VariantType.new("(b)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
    except GLib.Error:
        return False
    return bool(reply.unpack()[0])


def remote_action(name: Optional[str]) -> bool:
    """Send an action (or plain activation) to the running monitor.

    Returns False when no monitor is running.
    """
    if not is_running():
        return False
    launcher = Gio.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.IS_LAUNCHER)
    launcher.register(None)
    if name is None:
        launcher.activate()
    else:
        launcher.activate_action(name, None)
    launcher.get_dbus_connection().flush_sync(None)
    return True


def run(settings: Settings, background: bool = False, open_settings: bool = False) -> int:
    app = RamGuardApp(settings, background=background, open_settings=open_settings)
    return app.run(["ram-guard"])
