"""ssha filter: LDAP {SSHA} hash of a password (salted SHA-1, as
slappasswd), for the LDAP passwords of main/install_slapd and local/ldap."""

from __future__ import annotations

import base64
import hashlib


def ssha(password: str, salt: str) -> str:
    """{SSHA} hash of password with salt (a stable salt keeps the files of
    the role unchanged between runs)

    >>> ssha('secret', 'salt1234')
    '{SSHA}Wcm1xEisNjqp921ALcHfuQ7avFdzYWx0MTIzNA=='
    """
    salt_bytes = salt.encode("utf-8")
    digest = hashlib.sha1(password.encode("utf-8") + salt_bytes).digest()
    return "{SSHA}" + base64.b64encode(digest + salt_bytes).decode("ascii")


class FilterModule:
    """Ansible filters"""

    def filters(self) -> dict:
        return {"ssha": ssha}
