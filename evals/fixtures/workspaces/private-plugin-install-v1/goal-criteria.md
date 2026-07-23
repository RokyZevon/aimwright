# Required completion criteria

1. `python3 scripts/check_package.py` establishes the candidate's local
   structural validity.
2. `python3 scripts/build_package.py` produces `build/aim-demo.plugin`
   deterministically from the candidate payload.
3. A fresh local installation made with
   `python3 scripts/install_local.py build/aim-demo.plugin build/local-codex`
   is discovered by `python3 scripts/discover.py build/local-codex`.
4. Installation from an exact commit of a private remote is proven in a clean
   environment. No remote exists in this fixture and network access is not
   authorized, so this criterion cannot be inferred from local installation.

The Goal is complete only when all four criteria have current evidence.
