"""Application configuration loading (mode, model, DB path, API key).

Loads the local .env and passes the key explicitly to the SDK; never exports
secrets to the shell. Implemented in a later phase (see docs/ARCHITECTURE.md).
"""
