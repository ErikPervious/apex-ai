from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import winreg
import zipfile

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image, ImageTk
except ImportError:  # pragma: no cover
    Image = None
    ImageTk = None

APP_NAME = "Apex AI"
APP_PUBLISHER = "Paddock 47 / Apex AI"
APP_URL = "https://github.com/ErikPervious/apex-ai"
UNINSTALL_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ApexAI"


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parents[1]


def _read_bundled_version() -> str:
    vf = _bundle_root() / "payload_version.txt"
    if vf.is_file():
        return vf.read_text(encoding="utf-8").strip()
    return "1.0.0"


def _default_install_dir() -> Path:
    # Se ja houver instalacao anterior registrada no Windows, reutiliza o mesmo diretorio automaticamente
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_REG_PATH) as key:
            existing, _ = winreg.QueryValueEx(key, "InstallLocation")
            if isinstance(existing, str) and existing.strip():
                return Path(existing.strip())
    except OSError:
        pass
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "ApexAI"


def _create_windows_shortcut(
    lnk_path: Path,
    target_exe: Path,
    *,
    arguments: str = "",
    icon_path: Path | None = None,
    description: str = "Apex AI — Engenheiro de Corrida para iRacing",
) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    esc = lambda s: str(s).replace("'", "''")
    icon_loc = esc(icon_path if (icon_path and icon_path.is_file()) else target_exe)
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{esc(lnk_path)}'); "
        f"$sc.TargetPath = '{esc(target_exe)}'; "
        f"$sc.WorkingDirectory = '{esc(target_exe.parent)}'; "
        f"$sc.Arguments = '{esc(arguments)}'; "
        f"$sc.IconLocation = '{icon_loc},0'; "
        f"$sc.Description = '{esc(description)}'; "
        "$sc.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _register_uninstaller(install_dir: Path, version: str, icon_path: Path, uninstall_cmd: str) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_REG_PATH) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, APP_PUBLISHER)
        winreg.SetValueEx(key, "URLInfoAbout", 0, winreg.REG_SZ, APP_URL)
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(icon_path))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, uninstall_cmd)
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)


def _unregister_uninstaller() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_REG_PATH)
    except FileNotFoundError:
        pass


def _safe_chdir_temp() -> None:
    """Garante que o instalador nunca segure handle de diretorio dentro de install_dir/app."""
    try:
        os.chdir(tempfile.gettempdir())
    except OSError:
        pass


def _is_exe_locked(exe_path: Path) -> bool:
    if not exe_path.exists():
        return False
    try:
        with exe_path.open("r+b"):
            return False
    except OSError:
        return True


def _wait_for_app_exit(exe_path: Path, timeout_sec: float = 10.0) -> bool:
    if not exe_path.exists():
        return True
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if not _is_exe_locked(exe_path):
            return True
        time.sleep(0.35)
    return not _is_exe_locked(exe_path)


def _terminate_running_app(exe_path: Path, wait_sec: float = 5.0) -> None:
    if _wait_for_app_exit(exe_path, timeout_sec=wait_sec):
        return
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "ApexAI.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass
    _wait_for_app_exit(exe_path, timeout_sec=5.0)
    time.sleep(0.3)


def _desktop_dir() -> Path:
    # Suporta pasta Desktop redirecionada (ex: OneDrive) via PowerShell/User Shell Folders
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "[Environment]::GetFolderPath('Desktop')",
            ],
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
        if out:
            return Path(out)
    except Exception:
        pass
    return Path.home() / "Desktop"


def _start_menu_dir() -> Path:
    appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME


