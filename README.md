# Fawri (فَوري) — Desktop Assistant for Windows

Bilingual (**Arabic & English**) Windows desktop assistant with an always-on floating quick bar (`Alt+Space`), frosted pearl-silver glass UI, silent instant-sync Live voice mode, document automation (PDF / Word / Excel RTL), offline media/PDF/archive tools, system diagnostics, and **61 native Windows tools** with built-in safety (Recycle Bin deletes, automatic file backups, and one-click `Undo`).

## Download
Grab the latest standalone Windows installer (`Fawri-Setup-v*.exe` — no Python required) from **[GitHub Releases](https://github.com/madjedar/fawri/releases/latest)**.

## Quick Start (Source / Developers)
```powershell
python -m pip install -r requirements.txt
python fawri_launcher.py
```

Build the standalone Windows installer locally:
```powershell
.\packaging\build_installer.ps1 -Version "0.2.6"
```

## Safety Net
- File deletions go to the Windows Recycle Bin.
- File overwrites create backups inside `~/.local-agent/backups/`.
- Move/rename/copy/create/organize actions are recorded for one-click `Undo`.
- No `.env` files, API keys, or credentials are bundled in release installers.

## License & Code Signing
- Licensed under the **[MIT License](./LICENSE)**.
- Release signing and privacy policy: **[CODE_SIGNING_POLICY.md](./CODE_SIGNING_POLICY.md)**.
- Automated Windows build workflow: `.github/workflows/windows-build.yml`.
