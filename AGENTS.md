# AGENTS.md

## Installing RAM Guard for a user

RAM Guard is a per-user GNOME app. Do not use `sudo pip`; do not create a
systemd system service.

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 pipx      # Fedora: sudo dnf install python3-gobject gtk3 pipx
pipx install --system-site-packages ram-guard        # or: git+https://github.com/srosy2/ram-guard.git
ram-guard --install-autostart                        # starts now and at every login
ram-guard --list                                     # verify; closes nothing
```

- `--system-site-packages` is required: GTK bindings come from `python3-gi`.
- If `pipx` puts the binary in `~/.local/bin` and it is not on PATH, run
  `pipx ensurepath` and open a new terminal.
- To change the warning limit: `ram-guard --threshold 80 --save` (50–99).
- To silence warnings: `ram-guard --pause 1h` (or `forever`); undo with `ram-guard --resume`.
- To remove: `ram-guard --uninstall --purge && pipx uninstall ram-guard`.
- Never run `ram-guard` to close applications on the user's behalf; closing is
  always an explicit choice in the window.

## Working on the code

- Layout: `src/ram_guard/` (package), `tests/` (pytest; `test_style.py` is
  skipped without GTK).
- GTK is imported only in `app.py`, `ui.py` and `style.py`; keep `cli.py --list`,
  `config`, `memory`, `apps`, `killer` importable without GTK.
- Themes: `src/ram_guard/themes/<name>.css` plus an entry in `style.THEMES` and
  `config.THEMES`. All themes are loaded at once and switched by the
  `theme-<name>` style class, so every `@define-color` must be prefixed
  `<name>_` (bars and the graph look up `<name>_ok`, `_track`, `_spark`, ...).
- Collecting the app list reads PSS for every process (a few hundred ms);
  keep it off the GTK main thread (`ListWindow.start_refresh`).
- Checks: `ruff check src tests` and `python -m pytest`.
- The interface is English only; there is no translation layer.

- Release: bump `__version__` in `src/ram_guard/__init__.py`, push tag `vX.Y.Z`;
  `.github/workflows/release.yml` builds, publishes to PyPI and attaches
  SHA256SUMS to the GitHub release.
