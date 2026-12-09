# meci-runner-profiles

What a job sees on GitHub's hosted runner images, recorded on those images:
every command on `PATH` with the tool that owns it, path-valued environment
variables, folders actions expect, and on macOS the Xcode versions with their
simulator runtimes.

- `scripts/profile.py`: the recorder (Python standard library only).
- `.github/workflows/profiles.yml`: runs it daily on each image and commits
  `profiles/<image>.json` when something changed.

Only GitHub's public image contents live here. MeCI compares machines with
these profiles (OpenSpec change `find-machine-gaps` in the MeCI repo).