def perform_install(
    install_dir: Path,
    *,
    create_desktop: bool = True,
    create_start_menu: bool = True,
    create_mock_shortcut: bool = True,
    on_progress=None,
) -> Path:
    _safe_chdir_temp()
    payload_zip = _bundle_root() / "apex_ai_payload.zip"
    if not payload_zip.is_file():
        raise FileNotFoundError(f"Pacote interno não encontrado: {payload_zip}")

    version = _read_bundled_version()
    install_dir.mkdir(parents=True, exist_ok=True)
    app_dir = install_dir / "app"
    staging_dir = install_dir / "app_staging"
    backup_dir = install_dir / "app_old"
    exe_path = app_dir / "ApexAI.exe"

    # 1) Extrai primeiro em staging (se falhar, a instalacao atual permanece intacta)
    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(payload_zip, "r") as zf:
        members = zf.infolist()
        total = max(1, len(members))
        for idx, member in enumerate(members, start=1):
            zf.extract(member, staging_dir)
            if on_progress and (idx % 20 == 0 or idx == total):
                pct = 10 + int((idx / total) * 65)
                on_progress(pct, f"Preparando arquivos ({idx}/{total})...")

    if not (staging_dir / "ApexAI.exe").is_file():
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise RuntimeError("Pacote de atualização inválido: ApexAI.exe ausente após extração.")

    # 2) So encerra o app antigo depois que o staging esta 100% pronto
    if on_progress:
        on_progress(78, "Encerrando instância aberta do Apex AI...")
    _terminate_running_app(exe_path, wait_sec=5.0)

    # 3) Troca atomica segura de app_dir (preserva user_data/ com .env, settings.yaml e sessoes)
    if on_progress:
        on_progress(82, "Aplicando nova versão (mantendo suas configurações)...")
    if app_dir.exists():
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        swapped = False
        for _ in range(10):
            try:
                app_dir.rename(backup_dir)
                swapped = True
                break
            except OSError:
                time.sleep(0.4)

        if swapped:
            try:
                staging_dir.rename(app_dir)
            except Exception:
                # Reverte se o rename de staging falhar
                if not app_dir.exists() and backup_dir.exists():
                    try:
                        backup_dir.rename(app_dir)
                    except OSError:
                        pass
                raise
            shutil.rmtree(backup_dir, ignore_errors=True)
        else:
            # Fallback: substitui apenas itens internos de app_dir sem exigir remover a raiz app/
            for child in list(app_dir.iterdir()):
                for _ in range(10):
                    try:
                        if child.is_dir():
                            shutil.rmtree(child)
                        else:
                            child.unlink(missing_ok=True)
                        break
                    except OSError:
                        time.sleep(0.4)
            for child in list(staging_dir.iterdir()):
                dest = app_dir / child.name
                if dest.exists():
                    if dest.is_dir():
                        shutil.rmtree(dest, ignore_errors=True)
                    else:
                        dest.unlink(missing_ok=True)
                shutil.move(str(child), str(dest))
            shutil.rmtree(staging_dir, ignore_errors=True)
    else:
        staging_dir.rename(app_dir)

    # 4) Icone estavel fora de app/ para nunca quebrar atalhos durante atualizacoes
    icon_dest = install_dir / "apex_ai.ico"
    bundled_ico = _bundle_root() / "apex_ai.ico"
    app_ico = app_dir / "_internal" / "assets" / "branding" / "apex_ai.ico"
    if bundled_ico.is_file():
        shutil.copy2(bundled_ico, icon_dest)
    elif app_ico.is_file():
        shutil.copy2(app_ico, icon_dest)
    elif not icon_dest.is_file():
        icon_dest = exe_path

    # Copia o proprio instalador como desinstalador local
    uninstaller_exe = install_dir / "Uninstall_ApexAI.exe"
    if getattr(sys, "frozen", False):
        try:
            shutil.copy2(Path(sys.executable).resolve(), uninstaller_exe)
            uninstall_cmd = f'"{uninstaller_exe}" --uninstall --install-dir "{install_dir}"'
        except Exception:
            uninstall_cmd = f'cmd /c rmdir /s /q "{app_dir}"'
    else:
        uninstall_cmd = f'cmd /c rmdir /s /q "{app_dir}"'

    if on_progress:
        on_progress(90, "Criando atalhos e ícones no Windows...")

    if create_desktop:
        desk = _desktop_dir()
        _create_windows_shortcut(
            desk / "Apex AI.lnk",
            exe_path,
            icon_path=icon_dest,
            description="Apex AI — Engenheiro de Corrida para iRacing",
        )
        if create_mock_shortcut:
            _create_windows_shortcut(
                desk / "Apex AI (Teste Mock).lnk",
                exe_path,
                arguments="--mode mock",
                icon_path=icon_dest,
                description="Apex AI em modo simulado (sem precisar abrir o iRacing)",
            )

    if create_start_menu:
        sm = _start_menu_dir()
        _create_windows_shortcut(sm / "Apex AI.lnk", exe_path, icon_path=icon_dest)
        if create_mock_shortcut:
            _create_windows_shortcut(
                sm / "Apex AI (Teste Mock).lnk",
                exe_path,
                arguments="--mode mock",
                icon_path=icon_dest,
            )
        if uninstaller_exe.is_file():
            _create_windows_shortcut(
                sm / "Desinstalar Apex AI.lnk",
                uninstaller_exe,
                arguments=f'--uninstall --install-dir "{install_dir}"',
                icon_path=icon_dest,
                description="Remover Apex AI do Windows",
            )

    if on_progress:
        on_progress(96, "Registrando aplicativo no Windows...")
    _register_uninstaller(install_dir, version, icon_dest, uninstall_cmd)

    if on_progress:
        on_progress(100, f"Apex AI v{version} instalado com sucesso!")
    return exe_path


