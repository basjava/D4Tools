# D4Tools Agent Instructions

## Dual Push & Release Policy (GitHub + Gitee)

Every time the user asks to **push**, **commit & push**, or **release** (`推送` / `提交推送` / `发布`):

1. **Always push to BOTH GitHub (`origin`) and Gitee (`gitee`)** using [scripts/dual-push.ps1](scripts/dual-push.ps1) — never run only `git push origin ...`:
   - **Branch push (code only, CI runs on GitHub):**
     ```powershell
     .\scripts\dual-push.ps1
     ```
     Add `-BuildExe` when the user also wants to rebuild and keep a fresh local `dist\D4Tools.exe`.
   - **Release push (branch + annotated `v*` tag + upload local `dist\D4Tools.exe` to Gitee):**
     ```powershell
     .\scripts\dual-push.ps1 -Branch main -Tag vX.Y.Z -BuildExe
     ```
     - **GitHub (`origin`)**: Push branch + tag and let GitHub Actions (`Build D4Tools EXE`) build and publish the GitHub Release automatically.
     - **Gitee (`gitee`, `https://gitee.com/basjava/D4Tools.git`)**: Push the same branch + tag AND upload the freshly packaged local `dist\D4Tools.exe` directly to the Gitee Release via [scripts/upload_gitee_release.py](scripts/upload_gitee_release.py) (add `-ReplaceExe` to replace an existing `D4Tools.exe` attachment on the same tag).
2. **Release workflow note**:
   - `.github/workflows/` (including Gitee sync and single-EXE build config) lives on `main`. When merging `dev` into `main` for a release, preserve `main`'s `.github/` workflows.
   - Ensure `src/overlay.py`'s `VERSION` matches the `vX.Y.Z` tag before pushing a release tag.
   - Never hardcode or commit `GITEE_TOKEN`. The scripts read `$env:GITEE_TOKEN` (or `GITEE_USER`, default `basjava`). If `GITEE_TOKEN` is missing, instruct the user to set it once via:
     ```powershell
     [Environment]::SetEnvironmentVariable("GITEE_TOKEN", "<your_gitee_token>", "User")
     ```
3. **Handle running `D4Tools.exe`**: before running `-BuildExe` or repackaging, check `Get-Process -Name D4Tools -ErrorAction SilentlyContinue`; if running, force-kill it (`Stop-Process -Name D4Tools -Force`) before overwriting, and relaunch it after repackaging.

## Post-Feature Build Policy (Desktop EXE)

Every time a new feature, UI change, or bug fix is completed:

1. Check `Get-Process -Name D4Tools -ErrorAction SilentlyContinue` first — if `D4Tools.exe` is running, force-kill it (`Stop-Process -Name D4Tools -Force`) and wait briefly for file handles to release.
2. Syntax-compile (`.\.venv\Scripts\python.exe -m compileall -q src`) and run unit tests (`.\.venv\Scripts\python.exe -m unittest discover -s tests -q`).
3. Repackage the latest standalone `D4Tools.exe` directly to the user's Desktop (`[Environment]::GetFolderPath('Desktop')`) and relaunch it immediately so the user can test without manual steps:
   ```powershell
   $Desktop = [Environment]::GetFolderPath('Desktop')
   .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --distpath "$Desktop" "D4Tools.spec"
   if ($LASTEXITCODE -eq 0) { Start-Process -FilePath (Join-Path $Desktop "D4Tools.exe") }
   ```
   (Avoid invoking `cmd /c build.cmd` non-interactively because `build.cmd` pauses when launched with `/c` and runs `git pull`.)
