"""Evaluation harness (spec 070, ADR-0006 D6). ``python -m app.eval --help``.

Generation and scoring are separate: ``runner`` writes ``EvalRunRecord`` lines, ``scoring``
reads them and never calls an LLM. The contracts are in ``app.schemas.eval``.
"""
