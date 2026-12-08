"""
src/history -- download, store, check and reload HISTORICAL one-minute crypto bars.

Research and data only. Nothing in this package can create, send or suggest an order.
It reads market data from Alpaca (read-only) and saves it as CSV files.

Files:
    config.py       every setting in one place (folders, limits, timeouts)
    fetcher.py      talks to Alpaca; retries safely; turns the reply into a table
    store.py        writes and reads the CSV day files; never overwrites; fingerprints files
    downloader.py   the "plan -> download -> check -> store" workflow, one UTC day at a time
    loader.py       reads saved days back and sends them through the data-quality gate
    download.py     command-line tool:  python -m src.history.download ...
    show_history.py command-line tool:  python -m src.history.show_history ...
    example_load.py a tiny example of loading the saved CSV files with pandas
"""
