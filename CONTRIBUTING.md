# Contributing

hecras-bmi is a standalone BMI for HEC-RAS: any BMI framework or driver can use it. It was written so that HEC-RAS
can run a day at a time beside a basin model and be coupled through a daily ledger that must conserve, as
[Basin Ledger](https://github.com/northlinehydrology/basinledger) does. So the promise it makes is: **every value
is HEC-RAS's own, from HEC's unchanged solver, in SI converted exactly, and every input is the value HEC-RAS took.**

## Ways to contribute

- **Report a bug.** Open an issue with your HEC-RAS version, platform and Python, what you ran and what happened. A
  small public model that shows it is the most useful thing to attach.
- **Share a test model.** The tests run on HEC's Bald Eagle examples. Public models with lateral inflows, storage
  areas, 1D/2D connections, SI units or rain on a 2D mesh would widen them most.
- **Ask for a variable or input.** Say what you want to read or set, where HEC-RAS keeps it, and what you would check
  it against.
- **Pull requests** are welcome for fixes, variables, tests and documentation. For a larger change (a new HEC-RAS
  version, the Windows engine), open an issue first.

## Rules for changes

1. **HEC-RAS's numbers, not ours.** A volume is one HEC-RAS integrated, never an integral of its output the wrapper
   computes. The one exception is an input's own water, which is the integral of the series as written.
2. **HEC's solver, unchanged.** The wrapper writes the files around the solver and reads its results. No HEC
   software is in this repository or its packages.
3. **Inputs reach HEC-RAS exactly as read back.** A new input is written where the engine reads it (found by
   experiment, `docs/hecras-notes.md`), and reading it back gives the value as written.
4. **HEC-RAS's behavior is written down.** Anything a coupling has to know about (formats, where a value is read,
   units, restarts) goes in `docs/hecras-notes.md` with how it was found and a test where one can hold it.
5. **Plain writing.** Documentation and comments say what the code does and why, plainly.

## Running the checks

```bash
uv sync
uv run pytest
uv run python tools/bmi_conformance.py baldeagle-1d
```

Tests that run HEC-RAS need HEC's Linux engine and the staged example models (README, Tests). CI runs the tests that
need neither on Linux, macOS and Windows, and on Linux the whole suite and CSDMS's BMI conformance tests with HEC's
engine on the three examples in `tests/data/models`. The water quality restart test needs the Windows water quality
engine and runs locally (`HECRAS_BMI_WQ=1`).

## Releasing

A release sets the version in `pyproject.toml`, `src/hecras_bmi/__init__.py` and `CITATION.cff`, turns
`## Unreleased` in `CHANGELOG.md` into `## <version> (<date>)`, and pushes a tag `v<version>`. The publish
workflow checks the four agree, builds and checks the wheel on Linux, macOS and Windows, sends it to PyPI by trusted
publishing, and makes a GitHub release from the changelog's section, which Zenodo archives with a DOI.

## Conduct

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## License of contributions

Everything here is under the BSD 3-Clause license. By opening a pull request you agree to license your
contribution that way.
