# Engine check — NOT study results

Everything in this directory came from a deliberately truncated run made while
building the engine:

    backtest.py run --universe both --quick --no-prereg-check \
      --start 2022-01-01 --end 2024-01-01 --cap-mode proxy

That is two years instead of eleven, one value of `k` instead of five, one
portfolio configuration instead of three, and a dollar-volume proxy instead of
market-cap ranking. It exists to show that the pipeline runs end to end and
that the verification suite passes on both universes — nothing here is a
finding, and no number in it belongs in the presentation.

`verification.txt` in each universe directory is the part worth reading: the
accounting identity, dollar neutrality, the shuffle test, the sign flip, and
the hand-checkable single-name trace all pass for Universe A and Universe B.

Delete this directory and run the real study once `preregistration.md` is
written and committed.
