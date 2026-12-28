"""The PC's side of a drive: from the Pi's journal to the drive's folder.

The Pi keeps what it and the adapter said to each other (``journal.py``). Everything that is
made of that is made here, and can be made again whenever a formula or a rule changes:

* ``decode``: what each exchange in a journal was, and what it says.
* ``rows``: the readings as rows, the way ``log.csv`` has them.
* ``replay``: an adapter that answers from a journal, so the code that reads a car's codes,
  readiness and self-tests can read them from a drive.
* ``build``: journal in, ``log.csv`` and the report out.
* ``compare``: a drive built here against the files the logger in the car wrote for it
  (``wrangler-obd from-journal``).

Nothing here talks to an adapter, so none of it is sent to the Pi.
"""
