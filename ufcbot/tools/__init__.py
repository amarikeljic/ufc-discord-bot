"""Jobs a person runs by hand, each with ``python -m ufcbot.tools.<name>``.

train     refresh the dataset and retrain the model
careers   build or top up the professional-career cache the model trains on
odds      fetch the archive of sportsbook lines that the benchmark reads
evaluate  score the model by rolling origin and choose its Elo K
benchmark compare the model with the betting market on the same fights

The bot imports one thing from here, the nightly career top-up in ``careers``.
"""
