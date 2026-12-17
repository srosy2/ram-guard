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
- To remove: `ram-guard --uninstall --purge && pipx uninstall ram-guard`.
- Never run `ram-guard` to close applications on the user's behalf; closing is
  always an explicit choice in the window.

## Working on the code

- Layout: `src/ram_guard/` (package), `tests/` (pytest, no GTK needed),
  `po/` (translations).
- GTK is imported only in `app.py` and `ui.py`; keep `cli.py --list`, `config`,
  `memory`, `apps`, `killer` importable without GTK.
- Checks: `ruff check src tests` and `python -m pytest`.
- Strings are English and wrapped in `_()`. After changing them:

  ```bash
  xgettext -L Python --from-code=UTF-8 -k_ --package-name=ram-guard -o po/ram-guard.pot src/ram_guard/*.py
  # add translations to RU in po/make_ru.py, then:
  python3 po/make_ru.py
  msgfmt --check -o src/ram_guard/locale/ru/LC_MESSAGES/ram-guard.mo po/ru.po
  ```

- Release: bump `__version__` in `src/ram_guard/__init__.py`, push tag `vX.Y.Z`;
  `.github/workflows/release.yml` builds, publishes to PyPI and attaches
  SHA256SUMS to the GitHub release.
