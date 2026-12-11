# Contributing to Vecture CLI

Thank you for helping improve **Vecture CLI** by **Isora Cloud Group**!

## Development Workflow

1. Fork and clone the repository.
2. Create an isolated branch (`feat/<topic>` or `fix/<topic>`).
3. Install in editable mode:
   ```bash
   pip install -e .
   ```
4. Follow every rule in [`CLAUDE.md`](CLAUDE.md):
   * Keep 100% of code, UI copy, docstrings, comments, and documentation in English.
   * Always refer to APM modes as **Isolated** (`iso`) or **Standalone** (`std`).
   * Never pass secrets via command-line arguments or store passwords in SQLite logs.
5. Add unit tests under [`tests/`](tests/) covering any new behavior and run:
   ```bash
   python -m unittest discover -s tests -v
   ```
6. Open a Pull Request using the repository template.
