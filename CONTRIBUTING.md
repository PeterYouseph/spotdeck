# Contributing to SpotDeck

Thanks for your interest in contributing to **SpotDeck**!

## Local Development

```bash
git clone https://github.com/PeterYouseph/spotdeck.git
cd spotdeck
uv sync --extra dev
uv run pytest -v
```

## Versioning & Commit Conventions
- **Commits:** Follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`).
- **Versioning:** SpotDeck follows [Semantic Versioning](https://semver.org/) (`MAJOR.MINOR.PATCH`). Update `pyproject.toml`, `spotdeck/__init__.py`, and `CHANGELOG.md` together for releases, and tag releases with annotated tags (`git tag -a vX.Y.Z -m "Release vX.Y.Z"`).
- **Security:** Never commit Spotify Client IDs, OAuth tokens, `.db` history files, or downloaded helper binaries.
