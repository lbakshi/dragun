# Training work

This Python project is for reproducible model training experiments. Tinker runs
model operations remotely; the local SDK submits requests and manages results.
Data preparation, run configuration, and weight-handling code belong here as
they are developed. Training data and downloaded weights do not belong in Git.

## Setup

Install [uv](https://docs.astral.sh/uv/) and, from this directory, run:

```sh
uv sync --locked
uv run tinker auth login
uv run tinker auth status
```

Alternatively, set `TINKER_API_KEY` in your environment; do not commit or
paste credentials into the repository. Tinker's quickstart also describes
account and billing setup: https://tinker-docs.thinkingmachines.ai/tinker/quickstart/.

## Data and weights

The repository-root `dataset/` is ignored by Git and has an existing S3 pull
workflow documented in `engineering/infrastructure/terraform/dataset/README.md`.
Keep reusable preparation code and experiment settings in this project; record
the input dataset, model, and checkpoint for each future run.

Tinker checkpoints are remote. The SDK CLI can download a training or external
weights checkpoint locally; see `uv run tinker checkpoint download --help`.
Choose the checkpoint and an explicit destination, such as the ignored
repository-root `artifacts/` directory. Downloading a training checkpoint first
exports it through a temporary training session; consult the CLI help before
running it. A downloaded adapter is tied to its compatible base model and is
not necessarily a complete standalone model. No training or export workflow
has been implemented yet.