def perform_uninstall(install_dir: Path) -> None:
    _safe_chdir_temp()
    app_dir = install_dir / "app"
    _terminate_running_app(app_dir / "ApexAI.exe", wait_sec=6.0)
    if app_dir.exists():
        shutil.rmtree(app_dir, ignore_errors=True)
    desk = _desktop_dir()
    for name in ("Apex AI.lnk", "Apex AI (Teste Mock).lnk"):
        (desk / name).unlink(missing_ok=True)
    sm = _start_menu_dir()
    if sm.exists():
        shutil.rmtree(sm, ignore_errors=True)
    _unregister_uninstaller()


def _launch_app(exe_path: Path) -> None:
    if exe_path.is_file():
        subprocess.Popen(
            [str(exe_path)],
            cwd=str(exe_path.parent),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
        )


def run_gui(default_dir: Path) -> int:
    version = _read_bundled_version()
    root = tk.Tk()
    root.title(f"Instalador — {APP_NAME} v{version}")
    root.resizable(False, False)
    root.configure(bg="#0e1319")

    ico_file = _bundle_root() / "apex_ai.ico"
    if not ico_file.is_file():
        ico_file = _bundle_root() / "assets" / "branding" / "apex_ai.ico"
    if ico_file.is_file():
        try:
            root.iconbitmap(str(ico_file))
        except Exception:
            pass

    win_w = 640

    # 1) Banner superior (proporcao elegante sem esmagar o conteudo)
    banner_file = _bundle_root() / "apex_ai_banner.png"
    if not banner_file.is_file():
        banner_file = _bundle_root() / "assets" / "branding" / "apex_ai_banner.png"
    if Image is not None and ImageTk is not None and banner_file.is_file():
        img = Image.open(banner_file)
        # Recorte suave nas bordas superior/inferior para manter aspecto limpo em 640x185
        iw, ih = img.size
        target_ratio = win_w / 185.0
        cur_ratio = iw / ih
        if cur_ratio < target_ratio:
            new_h = int(iw / target_ratio)
            top = max(0, (ih - new_h) // 2)
            img = img.crop((0, top, iw, top + new_h))
        img = img.resize((win_w, 185), Image.Resampling.LANCZOS)
        banner_photo = ImageTk.PhotoImage(img)
        lbl_ban = tk.Label(root, image=banner_photo, bg="#0e1319", bd=0)
        lbl_ban.image = banner_photo  # type: ignore[attr-defined]
        lbl_ban.pack(side="top", fill="x")
    else:
        hdr = tk.Frame(root, bg="#141d29", height=84)
        hdr.pack(side="top", fill="x")
        tk.Label(
            hdr,
            text=f"APEX AI v{version} — INSTALADOR OFICIAL",
            fg="#56c8ff",
            bg="#141d29",
            font=("Segoe UI", 16, "bold"),
        ).pack(pady=24)

    # 2) Rodape fixo na parte inferior (sempre 100% visivel em qualquer DPI do Windows!)
    footer = tk.Frame(root, bg="#131a24", padx=24, pady=14)
    footer.pack(side="bottom", fill="x")
    tk.Frame(root, bg="#253244", height=1).pack(side="bottom", fill="x")

    # 3) Corpo central
    body = tk.Frame(root, bg="#0e1319", padx=24, pady=14)
    body.pack(side="top", fill="both", expand=True)

    tk.Label(
        body,
        text=f"Instalar {APP_NAME} v{version} (tudo incluso — não precisa instalar Python!)",
        fg="#eef3f8",
        bg="#0e1319",
        font=("Segoe UI", 11, "bold"),
        anchor="w",
    ).pack(fill="x")

    tk.Label(
        body,
        text="Pasta de instalação (suas configurações e chave API ficam preservadas nas atualizações):",
        fg="#95a4b8",
        bg="#0e1319",
        font=("Segoe UI", 9),
        anchor="w",
    ).pack(fill="x", pady=(8, 4))

    dir_var = tk.StringVar(value=str(default_dir))
    dir_row = tk.Frame(body, bg="#0e1319")
    dir_row.pack(fill="x")
    ent_dir = tk.Entry(
        dir_row,
        textvariable=dir_var,
        bg="#161f2b",
        fg="#eef3f8",
        insertbackground="#56c8ff",
        relief="flat",
        font=("Segoe UI", 10),
    )
    ent_dir.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))

    def _browse() -> None:
        chosen = filedialog.askdirectory(initialdir=dir_var.get())
        if chosen:
            dir_var.set(chosen)

    btn_browse = tk.Button(
        dir_row,
        text="Alterar...",
        command=_browse,
        bg="#1f2a38",
        fg="#eef3f8",
        activebackground="#2a3a4d",
        activeforeground="#ffffff",
        relief="flat",
        padx=12,
        pady=5,
        cursor="hand2",
        font=("Segoe UI", 9, "bold"),
    )
    btn_browse.pack(side="right")

    var_desktop = tk.BooleanVar(value=True)
    var_start = tk.BooleanVar(value=True)
    var_mock = tk.BooleanVar(value=True)
    var_launch = tk.BooleanVar(value=True)

    chk_kw = dict(
        bg="#0e1319",
        fg="#dce6f2",
        selectcolor="#162230",
        activebackground="#0e1319",
        activeforeground="#ffffff",
        font=("Segoe UI", 10),
        anchor="w",
    )
    tk.Checkbutton(body, text="Criar ícone do Apex AI na Área de Trabalho", variable=var_desktop, **chk_kw).pack(
        fill="x", pady=(10, 2)
    )
    tk.Checkbutton(body, text="Criar atalho no Menu Iniciar", variable=var_start, **chk_kw).pack(fill="x", pady=2)
    tk.Checkbutton(
        body,
        text="Criar atalho 'Apex AI (Teste Mock)' para testar sem abrir o iRacing",
        variable=var_mock,
        **chk_kw,
    ).pack(fill="x", pady=2)
    tk.Checkbutton(body, text="Abrir o Apex AI automaticamente ao concluir", variable=var_launch, **chk_kw).pack(
        fill="x", pady=2
    )

    style = ttk.Style()
    style.theme_use("clam")
    style.configure("Apex.Horizontal.TProgressbar", troughcolor="#161f2b", background="#2fd675", bordercolor="#243142")
    pbar = ttk.Progressbar(body, style="Apex.Horizontal.TProgressbar", maximum=100, mode="determinate")
    pbar.pack(fill="x", pady=(12, 4))

    lbl_status = tk.Label(body, text="Pronto para instalar.", fg="#7dd3fc", bg="#0e1319", font=("Segoe UI", 9), anchor="w")
    lbl_status.pack(fill="x")

    state = {"installing": False, "installed_exe": None}

    def _on_install() -> None:
        if state["installing"]:
            return
        state["installing"] = True
        btn_install.config(state="disabled", text="Instalando...")
        btn_cancel.config(state="disabled")
        target_dir = Path(dir_var.get().strip() or str(default_dir))

        def _prog(pct: int, msg: str) -> None:
            root.after(0, lambda: (pbar.config(value=pct), lbl_status.config(text=msg)))

        def _worker() -> None:
            try:
                exe = perform_install(
                    target_dir,
                    create_desktop=var_desktop.get(),
                    create_start_menu=var_start.get(),
                    create_mock_shortcut=var_mock.get(),
                    on_progress=_prog,
                )
                state["installed_exe"] = exe

                def _finish() -> None:
                    if var_launch.get():
                        _launch_app(exe)
                    messagebox.showinfo(
                        f"{APP_NAME} Instalado",
                        f"{APP_NAME} v{version} foi instalado com sucesso!\n\n"
                        f"Pasta: {target_dir}\n"
                        "Você já pode abrir pelo ícone criado na Área de Trabalho.",
                    )
                    root.destroy()

                root.after(0, _finish)
            except Exception as exc:
                def _fail() -> None:
                    state["installing"] = False
                    btn_install.config(state="normal", text="Instalar Agora")
                    btn_cancel.config(state="normal")
                    lbl_status.config(text=f"Erro: {exc}", fg="#fca5a5")
                    messagebox.showerror("Erro na Instalação", str(exc))

                root.after(0, _fail)

        threading.Thread(target=_worker, daemon=True).start()

    btn_cancel = tk.Button(
        footer,
        text="Cancelar",
        command=root.destroy,
        bg="#1f2a38",
        fg="#eef3f8",
        activebackground="#2a3a4d",
        activeforeground="#ffffff",
        relief="flat",
        padx=18,
        pady=8,
        cursor="hand2",
        font=("Segoe UI", 10, "bold"),
    )
    btn_cancel.pack(side="left")

    btn_install = tk.Button(
        footer,
        text="Instalar Agora",
        command=_on_install,
        bg="#16794b",
        fg="#ffffff",
        activebackground="#1d965d",
        activeforeground="#ffffff",
        relief="flat",
        padx=24,
        pady=8,
        cursor="hand2",
        font=("Segoe UI", 10, "bold"),
    )
    btn_install.pack(side="right")

    # Ajusta tamanho automaticamente ao conteudo real (respeita DPI 100%/125%/150%) e centraliza na tela
    root.update_idletasks()
    final_w = max(win_w, root.winfo_reqwidth())
    final_h = root.winfo_reqheight() + 8
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    pos_x = max(20, (screen_w - final_w) // 2)
    pos_y = max(20, (screen_h - final_h) // 2)
    root.geometry(f"{final_w}x{final_h}+{pos_x}+{pos_y}")

    root.mainloop()
    return 0


def main() -> int:
    _safe_chdir_temp()
    parser = argparse.ArgumentParser(description="Instalador oficial do Apex AI")
    parser.add_argument("--silent", action="store_true", help="Instala/atualiza silenciosamente sem janela")
    parser.add_argument("--relaunch", action="store_true", help="Reabre o Apex AI apos instalacao silenciosa")
    parser.add_argument("--uninstall", action="store_true", help="Desinstala o Apex AI")
    parser.add_argument("--install-dir", type=Path, default=_default_install_dir(), help="Pasta de instalacao")
    args = parser.parse_args()

    try:
        if args.uninstall:
            perform_uninstall(args.install_dir)
            if not args.silent:
                root = tk.Tk()
                root.withdraw()
                messagebox.showinfo(
                    f"{APP_NAME} Removido",
                    f"{APP_NAME} foi desinstalado.\n\n"
                    "Suas configurações pessoais (user_data) foram mantidas por segurança.",
                )
                root.destroy()
            return 0

        if args.silent:
            exe = perform_install(
                args.install_dir,
                create_desktop=True,
                create_start_menu=True,
                create_mock_shortcut=True,
            )
            if args.relaunch:
                _launch_app(exe)
            return 0

        return run_gui(args.install_dir)
    except Exception as exc:
        log_path = args.install_dir / "user_data" / "logs" / "installer.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] ERRO: {exc}\n")
                fh.write(traceback.format_exc())
        except Exception:
            pass
        if not args.silent:
            try:
                root = tk.Tk()
                root.withdraw()
                messagebox.showerror(
                    f"Erro — {APP_NAME}",
                    f"Falha ao executar o instalador:\n{exc}\n\nLog salvo em:\n{log_path}",
                )
                root.destroy()
            except Exception:
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
