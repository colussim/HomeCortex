# Platform dependency locks

- `voxtral-macos-arm64-py314.lock` records the separate Apple Silicon voice
  worker environment. Its direct dependencies are in the `voxtral` dependency
  group. It is installed independently of the Core and verification environments.

- `macos-arm64-py314.lock` is generated from the real HomeCortex Python 3.14
  environment supplied for Apple Silicon.
- `ventuno-arm64-py314.lock` will be generated only after the production
  VENTUNO Linux image, accelerator libraries and compatible Python version have
  been validated on hardware.
- `python-quality.lock` is a separate verification environment generated from
  the `quality` dependency group, with exact versions and distribution hashes.
  It is qualified without inference models or accelerator packages.

The lock files are complete installation snapshots. Direct project
dependencies and optional feature groups are declared in the root
`pyproject.toml`.

Regenerate only the verification lock with
`uv pip compile --group quality --python .venv/bin/python --generate-hashes --output-file requirements/python-quality.lock`.
Install it in an isolated environment with hash checking enabled. This lock does
not replace the production platform snapshot or qualify different target hardware.

