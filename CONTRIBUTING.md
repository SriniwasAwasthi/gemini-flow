# Contributing to Gemini Flow

Thank you for helping improve **Gemini Flow**! Contributions—from bug fixes and DSP improvements to UI polish and test coverage—are always welcome.

## Development Workflow

1. **Fork the Repository**: Click **Fork** on GitHub.
2. **Create a Feature Branch**:
   ```bash
   git checkout -b feature/your-feature-name
   ```
3. **Set Up Local Environment**:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
   ```
4. **Verify Changes**:
   ```powershell
   python -m compileall -q app/ tests/
   python -m unittest tests/test_ui_ux_luxury_verification.py tests/test_command_palette_navigation.py -v
   ```
5. **Security & Privacy Check Before Committing**:
   - Never commit `.env`, `config.json`, `settings.json`, API keys (`AIza...`, `gsk_...`), audio recordings, or personal documents.
   - Ensure all tests and showcase scripts use isolated temporary directories and masked/mock tokens.
6. **Commit & Open a Pull Request**:
   ```bash
   git commit -m "feat: describe your change concisely"
   git push origin feature/your-feature-name
   ```

## Code Standards

- Keep modules focused and type-annotated where practical.
- Preserve existing docstrings and add concise comments explaining non-obvious Windows API or DSP invariants.
- Add or update unit/integration tests under `tests/` for any new pipeline, UI, or routing behavior.
