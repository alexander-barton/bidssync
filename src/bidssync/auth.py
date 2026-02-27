"""Credential resolution: environment variable -> interactive prompt."""

import getpass
import os


def get_credential(service: str, key: str, prompt_label: str) -> str:
    """
    Resolve credential: env var BIDSSYNC_{SERVICE}_{KEY} -> interactive prompt.

    Examples:
        get_credential("xnat", "password", "XNAT password")
        -> checks BIDSSYNC_XNAT_PASSWORD, then prompts
        get_credential("redcap", "token", "REDCap API token")
        -> checks BIDSSYNC_REDCAP_TOKEN, then prompts
    """
    env_name = f"BIDSSYNC_{service.upper()}_{key.upper()}"
    value = os.environ.get(env_name)
    if value:
        return value
    return getpass.getpass(f"{prompt_label}: ")
