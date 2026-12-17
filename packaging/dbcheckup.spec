# PyInstaller: gera o executável portátil do DB-Checkup (ADR-005). Use scripts/build_exe.py.
# Um único arquivo (onefile), sem console, com a interface compilada embutida.
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

ROOT = Path(SPECPATH).parent
WEB = ROOT / "src" / "dbcheckup" / "web"
ICON = ROOT / "packaging" / "icon" / "dbcheckup.ico"  # ícone do .exe, da janela e da barra de tarefas
if not (WEB / "index.html").is_file():
    raise SystemExit("Interface não compilada: rode `npm run build` em ui/ (o build_exe.py já faz).")

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    datas=[
        (str(WEB), "dbcheckup/web"),
        # pacote de regras embutido e o schema dele (ADR-007); jsonschema traz os metaschemas
        *collect_data_files("dbcheckup.rules", includes=["schema/*.json", "builtin/**/*.json"]),
        *collect_data_files("jsonschema_specifications"),
        *copy_metadata("dbcheckup"),
        *copy_metadata("keyring"),
    ],
    # keyring acha o cofre (Windows Credential Manager) pelos backends: entram todos
    # psycopg carrega a implementação binária (libpq embutida) só em tempo de execução
    binaries=collect_dynamic_libs("psycopg_binary"),
    hiddenimports=[
        *collect_submodules("dbcheckup"),
        *collect_submodules("keyring.backends"),
        *collect_submodules("psycopg"),
        *collect_submodules("psycopg_binary"),
    ],
    excludes=["tkinter", "unittest", "pydoc", "test"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="DB-Checkup",
    icon=str(ICON),
    console=False,
    debug=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
)
