"""Script de entrada do PyInstaller (precisa ser um arquivo fora do pacote)."""

import sys

from dbcheckup.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
