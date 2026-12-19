# -*- coding: utf-8 -*-
"""
Telegram Free Packer (`tgf`)
Ultra-compress files or folders into RAR5 (-m5) with AES-256 content + filename encryption (-hp),
automatically keeping a single .rar when <= 1950 MiB or splitting into <2GB volumes for Telegram.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Prompt

from pykuai.core.base import BaseEngine
from pykuai.core.ui import print_error, print_step, print_warning

CONFIG_PATH = Path.home() / ".pykuai" / "tgf.json"
VOLUME_LIMIT_MB = 1950  # Safe margin under Telegram's 2 GB free upload limit

REG_PATHS = (
    r"HKCU\Software\Classes\*\shell\tgf",
    r"HKCU\Software\Classes\Directory\shell\tgf",
)

TGF_HELP_TITLE = "tgf · Telegram Free Packer"
TGF_HELP_TEXT = """[bold #FF9800]Overview[/]
Powered by [bold #00FF00]RAR5[/], [bold #00FF00]tgf[/] ultra-compresses any file or folder with full AES-256 encryption (both file contents and internal filenames via `-hp`), ready for Telegram free cloud storage.

[bold #FF9800]Smart <2GB Rule[/]
• Uses `-ma5 -m5 -v1950m` (Ultra compression + 1950 MB volume threshold).
• If the compressed output fits under 2 GB (only `part1.rar` is produced), it is automatically renamed to a clean single `<name>.rar`.
• If it still exceeds 2 GB after ultra-compression, volumes (`part1.rar`, `part2.rar`, ...) are kept automatically.

[bold #FF9800]Password & Context Menu[/]
• [bold #00FF00]Password[/]: Displayed in plain text for easy verification. Click [bold]Save[/] or [bold]⚡ Pack[/] to persist it in `~/.pykuai/tgf.json`.
• [bold #00FF00]Right-Click[/]: Toggle Windows Explorer context menu (`HKCU`, no admin required) to pack directly into the target's folder.

[bold #FF9800]RAR Engine[/]
Place `Rar.exe` (not `UnRAR.exe`) inside `pykuai/tools/` or install WinRAR.

[bold #FF9800]CLI Usage[/]
• `pykuai tt tgf` — Open interactive Studio
• `pykuai tt tgf <path>` — Pack directly using the saved password
• Shortcuts: `Esc` cancels · `F1` or `?` toggles this guide."""


# ============================================================================================
# Helpers & Config
# ============================================================================================
def _clean_path(raw: str) -> str:
    """Clean dragged/pasted paths including PowerShell `& '...'` prefix and quotes."""
    clean = (raw or "").strip()
    if clean.startswith("& "):
        clean = clean[2:].strip()
    if len(clean) >= 2 and clean[0] == clean[-1] and clean[0] in "\"'":
        clean = clean[1:-1].replace("''", "'") if clean[0] == "'" else clean[1:-1]
    return os.path.expanduser(clean)


def _load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {"password": ""}
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return {"password": str(data.get("password", ""))}
    except Exception:
        return {"password": ""}


def _save_config(password: str) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps({"password": password}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _resolve_rar_binary() -> Optional[str]:
    tools_rar = Path(__file__).resolve().parent.parent / "tools" / "Rar.exe"
    if tools_rar.is_file():
        return str(tools_rar)
    for candidate in (
        r"C:\Program Files\WinRAR\Rar.exe",
        r"C:\Program Files (x86)\WinRAR\Rar.exe",
    ):
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("Rar") or shutil.which("rar")


def _is_menu_installed() -> bool:
    if sys.platform != "win32":
        return False
    res = subprocess.run(["reg", "query", REG_PATHS[0]], capture_output=True)
    return res.returncode == 0


def _set_context_menu(enable: bool) -> bool:
    if sys.platform != "win32":
        return False
    if not enable:
        for key in REG_PATHS:
            subprocess.run(["reg", "delete", key, "/f"], capture_output=True)
        return False
    cmd_val = 'cmd /c tt tgf "%1" && timeout /t 3 || pause'
    for key in REG_PATHS:
        subprocess.run(
            ["reg", "add", key, "/ve", "/d", "tgf (Ultra Pack <2GB)", "/f"],
            capture_output=True,
        )
        subprocess.run(
            ["reg", "add", f"{key}\\command", "/ve", "/d", cmd_val, "/f"],
            capture_output=True,
        )
    return True


def _inspect_target(path_str: str) -> tuple[bool, str]:
    clean = _clean_path(path_str)
    if not clean:
        return False, ""
    target = Path(clean)
    if not target.exists():
        return False, "Not found"
    if target.is_file():
        mb = target.stat().st_size / (1024 * 1024)
        return True, f"✓ File · {mb:.1f} MB"
    if target.is_dir():
        return True, f"✓ Folder · {target.name}"
    return False, "Invalid path"


def _build_rar_cmd(rar_bin: str, password: str, target: Path, archive_base: Path) -> list[str]:
    return [
        rar_bin,
        "a",
        "-ma5",                   # RAR5 (AES-256)
        "-m5",                    # Ultra / Best compression
        f"-hp{password}",         # Encrypt content + filenames
        f"-v{VOLUME_LIMIT_MB}m",  # Split only if compressed output > 1950 MB
        "-ep1",                   # Strip base directory path
        "-r",                     # Recurse subdirectories
        "-y",                     # Assume Yes on prompts
        str(archive_base),
        str(target),
    ]


# ============================================================================================
# Interactive Studio (Cyber-Dark Textual, matching ghv/ifc/ytd)
# ============================================================================================
def _build_tgf_studio_app(initial_path: str = ""):
    from textual.app import ComposeResult
    from textual.containers import Container, Horizontal, VerticalScroll
    from textual.widgets import Button, Input, Static
    from pykuai.core.tui import ActionChip, StudioHeader, ToggleChip, ToolStudioApp

    init_clean = os.path.abspath(_clean_path(initial_path)) if _clean_path(initial_path) else ""
    cfg = _load_config()
    saved_pwd = cfg.get("password", "")
    rar_bin = _resolve_rar_binary()
    rar_note = f"RAR5 Ultra (-m5) · AES-256 (-hp) · ≤{VOLUME_LIMIT_MB} MB Single / >{VOLUME_LIMIT_MB} MB Split"
    if not rar_bin:
        rar_note = "⚠ Rar.exe not found — place Rar.exe in pykuai/tools/ or install WinRAR"

    class TgfStudioApp(ToolStudioApp):
        AUTO_FOCUS = "#src-input"
        HELP_TITLE = TGF_HELP_TITLE
        HELP_TEXT = TGF_HELP_TEXT

        def compose(self) -> ComposeResult:
            ok, status_text = _inspect_target(init_clean)
            status_cls = "status-ok" if ok else ("status-err" if init_clean else "status-dim")
            pwd_cls = "status-ok" if saved_pwd else "status-dim"
            pwd_status = "✓ Saved" if saved_pwd else "Not saved"
            menu_on = _is_menu_installed()

            with Container(id="studio-card"):
                yield StudioHeader.for_tool("tgf", "Telegram Free Packer")
                with VerticalScroll(id="studio-scroll"):
                    with Horizontal(classes="field-header"):
                        yield Static("Target", classes="field-label")
                        yield Static(status_text, id="src-status", classes=status_cls)
                    yield Input(
                        value=init_clean,
                        placeholder="Drop a file or folder, or paste its path",
                        id="src-input",
                        classes="cyber-input",
                    )

                    with Horizontal(classes="field-header"):
                        yield Static("Password", classes="field-label")
                        yield Static(pwd_status, id="pwd-status", classes=pwd_cls)
                    with Horizontal(classes="compact-tight"):
                        yield Input(
                            value=saved_pwd,
                            placeholder="Visible password (encrypts content & filenames)",
                            password=False,
                            id="pwd-input",
                            classes="cyber-slim",
                        )
                        yield ActionChip("Save", variant_class="-preset", id="btn-save-pwd")

                    if sys.platform == "win32":
                        with Horizontal(classes="compact-row option-row"):
                            yield Static("Menu", classes="field-label")
                            yield ToggleChip("Right-Click ON", value=True, active=menu_on, id="menu-on")
                            yield ToggleChip("Right-Click OFF", value=False, active=(not menu_on), id="menu-off")

                    yield Static(rar_note, classes="studio-note" if rar_bin else "status-err", markup=False)

                yield Static("", id="form-error", classes="hidden-err", markup=False)
                with Horizontal(classes="action-bar"):
                    yield ActionChip("⚡ Pack", variant_class="-primary", id="btn-run")
                    yield ActionChip("✕ Cancel", variant_class="-danger", id="btn-cancel")

        def on_mount(self) -> None:
            if init_clean and saved_pwd:
                self.query_one("#btn-run", ActionChip).focus()

        def _set_error(self, message: str = "") -> None:
            err = self.query_one("#form-error", Static)
            err.update(message)
            err.set_classes("shown-err" if message else "hidden-err")

        def _refresh_src_status(self, value: str) -> None:
            ok, msg = _inspect_target(value)
            badge = self.query_one("#src-status", Static)
            badge.update(msg)
            badge.set_classes("status-ok" if ok else ("status-err" if _clean_path(value) else "status-dim"))

        def on_input_changed(self, event: Input.Changed) -> None:
            if event.input.id == "src-input":
                self._refresh_src_status(event.value)
                self._set_error("")
            elif event.input.id == "pwd-input":
                badge = self.query_one("#pwd-status", Static)
                cur = event.value.strip()
                if cur and cur == _load_config().get("password", ""):
                    badge.update("✓ Saved")
                    badge.set_classes("status-ok")
                elif cur:
                    badge.update("Unsaved")
                    badge.set_classes("status-dim")
                else:
                    badge.update("Required")
                    badge.set_classes("status-err")
                self._set_error("")

        def on_input_submitted(self, event: Input.Submitted) -> None:
            if event.input.id == "pwd-input":
                self._save_password_action()
            elif event.input.id == "src-input":
                self._submit()

        def _save_password_action(self) -> None:
            pwd = self.query_one("#pwd-input", Input).value.strip()
            if not pwd:
                self._set_error("Password cannot be empty.")
                self.query_one("#pwd-input", Input).focus()
                return
            _save_config(pwd)
            badge = self.query_one("#pwd-status", Static)
            badge.update("✓ Saved")
            badge.set_classes("status-ok")
            self._set_error("")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            btn = event.button
            bid = btn.id or ""
            self._set_error("")

            if bid == "btn-save-pwd":
                self._save_password_action()
                return
            if bid in ("menu-on", "menu-off"):
                enable = bid == "menu-on"
                state = _set_context_menu(enable)
                self.query_one("#menu-on", ToggleChip).active = state
                self.query_one("#menu-off", ToggleChip).active = not state
                return
            if bid == "btn-run":
                self._submit()
            elif bid == "btn-cancel":
                self.exit(None)

        def _submit(self) -> None:
            src = _clean_path(self.query_one("#src-input", Input).value)
            if not src:
                self._set_error("Drop a file or folder, or paste its path.")
                self.query_one("#src-input", Input).focus()
                return
            ok, msg = _inspect_target(src)
            if not ok:
                self._set_error(f"Invalid target: {msg}")
                self.query_one("#src-input", Input).focus()
                return

            pwd = self.query_one("#pwd-input", Input).value.strip()
            if not pwd:
                self._set_error("Please enter an encryption password.")
                self.query_one("#pwd-input", Input).focus()
                return

            _save_config(pwd)
            self.exit((os.path.abspath(src), pwd))

    return TgfStudioApp()


def _launch_tgf_studio(initial_path: str = "") -> Optional[tuple[str, str]]:
    app = _build_tgf_studio_app(initial_path=initial_path)
    result = app.run(mouse=True)
    sys.stdout.flush()
    return result


# ============================================================================================
# Engine
# ============================================================================================
class TgfEngine(BaseEngine):
    name = "tgf"
    description = "Telegram Free Packer (RAR5)"
    usage = "tt tgf | tt tgf <path>"
    category = "Storage"
    requires = []
    help_text = TGF_HELP_TEXT

    def register_args(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("target", nargs="?", default="", help="File or folder path to pack")

    def run_direct(self, args: argparse.Namespace, console: Console) -> int:
        target = _clean_path(getattr(args, "target", "") or "")
        if not target:
            return self.run_interactive(console)
        pwd = _load_config().get("password", "")
        if not pwd:
            print_error("No password saved. Open `tt tgf` to enter and save a password first.")
            return 1
        return self._pack(os.path.abspath(target), pwd, console)

    def launch_with_path(self, console: Console, path: str) -> int:
        from pykuai.core.tui import is_interactive_tty

        clean = os.path.abspath(_clean_path(path))
        pwd = _load_config().get("password", "")
        if pwd and not is_interactive_tty():
            return self._pack(clean, pwd, console)
        return self.run_interactive(console, initial_path=clean)

    def run_interactive(self, console: Console, initial_path: str = "") -> int:
        from pykuai.core.tui import is_interactive_tty

        if is_interactive_tty():
            selection = _launch_tgf_studio(initial_path=initial_path)
            if not selection:
                console.print("[dim]› Cancelled.[/dim]")
                return 0
            src, pwd = selection
            return self._pack(src, pwd, console)

        if sys.stdin is None or not sys.stdin.isatty():
            print_error("Pass a target path with: pykuai tt tgf <path>")
            return 1

        console.print("[bold #FF9800]Telegram Free Packer (tgf)[/bold #FF9800]")
        try:
            raw_src = initial_path or Prompt.ask("[#10b981]?[/#10b981] Target file or folder path")
            saved_pwd = _load_config().get("password", "")
            pwd = Prompt.ask("[#10b981]?[/#10b981] Password", default=saved_pwd)
        except EOFError:
            print_error("Input ended before parameters were supplied.")
            return 1
        if not pwd.strip():
            print_error("Password cannot be empty.")
            return 1
        _save_config(pwd.strip())
        return self._pack(os.path.abspath(_clean_path(raw_src)), pwd.strip(), console)

    def _pack(self, src_str: str, password: str, console: Console) -> int:
        target = Path(src_str).resolve()
        if not target.exists():
            print_error(f"Path not found: {escape(str(target))}")
            return 1

        rar_bin = _resolve_rar_binary()
        if not rar_bin:
            print_error("Rar.exe not found. Place Rar.exe (not UnRAR.exe) in `pykuai/tools/` or install WinRAR.")
            return 1

        archive_base = target.parent / f"{target.name}.rar"
        for old in target.parent.glob(f"{target.name}*.rar"):
            try:
                old.unlink()
            except OSError:
                pass

        cmd = _build_rar_cmd(rar_bin, password, target, archive_base)
        print_step(f"Ultra-packing via [bold #00FF00]RAR5[/bold #00FF00]: [bold]{escape(target.name)}[/bold]")

        try:
            proc = subprocess.run(cmd, shell=False)
        except KeyboardInterrupt:
            console.print("\n[dim]Packing cancelled.[/dim]")
            return 130
        except OSError as exc:
            print_error(f"Failed to launch Rar.exe: {escape(str(exc))}")
            return 1

        if proc.returncode != 0:
            print_error(f"Rar.exe exited with code {proc.returncode}.")
            return proc.returncode

        part1 = target.parent / f"{target.name}.part1.rar"
        part2 = target.parent / f"{target.name}.part2.rar"
        if part1.exists() and not part2.exists():
            part1.rename(archive_base)

        if archive_base.exists():
            size_mb = archive_base.stat().st_size / (1024 * 1024)
            out_line = f"[bold #00FF00]{escape(str(archive_base))}[/bold #00FF00] [dim]({size_mb:.2f} MB)[/dim]"
            mode_line = f"[bold #FF9800]Single Archive (≤ {VOLUME_LIMIT_MB} MB)[/bold #FF9800]"
        else:
            parts = sorted(target.parent.glob(f"{target.name}.part*.rar"))
            out_line = f"[bold #00FF00]{escape(str(part1))}[/bold #00FF00] [dim]({len(parts)} volumes)[/dim]"
            mode_line = f"[bold #FF9800]Auto-Split ({len(parts)} × {VOLUME_LIMIT_MB} MB)[/bold #FF9800]"

        card = (
            "[bold #00FF00]✅ Packed for Telegram[/bold #00FF00]\n"
            f"  [bold #E0E0E0]Out:[/bold #E0E0E0]    {out_line}\n"
            f"  [bold #E0E0E0]Mode:[/bold #E0E0E0]   {mode_line}\n"
            f"  [bold #E0E0E0]Pass:[/bold #E0E0E0]   [bold #38BDF8]{escape(password)}[/bold #38BDF8]  [dim](AES-256 content + filenames)[/dim]"
        )
        console.print()
        console.print(Panel(card, border_style="#10b981", box=box.ROUNDED, expand=False))
        return 0