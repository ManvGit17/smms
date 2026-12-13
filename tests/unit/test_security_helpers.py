"""Password policy, hashing, signed tokens and CSRF tokens: pure functions."""

import datetime as dt

import jwt
import pytest
from pwdlib import PasswordHash
from pwdlib.hashers.bcrypt import BcryptHasher

from backend.app.core import security

KEY = "k" * 40
HASH = b"$argon2id$v=19$m=65536,t=3,p=4$examplesaltexamplesalt$examplehashexamplehashexamplehashexamplehas"


class TestPasswordPolicy:
    @pytest.mark.parametrize(
        "password, ok",
        [
            ("a" * 14, False),
            ("a" * 15, True),
            ("a" * 128, True),
            ("a" * 129, False),
            ("€" * 100, True),  # no 72-byte limit any more: Argon2 has none
            ("", False),
            (None, False),
            (123456789012345, False),
        ],
    )
    def test_policy(self, password, ok):
        assert (security.password_problem(password) is None) is ok

    def test_no_composition_rules(self):
        assert security.password_problem("only lowercase words here") is None


class TestHashing:
    def test_new_hashes_are_argon2id(self):
        assert security.hash_password("a long enough passphrase").startswith(b"$argon2id$")

    def test_hashes_are_salted(self):
        assert security.hash_password("same passphrase here") != security.hash_password(
            "same passphrase here"
        )

    def test_verify_current_hash_needs_no_upgrade(self):
        stored = security.hash_password("a long enough passphrase")
        assert security.verify_and_upgrade("a long enough passphrase", stored) == (True, None)

    def test_wrong_password_is_rejected(self):
        stored = security.hash_password("a long enough passphrase")
        assert security.verify_and_upgrade("not the passphrase!", stored) == (False, None)

    def test_old_bcrypt_hash_still_verifies_and_is_upgraded_to_argon2id(self):
        bcrypt_hash = PasswordHash((BcryptHasher(),)).hash("a long enough passphrase").encode()
        ok, upgraded = security.verify_and_upgrade("a long enough passphrase", bcrypt_hash)
        assert ok is True
        assert upgraded is not None and upgraded.startswith(b"$argon2id$")
        # and the upgraded hash then verifies on its own
        assert security.verify_and_upgrade("a long enough passphrase", upgraded) == (True, None)

    def test_wrong_password_against_bcrypt_never_upgrades(self):
        bcrypt_hash = PasswordHash((BcryptHasher(),)).hash("a long enough passphrase").encode()
        assert security.verify_and_upgrade("wrong passphrase!!", bcrypt_hash) == (False, None)

    @pytest.mark.parametrize("stored", [None, b"", b"not a hash", b"$2b$12$tooshort"])
    def test_garbage_stored_hash_is_a_failed_login_not_an_error(self, stored):
        assert security.verify_and_upgrade("anything at all here", stored) == (False, None)


class TestTokens:
    def test_round_trip(self):
        token = security.encode_token(KEY, "reset", dt.timedelta(minutes=5), {"em": "u@x.com"})
        claims = security.decode_token(KEY, token, "reset")
        assert claims is not None and claims["em"] == "u@x.com"

    def test_a_token_is_only_good_for_its_own_purpose(self):
        token = security.encode_token(KEY, "reset", dt.timedelta(minutes=5), {"em": "u@x.com"})
        for other in ("access", "verify", "invite"):
            assert security.decode_token(KEY, token, other) is None

    def test_expired_token_rejected(self):
        token = security.encode_token(KEY, "access", dt.timedelta(seconds=-1))
        assert security.decode_token(KEY, token, "access") is None

    def test_tampered_token_rejected(self):
        token = security.encode_token(KEY, "access", dt.timedelta(minutes=5))
        assert (
            security.decode_token(
                KEY, token[:-3] + ("AAA" if token[-3:] != "AAA" else "BBB"), "access"
            )
            is None
        )

    def test_other_key_rejected(self):
        token = security.encode_token("x" * 40, "access", dt.timedelta(minutes=5))
        assert security.decode_token(KEY, token, "access") is None

    def test_unsigned_token_rejected(self):
        """The classic attack: a token that claims no signature algorithm at all."""
        forged = jwt.encode(
            {
                "typ": "access",
                "iat": dt.datetime.now(dt.UTC),
                "exp": dt.datetime.now(dt.UTC) + dt.timedelta(minutes=5),
            },
            key="",
            algorithm="none",
        )
        assert security.decode_token(KEY, forged, "access") is None

    def test_missing_required_claims_rejected(self):
        bare = jwt.encode({"typ": "access"}, KEY, algorithm="HS256")
        assert security.decode_token(KEY, bare, "access") is None

    def test_garbage_is_not_an_error(self):
        assert security.decode_token(KEY, "definitely.not.atoken", "access") is None

    def test_every_token_has_its_own_id(self):
        a = security.encode_token(KEY, "access", dt.timedelta(minutes=1))
        b = security.encode_token(KEY, "access", dt.timedelta(minutes=1))
        assert (
            security.decode_token(KEY, a, "access")["jti"]
            != security.decode_token(KEY, b, "access")["jti"]
        )  # type: ignore[index]


class TestCsrfToken:
    def test_is_bound_to_one_access_token(self):
        assert security.csrf_token_for(KEY, "jti-1") == security.csrf_token_for(KEY, "jti-1")
        assert security.csrf_token_for(KEY, "jti-1") != security.csrf_token_for(KEY, "jti-2")

    def test_depends_on_the_secret(self):
        assert security.csrf_token_for(KEY, "jti-1") != security.csrf_token_for("z" * 40, "jti-1")


class TestFingerprintAndOpaqueTokens:
    def test_fingerprint_changes_with_the_hash(self):
        fp = security.password_fingerprint(HASH)
        assert security.fingerprint_matches(fp, HASH)
        assert not security.fingerprint_matches(fp, HASH + b"x")
        assert not security.fingerprint_matches(fp, None)

    def test_opaque_tokens_are_random_and_hashed_for_storage(self):
        a, b = security.new_opaque_token(), security.new_opaque_token()
        assert a != b and len(a) >= 43
        assert security.hash_opaque_token(a) != a and len(security.hash_opaque_token(a)) == 64
        assert security.hash_opaque_token(a) == security.hash_opaque_token(a)
