"""Converters from each source format to Akoma Ntoso (AKN) files, and the pipeline.

    raw files   data/raw/<jurisdiction>/<native_id>/<version_date>/
    AKN files   data/akn/<jurisdiction>/<native_id>/<lang>@<version_date>.xml
    manifest    data/akn/manifest.jsonl, one line per expression

Only Converter.fetch may use the network. convert() runs with sockets disabled.
"""
